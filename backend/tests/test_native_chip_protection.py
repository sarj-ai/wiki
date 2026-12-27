import uuid

from pydantic import JsonValue
import pytest

from app.document_transform.ir import utf16_length
from app.document_transform.native_chips.flow import (
    legacy_protected_conversion_count,
    plan_native_chips,
)
from app.document_transform.native_quote_spans import (
    InsideCode,
    OutsideCode,
    advance_code,
    native_inline_protected_ranges,
)
from app.document_transform.readability_json import array, bodies, obj


def _document(texts: tuple[str, ...]) -> dict[str, JsonValue]:
    content: list[JsonValue] = []
    start = 1
    for text in texts:
        content_text = text + "\n"
        end = start + utf16_length(content_text)
        content.append(
            {
                "startIndex": start,
                "endIndex": end,
                "paragraph": {
                    "paragraphStyle": {},
                    "elements": [
                        {
                            "startIndex": start,
                            "endIndex": end,
                            "textRun": {"content": content_text, "textStyle": {}},
                        }
                    ],
                },
            }
        )
        start = end
    return {
        "documentId": "quote-canary",
        "revisionId": "r1",
        "title": "NYC 2026",
        "tabs": [
            {"tabProperties": {"tabId": "t.0"}, "documentTab": {"body": {"content": content}}}
        ],
    }


def test_existing_date_pill_does_not_assign_a_title_day_to_its_neighboring_clock() -> None:
    prefix = "When: "
    suffix = " · 6:45 pm ET; doors 5:45 pm ET.\n"
    document = _document(
        (prefix + "\ufffc" + suffix.rstrip("\n"), "Saturday, November 14, 2026, 7:30–9 pm.")
    )
    document["title"] = "NYC · Sunday, November 15, 2026"
    _, tab = next(bodies(document))
    paragraph = obj(obj(array(obj(tab["body"])["content"])[0])["paragraph"])
    first = 1 + utf16_length(prefix)
    paragraph["elements"] = [
        {"startIndex": 1, "endIndex": first, "textRun": {"content": prefix, "textStyle": {}}},
        {
            "startIndex": first,
            "endIndex": first + 1,
            "dateElement": {
                "dateId": "existing-friday",
                "textStyle": {},
                "dateElementProperties": {
                    "timestamp": "2026-11-13T00:00:00Z",
                    "locale": "en",
                    "dateFormat": "DATE_FORMAT_MONTH_DAY_YEAR_ABBREVIATED",
                    "timeFormat": "TIME_FORMAT_DISABLED",
                    "displayText": "Nov 13, 2026",
                },
            },
        },
        {
            "startIndex": first + 1,
            "endIndex": first + 1 + utf16_length(suffix),
            "textRun": {"content": suffix, "textStyle": {}},
        },
    ]
    plan = plan_native_chips(document, operation_id=uuid.UUID(int=9))
    assert plan is not None
    assert len(plan.spans) == 2
    assert all(
        "6:45" not in span.original_text and "5:45" not in span.original_text for span in plan.spans
    )


@pytest.mark.parametrize(
    "marks",
    [
        pytest.param(('"', '"'), id="straight-double"),
        pytest.param(("“", "”"), id="curly-double"),
        pytest.param(("'", "'"), id="straight-single"),
        pytest.param(("‘", "’"), id="curly-single"),
        pytest.param(("`", "`"), id="inline-code"),
    ],
)
def test_inline_protected_date_and_unicode_preserve_the_eligible_neighbor(
    marks: tuple[str, str],
) -> None:
    left, right = marks
    text = f"😀 Keep {left}November 14, 2026{right}; visit November 15, 2026."
    plan = plan_native_chips(_document((text,)), operation_id=uuid.UUID(int=3))
    assert plan is not None
    assert [span.original_text for span in plan.spans] == ["November 15, 2026"]
    assert plan.spans[0].start == 1 + utf16_length(text[: text.index("November 15")])
    assert len(plan.skipped) == 1
    assert plan.skipped[0].reason == ("protected_code" if left == "`" else "protected_quotation")


def test_quote_continued_across_native_paragraphs_is_preserved() -> None:
    plan = plan_native_chips(
        _document(
            (
                "“The exhibition opens",
                "on November 14, 2026.”",
                "Visit November 15, 2026.",
            )
        ),
        operation_id=uuid.UUID(int=4),
    )
    assert plan is not None
    assert [span.original_text for span in plan.spans] == ["November 15, 2026"]
    assert [item.reason for item in plan.skipped] == ["protected_quotation"]


@pytest.mark.parametrize(
    ("opening", "reason"), [("“", "unclosed_quotation"), ("`", "unclosed_code")]
)
def test_many_unmatched_openers_and_date_candidates_are_preserved(
    opening: str, reason: str
) -> None:
    text = "😀 " + opening * 16_000 + " November 14, 2026;" * 100
    plan = plan_native_chips(_document((text,)), operation_id=uuid.UUID(int=5))
    assert plan is not None
    assert not plan.spans
    assert len(plan.skipped) == 100
    assert all(item.reason == reason for item in plan.skipped)


def test_code_delimiters_require_an_exact_close_and_preserve_unfinished_text() -> None:
    opened = advance_code(OutsideCode(), "``", 2, 4)
    ranges = opened.ranges
    assert opened.state == InsideCode("``", 2)
    assert not ranges
    still_open = advance_code(opened.state, "`", 8, 9)
    ranges = still_open.ranges
    assert still_open == opened
    assert not ranges
    closed = advance_code(still_open.state, "``", 12, 14)
    ranges = closed.ranges
    assert isinstance(closed.state, OutsideCode)
    assert [(item.start, item.end, item.reason) for item in ranges] == [(2, 14, "protected_code")]
    assert [
        (item.start, item.end, item.reason) for item in native_inline_protected_ranges("😀 `` x `")
    ] == [(3, 9, "unclosed_code")]


@pytest.mark.parametrize(
    ("mark", "start", "end"), [("", 0, 1), ("quote", 0, 5), ("`", -1, 0), ("`", 2, 2)]
)
def test_invalid_code_events_are_refused(mark: str, start: int, end: int) -> None:
    with pytest.raises(ValueError, match="Invalid inline code token"):
        advance_code(OutsideCode(), mark, start, end)


def test_saved_short_name_plan_stays_readable_but_is_not_created() -> None:
    document = _document(("Tue, December 23, 2026", "Due Dec 22, 2026"))
    saved = plan_native_chips(document, operation_id=uuid.UUID(int=6), planner_version=4)
    current = plan_native_chips(document, operation_id=uuid.UUID(int=6))
    assert saved is not None
    assert current is not None
    assert (saved.planner_version, current.planner_version) == (4, 5)
    assert [span.original_text for span in saved.spans] == ["Dec 22, 2026"]
    assert legacy_protected_conversion_count(saved) == 0
    assert [span.original_text for span in current.spans] == ["December 23, 2026"]


def test_short_month_date_keeps_its_year_in_the_text() -> None:
    document = _document(
        ("Last updated Dec 18, 2026", "The office closes on December 22", "Budget 2027")
    )
    checkpoint = plan_native_chips(document, operation_id=uuid.UUID(int=7))
    assert checkpoint is None or not checkpoint.spans


def _document_with_date_chip(day: str, text: str) -> dict[str, JsonValue]:
    document = _document(("x", text))
    document["title"] = "Office notes"
    (_, tab), *_ = bodies(document)
    paragraph = obj(obj(array(obj(tab["body"])["content"])[0])["paragraph"])
    paragraph["elements"] = [
        {
            "startIndex": 1,
            "endIndex": 2,
            "dateElement": {
                "dateId": "chip-1",
                "dateElementProperties": {
                    "timestamp": f"{day}T00:00:00Z",
                    "displayText": day,
                },
            },
        },
        {"startIndex": 2, "endIndex": 3, "textRun": {"content": "\n", "textStyle": {}}},
    ]
    return document


@pytest.mark.parametrize(
    ("text", "days"),
    [
        ("The office closes on December 22. Budget 2027", []),
        ("The office closes on December 22. Budget 2026", ["2026-12-22"]),
        ("The office closes on December 22.", ["2026-12-22"]),
    ],
)
def test_a_year_inside_a_date_chip_counts_for_the_next_run(text: str, days: list[str]) -> None:
    document = _document_with_date_chip("2026-12-18", text)
    checkpoint = plan_native_chips(document, operation_id=uuid.UUID(int=8))
    spans = checkpoint.spans if checkpoint is not None else ()
    assert [span.date_value.timestamp[:10] for span in spans] == days


def test_a_plan_saved_before_chip_years_can_still_be_recomputed() -> None:
    document = _document_with_date_chip("2026-12-18", "Closes on December 22. Budget 2027")
    saved = plan_native_chips(document, operation_id=uuid.UUID(int=9), planner_version=3)
    assert saved is not None
    assert [span.date_value.timestamp[:10] for span in saved.spans] == ["2027-12-22"]
