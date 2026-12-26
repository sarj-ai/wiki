from collections.abc import Sequence
from typing import NamedTuple

from pydantic import JsonValue

from app.document_transform.readability_json import array, obj


type _Json = dict[str, JsonValue]

_TWIPS_PER_POINT = 20
_PASTED_PADDING_PT = 1
_COVERED_PADDING_PT = 5
_FORMATTED_TO_PASTED_FONT_SIZE = 10 / 11
_CELL_CONTENT_KEYS = frozenset({"backgroundColor", "columnSpan", "rowSpan"})
_BORDER_KEYS = ("borderTop", "borderBottom", "borderLeft", "borderRight")
_PADDING_KEYS = ("paddingTop", "paddingBottom", "paddingLeft", "paddingRight")


class CellPosition(NamedTuple):
    row: int
    column: int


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


def widened_for_padding(widths: tuple[int, ...], *, padding_pt: int) -> tuple[int, ...]:
    added = 2 * (padding_pt - _PASTED_PADDING_PT) * _TWIPS_PER_POINT
    return tuple(width + added for width in widths)


def scaled_to_page(
    widths: tuple[int, ...], *, padding_pt: int, total: int
) -> tuple[int, ...] | None:
    widened = widened_for_padding(widths, padding_pt=padding_pt)
    scaled = [width * total // sum(widened) for width in widened]
    scaled[-1] += total - sum(scaled)
    old_inset = 2 * _PASTED_PADDING_PT * _TWIPS_PER_POINT
    new_inset = 2 * padding_pt * _TWIPS_PER_POINT
    if any(
        new - new_inset < (old - old_inset) * _FORMATTED_TO_PASTED_FONT_SIZE
        for old, new in zip(widths, scaled, strict=True)
    ):
        return None
    return tuple(scaled)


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
