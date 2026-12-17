from pydantic import JsonValue
import pytest

from app.document_transform.header_stage_marker import (
    created_header_ids,
    without_marker_ranges_docs_copied_into_created_headers,
)
from app.document_transform.readability_json import array, obj


type JsonObject = dict[str, JsonValue]

_MARKER = "sarj-transform-operation-headers-hash"
_NEW_HEADER = "kix.header-new"
_BODY_RANGE: JsonObject = {"startIndex": 10, "endIndex": 11}
_COPIED_INTO_NEW_HEADER: JsonObject = {"startIndex": 0, "endIndex": 1, "segmentId": _NEW_HEADER}
_OTHER_HEADER_RANGE: JsonObject = {"startIndex": 0, "endIndex": 1, "segmentId": "kix.other"}


def _document_with_marker(ranges: list[JsonValue]) -> JsonObject:
    definition: JsonObject = {"name": _MARKER, "namedRangeId": "range-1", "ranges": ranges}
    return {
        "revisionId": "revision-2",
        "tabs": [
            {
                "tabProperties": {"tabId": "tab-1"},
                "documentTab": {
                    "body": {"content": []},
                    "namedRanges": {_MARKER: {"namedRanges": [definition]}},
                },
            }
        ],
    }


def _marker_ranges(document: JsonObject) -> list[JsonValue]:
    tab = obj(obj(array(document["tabs"])[0])["documentTab"])
    entry = obj(obj(tab["namedRanges"])[_MARKER])
    return array(obj(array(entry["namedRanges"])[0])["ranges"])


def test_created_header_ids_come_only_from_create_header_replies() -> None:
    replies: JsonValue = [
        {},
        {"createHeader": {"headerId": _NEW_HEADER}},
        {"createFooter": {"footerId": "kix.footer"}},
        {"createHeader": {"headerId": ""}},
    ]

    assert created_header_ids(replies) == frozenset({_NEW_HEADER})
    assert created_header_ids(None) == frozenset()


def test_marker_copied_into_a_created_header_is_set_aside() -> None:
    document = _document_with_marker([_BODY_RANGE, _COPIED_INTO_NEW_HEADER])

    trimmed = without_marker_ranges_docs_copied_into_created_headers(
        document, _MARKER, frozenset({_NEW_HEADER})
    )

    assert _marker_ranges(trimmed) == [_BODY_RANGE]
    assert _marker_ranges(document) == [_BODY_RANGE, _COPIED_INTO_NEW_HEADER]


@pytest.mark.parametrize(
    ("ranges", "header_ids"),
    [
        pytest.param(
            [_BODY_RANGE, _OTHER_HEADER_RANGE], frozenset({_NEW_HEADER}), id="other-header"
        ),
        pytest.param([_BODY_RANGE, _COPIED_INTO_NEW_HEADER], frozenset[str](), id="no-reply"),
        pytest.param(
            [_BODY_RANGE, {"startIndex": 4, "endIndex": 5}],
            frozenset({_NEW_HEADER}),
            id="second-body-range",
        ),
    ],
)
def test_marker_ranges_outside_created_headers_are_kept(
    ranges: list[JsonValue], header_ids: frozenset[str]
) -> None:
    document = _document_with_marker(ranges)

    trimmed = without_marker_ranges_docs_copied_into_created_headers(document, _MARKER, header_ids)

    assert _marker_ranges(trimmed) == ranges
