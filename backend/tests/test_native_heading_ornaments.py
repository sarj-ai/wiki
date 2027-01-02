from collections.abc import Sequence
from copy import deepcopy
from typing import Literal, NamedTuple, override
import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.errors import (
    DocumentGatewayError,
    InPlacePostMutationVerificationError,
    SourceChangedError,
)
from app.document_transform.gateway import InPlaceStageResult
from app.document_transform.google_gateway import GoogleDocumentGateway
from app.document_transform.ir import utf16_length
from app.document_transform.native_heading_ornaments import (
    HeadingOrnamentPlan,
    HeadingOrnamentProvider,
    plan_heading_ornaments,
)
from app.document_transform.readability_json import array, content, integer, obj
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, FileId
from app.models.user import User


type _Json = dict[str, JsonValue]


class _Run(NamedTuple):
    text: str
    style: _Json


class _Line(NamedTuple):
    runs: tuple[str | _Run, ...]
    style: str = "HEADING_2"
    ornament: str = ""
    trailing: str = ""
    direction: str = "LEFT_TO_RIGHT"


_FILE = FileId("source")
_OPERATION = uuid.UUID("0199c000-0000-7000-8000-000000000046")
_MARKER = f"sarj_heading_ornaments_{_OPERATION.hex}"
_BOLD: _Json = {"bold": True}
_LINK: _Json = {"link": {"url": "https://example.test/plan"}}
_LINES = (
    _Line((_Run("Harbour Clinics: Autumn Rota", _BOLD),), "HEADING_1", ornament="🏥 "),
    _Line(("Staff bring a ⚠️ card and ", _Run("the plan", _LINK), "."), "NORMAL_TEXT"),
    _Line(("Why ", _Run("small", {"italic": True}), " teams win"), ornament="⭐️ "),
    _Line(("⚠️ Risks",)),
    _Line(("الخطوات التالية",), ornament="🚀 ", direction="RIGHT_TO_LEFT"),
    _Line(("Fixed",), "HEADING_3", ornament="🐛\u00a0"),
    _Line(("Fixed",), "HEADING_3", ornament="🐛 "),
    _Line(("Done 👍🏽",), "NORMAL_TEXT"),
    _Line((_Run("Opening day", _BOLD),), trailing=" 🎉"),
)


def _document(lines: Sequence[_Line] = _LINES, *, removed: bool = False) -> _Json:
    index = 1
    body: list[JsonValue] = [{"endIndex": 1, "sectionBreak": {"sectionStyle": {}}}]
    for ordinal, line in enumerate(lines):
        first, *rest = (run if isinstance(run, _Run) else _Run(run, {}) for run in line.runs)
        if not removed:
            first = first._replace(text=line.ornament + first.text)
            rest = [*rest, _Run(line.trailing, {})] if line.trailing else rest
        start = index
        parts: list[JsonValue] = []
        for text, style in (first, *rest, _Run("\n", {})):
            end = index + utf16_length(text)
            run: _Json = {"content": text, "textStyle": deepcopy(style)}
            parts.append({"startIndex": index, "endIndex": end, "textRun": run})
            index = end
        layout: _Json = {
            "namedStyleType": line.style,
            "headingId": f"h.{ordinal}",
            "direction": line.direction,
        }
        paragraph: _Json = {"elements": parts, "paragraphStyle": layout}
        body.append({"startIndex": start, "endIndex": index, "paragraph": paragraph})
    terminal: _Json = {"startIndex": index - 1, "endIndex": index}
    names = ("earlier", _MARKER) if removed else ("earlier",)
    named: _Json = {
        name: {"name": name, "namedRanges": [{"name": name, "ranges": [dict(terminal)]}]}
        for name in names
    }
    return {
        "revisionId": "after" if removed else "before",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0"},
                "documentTab": {"body": {"content": body}, "namedRanges": named},
            }
        ],
    }


def _tab(document: _Json) -> _Json:
    return obj(obj(array(document["tabs"])[0])["documentTab"])


def _paragraph(document: _Json, ordinal: int) -> _Json:
    return obj(obj(content(_tab(document))[ordinal + 1])["paragraph"])


def _run(document: _Json, ordinal: int, part: int = 0) -> _Json:
    return obj(obj(array(_paragraph(document, ordinal)["elements"])[part])["textRun"])


def _removed_text(document: _Json, plan: HeadingOrnamentPlan) -> list[str]:
    text = " " + "".join(
        str(obj(obj(part)["textRun"])["content"])
        for element in content(_tab(document))[1:]
        for part in array(obj(obj(element)["paragraph"])["elements"])
    )
    units = text.encode("utf-16-le")
    return [units[2 * start : 2 * end].decode("utf-16-le") for start, end in plan.deletions]


class _Docs(GoogleDocumentGateway):
    def __init__(
        self, document: _Json, after: _Json | None = None, *, comments: bool = False
    ) -> None:
        super().__init__(user=User(), files=object.__new__(GoogleFilesService), logo_uri="")
        self.current = document
        self.after = after
        self.comments = comments
        self.writes: list[list[_Json]] = []

    @property
    def provider(self) -> HeadingOrnamentProvider:
        assert self.heading_ornament_provider is not None
        return self.heading_ornament_provider

    @override
    def _get_document_sync(self, file_id: FileId) -> _Json:
        return deepcopy(self.current)

    @override
    def _comments_absent_sync(self, source_id: FileId) -> bool:
        return not self.comments

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: _Json,
        requests: list[_Json],
    ) -> InPlaceStageResult:
        assert (document_id, marker_name) == (_FILE, _MARKER)
        assert required_revision_id == self.current["revisionId"]
        self.writes.append(requests)
        if self.after is None:
            raise DocumentGatewayError(http_status=400)
        self.current = self.after
        return InPlaceStageResult(
            revision_id=DocsRevisionId("after"), document=deepcopy(self.current)
        )


@pytest.fixture
def plan() -> HeadingOrnamentPlan:
    planned = plan_heading_ornaments(_document())
    assert planned is not None
    return planned


async def test_only_the_ornaments_are_deleted(plan: HeadingOrnamentPlan) -> None:
    assert _removed_text(_document(), plan) == [
        "🏥 ",
        "⭐️ ",
        "🚀 ",
        "🐛\u00a0",
        "🐛 ",
        " 🎉",
    ]
    gateway = _Docs(_document(), _document(removed=True))
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.completed_revision_id == "after"
    assert await gateway.provider.apply(_FILE, completed, _OPERATION) == completed
    starts = [
        integer(obj(obj(request["deleteContentRange"])["range"])["startIndex"])
        for request in gateway.writes[0]
    ]
    assert starts == sorted(starts, reverse=True)
    assert len(gateway.writes) == 1
    assert plan_heading_ornaments(gateway.current) is None


async def test_interrupted_write_is_recovered_without_a_second_write(
    plan: HeadingOrnamentPlan,
) -> None:
    gateway = _Docs(_document(removed=True))
    completed = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert completed.completed_revision_id == "after"
    assert not gateway.writes


@pytest.mark.parametrize("ornament", ["🐛", "🐛\u00a0"])
def test_ornament_in_its_own_run_is_removed(ornament: str) -> None:
    source = _document()
    parts = array(_paragraph(source, 5)["elements"])
    first = obj(parts[0])
    start, end = integer(first["startIndex"]), integer(first["endIndex"])
    split = start + utf16_length(ornament)
    label = "🐛\u00a0Fixed".removeprefix(ornament)
    parts[0:1] = [
        {
            "startIndex": start,
            "endIndex": split,
            "textRun": {"content": ornament, "textStyle": _BOLD},
        },
        {"startIndex": split, "endIndex": end, "textRun": {"content": label, "textStyle": {}}},
    ]
    planned = plan_heading_ornaments(source)
    expected = plan_heading_ornaments(_document())
    assert planned is not None
    assert expected is not None
    assert planned.deletions == expected.deletions
    assert planned.expected_sha256 == expected.expected_sha256


@pytest.mark.parametrize(
    "alteration",
    ["word", "emphasis", "heading_level", "heading_id", "direction", "link", "warning", "leftover"],
)
async def test_any_other_change_is_rejected(
    plan: HeadingOrnamentPlan,
    alteration: Literal[
        "word",
        "emphasis",
        "heading_level",
        "heading_id",
        "direction",
        "link",
        "warning",
        "leftover",
    ],
) -> None:
    after = _document(removed=True)
    match alteration:
        case "word":
            _run(after, 5)["content"] = "Mixed"
        case "emphasis":
            _run(after, 0)["textStyle"] = {}
        case "heading_level":
            obj(_paragraph(after, 0)["paragraphStyle"])["namedStyleType"] = "NORMAL_TEXT"
        case "heading_id":
            obj(_paragraph(after, 2)["paragraphStyle"])["headingId"] = "h.new"
        case "direction":
            obj(_paragraph(after, 4)["paragraphStyle"])["direction"] = "LEFT_TO_RIGHT"
        case "link":
            _run(after, 1, 1)["textStyle"] = {}
        case "warning":
            _run(after, 3)["content"] = "Risks"
        case "leftover":
            _run(after, 6)["content"] = " Fixed"
    gateway = _Docs(_document(), after)
    with pytest.raises(InPlacePostMutationVerificationError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)


async def test_rejected_write_leaves_the_document_and_is_remembered(
    plan: HeadingOrnamentPlan,
) -> None:
    gateway = _Docs(_document())
    declined = await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert declined.declined == "provider_rejected"
    assert await gateway.provider.apply(_FILE, declined, _OPERATION) == declined
    assert len(gateway.writes) == 1


@pytest.mark.parametrize("cause", ["revision", "comment"])
async def test_concurrent_activity_stops_before_the_write(
    plan: HeadingOrnamentPlan, cause: Literal["revision", "comment"]
) -> None:
    document = _document()
    if cause == "revision":
        document["revisionId"] = "concurrent"
    gateway = _Docs(document, _document(removed=True), comments=cause == "comment")
    with pytest.raises(SourceChangedError):
        await gateway.provider.apply(_FILE, plan, _OPERATION)
    assert not gateway.writes


_PAIR = (
    _Line(("Goals",), ornament="🎯 "),
    _Line(("Timeline",), ornament="📅 "),
)


@pytest.mark.parametrize(
    "kept",
    [
        "⚠️ Breaking changes",
        "✅ Done this week",
        "🛑 Risks",
        "🔒 Security fixes",
        "⭐ Option B",
        "🏆 Vendor B",
        "🥇 Vendor A",
        "🐛 Login fails",
        "📉 Churn",
        "🔴 Payments",
        "Payments 🔴",
        "Phase 1️⃣",
        "3️⃣ options",
        "🎉 2027",
        "🚀 – Launch",
        "Launch – 👩‍🚀",
        "👍🏽 Benefits",
        "1. 🚀 Launch",
        "🚀\ufe0e Launch",
        '"🚀 Launch" explained',
        "Launch 🚀 plan",
        "🚀",
        "$ Pricing",
        "→ Next steps",
        "—  Results",
        "أ. النتائج",
    ],
)
def test_meaningful_or_unproven_marks_stay(kept: str) -> None:
    source = _document((*_PAIR, _Line((kept,))))
    planned = plan_heading_ornaments(source)
    assert planned is not None
    assert _removed_text(source, planned) == ["🎯 ", "📅 "]


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param(
            (
                _Line(("Launch: Riyadh",), ornament="🚀 "),
                _Line(("Launch: Jeddah",), ornament="🚀 "),
            ),
            id="one symbol on different labels",
        ),
        pytest.param(
            (_Line(("Launch",), ornament="🚀 "), _Line(("🚀 marks a launch.",), "NORMAL_TEXT")),
            id="symbol explained in the text",
        ),
        pytest.param(
            (_Line(("Growth",), ornament="📈 "), _Line(("📉 Growth",))), id="rising and falling"
        ),
        pytest.param((_Line((_Run("Launch", _LINK),), ornament="🚀 "),), id="linked heading"),
        pytest.param(
            (_Line((_Run("Launch", {"backgroundColor": {}}),), ornament="🚀 "),),
            id="highlighted heading",
        ),
        pytest.param(
            (
                _Line(
                    (_Run("launch", {"weightedFontFamily": {"fontFamily": "Courier New"}}),),
                    ornament="🚀 ",
                ),
            ),
            id="code heading",
        ),
        pytest.param((_Line(("Launch",), "NORMAL_TEXT", ornament="🚀 "),), id="body text"),
    ],
)
def test_symbols_with_a_role_stay(lines: tuple[_Line, ...]) -> None:
    source = _document((*_PAIR, *lines))
    planned = plan_heading_ornaments(source)
    assert planned is not None
    assert _removed_text(source, planned) == ["🎯 ", "📅 "]


def _headings_after_format(*headings: str) -> list[str]:
    source = _document(tuple(_Line((heading,)) for heading in headings))
    if (planned := plan_heading_ornaments(source)) is None:
        return list(headings)
    units = (" " + "".join(f"{heading}\n" for heading in headings)).encode("utf-16-le")
    for start, end in reversed(planned.deletions):
        units = units[: 2 * start] + units[2 * end :]
    after = units.decode("utf-16-le")[1:].splitlines()
    assert plan_heading_ornaments(_document(tuple(_Line((line,)) for line in after))) is None
    return after


def test_emoji_at_a_heading_edge_go_as_whole_clusters(subtests: pytest.Subtests) -> None:
    for heading, expected in [
        ("🚀 Riyadh", "Riyadh"),
        ("🚀Launch", "Launch"),
        ("Launch 🚀", "Launch"),
        ("Launch 🚀 ", "Launch"),
        ("🎉 Launch 🎉", "Launch"),
        ("🚀 🔥 Launch", "Launch"),
        ("🐛🐛 Bugs", "Bugs"),
        ("💰 100 budget", "100 budget"),
        ("👩‍🚀 Launch crew", "Launch crew"),
        ("Launch crew 👨🏽‍👩🏽‍👧🏽", "Launch crew"),
        ("👋🏽 Welcome", "Welcome"),
        ("✍🏽 Notes", "Notes"),
        ("⚙️ Setup", "Setup"),
        ("❤️‍🔥 Favourites", "Favourites"),
        ("🇸🇦 Saudi Arabia", "Saudi Arabia"),
        ("🏴󠁧󠁢󠁳󠁣󠁴󠁿 Scotland", "Scotland"),
        ("1️⃣ First step", "First step"),
        ("#️⃣ Hashtags", "Hashtags"),
        ("🚀 🔴 Payments", "🔴 Payments"),
        ("🚀 الإطلاق 🎉", "الإطلاق"),
        ("🚀", "🚀"),
        ("🚀 🎯", "🚀 🎯"),
        ("⚙ Setup", "⚙ Setup"),
    ]:
        with subtests.test(heading=heading, expected=expected):
            assert _headings_after_format(heading) == [expected]


def test_emoji_that_tell_headings_apart_stay(subtests: pytest.Subtests) -> None:
    for case, headings, expected in [
        ("numbers in order", ("1️⃣ Plan", "2️⃣ Build", "3️⃣ Ship"), ("Plan", "Build", "Ship")),
        ("numbers from two", ("2️⃣ Build", "3️⃣ Ship"), None),
        ("number used again", ("1️⃣ Plan", "2️⃣ Build", "Repeat 2️⃣"), None),
        ("same on every heading", ("🔹 Scope", "🔹 Owners"), ("Scope", "Owners")),
        ("same on some headings", ("🔹 Scope", "🔹 Owners", "Dates"), None),
        ("only the symbol differs", ("🇸🇦 Pricing", "🇦🇪 Pricing"), None),
        ("symbol marks one of two", ("🎯 Goals", "Goals"), None),
    ]:
        with subtests.test(case):
            assert _headings_after_format(*headings) == list(expected or headings)


def test_a_heading_with_a_suggestion_stays() -> None:
    source = _document(_PAIR)
    _run(source, 0)["suggestedDeletionIds"] = ["s.1"]
    planned = plan_heading_ornaments(source)
    assert planned is not None
    assert _removed_text(source, planned) == ["📅 "]


@pytest.mark.parametrize("joined", [True, False])
async def test_runs_around_a_removed_emoji_may_be_joined(*, joined: bool) -> None:
    source = _document((_Line(("Launch",), trailing=" 🚀"),))
    planned = plan_heading_ornaments(source)
    assert planned is not None
    after = _document((_Line(("Launch",)),), removed=True)
    if joined:
        parts = array(_paragraph(after, 0)["elements"])
        parts[:] = [
            {"startIndex": 1, "endIndex": 8, "textRun": {"content": "Launch\n", "textStyle": {}}}
        ]
    gateway = _Docs(source, after)
    completed = await gateway.provider.apply(_FILE, planned, _OPERATION)
    assert completed.completed_revision_id == "after"


@pytest.mark.parametrize("obstacle", ["contents", "named_range", "tabs", "suggestion"])
def test_unsupported_documents_stay(
    obstacle: Literal["contents", "named_range", "tabs", "suggestion"],
) -> None:
    source = _document(_PAIR)
    match obstacle:
        case "contents":
            content(_tab(source)).insert(1, {"tableOfContents": {"content": []}})
        case "named_range":
            span: _Json = {"startIndex": 1, "endIndex": 6}
            obj(_tab(source)["namedRanges"])["mine"] = {"namedRanges": [{"ranges": [span]}]}
        case "tabs":
            second = deepcopy(obj(array(source["tabs"])[0]))
            second["tabProperties"] = {"tabId": "t.1"}
            array(source["tabs"]).append(second)
        case "suggestion":
            for ordinal in range(len(_PAIR)):
                _run(source, ordinal)["suggestedDeletionIds"] = ["s.1"]
    assert plan_heading_ornaments(source) is None
