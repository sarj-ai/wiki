from copy import deepcopy
from dataclasses import dataclass
from itertools import pairwise

from pydantic import JsonValue
import pytest

from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.executor import list_font_anchors
from app.document_transform.gateway import NativeDocumentSnapshot
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import parse_google_document
from app.document_transform.native_fonts.defense import (
    defend_native_font_requests,
    preserved_native_font_blocks,
)
from app.document_transform.native_fonts.proof import (
    NativeFontVerificationPolicy,
    capture_native_font_proof,
    verify_native_font_proof,
)
from app.document_transform.native_table_font import (
    TableFontPlan,
    plan_table_fonts,
    project_table_fonts,
    script_font_proof_document,
    table_font_proof_matches,
    table_font_requests,
)
from app.document_transform.readability_json import array, bulletless_document, integer, obj
from app.document_transform.source_access import NativeSourceAccess, PersonalDrive
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, DocsTabId, FileId
from tests.bulk_round6_support import BulkDrive, bulk_user
from tests.native_table_style_support import (
    Json,
    apply_table_requests,
    body_content,
    paragraph_parts,
    run_style,
    text_run,
    utf16,
)


LIST_START = 1
TAB = DocsTabId("tab-a")
NUNITO: Json = {"fontFamily": "Nunito", "weight": 400}
ARIAL: Json = {"fontFamily": "Arial", "weight": 400}
MONO: Json = {"fontFamily": "Roboto Mono", "weight": 400}
LINK: Json = {
    "link": {"url": "https://example.com/faq"},
    "underline": True,
    "foregroundColor": {"color": {"rgbColor": {"blue": 0.93333334}}},
}

type Run = tuple[str, Json]


def _item(start: int, runs: list[Run], *, terminator: Json | None = None) -> Json:
    elements: list[Json] = []
    cursor = start
    pieces = (
        [*runs[:-1], (runs[-1][0] + "\n", runs[-1][1])]
        if terminator is None
        else [*runs, ("\n", terminator)]
    )
    for content, style in pieces:
        elements.append(
            {
                "startIndex": cursor,
                "endIndex": cursor + utf16(content),
                "textRun": {"content": content, "textStyle": deepcopy(style)},
            }
        )
        cursor += utf16(content)
    return {
        "startIndex": start,
        "endIndex": cursor,
        "paragraph": {
            "bullet": {"listId": "kix.list.1", "textStyle": {}},
            "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
            "elements": list(elements),
        },
    }


def _document(*items: list[Run]) -> Json:
    content: list[JsonValue] = [{"endIndex": 1, "sectionBreak": {"sectionStyle": {}}}]
    document: Json = {
        "documentId": "source",
        "revisionId": "revision-1",
        "tabs": [
            {
                "tabProperties": {"tabId": TAB},
                "documentTab": {
                    "body": {"content": content},
                    "namedStyles": {"styles": [{"namedStyleType": "NORMAL_TEXT", "textStyle": {}}]},
                    "lists": {"kix.list.1": {"listProperties": {"nestingLevels": [{}]}}},
                },
            }
        ],
    }
    cursor = LIST_START
    for runs in items:
        paragraph = _item(cursor, runs)
        content.append(paragraph)
        cursor = integer(paragraph["endIndex"])
    return document


def _items(document: Json) -> list[Json]:
    content = array(obj(obj(obj(array(document["tabs"])[0])["documentTab"])["body"])["content"])
    return [obj(value) for value in content if "bullet" in obj(obj(value).get("paragraph", {}))]


def _starts(document: Json) -> frozenset[tuple[DocsTabId, int]]:
    return frozenset((TAB, integer(item["startIndex"])) for item in _items(document))


def _write(style: Json, update: Json) -> None:
    fields = str(update["fields"]).split(",")
    if "weightedFontFamily" in fields and "bold" not in fields:
        style.pop("bold", None)
    for field in fields:
        style[field] = deepcopy(obj(update["textStyle"])[field])


def _split(part: Json, cuts: list[int]) -> list[Json]:
    remaining = str(text_run(part)["content"])
    pieces: list[Json] = []
    for left, right in pairwise(cuts):
        piece = ""
        while utf16(piece) < right - left:
            piece, remaining = piece + remaining[0], remaining[1:]
        split = deepcopy(part)
        split["startIndex"], split["endIndex"] = left, right
        text_run(split)["content"] = piece
        pieces.append(split)
    return pieces


def _style_item(item: Json, update: Json) -> None:
    bounds = obj(update["range"])
    low, high = integer(bounds["startIndex"]), integer(bounds["endIndex"])
    start, end = integer(item["startIndex"]), integer(item["endIndex"])
    if end <= low or start >= high:
        return
    paragraph = obj(item["paragraph"])
    if "bullet" in paragraph and (low, high) == (start, end - 1):
        _write(obj(obj(paragraph["bullet"])["textStyle"]), update)
    reach = end if high == end - 1 else high
    parts: list[Json] = []
    for part in paragraph_parts(item):
        left, right = integer(part["startIndex"]), integer(part["endIndex"])
        cuts = sorted({left, right, min(max(low, left), right), min(max(reach, left), right)})
        for piece in _split(part, cuts):
            if low <= integer(piece["startIndex"]) and integer(piece["endIndex"]) <= reach:
                _write(run_style(piece), update)
            parts.append(piece)
    paragraph["elements"] = list(_merged(parts))


def _merged(parts: list[Json]) -> list[Json]:
    merged: list[Json] = []
    for part in parts:
        previous = merged[-1] if merged else None
        if previous is not None and run_style(previous) == run_style(part):
            text_run(previous)["content"] = str(text_run(previous)["content"]) + str(
                text_run(part)["content"]
            )
            previous["endIndex"] = part["endIndex"]
        else:
            merged.append(part)
    return merged


def _apply(document: Json, requests: list[Json]) -> Json:
    result = deepcopy(document)
    for request in requests:
        for item in _items(result):
            _style_item(item, obj(request["updateTextStyle"]))
    return result


@dataclass(frozen=True, slots=True)
class _Styled:
    plan: TableFontPlan
    document: Json


def _styled(source: Json) -> _Styled:
    plan = plan_table_fonts(source, _starts(source))
    return _Styled(plan, _apply(source, table_font_requests(plan)))


def _visible(item: Json) -> list[tuple[str, Json]]:
    return [
        (str(text_run(part)["content"]).removesuffix("\n"), run_style(part))
        for part in paragraph_parts(item)
        if str(text_run(part)["content"]) != "\n"
    ]


def test_imported_list_items_take_the_brand_font_and_keep_labels_and_bullets() -> None:
    source = _document(
        [("Staff login for the interviewer.", {})],
        [("Decline this:", {"bold": True}), (" a pop-up with a reason.", {})],
        [("Explicit Arial item.", {"weightedFontFamily": ARIAL})],
    )
    styled = _styled(source)
    plan, actual = styled.plan, styled.document
    assert len(plan.lists) == 3
    assert not plan.tables
    assert TableFontPlan.model_validate(plan.model_dump(mode="json")) == plan
    assert "Staff login" not in plan.model_dump_json()
    for item, target in zip(_items(source), plan.lists, strict=True):
        whole = (integer(item["startIndex"]), integer(item["endIndex"]) - 1)
        assert all((run.start, run.end) != whole for run in target.runs)
    first, label, explicit = _items(actual)
    assert [style for _, style in _visible(first)] == [{"weightedFontFamily": NUNITO}]
    assert _visible(label) == [
        ("Decline this:", {"bold": True, "weightedFontFamily": NUNITO}),
        (" a pop-up with a reason.", {"weightedFontFamily": NUNITO}),
    ]
    assert [style for _, style in _visible(explicit)] == [{"weightedFontFamily": NUNITO}]
    assert all(
        obj(item["paragraph"])["bullet"] == {"listId": "kix.list.1", "textStyle": {}}
        for item in _items(actual)
    )
    projected = project_table_fonts(source, plan)
    assert projected is not None
    assert project_table_fonts(actual, plan, applied=True) == projected
    assert not table_font_proof_matches(source, plan, applied=True)
    assert not plan_table_fonts(actual, _starts(actual)).lists


def _tamper(document: Json, change: str) -> None:
    first, label = _items(document)[:2]
    match change:
        case "family":
            run_style(paragraph_parts(first)[0])["weightedFontFamily"] = ARIAL
        case "weight":
            run_style(paragraph_parts(first)[0])["weightedFontFamily"] = {
                "fontFamily": "Nunito",
                "weight": 700,
            }
        case "bold":
            run_style(paragraph_parts(label)[0]).pop("bold")
        case "italic":
            run_style(paragraph_parts(first)[0])["italic"] = True
        case "size":
            run_style(paragraph_parts(first)[0])["fontSize"] = {"magnitude": 14, "unit": "PT"}
        case "bullet":
            obj(obj(first["paragraph"])["bullet"])["textStyle"] = {"weightedFontFamily": NUNITO}
        case "nesting":
            obj(obj(first["paragraph"])["bullet"])["nestingLevel"] = 1
        case _:
            part = paragraph_parts(first)[0]
            text_run(part)["content"] = f"X{str(text_run(part)['content'])[1:]}"


@pytest.mark.parametrize(
    "change", ["family", "weight", "bold", "italic", "size", "bullet", "nesting", "text"]
)
def test_list_font_proof_rejects_every_unplanned_change(change: str) -> None:
    source = _document(
        [("Staff login for the interviewer.", {})],
        [("Decline this:", {"bold": True}), (" a pop-up with a reason.", {})],
    )
    styled = _styled(source)
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)
    tampered = deepcopy(styled.document)
    _tamper(tampered, change)
    assert not table_font_proof_matches(tampered, styled.plan, applied=True)


def test_code_runs_keep_their_family_and_ineligible_items_are_untouched() -> None:
    source = _document(
        [("Run ", {}), ("make deploy", {"weightedFontFamily": MONO})],
        [("مرحبا بالعالم", {})],
        [("Not eligible for restyling.", {})],
    )
    code, arabic, skipped = _items(source)
    starts = frozenset({(TAB, integer(code["startIndex"])), (TAB, integer(arabic["startIndex"]))})
    plan = plan_table_fonts(source, starts)
    actual = _apply(source, table_font_requests(plan))
    assert [target.start for target in plan.lists] == [integer(code["startIndex"])]
    assert [style for _, style in _visible(_items(actual)[0])] == [
        {"weightedFontFamily": NUNITO},
        {"weightedFontFamily": MONO},
    ]
    assert _items(actual)[1:] == [arabic, skipped]
    assert table_font_proof_matches(actual, plan, applied=True)
    assert plan_table_fonts(source).lists == ()


def test_terminator_written_by_docs_with_the_last_run_still_verifies() -> None:
    source = _document([("Plain item", {})])
    item = _items(source)[0]
    replacement = _item(
        integer(item["startIndex"]),
        [("Plain ", {}), ("ending bold", {"bold": True})],
        terminator={"weightedFontFamily": ARIAL},
    )
    item.clear()
    item.update(replacement)
    styled = _styled(source)
    last = paragraph_parts(_items(styled.document)[0])[-1]
    assert text_run(last) == {
        "content": "ending bold\n",
        "textStyle": {"bold": True, "weightedFontFamily": NUNITO},
    }
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)


def _snapshot(source: Json, title: str) -> NativeDocumentSnapshot:
    return NativeDocumentSnapshot(
        title=title,
        parent_folder_id=FileId("folder"),
        modified_time="now",
        revision_id=DocsRevisionId("revision-1"),
        google_document=source,
        access=NativeSourceAccess(owned_by_me=True, can_edit=True, location=PersonalDrive()),
    )


def _decision_source() -> Json:
    return _document(
        [("Staff login for the interviewer.", {})],
        [("Decline this:", {"bold": True}), (" a pop-up with a reason.", {})],
    )


@pytest.mark.parametrize("linked", [False, True])
async def test_public_gateway_verifies_list_font_only_with_the_plan(*, linked: bool) -> None:
    gateway = GoogleDocumentGateway(
        user=bulk_user(),
        files=GoogleFilesService(user=bulk_user(), drive=BulkDrive()),
        logo_uri=CURRENT_BRAND_MANIFEST.assets.logo_uri,
    )
    source = _market_source() if linked else _decision_source()
    styled = _market_styled() if linked else _styled(source)
    inspection = await gateway.inspect_in_place(
        snapshot=_snapshot(source, "Decision"), title="Decision", table_font_plan=styled.plan
    )
    expected = parse_google_document(source, title="Decision")
    unproven = await gateway.verify_in_place(
        document=styled.document,
        title="Decision",
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
    )
    assert not unproven.structure_preserved
    verification = await gateway.verify_in_place(
        document=styled.document,
        title="Decision",
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=True,
        table_font_plan=styled.plan,
    )
    assert verification.content_preserved
    assert verification.structure_preserved


def _market_source() -> Json:
    return _document(
        [("Staff login for the interviewer.", {})],
        [
            ("Candidate side:", {"bold": True}),
            (" ", {}),
            ("picks a time by email", LINK),
            (", can reschedule later.", {}),
        ],
        [("The data law calls for ", {}), ("explicit consent", LINK), (". Keep a person.", {})],
        [("Price: ", {"bold": True}), ("a listing", {"italic": True}), (" shows 89.", {})],
    )


def _market_styled() -> _Styled:
    source = _market_source()
    plan = plan_table_fonts(source, list_font_anchors(parse_google_document(source, title="M")))
    return _Styled(plan, _apply(source, table_font_requests(plan)))


def test_linked_and_mixed_emphasis_list_items_take_the_brand_font() -> None:
    styled = _market_styled()
    assert len(styled.plan.lists) == 4
    _, mixed, linked, italic = _items(styled.document)
    assert _visible(mixed) == [
        ("Candidate side:", {"bold": True, "weightedFontFamily": NUNITO}),
        (" ", {"weightedFontFamily": NUNITO}),
        ("picks a time by email", {**LINK, "weightedFontFamily": NUNITO}),
        (", can reschedule later.", {"weightedFontFamily": NUNITO}),
    ]
    assert _visible(linked)[1] == ("explicit consent", {**LINK, "weightedFontFamily": NUNITO})
    assert _visible(italic)[1] == ("a listing", {"italic": True, "weightedFontFamily": NUNITO})
    assert all(
        obj(item["paragraph"])["bullet"] == {"listId": "kix.list.1", "textStyle": {}}
        for item in _items(styled.document)
    )
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)


def test_native_font_proof_binds_linked_list_items_after_the_brand_font() -> None:
    source = _market_source()
    expected = parse_google_document(source, title="M")
    proofs = capture_native_font_proof(
        source, expected, transformed=expected, target_font_family="Nunito"
    )
    policy = NativeFontVerificationPolicy(require_target_family=True)
    actual = _market_styled().document
    tampered = deepcopy(actual)
    run_style(paragraph_parts(_items(tampered)[2])[1])["foregroundColor"] = {
        "color": {"rgbColor": {"blue": 0.8}}
    }
    assert len(proofs) == 2
    assert verify_native_font_proof(actual, proofs, diagnostic_stage="content", font_policy=policy)
    assert not verify_native_font_proof(
        source, proofs, diagnostic_stage="content", font_policy=policy
    )
    assert not verify_native_font_proof(
        tampered, proofs, diagnostic_stage="content", font_policy=policy
    )


def test_in_place_font_defense_reads_list_items_without_their_bullets() -> None:
    source = _market_source()
    before = deepcopy(source)
    document = parse_google_document(source, title="M")
    rich_ids = tuple(
        block.id for block in document.blocks if not block.editable and block.font_style_ranges
    )
    assert rich_ids
    assert preserved_native_font_blocks(source, document, document) == rich_ids
    view = bulletless_document(source)
    assert view is not None
    assert preserved_native_font_blocks(view, document, document) == ()
    assert source == before
    assert all("bullet" not in obj(item["paragraph"]) for item in _items(view))
    brand_writes: list[Json] = [
        {
            "updateTextStyle": {
                "range": {"tabId": TAB, "startIndex": span.start_index, "endIndex": span.end_index},
                "textStyle": {"weightedFontFamily": {"fontFamily": "Nunito"}},
                "fields": "weightedFontFamily.fontFamily",
            }
        }
        for block in document.blocks
        if block.id in rich_ids
        for span in block.font_style_ranges
    ]
    defended = defend_native_font_requests(brand_writes, document=view, original=document)
    assert all(
        obj(obj(request["updateTextStyle"])["textStyle"])["weightedFontFamily"]
        == {"fontFamily": "Nunito", "weight": 400}
        for request in defended
    )
    assert {(tab, start) for tab, start in list_font_anchors(document)} >= {
        (block.source_range.tab_id, block.source_range.start_index)
        for block in document.blocks
        if block.id in rich_ids and block.source_range is not None
    }


ARABIC_ITEM = "يتحقق من هوية العميل برقم الجوال."
TAJAWAL: Json = {"fontFamily": "Tajawal", "weight": 400}


def _rtl(document: Json) -> Json:
    for item in _items(document):
        obj(obj(item["paragraph"])["paragraphStyle"])["direction"] = "RIGHT_TO_LEFT"
    return document


def _apply_with_spacing(document: Json, requests: list[Json]) -> Json:
    result = _apply(document, [request for request in requests if "updateTextStyle" in request])
    for request in requests:
        if "updateParagraphStyle" not in request:
            continue
        update = obj(request["updateParagraphStyle"])
        start = integer(obj(update["range"])["startIndex"])
        item = next(item for item in _items(result) if item["startIndex"] == start)
        style = obj(obj(item["paragraph"])["paragraphStyle"])
        style["spaceBelow"] = deepcopy(obj(update["paragraphStyle"])["spaceBelow"])
    return result


def _arabic_source() -> Json:
    return _rtl(_document([(ARABIC_ITEM, {})], [("قائمة ", {}), ("Ops", {"bold": True})]))


def _arabic_styled() -> _Styled:
    source = _arabic_source()
    plan = plan_table_fonts(source, script_list_starts=_starts(source))
    return _Styled(plan, _apply_with_spacing(source, table_font_requests(plan)))


def test_arabic_list_items_take_tajawal_and_list_spacing() -> None:
    source, styled = _arabic_source(), _arabic_styled()
    arabic, mixed = _items(styled.document)
    assert all(target.source_element is not None for target in styled.plan.lists)
    assert [style for _, style in _visible(arabic)] == [{"weightedFontFamily": TAJAWAL}]
    assert _visible(mixed) == [
        ("قائمة ", {"weightedFontFamily": TAJAWAL}),
        ("Ops", {"bold": True, "weightedFontFamily": NUNITO}),
    ]
    assert all(
        obj(item["paragraph"])["bullet"] == {"listId": "kix.list.1", "textStyle": {}}
        for item in _items(styled.document)
    )
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)
    assert not table_font_proof_matches(source, styled.plan, applied=True)
    restored = script_font_proof_document(styled.document, styled.plan, applied=True)
    assert _items(restored) == _items(source)
    assert not plan_table_fonts(styled.document, script_list_starts=_starts(styled.document)).lists


def _arabic_tamper(document: Json, change: str) -> None:
    item = _items(document)[0]
    style = obj(obj(item["paragraph"])["paragraphStyle"])
    match change:
        case "arial":
            run_style(paragraph_parts(item)[0])["weightedFontFamily"] = ARIAL
        case "spacing-lost":
            style.pop("spaceBelow")
        case "spacing-wrong":
            style["spaceBelow"] = {"magnitude": 6, "unit": "PT"}
        case "bullet":
            obj(obj(item["paragraph"])["bullet"])["textStyle"] = {"weightedFontFamily": TAJAWAL}
        case "direction":
            style["direction"] = "LEFT_TO_RIGHT"
        case _:
            style["alignment"] = "JUSTIFIED"


@pytest.mark.parametrize(
    "change", ["arial", "spacing-lost", "spacing-wrong", "bullet", "direction", "alignment"]
)
def test_arabic_list_proof_rejects_every_unplanned_change(change: str) -> None:
    styled = _arabic_styled()
    tampered = deepcopy(styled.document)
    _arabic_tamper(tampered, change)
    assert not table_font_proof_matches(tampered, styled.plan, applied=True)


_AUTHORED_FAMILY: list[Run] = [(ARABIC_ITEM, {"weightedFontFamily": ARIAL})]
_LATIN_ONLY: list[Run] = [("Latin only item.", {})]
_SHIFTED: list[Run] = [(ARABIC_ITEM, {"baselineOffset": "SUPERSCRIPT"})]


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param(_AUTHORED_FAMILY, id="authored-family"),
        pytest.param(_LATIN_ONLY, id="latin"),
        pytest.param(_SHIFTED, id="shifted"),
    ],
)
def test_arabic_list_path_skips_unclear_items(runs: list[Run]) -> None:
    source = _rtl(_document(runs))
    assert not plan_table_fonts(source, script_list_starts=_starts(source)).lists


def test_arabic_list_item_with_authored_spacing_is_skipped() -> None:
    source = _rtl(_document([(ARABIC_ITEM, {})]))
    style = obj(obj(_items(source)[0]["paragraph"])["paragraphStyle"])
    style["spaceBelow"] = {"magnitude": 4, "unit": "PT"}
    assert not plan_table_fonts(source, script_list_starts=_starts(source)).lists


SUPERSCRIPT: Json = {"baselineOffset": "SUPERSCRIPT"}


def _footnote_source(marker: str) -> Json:
    return _document(
        [("Enterprise: signed two banks.", {})],
        [
            ("Product:", {"bold": True}),
            (" latency down to 480 ms p50", {}),
            (marker, SUPERSCRIPT),
            (".", {}),
        ],
    )


def _footnote_styled() -> _Styled:
    source = _footnote_source("4")
    plan = plan_table_fonts(source, list_font_anchors(parse_google_document(source, title="B")))
    return _Styled(plan, _apply(source, table_font_requests(plan)))


def test_list_item_with_a_footnote_marker_takes_the_brand_font_and_keeps_the_marker() -> None:
    styled = _footnote_styled()
    footnoted = _items(styled.document)[1]
    tampered = deepcopy(styled.document)
    run_style(paragraph_parts(_items(tampered)[1])[2]).pop("baselineOffset")
    assert len(styled.plan.lists) == 2
    assert _visible(footnoted) == [
        ("Product:", {"bold": True, "weightedFontFamily": NUNITO}),
        (" latency down to 480 ms p50", {"weightedFontFamily": NUNITO}),
        ("4", {**SUPERSCRIPT, "weightedFontFamily": NUNITO}),
        (".", {"weightedFontFamily": NUNITO}),
    ]
    assert obj(footnoted["paragraph"])["bullet"] == {"listId": "kix.list.1", "textStyle": {}}
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)
    assert not table_font_proof_matches(tampered, styled.plan, applied=True)


def test_native_font_proof_binds_the_footnote_marker_of_a_list_item() -> None:
    source = _footnote_source("4")
    expected = parse_google_document(source, title="B")
    proofs = capture_native_font_proof(
        source, expected, transformed=expected, target_font_family="Nunito"
    )
    policy = NativeFontVerificationPolicy(require_target_family=True)
    actual = _footnote_styled().document
    tampered = deepcopy(actual)
    run_style(paragraph_parts(_items(tampered)[1])[2])["baselineOffset"] = "SUBSCRIPT"
    assert proofs
    assert verify_native_font_proof(actual, proofs, diagnostic_stage="content", font_policy=policy)
    assert not verify_native_font_proof(
        tampered, proofs, diagnostic_stage="content", font_policy=policy
    )


@pytest.mark.parametrize("marker", ["see note 12 b", "4\v5"])
def test_list_item_with_a_long_or_broken_shifted_run_is_left_alone(marker: str) -> None:
    source = _footnote_source(marker)
    plan = plan_table_fonts(source, list_font_anchors(parse_google_document(source, title="B")))
    assert [target.start for target in plan.lists] == [LIST_START]


GREEN: Json = {"foregroundColor": {"color": {"rgbColor": {"green": 0.5}}}}
CODE: Json = {"weightedFontFamily": MONO, **GREEN}
_LATIN_BOLD_BREAK: list[Run] = [("Pilot:", {"bold": True}), (" Free.", {})]
_ARABIC_BOLD_BREAK: list[Run] = [("المرحلة:", {"bold": True}), (" تحقق.", {})]
_CODE_BOLD_BREAK: list[Run] = [("Use ", {}), ("key", CODE), (" here.", {})]


def _imported_bold_break(runs: list[Run], kind: str) -> Json:
    document = _document(runs)
    item = _item(LIST_START, runs, terminator={"bold": True})
    body_content(document)[-1] = item
    if kind == "arabic-list":
        _rtl(document)
    if kind == "quote":
        paragraph = obj(item["paragraph"])
        paragraph.pop("bullet")
        obj(paragraph["paragraphStyle"])["indentStart"] = {"magnitude": 30, "unit": "PT"}
    return document


def _apply_break_plan(source: Json, requests: list[Json]) -> Json:
    result = apply_table_requests(source, [r for r in requests if "updateTextStyle" not in r])
    item = obj(body_content(result)[-1])
    for request in requests:
        if "updateTextStyle" in request:
            _style_item(item, obj(request["updateTextStyle"]))
    return result


@pytest.mark.parametrize(
    ("kind", "runs"),
    [
        pytest.param("ordinary-list", _LATIN_BOLD_BREAK, id="ordinary"),
        pytest.param("arabic-list", _ARABIC_BOLD_BREAK, id="arabic"),
        pytest.param("inline-code-list", _CODE_BOLD_BREAK, id="code-list"),
        pytest.param("quote", _CODE_BOLD_BREAK, id="code-quote"),
    ],
)
def test_family_write_preserves_the_imported_bold_paragraph_break(
    kind: str, runs: list[Run]
) -> None:
    source = _imported_bold_break(runs, kind)
    starts = frozenset({(TAB, LIST_START)})
    plan = plan_table_fonts(
        source,
        list_starts=starts if kind == "ordinary-list" else frozenset(),
        script_starts=starts if kind == "quote" else frozenset(),
        script_list_starts=starts if kind in {"arabic-list", "inline-code-list"} else frozenset(),
    )
    requests = table_font_requests(plan)
    end = integer(obj(body_content(source)[-1])["endIndex"])
    assert {
        "updateTextStyle": {
            "range": {"tabId": TAB, "startIndex": end - 1, "endIndex": end},
            "textStyle": {"bold": True},
            "fields": "bold",
        }
    } in requests
    applied = _apply_break_plan(source, requests)
    projected = project_table_fonts(source, plan)
    assert projected is not None
    assert project_table_fonts(applied, plan, applied=True) == projected
    run_style(paragraph_parts(obj(body_content(applied)[-1]))[-1]).pop("bold")
    assert not table_font_proof_matches(applied, plan, applied=True)


def _code_source() -> Json:
    return _document(
        [("Plain item.", {})],
        [("New ", {}), ("call.ended", CODE), (" webhook field ", {}), ("hangup_reason", CODE)],
    )


def _code_styled() -> _Styled:
    source = _code_source()
    plan = plan_table_fonts(source, script_list_starts=_starts(source))
    return _Styled(plan, _apply(source, table_font_requests(plan)))


def test_list_item_with_inline_code_takes_the_brand_font_and_keeps_the_code() -> None:
    source, styled = _code_source(), _code_styled()
    (target,) = styled.plan.lists
    assert (target.source_element, target.space_below) == (_items(source)[1], None)
    assert _visible(_items(styled.document)[1]) == [
        ("New ", {"weightedFontFamily": NUNITO}),
        ("call.ended", CODE),
        (" webhook field ", {"weightedFontFamily": NUNITO}),
        ("hangup_reason", CODE),
    ]
    assert obj(_items(styled.document)[1]["paragraph"])["bullet"] == {
        "listId": "kix.list.1",
        "textStyle": {},
    }
    assert table_font_proof_matches(styled.document, styled.plan, applied=True)
    assert not table_font_proof_matches(source, styled.plan, applied=True)
    restored = script_font_proof_document(styled.document, styled.plan, applied=True)
    assert _items(restored) == _items(source)
    assert not plan_table_fonts(styled.document, script_list_starts=_starts(styled.document)).lists


def _code_tamper(item: Json, change: str) -> None:
    parts = paragraph_parts(item)
    match change:
        case "code-family":
            run_style(parts[1])["weightedFontFamily"] = NUNITO
        case "code-colour":
            run_style(parts[1]).pop("foregroundColor")
        case "prose-arial":
            run_style(parts[0])["weightedFontFamily"] = ARIAL
        case _:
            obj(obj(item["paragraph"])["bullet"])["textStyle"] = {"weightedFontFamily": NUNITO}


@pytest.mark.parametrize("change", ["code-family", "code-colour", "prose-arial", "bullet"])
def test_inline_code_list_proof_rejects_every_unplanned_change(change: str) -> None:
    styled = _code_styled()
    tampered = deepcopy(styled.document)
    _code_tamper(_items(tampered)[1], change)
    assert not table_font_proof_matches(tampered, styled.plan, applied=True)


_CODE_ONLY: list[Run] = [("call.ended", CODE)]
_AUTHORED_PROSE: list[Run] = [("Arial ", {"weightedFontFamily": ARIAL}), ("x.y", CODE)]
_CODE_EDGE: list[Run] = [("\ue907New ", {}), ("x.y", CODE)]


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param(_CODE_ONLY, id="code-only"),
        pytest.param(_AUTHORED_PROSE, id="authored-family"),
        pytest.param(_CODE_EDGE, id="code-block-edge"),
    ],
)
def test_inline_code_list_path_skips_unclear_items(runs: list[Run]) -> None:
    source = _document(runs)
    assert not plan_table_fonts(source, script_list_starts=_starts(source)).lists
