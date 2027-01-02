from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
import re
from typing import ClassVar, Literal, NotRequired, TypedDict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.document_transform.ir import utf16_length


_ADDRESS = re.compile(
    r"(?<!\w)\d{1,6}[A-Za-z]?\s+(?:[NSEW]\.?(?:\s+))?(?:[A-Za-z0-9][A-Za-z0-9’'-]*\.?\s+){0,5}?(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Place|Pl|Way|Broadway)\b\.?",
    re.IGNORECASE,
)
_MONTHS = "January February March April May June July August September October November December"
_MONTH = "(?:" + "|".join(_MONTHS.split()) + ")"
_RANGE_MONTH = (
    "(?:"
    + "|".join((*_MONTHS.split(), *(month[:3] for month in _MONTHS.split()), "Sept"))
    + r")\.?"
)
_SHORT_MONTH = r"(?:Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?"
_WRITTEN_DATE = rf"\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH}\s+\d{{1,2}}(?:,?\s+\d{{4}})?|\d{{1,2}}\s+{_MONTH}(?:\s+\d{{4}})?|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
_FULL_NAME_DATE = re.compile(rf"(?<!\w)(?:{_WRITTEN_DATE})(?!\w)", re.IGNORECASE)
_SHORT_MONTH_DATE_WITH_YEAR = (
    rf"{_SHORT_MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_SHORT_MONTH},?\s+\d{{4}}"
)
_DATE = re.compile(
    rf"(?<!\w)(?:{_WRITTEN_DATE}|{_SHORT_MONTH_DATE_WITH_YEAR})(?!\w)", re.IGNORECASE
)
_CLOCK = r"(?P<{p}hour>\d{{1,2}})(?::(?P<{p}minute>\d{{2}}))?\s*(?P<{p}period>[ap]\.?m)?"
_TIME_RANGE = re.compile(
    r"^[,\s]+"
    + _CLOCK.format(p="a")
    + r"(?:\s*(?:–|—|-|to)\s*"
    + _CLOCK.format(p="b")
    + r")?(?!\w|:)",
    re.IGNORECASE,
)
_ANCHORED_CLOCK = re.compile(
    r"(?<![\w:])(?:\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m)?\s*[–—-]\s*\d{1,2}(?::\d{2})?\s*[ap]\.?m|\d{1,2}(?::\d{2})?\s*[ap]\.?m)(?!\w)",
    re.IGNORECASE,
)
_RECURRING = re.compile(
    r"\b(?:every|daily|weekly|opening hours|business hours|hours:)|\b(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)\s*[–-]\s*(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)\b",
    re.IGNORECASE,
)
YEAR_NOT_STATED = "year_not_stated"
SHARED_DATE_RANGE = "date_range_shares_month_or_year"
_ANY_LEAP_YEAR = 2028
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_SHORT_NAME_LENGTH = 3
_SHORT_WEEKDAYS = tuple(name[:_SHORT_NAME_LENGTH] for name in _WEEKDAYS)
_FULL_WEEKDAY = "(?i:" + "|".join(_WEEKDAYS) + ")"
_CAPITALIZED_SHORT_WEEKDAY = r"(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri|Sat|Sun)\.?"
_WEEKDAY = rf"(?:{_FULL_WEEKDAY}|{_CAPITALIZED_SHORT_WEEKDAY})"
_FULL_WEEKDAY_PREFIX = re.compile(rf"\b({_FULL_WEEKDAY}),?\s*$")
_WEEKDAY_PREFIX = re.compile(rf"\b({_WEEKDAY}),?\s*$")
_RANGE_START = re.compile(
    rf"(?<![\w-])((?:{_RANGE_MONTH}\s*)?\d{{1,2}}(?:\s*{_RANGE_MONTH})?)\s*(?:[–—/-]|to|through|until|and|or|&)\s*(?:{_WEEKDAY},?\s*)?$",
    re.IGNORECASE,
)
_DATE_CONNECTOR = re.compile(
    rf"\s*(?:(?P<range>[–—-]|to|through|until)|[/&]|and|or)\s*(?:{_WEEKDAY},?\s*)?",
    re.IGNORECASE,
)
_RANGE_END = re.compile(
    rf"\s*(?:[–—-]|to|through|until)\s*(?:{_WEEKDAY},?\s*)?(?:{_RANGE_MONTH}\s*\d{{1,2}}|\d{{1,2}}\s*{_RANGE_MONTH}|(?P<day>\d{{1,2}}))(?![\w:%]|\.\d|\s*[ap]\.?m\b)",
    re.IGNORECASE,
)
_MONTH_AND_DAY = re.compile(rf"{_MONTH}\s+(\d{{1,2}})", re.IGNORECASE)
_MONTH_NAME = re.compile(_MONTH, re.IGNORECASE)
_NYC = re.compile(
    r"\b(?:NYC|New York(?: City)?|Manhattan|Brooklyn|Queens|Bronx|Staten Island)\b", re.IGNORECASE
)
_OTHER_CITY = re.compile(
    r"\b(?:London|Paris|Los Angeles|San Francisco|Chicago|Boston|Riyadh|Dubai)\b", re.IGNORECASE
)
_DATE_FORMATS = (
    "%Y-%m-%d",
    "%B %d, %Y",
    "%B %d %Y",
    "%d %B %Y",
    "%b %d, %Y",
    "%b %d %Y",
    "%d %b %Y",
    "%d %b, %Y",
)
_HALF_DAY_HOURS = 12
_MONTH_COUNT = 12
_LONGEST_MONTH = 31
_RANGE_ENDPOINTS = 2


@dataclass(frozen=True, slots=True)
class NativeChipContext:
    city: str | None = None
    time_zone: str | None = None
    year: int | None = None
    locale: Literal["en-US", "en-GB"] | None = None
    conflicting_city: bool = False
    conflicting_time_zone: bool = False
    anchored_date: date | None = None
    full_names_only: bool = False
    allow_split_ranges: bool = False


class NativeDateProperties(TypedDict):
    timestamp: str
    timeZoneId: NotRequired[str]
    locale: Literal["en"]
    dateFormat: Literal["DATE_FORMAT_ISO8601"]
    timeFormat: Literal["TIME_FORMAT_HOUR_MINUTE_TIMEZONE", "TIME_FORMAT_DISABLED"]


@dataclass(frozen=True, slots=True)
class NativeDateValue:
    timestamp: str
    time_zone: str
    has_time: bool

    def properties(self) -> NativeDateProperties:
        timestamp = self.timestamp
        if not self.has_time:
            local_date = (
                datetime.fromisoformat(timestamp).astimezone(ZoneInfo(self.time_zone)).date()
            )
            timestamp = local_date.isoformat() + "T00:00:00Z"
        properties: NativeDateProperties = {
            "timestamp": timestamp,
            "locale": "en",
            "dateFormat": "DATE_FORMAT_ISO8601",
            "timeFormat": "TIME_FORMAT_HOUR_MINUTE_TIMEZONE"
            if self.has_time
            else "TIME_FORMAT_DISABLED",
        }
        if self.has_time:
            properties["timeZoneId"] = self.time_zone
        return properties


@dataclass(frozen=True, slots=True)
class _NativeSpan:
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class ResolvedNativeDateSpan(_NativeSpan):
    resolution: ClassVar[Literal["resolved-date"]] = "resolved-date"
    kind: ClassVar[Literal["date"]] = "date"
    skip_reason: ClassVar[None] = None
    date_value: NativeDateValue


@dataclass(frozen=True, slots=True)
class LocatedNativePlaceSpan(_NativeSpan):
    resolution: ClassVar[Literal["located-place"]] = "located-place"
    kind: ClassVar[Literal["place"]] = "place"
    skip_reason: ClassVar[None] = None
    date_value: ClassVar[None] = None


@dataclass(frozen=True, slots=True)
class BlockedNativeSpan(_NativeSpan):
    resolution: ClassVar[Literal["blocked"]] = "blocked"
    date_value: ClassVar[None] = None
    kind: Literal["date", "place"]
    skip_reason: str


DetectedNativeSpan = ResolvedNativeDateSpan | LocatedNativePlaceSpan | BlockedNativeSpan


def native_chip_context(
    title: str,
    context_text: str,
    *,
    full_names_only: bool = False,
    allow_split_ranges: bool = False,
) -> NativeChipContext:
    context = title + "\n" + context_text
    nyc = bool(_NYC.search(context))
    zones = set(
        re.findall(
            r"\b(?:America|Europe|Asia|Africa|Australia|Pacific|Atlantic|Indian|Etc)/(?:[A-Za-z_]+/)?[A-Za-z_]+\b",
            context,
        )
    )
    explicit_zone = next(iter(zones)) if len(zones) == 1 else None
    years = set(re.findall(r"\b20\d{2}\b", context))
    conflict = nyc and bool(_OTHER_CITY.search(context))
    result = NativeChipContext(
        city="New York City" if nyc and not conflict else None,
        time_zone=explicit_zone if not conflict else None,
        year=int(next(iter(years))) if len(years) == 1 else None,
        conflicting_city=conflict,
        conflicting_time_zone=len(zones) > 1,
        full_names_only=full_names_only,
        allow_split_ranges=allow_split_ranges,
    )
    return replace(result, anchored_date=_title_date(title, context=result))


def _title_date(title: str, *, context: NativeChipContext) -> date | None:
    matches = list(_date_pattern(context).finditer(title))
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.search(
        rf"(?<!\w)(?:{_RANGE_MONTH}\s*)?\d{{1,2}}(?:\s*{_RANGE_MONTH})?\s*(?:[–—-]|to|through|until|and|or|&)\s*$",
        title[: match.start()],
        re.IGNORECASE,
    ) or re.match(
        rf"\s*(?:[–—-]|to|through|until|and|or|&)\s*(?:{_RANGE_MONTH}\s*)?\d",
        title[match.end() :],
        re.IGNORECASE,
    ):
        return None
    value = _parse_date(match[0], context=context)
    weekday = _weekday_before(title[: match.start()], context)
    iso_without_label = (
        re.fullmatch(r"\d{4}-\d{2}-\d{2}", match[0]) is not None
        and weekday is None
        and re.search(r"\bDate:\s*$", title[: match.start()], re.IGNORECASE) is None
    )
    if (
        value is None
        or iso_without_label
        or weekday not in {None, value.weekday()}
        or _ends_shared_range(title[: match.start()], match[0], context)
    ):
        return None
    return value


def detect_address_spans(
    text: str, *, context: NativeChipContext
) -> tuple[DetectedNativeSpan, ...]:
    reason = (
        "conflicting_city_context"
        if context.conflicting_city
        else "missing_city_context"
        if context.city is None
        else None
    )
    return tuple(
        BlockedNativeSpan(
            utf16_length(text[: match.start()]),
            utf16_length(text[: match.end()]),
            match[0],
            "place",
            reason,
        )
        if reason is not None
        else LocatedNativePlaceSpan(
            utf16_length(text[: match.start()]),
            utf16_length(text[: match.end()]),
            match[0],
        )
        for match in _ADDRESS.finditer(text)
    )


def detect_date_spans(text: str, *, context: NativeChipContext) -> tuple[DetectedNativeSpan, ...]:
    spans = tuple(
        span
        for match in _date_pattern(context).finditer(text)
        for span in _detected_date_spans(text, match, context=context)
    )
    # An explicit paragraph date owns its local scope. A title date must never
    # assign a different day to a remaining clock, including an unresolved date.
    if spans or context.anchored_date is None or _RECURRING.search(text):
        return spans
    anchored: list[DetectedNativeSpan] = []
    for match in _ANCHORED_CLOCK.finditer(text):
        start = utf16_length(text[: match.start()])
        end = utf16_length(text[: match.end()])
        if not any(start < span.end and span.start < end for span in spans):
            anchored.extend(_anchored_time_spans(text, match, context=context))
    return tuple(sorted((*spans, *anchored), key=lambda span: span.start))


def _detected_date_spans(
    text: str, match: re.Match[str], *, context: NativeChipContext
) -> tuple[DetectedNativeSpan, ...]:
    value = _parse_date(match[0], context=context)
    if value is None:
        return (
            _blocked_date_span(
                text, match.start(), match.end(), reason=_unresolved_date_reason(match[0], context)
            ),
        )
    if _ends_shared_range(text[: match.start()], match[0], context):
        return (_blocked_date_span(text, match.start(), match.end(), reason=SHARED_DATE_RANGE),)
    if _weekday_before(text[: match.start()], context) not in {None, value.weekday()}:
        return (
            _blocked_date_span(text, match.start(), match.end(), reason="weekday_date_conflict"),
        )
    times = _TIME_RANGE.match(text[match.end() :])
    if times is None or _RECURRING.search(text):
        return (_date_span(text, match.start(), match.end(), value, context=context),)
    return _timed_date_spans(text, match, times, value, context=context)


def _date_pattern(context: NativeChipContext) -> re.Pattern[str]:
    return _FULL_NAME_DATE if context.full_names_only else _DATE


def _weekday_before(prefix: str, context: NativeChipContext) -> int | None:
    pattern = _FULL_WEEKDAY_PREFIX if context.full_names_only else _WEEKDAY_PREFIX
    match = pattern.search(prefix)
    if match is None:
        return None
    return _SHORT_WEEKDAYS.index(match[1][:_SHORT_NAME_LENGTH].capitalize())


def _ends_shared_range(prefix: str, text: str, context: NativeChipContext) -> bool:
    match = _RANGE_START.search(prefix)
    if context.allow_split_ranges or match is None:
        return False
    start = match[1]
    if start.isdigit():
        return re.match(r"\d{1,2}\s", text) is not None
    return _DATE.fullmatch(start) is None or _parse_date(start, context=context) is None


def borrows_year(date_text: str) -> bool:
    return _MONTH_NAME.search(date_text) is not None and re.search(r"\b\d{4}\b", date_text) is None


def dates_are_joined(date_text: str, between: str) -> bool:
    match = _DATE_CONNECTOR.fullmatch(between)
    return match is not None and (match["range"] is not None or borrows_year(date_text))


def starts_partial_range(date_text: str, following: str) -> bool:
    end = _RANGE_END.match(following)
    if end is None:
        return False
    if end["day"] is None:
        return True
    start = _MONTH_AND_DAY.fullmatch(date_text)
    return start is not None and int(start[1]) < int(end["day"]) <= _LONGEST_MONTH


def _timed_date_spans(
    text: str,
    match: re.Match[str],
    times: re.Match[str],
    value: date,
    *,
    context: NativeChipContext,
) -> tuple[DetectedNativeSpan, ...]:
    try:
        values = _zoned_time_values(value, times, context=context)
    except ValueError as error:
        return (
            _blocked_date_span(text, match.start(), match.end() + times.end(), reason=str(error)),
        )
    first = _resolved_date_span(
        text,
        match.start(),
        match.end() + _time_endpoint_end(times, "a"),
        value=values[0],
    )
    if len(values) == 1:
        return (first,)
    second = _resolved_date_span(
        text,
        match.end() + times.start("bhour"),
        match.end() + _time_endpoint_end(times, "b"),
        value=values[1],
    )
    return first, second


def _anchored_time_spans(
    text: str, match: re.Match[str], *, context: NativeChipContext
) -> tuple[DetectedNativeSpan, ...]:
    times = _TIME_RANGE.match(" " + match[0])
    if times is None or context.anchored_date is None:
        return ()
    try:
        values = _zoned_time_values(context.anchored_date, times, context=context)
    except ValueError as error:
        return (_blocked_date_span(text, match.start(), match.end(), reason=str(error)),)
    offset = match.start() - 1
    first = _resolved_date_span(
        text, match.start(), offset + _time_endpoint_end(times, "a"), value=values[0]
    )
    if len(values) == 1:
        return (first,)
    second = _resolved_date_span(
        text,
        offset + times.start("bhour"),
        offset + _time_endpoint_end(times, "b"),
        value=values[1],
    )
    return first, second


def _zoned_time_values(
    day: date, times: re.Match[str], *, context: NativeChipContext
) -> tuple[NativeDateValue, ...]:
    if context.conflicting_time_zone:
        msg = "conflicting_time_zone_context"
        raise ValueError(msg)
    zone = context.time_zone or ("America/New_York" if context.city == "New York City" else None)
    if zone is None:
        msg = "missing_time_zone"
        raise ValueError(msg)
    clocks = _range_clocks(times)
    first = NativeDateValue(_local_instant(day, clocks[0], zone), zone, has_time=True)
    if len(clocks) == 1:
        return (first,)
    end_day = day + timedelta(days=1) if clocks[1] <= clocks[0] else day
    return first, NativeDateValue(_local_instant(end_day, clocks[1], zone), zone, has_time=True)


def _time_endpoint_end(match: re.Match[str], prefix: Literal["a", "b"]) -> int:
    for field in ("period", "minute", "hour"):
        if match[prefix + field]:
            return match.end(prefix + field)
    msg = "Time endpoint has no hour"
    raise ValueError(msg)


def _unresolved_date_reason(text: str, context: NativeChipContext) -> str:
    states_no_year = context.year is None and not re.search(r"\b\d{4}\b", text)
    valid_in_a_leap_year = (
        _parse_date(text, context=replace(context, year=_ANY_LEAP_YEAR)) is not None
    )
    return (
        YEAR_NOT_STATED if states_no_year and valid_in_a_leap_year else "ambiguous_or_invalid_date"
    )


def _blocked_date_span(text: str, start: int, end: int, *, reason: str) -> BlockedNativeSpan:
    return BlockedNativeSpan(
        utf16_length(text[:start]), utf16_length(text[:end]), text[start:end], "date", reason
    )


def _resolved_date_span(
    text: str, start: int, end: int, *, value: NativeDateValue
) -> ResolvedNativeDateSpan:
    return ResolvedNativeDateSpan(
        utf16_length(text[:start]), utf16_length(text[:end]), text[start:end], value
    )


def _date_span(
    text: str, start: int, end: int, value: date, *, context: NativeChipContext
) -> DetectedNativeSpan:
    if context.conflicting_time_zone:
        return _blocked_date_span(text, start, end, reason="conflicting_time_zone_context")
    zone = context.time_zone or (
        "America/New_York" if context.city == "New York City" else "Etc/UTC"
    )
    try:
        timestamp = _local_instant(value, time(0), zone)
    except ValueError as error:
        return _blocked_date_span(text, start, end, reason=str(error))
    return _resolved_date_span(
        text,
        start,
        end,
        value=NativeDateValue(timestamp, zone, has_time=False),
    )


def _parse_date(text: str, *, context: NativeChipContext) -> date | None:
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", text):
        first, second, year = map(int, text.split("/"))
        if first <= _MONTH_COUNT and second <= _MONTH_COUNT and context.locale is None:
            return None
        month, day = (
            (second, first)
            if context.locale == "en-GB" or first > _MONTH_COUNT
            else (first, second)
        )
        try:
            return date(year, month, day)
        except ValueError:
            return None
    has_year = re.search(r"\b\d{4}\b", text)
    if not has_year:
        if context.year is None:
            return None
        text = f"{text} {context.year}"
    text = re.sub(
        rf"\b{_SHORT_MONTH}(?=\W)",
        lambda month: month[0][:_SHORT_NAME_LENGTH],
        text,
        flags=re.IGNORECASE,
    )
    for format_value in _DATE_FORMATS:
        try:
            return datetime.strptime(text, format_value).replace(tzinfo=UTC).date()
        except ValueError:
            continue
    return None


def _range_clocks(match: re.Match[str]) -> tuple[time, ...]:
    first_period = match["aperiod"]
    second_period = match["bperiod"]
    if (
        not first_period
        and not second_period
        and int(match["ahour"]) <= _HALF_DAY_HOURS
        and (not match["bhour"] or int(match["bhour"]) <= _HALF_DAY_HOURS)
    ):
        msg = "ambiguous_meridiem"
        raise ValueError(msg)
    if not first_period and second_period and int(match["bhour"]) < int(match["ahour"]):
        msg = "ambiguous_range_meridiem"
        raise ValueError(msg)
    first = _clock(match["ahour"], match["aminute"], first_period or second_period)
    if not match["bhour"]:
        return (first,)
    return first, _clock(match["bhour"], match["bminute"], second_period or first_period)


def _clock(hour: str, minute: str | None, period: str | None) -> time:
    number = int(hour)
    if period:
        if not 1 <= number <= _HALF_DAY_HOURS:
            msg = "invalid_clock_time"
            raise ValueError(msg)
        number = number % _HALF_DAY_HOURS + (
            _HALF_DAY_HOURS if period.lower().startswith("p") else 0
        )
    try:
        return time(number, int(minute or 0))
    except ValueError as error:
        msg = "invalid_clock_time"
        raise ValueError(msg) from error


def _local_instant(day: date, clock: time, zone: str) -> str:
    local = datetime.combine(day, clock)
    try:
        timezone = ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError) as error:
        msg = "unsupported_time_zone"
        raise ValueError(msg) from error
    candidates = set()
    for fold in (0, 1):
        instant = local.replace(tzinfo=timezone, fold=fold).astimezone(UTC)
        if instant.astimezone(timezone).replace(tzinfo=None) == local:
            candidates.add(instant)
    if not candidates:
        msg = "nonexistent_local_time"
        raise ValueError(msg)
    if len(candidates) != 1:
        msg = "ambiguous_local_time"
        raise ValueError(msg)
    return next(iter(candidates)).isoformat(timespec="seconds").replace("+00:00", "Z")
