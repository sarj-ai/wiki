from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, override
import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.brand import SarjBrandProfile, build_copy_mutations
from app.document_transform.errors import DocumentGatewayError, InPlaceNeedsReviewError
from app.document_transform.executor import DocumentTransformExecutor
from app.document_transform.gateway import InPlaceStageResult
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import DocumentIR, parse_google_document
from app.document_transform.native_fonts.defense import apply_native_font_preservation
from app.document_transform.native_fonts.proof import (
    NativeFontVerificationPolicy,
    capture_native_font_proof,
    verify_native_font_proof,
)
from app.document_transform.native_preservation import (
    exactly_preserved_plain_blocks,
    preserved_native_findings,
)
from app.document_transform.readability_json import array, bodies, content, obj
from app.document_transform.schemas import (
    DocumentTransformCheckpoint,
    FindingSeverity,
    InPlaceCheckpointPayload,
    TextPatch,
    TransformFinding,
    TransformMode,
    TransformPhase,
)
from app.identifiers import DocsRevisionId, TaskId
from tests.test_document_transform import (
    _CheckpointStore,
    _Generator,
    _in_place_request,
    _InPlaceGateway,
)
from tests.test_document_transform_header_provenance import _snapshot


@pytest.mark.parametrize(
    ("mode", "unsafe"),
    [(TransformMode.UNSLOP, False), (TransformMode.BOTH, False), (TransformMode.UNSLOP, True)],
)
async def test_reviewed_in_place_edit_survives_an_unmet_editorial_target(
    mode: TransformMode,
    *,
    unsafe: bool,
) -> None:
    source = "The room contains 3 seats. " + (
        "The team discussed the arrangement and described the plan. " * 10
    )
    replacement = "The room contains 3 seats. " + (
        "The team discussed the arrangement and described the plan. " * 9
    )
    source = source.rstrip()
    replacement = replacement.rstrip()
    if unsafe:
        replacement = replacement.replace("3 seats", "4 seats")

    class ReviewedGenerator(_Generator):
        supports_semantic_rewrite = True

        @override
        async def generate(self, document: DocumentIR, *, phase: TransformPhase) -> list[TextPatch]:
            self.calls.append(phase)
            block = next(block for block in document.blocks if block.editable)
            return [
                TextPatch(
                    block_id=block.id,
                    expected_sha256=block.sha256,
                    replacement=replacement.rstrip(),
                )
            ]

        @override
        async def verify(self, document: DocumentIR, patches: list[TextPatch]) -> frozenset[str]:
            return frozenset(patch.block_id for patch in patches)

    gateway = _InPlaceGateway(source)
    store = _CheckpointStore(gateway.events)
    result = await DocumentTransformExecutor(
        gateway=gateway,
        generator=ReviewedGenerator(),
        checkpoint_store=store,
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
    ).execute(operation_id=uuid.uuid7(), request=_in_place_request(mode))
    if unsafe:
        assert result.model_patch_count == 0
        assert result.needs_review
        assert "protected_content_changed" in {finding.code for finding in result.findings}
        if mode is TransformMode.UNSLOP:
            assert not result.changed
    else:
        assert result.changed
        assert result.model_patch_count == 1
        assert not result.needs_review
        assert "concision_target_unmet" in {finding.code for finding in result.findings}
        assert all(finding.severity is FindingSeverity.INFORMATIONAL for finding in result.findings)
    assert "complex_native_structure_preserved" not in {finding.code for finding in result.findings}
    assert (
        parse_google_document(gateway.document, title="Source").blocks[0].text
        == (source if unsafe else replacement).rstrip()
    )


def _native(*, protected: bool = False) -> dict[str, Any]:
    parts = [
        {
            "startIndex": 1,
            "endIndex": 7,
            "textRun": {"content": "Alpha ", "textStyle": {"bold": True, "smallCaps": True}},
        },
        {
            "startIndex": 7,
            "endIndex": 12,
            "textRun": {"content": "Beta\n", "textStyle": {"bold": False}},
        },
    ]
    if protected:
        parts = [
            parts[0],
            {"startIndex": 7, "endIndex": 8, "pageBreak": {}},
            {"startIndex": 8, "endIndex": 9, "textRun": {"content": "\n"}},
        ]
    return {
        "revisionId": "revision",
        "tabs": [
            {
                "tabProperties": {"tabId": "tab"},
                "documentTab": {
                    "body": {
                        "content": [
                            {
                                "startIndex": 1,
                                "endIndex": 9 if protected else 12,
                                "paragraph": {"elements": parts},
                            }
                        ]
                    }
                },
            }
        ],
    }


def _finding() -> TransformFinding:
    return TransformFinding(
        code="google_doc_text_target_unsupported", block_id="b0", detail="Original warning"
    )


def test_legacy_finding_payload_defaults_to_review() -> None:
    finding = TransformFinding.model_validate(
        {"code": "legacy_warning", "block_id": None, "detail": "Review required"}
    )
    assert finding.severity is FindingSeverity.REVIEW
    assert "severity" not in finding.model_dump(mode="json")


def test_informational_finding_payload_persists_severity() -> None:
    finding = TransformFinding(
        code="native_rich_text_preserved",
        block_id="b0",
        detail="Rich text was preserved.",
        severity=FindingSeverity.INFORMATIONAL,
    )
    assert finding.model_dump(mode="json")["severity"] == "informational"


@pytest.mark.parametrize("protected", [False, True])
@pytest.mark.parametrize("mode", [TransformMode.FORMAT, TransformMode.BOTH])
@pytest.mark.parametrize("font_family", ["Arial", "Nunito"])
def test_exact_preserved_blocks_receive_truthful_persistable_findings(
    *, protected: bool, mode: TransformMode, font_family: str
):
    native = _native(protected=protected)
    for part in native["tabs"][0]["documentTab"]["body"]["content"][0]["paragraph"]["elements"]:
        if "textRun" in part:
            part["textRun"].setdefault("textStyle", {})["weightedFontFamily"] = {
                "fontFamily": font_family
            }
    original = parse_google_document(native, title="Source")
    assert not original.blocks[0].editable
    result = preserved_native_findings(
        original=original,
        transformed=original,
        findings=(_finding(),),
        native_document=native,
        mode=mode,
    )
    assert result is not None
    assert result[0].code == "native_rich_text_preserved"
    assert result[0].block_id == "b0"
    assert result[0].severity is FindingSeverity.INFORMATIONAL
    assert "preserved" in result[0].detail
    if not protected:
        assert result[0].detail == (
            "Rich text wording and native structure were preserved; supported font formatting was checked."
        )
    requests = build_copy_mutations(
        original,
        original,
        profile=SarjBrandProfile(),
        headers=(),
        logo_uri="https://example.test/logo.png",
    )
    assert not any(
        "insertText" in request or "deleteContentRange" in request for request in requests
    )
    font_requests = [
        request["updateTextStyle"] for request in requests if "updateTextStyle" in request
    ]
    assert len(font_requests) == (0 if protected else 2)
    assert all(request["fields"] == "weightedFontFamily.fontFamily" for request in font_requests)


@pytest.mark.parametrize(
    "change",
    [
        "text",
        "partial_ranges",
        "missing_range",
        "wrong_tab",
        "unknown_finding",
        "unknown_block",
    ],
)
def test_allowance_never_covers_unproven_or_modified_blocks(change: str):
    native = _native()
    original = parse_google_document(native, title="Source")
    transformed = original
    findings = (_finding(),)
    mode = TransformMode.FORMAT
    match change:
        case "text":
            transformed = replace(original, blocks=(replace(original.blocks[0], text="Changed"),))
        case "partial_ranges" | "missing_range":
            block = original.blocks[0]
            original = replace(
                original,
                blocks=(
                    replace(
                        block,
                        font_style_ranges=block.font_style_ranges[:1]
                        if change == "partial_ranges"
                        else (),
                    ),
                ),
            )
            transformed = original
        case "wrong_tab":
            native["tabs"][0]["tabProperties"]["tabId"] = "other"
        case "unknown_finding":
            findings = (TransformFinding(code="other_warning", block_id="b0", detail="Unrelated"),)
        case "unknown_block":
            findings = (_finding().model_copy(update={"block_id": "other"}),)
        case _:
            raise AssertionError(change)
    assert (
        preserved_native_findings(
            original=original,
            transformed=transformed,
            findings=findings,
            native_document=native,
            mode=mode,
        )
        is None
    )


def test_unslop_retains_review_for_untouched_native_span_without_blocking_other_edits() -> None:
    native = _native(protected=True)
    original = parse_google_document(native, title="Source")
    finding = _finding()
    result = preserved_native_findings(
        original=original,
        transformed=original,
        findings=(finding,),
        native_document=native,
        mode=TransformMode.UNSLOP,
    )
    assert result is not None
    assert result == (finding,)
    assert result[0].severity is FindingSeverity.REVIEW


def test_editorial_finding_for_unknown_source_block_does_not_authorize_mutation() -> None:
    native = _native()
    original = parse_google_document(native, title="Source")
    assert (
        preserved_native_findings(
            original=original,
            transformed=original,
            findings=(
                TransformFinding(
                    code="concision_target_unmet", block_id="unknown", detail="Review"
                ),
            ),
            native_document=native,
            mode=TransformMode.UNSLOP,
        )
        is None
    )


async def test_existing_protected_checkpoint_hash_rejects_native_element_tampering():
    original = _native(protected=True)
    original["documentId"] = "source"
    expected = parse_google_document(original, title="Source")
    changed = deepcopy(original)
    changed["tabs"][0]["documentTab"]["body"]["content"][0]["paragraph"]["elements"][1][
        "pageBreak"
    ] = {"textStyle": {"bold": True}}
    gateway = object.__new__(GoogleDocumentGateway)
    gateway._logo_uri = "https://example.test/logo.png"
    inspection = await gateway.inspect_in_place(snapshot=_snapshot(original), title="Source")
    result = await gateway.verify_in_place(
        document=changed,
        title="Source",
        expected=expected,
        structural_sha256=inspection.structural_sha256,
        protected_structure_sha256=inspection.protected_structure_sha256,
        verify_brand=False,
    )
    assert result.content_preserved
    assert not result.structure_preserved


@pytest.mark.parametrize("protected", [False, True])
@pytest.mark.parametrize("mode", [TransformMode.FORMAT, TransformMode.BOTH])
@pytest.mark.parametrize("legacy_components", [False, True])
async def test_in_place_preservation_receipt_survives_interruption_and_completed_replay(
    monkeypatch: pytest.MonkeyPatch,
    *,
    protected: bool,
    mode: TransformMode,
    legacy_components: bool,
):
    gateway = _InPlaceGateway("Source")
    document = _native(protected=protected)
    document["documentId"] = "source"
    document["revisionId"] = "revision-1"
    gateway.document = document
    assert gateway.snapshot is not None
    gateway.snapshot = replace(gateway.snapshot, google_document=document, web_url=None)
    store = _CheckpointStore(gateway.events)
    operation, task = uuid.uuid7(), TaskId(uuid.uuid7())
    attempts: list[object] = []

    async def apply(**kwargs: object) -> InPlaceStageResult:
        attempts.append(kwargs["requests"])
        if len(attempts) == 1:
            raise DocumentGatewayError
        return InPlaceStageResult(
            revision_id=DocsRevisionId("revision-1"), document=deepcopy(document)
        )

    monkeypatch.setattr(gateway, "apply_in_place_stage", apply)
    request = _in_place_request(mode)

    def executor(
        checkpoint: DocumentTransformCheckpoint | None = None,
    ) -> DocumentTransformExecutor:
        return DocumentTransformExecutor(
            gateway=gateway,
            generator=_Generator(),
            checkpoint_store=store,
            task_id=task,
            lease_token=uuid.uuid7(),
            checkpoint=checkpoint,
            checkpoint_generation=store.generation,
        )

    with pytest.raises(DocumentGatewayError):
        await executor().execute(operation_id=operation, request=request)
    checkpoint = store.checkpoints[-1]
    if legacy_components:
        payload = checkpoint.model_dump(mode="json")
        for proof in payload["native_font_proof"] or []:
            proof.pop("components", None)
        checkpoint = InPlaceCheckpointPayload.model_validate(payload).root
    assert checkpoint.findings[0].code == "native_rich_text_preserved"
    result = await executor(checkpoint).execute(operation_id=operation, request=request)
    assert result.findings == checkpoint.findings
    assert result.findings[0].severity is FindingSeverity.INFORMATIONAL
    assert not result.needs_review
    assert attempts[0] == attempts[1]
    completed = executor(store.checkpoints[-1])
    assert await completed.execute(operation_id=operation, request=request) == result
    assert len(attempts) == 2
    missing_proof = store.checkpoints[-1].model_copy(update={"native_font_proof": None})
    with pytest.raises(InPlaceNeedsReviewError):
        await executor(missing_proof).execute(operation_id=operation, request=request)
    assert len(attempts) == 2


@pytest.mark.parametrize("stage", ["content", "headers"])
async def test_persisted_font_proof_rejects_provider_style_loss_even_when_gateway_verifies(
    monkeypatch: pytest.MonkeyPatch, stage: str
):
    gateway = _InPlaceGateway("Source", missing_header=stage == "headers")
    document = _native()
    document["documentId"] = "source"
    document["revisionId"] = "revision-1"
    gateway.document = document
    assert gateway.snapshot is not None
    gateway.snapshot = replace(gateway.snapshot, google_document=document, web_url=None)
    store = _CheckpointStore(gateway.events)

    async def apply(**_kwargs: object) -> InPlaceStageResult:
        changed = deepcopy(document)
        changed["tabs"][0]["documentTab"]["body"]["content"][0]["paragraph"]["elements"][0][
            "textRun"
        ]["textStyle"]["bold"] = False
        return InPlaceStageResult(revision_id=DocsRevisionId("revision-1"), document=changed)

    monkeypatch.setattr(gateway, "apply_in_place_stage", apply)
    executor = DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=store,
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
    )
    with pytest.raises(InPlaceNeedsReviewError):
        await executor.execute(
            operation_id=uuid.uuid7(), request=_in_place_request(TransformMode.FORMAT)
        )
    assert store.checkpoints[-1].stage.value != "complete"


def _code_native(text: str = "make deploy \u000b  --canary 10\n") -> dict[str, JsonValue]:
    end = 1 + len(text)
    run: dict[str, JsonValue] = {
        "startIndex": 1,
        "endIndex": end,
        "textRun": {
            "content": text,
            "textStyle": {"weightedFontFamily": {"fontFamily": "Courier New", "weight": 400}},
        },
    }
    paragraph: dict[str, JsonValue] = {
        "elements": [run],
        "paragraphStyle": {"namedStyleType": "NORMAL_TEXT"},
    }
    return {
        "documentId": "source",
        "revisionId": "revision-1",
        "tabs": [
            {
                "tabProperties": {"tabId": "tab"},
                "documentTab": {
                    "body": {
                        "content": [{"startIndex": 1, "endIndex": end, "paragraph": paragraph}]
                    }
                },
            }
        ],
    }


def _mixed_script_native() -> dict[str, JsonValue]:
    native = _code_native("Button: \u0641\u0627\u0647\u0645 / Got it\n")
    paragraph = _code_paragraph(native)
    whole = obj(array(paragraph["elements"])[0])
    text = obj(whole["textRun"])["content"]
    assert isinstance(text, str)
    label: dict[str, JsonValue] = {
        "startIndex": 1,
        "endIndex": 9,
        "textRun": {"content": text[:8], "textStyle": {}},
    }
    answer: dict[str, JsonValue] = {
        "startIndex": 9,
        "endIndex": whole["endIndex"],
        "textRun": {"content": text[8:], "textStyle": {"bold": True}},
    }
    runs: list[JsonValue] = [label, answer]
    paragraph["elements"] = runs
    return native


def _code_paragraph(native: dict[str, JsonValue]) -> dict[str, JsonValue]:
    _tab_id, tab = next(bodies(native))
    return obj(obj(content(tab)[0])["paragraph"])


def _code_style(native: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return obj(obj(obj(array(_code_paragraph(native)["elements"])[0])["textRun"])["textStyle"])


@dataclass(frozen=True, slots=True)
class _ExactSelection:
    document: DocumentIR
    block_ids: tuple[str, ...]


def _exactly_preserved(native: dict[str, JsonValue]) -> _ExactSelection:
    original = parse_google_document(native, title="Source")
    selected = exactly_preserved_plain_blocks(original, native)
    return _ExactSelection(apply_native_font_preservation(original, selected), selected)


@pytest.mark.parametrize("text", ["make deploy \u000b  --canary 10\n", "uv run pytest\n"])
def test_code_font_paragraph_is_preserved_only_with_an_exact_family_proof(text: str) -> None:
    native = _code_native(text)
    original = parse_google_document(native, title="Source")
    assert not original.blocks[0].editable
    assert not original.blocks[0].font_style_ranges
    assert (
        preserved_native_findings(
            original=original,
            transformed=original,
            findings=(_finding(),),
            native_document=native,
            mode=TransformMode.FORMAT,
        )
        is None
    )
    selection = _exactly_preserved(native)
    preserved, selected = selection.document, selection.block_ids
    assert selected == ("b0",)
    result = preserved_native_findings(
        original=preserved,
        transformed=preserved,
        findings=(_finding(),),
        native_document=native,
        mode=TransformMode.FORMAT,
    )
    assert result is not None
    assert result[0].code == "native_rich_text_preserved"
    assert result[0].detail == (
        "Text and protected native elements in this paragraph were preserved without modification"
    )
    proofs = capture_native_font_proof(
        native,
        preserved,
        transformed=preserved,
        target_font_family="Nunito",
        preserved_family_block_ids=selected,
    )
    assert len(proofs) == 1


def test_editable_and_rich_paragraphs_are_not_selected_for_exact_preservation() -> None:
    plain = _code_native()
    _code_style(plain).clear()
    assert exactly_preserved_plain_blocks(parse_google_document(plain, title="S"), plain) == ()
    rich = _native(protected=True)
    assert exactly_preserved_plain_blocks(parse_google_document(rich, title="S"), rich) == ()
    styled = _native()
    assert exactly_preserved_plain_blocks(parse_google_document(styled, title="S"), styled) == ()


def _split_code_run(paragraph: dict[str, JsonValue]) -> None:
    whole = obj(array(paragraph["elements"])[0])
    text = obj(whole["textRun"])["content"]
    assert isinstance(text, str)
    first: dict[str, JsonValue] = {
        "startIndex": 1,
        "endIndex": 5,
        "textRun": {"content": text[:4], "textStyle": {}},
    }
    second: dict[str, JsonValue] = {
        **whole,
        "startIndex": 5,
        "textRun": {**obj(whole["textRun"]), "content": text[4:]},
    }
    split: list[JsonValue] = [first, second]
    paragraph["elements"] = split


@pytest.mark.parametrize("change", ["none", "family", "bold", "alignment", "text_split"])
def test_exact_code_paragraph_proof_rejects_any_native_change(change: str) -> None:
    native = _code_native()
    selection = _exactly_preserved(native)
    preserved, selected = selection.document, selection.block_ids
    proofs = capture_native_font_proof(
        native,
        preserved,
        transformed=preserved,
        target_font_family="Nunito",
        preserved_family_block_ids=selected,
    )
    after = deepcopy(native)
    paragraph = _code_paragraph(after)
    match change:
        case "none":
            pass
        case "family":
            _code_style(after)["weightedFontFamily"] = {"fontFamily": "Nunito", "weight": 400}
        case "bold":
            _code_style(after)["bold"] = True
        case "alignment":
            obj(paragraph["paragraphStyle"])["alignment"] = "JUSTIFIED"
        case "text_split":
            _split_code_run(paragraph)
        case _:
            raise AssertionError(change)
    assert verify_native_font_proof(
        after,
        proofs,
        font_policy=NativeFontVerificationPolicy(
            preserved_family_block_ids=selected, require_target_family=True
        ),
    ) is (change == "none")


class _FixedOutputGateway(_InPlaceGateway):
    def __init__(self, output: dict[str, JsonValue]) -> None:
        super().__init__("Source")
        self.output = output

    @override
    async def apply_in_place_stage(self, **_kwargs: object) -> InPlaceStageResult:
        return InPlaceStageResult(
            revision_id=DocsRevisionId("revision-1"), document=deepcopy(self.output)
        )


def _exact_source(source: str) -> dict[str, JsonValue]:
    return _code_native() if source == "code_font" else _mixed_script_native()


def _formatted_output(source: str) -> dict[str, JsonValue]:
    output = _exact_source(source)
    if source == "code_font":
        style = obj(_code_paragraph(output).setdefault("paragraphStyle", {}))
        shade = 0xF5 / 0xFF
        style["keepLinesTogether"] = True
        style["shading"] = {
            "backgroundColor": {
                "color": {"rgbColor": {"red": shade, "green": shade, "blue": shade}}
            }
        }
    return output


@dataclass(frozen=True, slots=True)
class _InPlaceRun:
    executor: DocumentTransformExecutor
    store: _CheckpointStore


def _in_place_run(document: dict[str, JsonValue], output: dict[str, JsonValue]) -> _InPlaceRun:
    gateway = _FixedOutputGateway(output)
    gateway.document = document
    assert gateway.snapshot is not None
    gateway.snapshot = replace(gateway.snapshot, google_document=document, web_url=None)
    store = _CheckpointStore(gateway.events)
    executor = DocumentTransformExecutor(
        gateway=gateway,
        generator=_Generator(),
        checkpoint_store=store,
        task_id=TaskId(uuid.uuid7()),
        lease_token=uuid.uuid7(),
    )
    return _InPlaceRun(executor, store)


@pytest.mark.parametrize("source", ["code_font", "mixed_script"])
async def test_in_place_format_keeps_code_font_paragraph_exactly(source: str) -> None:
    document = _exact_source(source)
    run = _in_place_run(document, _formatted_output(source))
    result = await run.executor.execute(
        operation_id=uuid.uuid7(), request=_in_place_request(TransformMode.FORMAT)
    )
    assert not result.needs_review
    assert "native_rich_text_preserved" in {finding.code for finding in result.findings}
    assert run.store.checkpoints[-1].preserved_font_block_ids == ("b0",)


@pytest.mark.parametrize("source", ["code_font", "mixed_script"])
async def test_in_place_format_rejects_a_font_change_on_an_exact_paragraph(source: str) -> None:
    document = _exact_source(source)
    output = _formatted_output(source)
    _code_style(output)["weightedFontFamily"] = {"fontFamily": "Nunito", "weight": 400}
    run = _in_place_run(document, output)
    with pytest.raises(InPlaceNeedsReviewError):
        await run.executor.execute(
            operation_id=uuid.uuid7(), request=_in_place_request(TransformMode.FORMAT)
        )


def test_mixed_script_paragraph_with_partial_font_ranges_is_preserved_exactly() -> None:
    native = _mixed_script_native()
    original = parse_google_document(native, title="Source")
    block = original.blocks[0]
    assert not block.editable
    assert block.font_style_ranges
    assert block.source_range is not None
    assert block.font_style_ranges[-1].end_index < block.source_range.end_index
    assert (
        preserved_native_findings(
            original=original,
            transformed=original,
            findings=(_finding(),),
            native_document=native,
            mode=TransformMode.FORMAT,
        )
        is None
    )
    selection = _exactly_preserved(native)
    assert selection.block_ids == ("b0",)
    result = preserved_native_findings(
        original=selection.document,
        transformed=selection.document,
        findings=(_finding(),),
        native_document=native,
        mode=TransformMode.FORMAT,
    )
    assert result is not None
    assert result[0].code == "native_rich_text_preserved"


def test_tiled_font_only_paragraphs_keep_their_font_write() -> None:
    styled = _native()
    original = parse_google_document(styled, title="S")
    assert original.blocks[0].font_style_ranges
    assert exactly_preserved_plain_blocks(original, styled) == ()
