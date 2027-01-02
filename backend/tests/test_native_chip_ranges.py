import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.ir import utf16_length
from app.document_transform.native_chips.detection import (
    SHARED_DATE_RANGE,
    YEAR_NOT_STATED,
    NativeChipContext,
    detect_date_spans,
)
from app.document_transform.native_chips.flow import plan_native_chips


_TWO_YEARS = "Plans for 2026 and 2027"
_ONE_YEAR = "Plan for 2027"
_LINK: dict[str, JsonValue] = {"link": {"url": "https://example.com"}}


def _run(text: str, style: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
    return {"content": text, "textStyle": style or {}}


def _document(*paragraphs: tuple[dict[str, JsonValue], ...]) -> dict[str, JsonValue]:
    content: list[JsonValue] = []
    start = 1
    for runs in paragraphs:
        elements: list[JsonValue] = []
        first = start
        for run in runs:
            end = start + utf16_length(str(run["content"]))
            elements.append(
                {
                    "startIndex": start,
                    "endIndex": end,
                    "textRun": run,
                }
            )
            start = end
        content.append(
            {
                "startIndex": first,
                "endIndex": start,
                "paragraph": {"paragraphStyle": {}, "elements": elements},
            }
        )
    return {
        "documentId": "date-ranges",
        "revisionId": "r1",
        "title": "Plan",
        "tabs": [
            {"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": content}}}
        ],
    }


def _plain(*texts: str) -> dict[str, JsonValue]:
    return _document(*((_run(f"{text}\n"),) for text in texts))


def _chips(document: dict[str, JsonValue]) -> list[str]:
    checkpoint = plan_native_chips(document, operation_id=uuid.UUID(int=1))
    spans = () if checkpoint is None else checkpoint.spans
    return [span.date_value.timestamp[:10] for span in reversed(spans)]


@pytest.mark.parametrize(
    "text",
    [
        "🗓️ Quarter: January 4 to March 31, 2027",
        "January 4, 2027 to March 31",
        "January 4 – Wednesday, March 31, 2027",
        "4 January until 31 March 2027",
    ],
)
def test_a_range_with_one_unknown_year_stays_as_written(text: str) -> None:
    document = _plain(text, _TWO_YEARS)
    checkpoint = plan_native_chips(document, operation_id=uuid.UUID(int=1))
    assert checkpoint is not None
    assert checkpoint.requests == []
    assert {item.reason for item in checkpoint.skipped} == {YEAR_NOT_STATED, SHARED_DATE_RANGE}


def test_a_range_that_cannot_convert_whole_stays_as_written(subtests: pytest.Subtests) -> None:
    for case, text in [
        ("year-would-run-backwards", "December 20 to January 5, 2027"),
        ("list-year-would-run-backwards", "December 20 and January 5, 2027"),
        ("invalid-end", "January 4 to February 30, 2027"),
        ("end-has-only-a-day", "January 4–15, 2027"),
        ("end-has-a-short-month", "January 4 – Mar 31, 2027"),
        ("start-has-a-short-month", "Jan 4 – March 31, 2027"),
        ("start-has-only-a-day", "4 to 15 January 2027"),
    ]:
        with subtests.test(case):
            assert _chips(_plain(text, _ONE_YEAR)) == []


@pytest.mark.parametrize(
    ("text", "context", "days"),
    [
        ("January 4 to March 31, 2027", _ONE_YEAR, ["2027-01-04", "2027-03-31"]),
        ("🗓️ January 4, 2027 – March 31, 2027", _TWO_YEARS, ["2027-01-04", "2027-03-31"]),
        ("December 20, 2026 to January 5, 2027", _TWO_YEARS, ["2026-12-20", "2027-01-05"]),
        ("Moved from March 31, 2027 to January 4, 2027", _ONE_YEAR, ["2027-03-31", "2027-01-04"]),
    ],
)
def test_a_range_with_both_years_known_converts_whole(
    text: str, context: str, days: list[str]
) -> None:
    assert _chips(_plain(text, context)) == days


def test_a_complete_date_outside_a_range_still_converts(subtests: pytest.Subtests) -> None:
    for text in [
        "January 4, 2027 and March 31",
        "10 Main Street – January 4, 2027",
        "January 4, 2027 – 15 agencies",
        "January 4, 2027 - 7 pm doors",
        "January 4, 2027. Review by March 31",
        "Milestone 3 – January 4, 2027",
    ]:
        with subtests.test(text=text):
            assert _chips(_plain(text, _TWO_YEARS)) == ["2027-01-04"]


@pytest.mark.parametrize("text", ["January 4 – 2 seats", "January 4 - 7 pm", "January 4 - 10:30"])
def test_a_number_that_cannot_end_the_range_does_not_block_the_date(text: str) -> None:
    assert _chips(_plain(text, _ONE_YEAR)) == ["2027-01-04"]


def test_a_linked_half_keeps_the_other_half_as_text() -> None:
    linked = _document((_run("January 4, 2027", _LINK), _run(" to March 31, 2027\n")))
    assert _chips(linked) == []


def test_the_chip_limit_never_splits_a_range() -> None:
    singles = ["Due January 4, 2027"] * 99
    document = _plain(*singles, "January 5, 2027 to March 31, 2027", "Due January 6, 2027")
    checkpoint = plan_native_chips(document, operation_id=uuid.UUID(int=1))
    assert checkpoint is not None
    assert len(checkpoint.spans) == 100
    assert checkpoint.spans[0].original_text == "January 6, 2027"
    assert [item.reason for item in checkpoint.skipped] == ["conversion_limit"] * 2


def test_a_plan_saved_before_whole_ranges_keeps_its_dates() -> None:
    document = _plain("January 4 to March 31, 2027", _TWO_YEARS)
    saved = plan_native_chips(document, operation_id=uuid.UUID(int=1), planner_version=5)
    assert saved is not None
    assert [span.original_text for span in saved.spans] == ["March 31, 2027"]


def test_full_names_only_detection_blocks_the_end_of_a_shared_range() -> None:
    context = NativeChipContext(full_names_only=True)
    start, end = detect_date_spans("January 4 to March 31, 2027", context=context)
    assert (start.skip_reason, end.skip_reason) == (YEAR_NOT_STATED, SHARED_DATE_RANGE)
