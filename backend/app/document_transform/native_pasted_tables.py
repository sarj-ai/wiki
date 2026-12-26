from collections.abc import Sequence
import math
import re
from typing import NamedTuple

from pydantic import JsonValue

from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.nunito_widths import nunito_bold_width_em
from app.document_transform.readability_json import array, obj


type _Json = dict[str, JsonValue]

_TWIPS_PER_POINT = 20
_PASTED_PADDING_PT = 1
_COVERED_PADDING_PT = 5
_TABLE_FONT_SIZE_PT = CURRENT_BRAND_MANIFEST.document.table_size_pt or 10
_ARIAL_TO_TABLE_FONT = 1.13
_PASTED_CODE_CHARACTER_PT = 6.6
_FONT_CHANGE_TOLERANCE = 1.1
_LINE_SLACK_PT = 1
_MAX_PHRASE_WORDS = 3
_BREAKING_SPACE = re.compile(r"[ \t]+")
_LINE_BREAK = re.compile(r"[\n\v]")
_CELL_CONTENT_KEYS = frozenset({"backgroundColor", "columnSpan", "rowSpan"})
_BORDER_KEYS = ("borderTop", "borderBottom", "borderLeft", "borderRight")
_PADDING_KEYS = ("paddingTop", "paddingBottom", "paddingLeft", "paddingRight")


class CellPosition(NamedTuple):
    row: int
    column: int


class PastedText(NamedTuple):
    column: int
    columns: int
    text: str
    restyled: bool


class PastedRows(NamedTuple):
    rows: tuple[_Json, ...]
    bordered: bool


def without_pasted_styles(
    rows: Sequence[_Json], covered: frozenset[CellPosition]
) -> PastedRows | None:
    for bordered in (True, False):
        cleaned = [
            _without_pasted_row_style(index, row, covered, bordered=bordered)
            for index, row in enumerate(rows)
        ]
        known = tuple(row for row in cleaned if row is not None)
        if len(known) == len(rows):
            return PastedRows(known, bordered)
    return None


def _without_pasted_row_style(
    index: int, row: _Json, covered: frozenset[CellPosition], *, bordered: bool
) -> _Json | None:
    cells: list[JsonValue] = []
    for column, value in enumerate(array(row["tableCells"])):
        cell = obj(value)
        style = obj(cell.get("tableCellStyle", {}))
        kept = {key: item for key, item in style.items() if key in _CELL_CONTENT_KEYS}
        hidden = CellPosition(index, column) in covered
        if style != {**kept, **_pasted_style(covered=hidden, bordered=bordered)}:
            return None
        cells.append({**cell, "tableCellStyle": kept})
    return {**row, "tableCells": cells}


def is_border_docs_keeps_inside_pasted_merge(border: JsonValue) -> bool:
    return any(border == _pasted_border(bordered=bordered) for bordered in (True, False))


def widths_fitted_to_text(
    widths: tuple[int, ...], texts: Sequence[PastedText], *, padding_pt: int, total: int | None
) -> tuple[int, ...] | None:
    added = 2 * (padding_pt - _PASTED_PADDING_PT) * _TWIPS_PER_POINT
    widened = tuple(width + added for width in widths)
    for keep_phrases in (True, False):
        needed = _needed_widths(widths, texts, padding_pt=padding_pt, keep_phrases=keep_phrases)
        wanted = tuple(map(max, widened, needed, strict=True))
        if total is None or sum(wanted) <= total:
            return wanted
        if sum(needed) <= total:
            return _shrunk_towards(needed, wanted, total=total)
    return None


def _shrunk_towards(
    needed: tuple[int, ...], wanted: tuple[int, ...], *, total: int
) -> tuple[int, ...]:
    spare = [want - need for want, need in zip(wanted, needed, strict=True)]
    room = total - sum(needed)
    shrunk = [need + extra * room // sum(spare) for need, extra in zip(needed, spare, strict=True)]
    shrunk[-1] += total - sum(shrunk)
    return tuple(shrunk)


def _needed_widths(
    widths: tuple[int, ...], texts: Sequence[PastedText], *, padding_pt: int, keep_phrases: bool
) -> tuple[int, ...]:
    inset = (2 * padding_pt + _LINE_SLACK_PT) * _TWIPS_PER_POINT
    needed = [inset] * len(widths)
    for item in sorted(texts, key=lambda item: item.columns):
        last = item.column + item.columns - 1
        pasted = sum(widths[item.column : last + 1]) - 2 * _PASTED_PADDING_PT * _TWIPS_PER_POINT
        room = pasted * _FONT_CHANGE_TOLERANCE
        longest = _longest_piece_twips(item, room=room, keep_phrases=keep_phrases)
        spanned = sum(needed[item.column : last])
        needed[last] = max(needed[last], math.ceil(longest) + inset - spanned)
    return tuple(needed)


def _longest_piece_twips(item: PastedText, *, room: float, keep_phrases: bool) -> float:
    lines = [_BREAKING_SPACE.split(line.strip()) for line in _LINE_BREAK.split(item.text)]
    longest_word = max((_length_twips(word, item) for words in lines for word in words), default=0)
    if not keep_phrases:
        return min(longest_word, room)
    phrases = [" ".join(words) for words in lines if len(words) <= _MAX_PHRASE_WORDS]
    kept = [length for phrase in phrases if (length := _length_twips(phrase, item)) <= room]
    return max(min(longest_word, room), *kept, 0)


def _length_twips(text: str, item: PastedText) -> float:
    points = nunito_bold_width_em(text) * _TABLE_FONT_SIZE_PT
    if not item.restyled:
        points = max(points * _ARIAL_TO_TABLE_FONT, len(text) * _PASTED_CODE_CHARACTER_PT)
    return points * _TWIPS_PER_POINT


def _pasted_style(*, covered: bool, bordered: bool) -> _Json:
    inset: JsonValue = {
        "magnitude": _COVERED_PADDING_PT if covered else _PASTED_PADDING_PT,
        "unit": "PT",
    }
    return {
        "contentAlignment": "TOP" if covered else "MIDDLE",
        **dict.fromkeys(_BORDER_KEYS, _pasted_border(bordered=bordered)),
        **dict.fromkeys(_PADDING_KEYS, inset),
    }


def _pasted_border(*, bordered: bool) -> _Json:
    return {
        "color": {"color": {"rgbColor": {}}},
        "dashStyle": "SOLID",
        "width": {"magnitude": 0.75, "unit": "PT"} if bordered else {"unit": "PT"},
    }
