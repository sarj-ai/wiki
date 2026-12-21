from copy import deepcopy
from typing import Literal, override
import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.errors import InPlacePostMutationVerificationError, SourceChangedError
from app.document_transform.gateway import InPlaceStageResult
from app.document_transform.google_gateway import GoogleDocumentGateway, post_mutation_marker_range
from app.document_transform.ir import utf16_length
from app.document_transform.native_literal_lists import LiteralListPlan, plan_literal_lists
from app.document_transform.readability_json import array, content, obj
from app.files.service import GoogleFilesService
from app.identifiers import DocsRevisionId, FileId
from app.models.user import User


def _document(*, converted: bool) -> dict[str, JsonValue]:
    body: list[JsonValue] = []
    index = 1
    for ordinal, label in enumerate(
        (
            "Workshop 🧰",
            "Handover materials",
            "- Measuring tape",
            "* فرشاة صغيرة",
            "Offset is -2 mm.",
            "- A standalone dash sentence.",
            "Close the frame",
            "Record the result",
        )
    ):
        item = ordinal in {2, 3}
        text = label
        style: dict[str, JsonValue] = {
            "namedStyleType": "HEADING_2" if ordinal == 1 else "NORMAL_TEXT",
            "direction": "RIGHT_TO_LEFT" if ordinal == 3 else "LEFT_TO_RIGHT",
        }
        paragraph: dict[str, JsonValue] = {"paragraphStyle": style}
        if ordinal in {6, 7}:
            paragraph["bullet"] = {"listId": "dash" if ordinal == 6 else "ordered"}
        if item and converted:
            text = text[2:]
            paragraph["bullet"] = {"listId": "generated"}
            style.update(
                {
                    "indentStart": {"magnitude": 36, "unit": "PT"},
                    "indentFirstLine": {"magnitude": 18, "unit": "PT"},
                    "alignment": "START",
                    "lineSpacing": 100,
                    "spaceBelow": {"magnitude": 2 if ordinal == 2 else 6, "unit": "PT"},
                }
            )
        runs = _text_runs(text, linked=ordinal == 2, bold=item)
        first = index
        parts: list[JsonValue] = []
        for run in runs:
            end = index + utf16_length(str(run["content"]))
            parts.append(
                {
                    "startIndex": index,
                    "endIndex": end,
                    "textRun": run,
                }
            )
            index = end
        paragraph["elements"] = parts
        body.append({"startIndex": first, "endIndex": index, "paragraph": paragraph})
    lists: dict[str, JsonValue] = {
        "dash": {"listProperties": {"nestingLevels": [{"glyphSymbol": "-", "glyphFormat": "%0"}]}},
        "ordered": {
            "listProperties": {"nestingLevels": [{"glyphType": "DECIMAL", "startNumber": 7}]}
        },
    }
    if converted:
        lists["generated"] = {
            "listProperties": {
                "nestingLevels": [
                    {
                        "glyphSymbol": "●",
                        "glyphFormat": "%0",
                        "indentStart": {"magnitude": 36, "unit": "PT"},
                        "indentFirstLine": {"magnitude": 18, "unit": "PT"},
                    }
                ]
            }
        }
    return {
        "revisionId": "after" if converted else "before",
        "tabs": [
            {
                "tabProperties": {"tabId": "t.0"},
                "documentTab": {"body": {"content": body}, "lists": lists},
            }
        ],
    }


def _text_runs(text: str, *, linked: bool, bold: bool) -> list[dict[str, JsonValue]]:
    if not linked:
        return [{"content": text + "\n", "textStyle": {"bold": bold}}]
    return [
        {"content": text.removesuffix("tape"), "textStyle": {"bold": bold}},
        {"content": "tape", "textStyle": {"link": {"url": "https://example.test/tape"}}},
        {"content": "\n", "textStyle": {"bold": bold}},
    ]


def _tab(document: dict[str, JsonValue]) -> dict[str, JsonValue]:
    return obj(obj(array(document["tabs"])[0])["documentTab"])


type _Alteration = Literal["text", "emphasis", "nesting", "sequence", "link"]


class _Provider(GoogleDocumentGateway):
    def __init__(self, source: dict[str, JsonValue], target: dict[str, JsonValue]) -> None:
        super().__init__(user=User(), files=object.__new__(GoogleFilesService), logo_uri="")
        self.current = source
        self.target = target
        self.writes: list[list[dict[str, JsonValue]]] = []

    @override
    def _get_document_sync(self, file_id: FileId) -> dict[str, JsonValue]:
        return deepcopy(self.current)

    @override
    def _comments_absent_sync(self, source_id: FileId) -> bool:
        return True

    @override
    async def apply_in_place_stage(
        self,
        *,
        document_id: FileId,
        required_revision_id: DocsRevisionId,
        marker_name: str,
        marker_range: dict[str, JsonValue],
        requests: list[dict[str, JsonValue]],
    ) -> InPlaceStageResult:
        assert required_revision_id == self.current["revisionId"]
        assert document_id == FileId("source")
        self.writes.append(requests)
        self.current = self.target
        return InPlaceStageResult(
            revision_id=DocsRevisionId("after"), document=deepcopy(self.target)
        )


def _marked_postimage(plan: LiteralListPlan, operation: uuid.UUID) -> dict[str, JsonValue]:
    expected = _document(converted=True)
    marker = f"sarj_literal_lists_{operation.hex}"
    final_range = post_mutation_marker_range(
        dict(plan.marker_range), [dict(r) for r in plan.requests]
    )
    _tab(expected)["namedRanges"] = {
        marker: {"namedRanges": [{"name": marker, "ranges": [final_range]}]}
    }
    return expected


def _damage(document: dict[str, JsonValue], alteration: _Alteration) -> None:
    first_item = obj(obj(content(_tab(document))[2])["paragraph"])
    run = obj(obj(array(first_item["elements"])[0])["textRun"])
    match alteration:
        case "text":
            run["content"] = "Measuring ruler\n"
        case "emphasis":
            run["textStyle"] = {"bold": False}
        case "nesting":
            obj(first_item["bullet"])["nestingLevel"] = 1
        case "sequence":
            obj(_tab(document)["lists"]).pop("ordered")
        case "link":
            obj(obj(array(first_item["elements"])[1])["textRun"])["textStyle"] = {}


@pytest.fixture
def plan() -> LiteralListPlan:
    planned = plan_literal_lists(_document(converted=False))
    assert planned is not None
    return planned


async def test_literal_list_gateway_recovers_marked_write(plan: LiteralListPlan) -> None:
    operation = uuid.uuid7()
    document = _marked_postimage(plan, operation)
    assert plan_literal_lists(document) is None
    gateway = _Provider(_document(converted=False), document)
    provider = gateway.literal_list_provider
    assert provider is not None
    completed = await provider.apply(FileId("source"), plan, operation)
    assert completed.completed_revision_id == "after"
    assert await provider.apply(FileId("source"), plan, operation) == completed
    assert gateway.writes == [list(plan.requests)]


@pytest.mark.parametrize("alteration", ["text", "emphasis", "nesting", "sequence", "link"])
async def test_literal_list_gateway_rejects_unexpected_postimage(
    plan: LiteralListPlan,
    alteration: _Alteration,
) -> None:
    operation = uuid.uuid7()
    document = _marked_postimage(plan, operation)
    _damage(document, alteration)
    gateway = _Provider(_document(converted=False), document)
    provider = gateway.literal_list_provider
    assert provider is not None
    with pytest.raises(InPlacePostMutationVerificationError):
        await provider.apply(FileId("source"), plan, operation)
    assert len(gateway.writes) == 1


async def test_literal_list_gateway_rejects_concurrent_preimage(plan: LiteralListPlan) -> None:
    document = _document(converted=False)
    document["revisionId"] = "concurrent"
    gateway = _Provider(document, _document(converted=True))
    provider = gateway.literal_list_provider
    assert provider is not None
    with pytest.raises(SourceChangedError):
        await provider.apply(FileId("source"), plan, uuid.uuid7())
    assert not gateway.writes
