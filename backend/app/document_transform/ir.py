from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
import hashlib
import json
import math
import re
from typing import Any, Literal
import unicodedata

from pydantic import JsonValue

from app.document_transform.brand_manifest import CURRENT_BRAND_MANIFEST
from app.document_transform.code_syntax import is_code_font_family
from app.document_transform.errors import SourceTooLargeError, UnsupportedSourceError
from app.document_transform.limits import MAX_MARKDOWN_BYTES
from app.document_transform.markdown_inline_code import multiline_inline_code_lines
from app.document_transform.native_code_source import protect_native_code
from app.document_transform.native_prose import brandable_prose, linked_prose_tail
from app.identifiers import DocsSegmentId, DocsTabId


MAX_DOC_UTF16_UNITS = 500_000
ARABIC_FONT_FAMILY: Literal["Tajawal"] = "Tajawal"
MAX_DOC_TABS = 50
MAX_DOCUMENT_BLOCKS = 750
_MIN_TABLE_COLUMNS = 2
_MAX_AUTHORED_LEAD_IN_LENGTH = 160
_MAX_SHORT_TITLE_WORDS = 6
_MAX_AUTHORED_LABEL_LENGTH = 80
_MIN_TERMINAL_TEXT_RUN_COUNT = 2
_MAX_BASELINE_MARKER_LENGTH = 12
_BASELINE_MARKER_OFFSETS = frozenset({"SUPERSCRIPT", "SUBSCRIPT"})
_RGB_CHANNEL_MAX = 255
DOCS_CODE_BLOCK_BOUNDARY = "\ue907"
SOFT_LINE_BREAK = "\v"
_MAX_KEPT_LINE_BLOCK_LENGTH = 1000
_MAX_KEPT_LINE_BLOCK_LINES = 30
_BLACK_TEXT = "#000000"
_NUMERIC_MICROSECOND_UNIT_PATTERN = re.compile(r"(?<![\w.,])([0-9]+(?:\.[0-9]+)?[ \t]*)µs(?!\w)")


class BlockKind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    CHECKLIST = "checklist"
    QUOTE = "quote"
    CODE = "code"
    TABLE = "table"
    BLANK = "blank"


LISTED_BLOCK_KINDS = frozenset({BlockKind.LIST_ITEM, BlockKind.CHECKLIST})
PROSE_BLOCK_KINDS = frozenset({BlockKind.PARAGRAPH, BlockKind.HEADING})


@dataclass(frozen=True, slots=True)
class SourceRange:
    start_index: int
    end_index: int
    tab_id: DocsTabId
    segment_id: DocsSegmentId | None = None


@dataclass(frozen=True, slots=True)
class NativeContent:
    # Offsets refer to displayed paragraph text, not Google Docs indexes.
    # The exact non-style payload retains unknown properties and suggestions.
    kind: str
    text_offset: int
    display_text: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class TextHighlight:
    start: int
    end: int
    color: str


@dataclass(frozen=True, slots=True)
class TextSpan:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class ParagraphIndent:
    start: float
    end: float
    first_line: float


@dataclass(frozen=True, slots=True)
class TextBlock:
    id: str
    kind: BlockKind
    text: str
    level: int | None = None
    source_range: SourceRange | None = None
    editable: bool = True
    # Formatting permission is independent from permission to replace prose.
    # These ranges permit font changes, never a text replacement. Ordinary prose
    # also resets decorative weight while retaining links and other run properties.
    font_style_ranges: tuple[SourceRange, ...] = ()
    native_content: tuple[NativeContent, ...] = ()
    native_named_style: str | None = None
    # Source provenance, not a semantic role. Retain the original text digest
    # through replacements so request reconstruction cannot mistake edited text
    # for an unchanged provider paragraph.
    source_named_style: str | None = None
    source_style_text_sha256: str | None = None
    native_bullet_json: str | None = None
    # Uniform authored emphasis is independent of the document's heading tree.
    authored_emphasis: tuple[tuple[str, bool], ...] = ()
    authored_label_end: int | None = None
    authored_highlights: tuple[TextHighlight, ...] = ()
    authored_colors: tuple[TextHighlight, ...] = ()
    authored_bold: tuple[TextSpan, ...] = ()
    authored_italic: tuple[TextSpan, ...] = ()
    authored_underline: tuple[TextSpan, ...] = ()
    authored_strikethrough: tuple[TextSpan, ...] = ()
    authored_superscript: tuple[TextSpan, ...] = ()
    authored_subscript: tuple[TextSpan, ...] = ()
    authored_indent: ParagraphIndent | None = None
    # Copy-only, durably attested layout expectation; never a semantic role.
    pagination_keep_with_next: bool | None = None
    suppress_space_above: bool = False
    suppress_space_below: bool = False
    # In-place only: exact source-bound paragraph layout, not a new semantic role.
    preserved_paragraph_style_sha256: str | None = None
    preserved_font_family: bool = False
    preserved_visual_authority: bool = False
    protected_suffix: str | None = None
    protected_suffix_links_sha256: str | None = None
    native_prefix_style_json: str | None = None
    native_space_below_pt: float | None = None
    has_footnote_reference: bool = False
    closes_list: bool = False
    follows_unstyled_paragraph: bool = False

    @property
    def requires_font_only_format(self) -> bool:
        return not self.editable or self.protected_suffix is not None

    @property
    def is_authored_lead_in(self) -> bool:
        return (
            self.kind == BlockKind.PARAGRAPH
            and len(self.text) <= _MAX_AUTHORED_LEAD_IN_LENGTH
            and dict(self.authored_emphasis).get("bold") is True
        )

    @property
    def is_bold_label_line(self) -> bool:
        return self.is_authored_lead_in and (
            self.text.endswith(":") or is_short_bold_title(self.text)
        )

    @property
    def is_short_line_broken_block(self) -> bool:
        return (
            self.kind is BlockKind.PARAGRAPH
            and not self.requires_font_only_format
            and SOFT_LINE_BREAK in self.text
            and len(self.text) <= _MAX_KEPT_LINE_BLOCK_LENGTH
            and self.text.count(SOFT_LINE_BREAK) < _MAX_KEPT_LINE_BLOCK_LINES
        )

    @property
    def keeps_with_next_by_default(self) -> bool:
        return self.kind is BlockKind.HEADING or (
            self.is_bold_label_line and not self.requires_font_only_format
        )

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class BlockClassification:
    kind: BlockKind
    level: int | None


@dataclass(frozen=True, slots=True)
class DocumentIR:
    title: str
    blocks: tuple[TextBlock, ...]
    source_format: str
    tab_ids: tuple[DocsTabId, ...] = ()
    copy_font_defended: bool = False

    @property
    def text_sha256(self) -> str:
        payload = json.dumps(
            {
                "blocks": [
                    {
                        "editable": block.editable,
                        "id": block.id,
                        "kind": block.kind,
                        "level": block.level,
                        "source_range": (
                            {
                                "end": block.source_range.end_index,
                                "segment": block.source_range.segment_id,
                                "start": block.source_range.start_index,
                                "tab": block.source_range.tab_id,
                            }
                            if block.source_range is not None
                            else None
                        ),
                        "text": block.text,
                        **_native_content_payload(block),
                    }
                    for block in self.blocks
                ],
                "source_format": self.source_format,
                "tab_ids": self.tab_ids,
                "title": self.title,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    def replace_blocks(self, replacements: dict[str, str]) -> DocumentIR:
        return replace(
            self,
            blocks=tuple(
                replace(block, text=replacements[block.id], kind=BlockKind.BLANK, editable=False)
                if block.id in replacements and not replacements[block.id]
                else replace(block, text=replacements.get(block.id, block.text))
                for block in self.blocks
            ),
        )

    @property
    def semantic_sha256(self) -> str:
        payload = json.dumps(
            [
                {
                    "editable": block.editable,
                    "kind": block.kind,
                    "level": block.level,
                    "text": block.text,
                    **_native_content_payload(block),
                }
                for block in self.blocks
            ],
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


def authored_title_ids(document: DocumentIR) -> frozenset[str]:
    if document.source_format not in {"markdown", "google_doc"}:
        return frozenset()
    seen: set[DocsTabId | None] = set()
    titles: set[str] = set()
    for block in document.blocks:
        source = block.source_range
        if not block.text.strip() or (source is not None and source.segment_id is not None):
            continue
        tab = source.tab_id if source is not None else None
        if block.native_named_style == "TITLE" or (
            tab not in seen and block.kind is BlockKind.HEADING and block.level == 1
        ):
            titles.add(block.id)
        seen.add(tab)
    return frozenset(titles)


_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST = re.compile(r"^\s*(?:[-*+] |\d+[.)] )(.*)$")


def _native_content_payload(block: TextBlock) -> dict[str, Any]:
    # Keep fingerprints of existing plain-text documents backward compatible.
    style: dict[str, str | None] = (
        {"native_named_style": block.native_named_style} if block.native_named_style else {}
    )
    if block.native_bullet_json is not None:
        style["native_bullet_json"] = block.native_bullet_json
    if block.protected_suffix is not None:
        style["protected_suffix"] = block.protected_suffix
        style["protected_suffix_links_sha256"] = block.protected_suffix_links_sha256
    if not block.native_content:
        return style
    return {
        **style,
        "native_content": [
            {
                "kind": chip.kind,
                "offset": chip.text_offset,
                "display": chip.display_text,
                "payload": chip.payload_json,
            }
            for chip in block.native_content
        ],
    }


def verify_planned_date_conversions(
    original: DocumentIR,
    actual: DocumentIR,
    *,
    source_block_hashes: dict[str, str],
) -> bool:
    # Content-only check: callers still require revision, protected-object,
    # topology and checkpoint checks. Generic hashes never equate text/chips.
    if (
        original.title != actual.title
        or original.source_format != actual.source_format
        or original.tab_ids != actual.tab_ids
        or len(original.blocks) != len(actual.blocks)
        or not source_block_hashes.keys() <= {block.id for block in original.blocks}
    ):
        return False
    normalized: list[TextBlock] = []
    for before, after in zip(original.blocks, actual.blocks, strict=True):
        if before.id != after.id or before.kind != after.kind or before.level != after.level:
            return False
        if before.source_range is None or after.source_range is None:
            return False
        if (
            before.source_range.tab_id != after.source_range.tab_id
            or before.source_range.segment_id != after.source_range.segment_id
        ):
            return False
        if before.id in source_block_hashes:
            if before.sha256 != source_block_hashes[before.id] or not _is_exact_date_conversion(
                before, after
            ):
                return False
            normalized.append(replace(after, editable=before.editable, native_content=()))
        else:
            normalized.append(after)
    return original.semantic_sha256 == replace(actual, blocks=tuple(normalized)).semantic_sha256


def _is_exact_date_conversion(before: TextBlock, after: TextBlock) -> bool:
    if (
        not before.editable
        or before.native_content
        or before.kind != BlockKind.PARAGRAPH
        or before.text != after.text
        or len(after.native_content) != 1
    ):
        return False
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", before.text):
        return False
    try:
        date.fromisoformat(before.text)
    except ValueError:
        return False
    chip = after.native_content[0]
    if chip.kind != "dateElement" or chip.text_offset != 0 or chip.display_text != before.text:
        return False
    payload = json.loads(chip.payload_json)
    element = payload["element"]
    properties = element.get("dateElementProperties", {})
    return (
        not payload["outer"]
        and set(element) <= {"dateId", "dateElementProperties"}
        and set(properties)
        <= {"timestamp", "timeZoneId", "locale", "dateFormat", "timeFormat", "displayText"}
        and isinstance(properties.get("timestamp"), str)
        and re.fullmatch(re.escape(before.text) + r"T00:00:00(?:\.0+)?Z", properties["timestamp"])
        is not None
        and properties.get("timeZoneId", "Etc/UTC") in {"Etc/UTC", "UTC"}
        and properties.get("locale", "en") == "en"
        and properties.get("dateFormat") == "DATE_FORMAT_ISO8601"
        and properties.get("timeFormat", "TIME_FORMAT_DISABLED") == "TIME_FORMAT_DISABLED"
        and properties.get("displayText") == before.text
    )


def parse_markdown(content: str, *, title: str) -> DocumentIR:
    try:
        encoded = content.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise UnsupportedSourceError from exc
    if len(encoded) > MAX_MARKDOWN_BYTES:
        raise SourceTooLargeError
    # CommonMark line maps count CR/LF boundaries. Other Unicode separators
    # remain literal characters, including inside inline code.
    lines = re.split(r"\r\n?|\n", content)
    if not lines[-1]:
        lines.pop()
    if any(_looks_like_raw_html(line) for line in lines):
        raise UnsupportedSourceError
    protected_lines = _frontmatter_lines(lines) | _table_lines(lines)
    inline_code_lines = multiline_inline_code_lines(content)
    blocks: list[TextBlock] = []
    fence_marker: str | None = None
    fence_lines: list[str] = []
    for line_index, line in enumerate(lines):
        stripped = line.lstrip()
        fence = re.match(r"(`{3,}|~{3,})", stripped)
        is_closing_fence = (
            fence_marker is not None
            and fence is not None
            and fence.group(1)[0] == fence_marker[0]
            and len(fence.group(1)) >= len(fence_marker)
            and not stripped[len(fence.group(1)) :].strip()
        )
        if fence_marker is None and fence is not None:
            fence_lines.append(line)
            fence_marker = fence.group(1)
            continue
        if is_closing_fence:
            fence_lines.append(line)
            _append_block(blocks, BlockKind.CODE, "\n".join(fence_lines), editable=False)
            fence_lines = []
            fence_marker = None
            continue
        if fence_marker is not None:
            fence_lines.append(line)
            continue
        _append_markdown_line(blocks, line, protected=line_index in protected_lines)
        if line_index in inline_code_lines:
            blocks[-1] = replace(blocks[-1], editable=False)
    if fence_marker is not None:
        raise UnsupportedSourceError
    return DocumentIR(title=title, blocks=tuple(blocks), source_format="markdown")


def _append_markdown_line(blocks: list[TextBlock], line: str, *, protected: bool) -> None:
    if protected:
        _append_block(blocks, BlockKind.TABLE, line, editable=False)
        return
    if line.startswith(("    ", "\t")) and line.strip():
        _append_block(blocks, BlockKind.CODE, line, editable=False)
        return
    if (heading := _HEADING.match(line)) is not None:
        _append_block(blocks, BlockKind.HEADING, heading.group(2), level=len(heading.group(1)))
        return
    if (list_item := _LIST.match(line)) is not None:
        item_text = list_item.group(1)
        if item_text.startswith(("[ ] ", "[x] ", "[X] ")):
            _append_block(blocks, BlockKind.CHECKLIST, item_text[4:])
        else:
            _append_block(blocks, BlockKind.LIST_ITEM, item_text)
        return
    if (quote := re.match(r"^ {0,3}> ?(.*)$", line)) is not None:
        _append_block(blocks, BlockKind.QUOTE, quote.group(1), editable=False)
        return
    if line.startswith("|") and line.endswith("|"):
        _append_block(blocks, BlockKind.TABLE, line, editable=False)
        return
    if not line.strip():
        _append_block(blocks, BlockKind.BLANK, "", editable=False)
        return
    _append_block(blocks, BlockKind.PARAGRAPH, line)


def parse_google_document(document: dict[str, Any], *, title: str) -> DocumentIR:
    revision_id = document.get("revisionId")
    if not isinstance(revision_id, str) or not revision_id:
        raise UnsupportedSourceError
    tabs = document.get("tabs")
    if not isinstance(tabs, list) or not tabs:
        raise UnsupportedSourceError
    flattened = list(_walk_tabs(tabs))
    if len(flattened) > MAX_DOC_TABS:
        raise SourceTooLargeError
    blocks: list[TextBlock] = []
    total_units = 0
    for tab in flattened:
        tab_id = _tab_id(tab)
        body = tab.get("documentTab", {}).get("body", {})
        content = body.get("content", []) if isinstance(body, dict) else []
        if not isinstance(content, list):
            raise UnsupportedSourceError
        for element in content:
            parsed = _parse_structural_element(element, tab_id, len(blocks))
            if parsed is None:
                continue
            total_units = _append_google_block(blocks, parsed, total_units)
    return protect_native_code(
        DocumentIR(
            title=title,
            blocks=tuple(blocks),
            source_format="google_doc",
            tab_ids=tuple(_tab_id(tab) for tab in flattened),
        ),
        document,
    )


def _append_google_block(blocks: list[TextBlock], block: TextBlock, total_units: int) -> int:
    total_units += utf16_length(block.text)
    if total_units > MAX_DOC_UTF16_UNITS:
        raise SourceTooLargeError
    if len(blocks) >= MAX_DOCUMENT_BLOCKS:
        raise SourceTooLargeError
    blocks.append(block)
    return total_units


def utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def rewrite_markdown(
    source: str,
    original: DocumentIR,
    transformed: DocumentIR,
) -> str:
    transformed_by_id = {block.id: block for block in transformed.blocks}
    replacements: list[tuple[int, int, str]] = []
    cursor = 0
    for block in original.blocks:
        if not block.text:
            continue
        start = source.find(block.text, cursor)
        if start < 0:
            raise UnsupportedSourceError
        end = start + len(block.text)
        cursor = end
        replacement = transformed_by_id[block.id].text
        if replacement != block.text:
            if not replacement and block.kind in PROSE_BLOCK_KINDS:
                deleted = _deleted_markdown_line(source, start=start, end=end, block=block)
                start, end = deleted.start, deleted.stop
            replacements.append((start, end, replacement))
    output = source
    for start, end, replacement in reversed(replacements):
        output = f"{output[:start]}{replacement}{output[end:]}"
    return output


def _deleted_markdown_line(source: str, *, start: int, end: int, block: TextBlock) -> range:
    line_start = source.rfind("\n", 0, start) + 1
    line_end = source.find("\n", end)
    if line_end < 0:
        line_end = len(source)
    line = source[line_start:line_end].removesuffix("\r")
    if block.kind is BlockKind.HEADING:
        heading = _HEADING.fullmatch(line)
        if heading is None or heading.group(2) != block.text:
            raise UnsupportedSourceError
    elif line != block.text:
        raise UnsupportedSourceError
    end = min(line_end + 1, len(source))
    next_end = source.find("\n", end)
    if next_end < 0:
        next_end = len(source)
    if not source[end:next_end].strip():
        end = min(next_end + 1, len(source))
    return range(line_start, end)


def _append_block(
    blocks: list[TextBlock],
    kind: BlockKind,
    text: str,
    *,
    level: int | None = None,
    editable: bool = True,
) -> None:
    if len(blocks) >= MAX_DOCUMENT_BLOCKS:
        raise SourceTooLargeError
    blocks.append(
        TextBlock(
            id=f"b{len(blocks)}",
            kind=kind,
            text=text,
            level=level,
            editable=editable,
        )
    )


def _looks_like_raw_html(line: str) -> bool:
    stripped = line.lstrip()
    return stripped.startswith("<!--") or re.match(r"</?[A-Za-z][^>]*>", stripped) is not None


def _frontmatter_lines(lines: list[str]) -> set[int]:
    if not lines or lines[0].strip() != "---":
        return set()
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() in {"---", "..."}:
            return set(range(index + 1))
    raise UnsupportedSourceError


def _table_lines(lines: list[str]) -> set[int]:
    protected: set[int] = set()
    index = 0
    while index + 1 < len(lines):
        if _is_table_row(lines[index]) and _is_table_separator(lines[index + 1]):
            protected.update({index, index + 1})
            cursor = index + 2
            while cursor < len(lines) and _is_table_row(lines[cursor]):
                protected.add(cursor)
                cursor += 1
            index = cursor
            continue
        index += 1
    return protected


def _is_table_row(line: str) -> bool:
    return "|" in line and len(_table_cells(line)) >= _MIN_TABLE_COLUMNS


def _is_table_separator(line: str) -> bool:
    cells = _table_cells(line)
    return len(cells) >= _MIN_TABLE_COLUMNS and all(
        re.fullmatch(r":?-{3,}:?", cell) for cell in cells
    )


def _table_cells(line: str) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in line.strip().strip("|").split("|"))


def _walk_tabs(tabs: list[Any]) -> Iterator[dict[str, Any]]:
    for candidate in tabs:
        if not isinstance(candidate, dict):
            raise UnsupportedSourceError
        yield candidate
        children = candidate.get("childTabs", [])
        if not isinstance(children, list):
            raise UnsupportedSourceError
        yield from _walk_tabs(children)


def _tab_id(tab: dict[str, Any]) -> DocsTabId:
    properties = tab.get("tabProperties")
    tab_id = properties.get("tabId") if isinstance(properties, dict) else None
    if not isinstance(tab_id, str) or not tab_id:
        raise UnsupportedSourceError
    return DocsTabId(tab_id)


@dataclass(slots=True)
class _ParagraphRuns:
    runs: list[tuple[str, bool]]
    native_content: list[NativeContent]
    contains_non_text: bool


def _parse_structural_element(
    element: object,
    tab_id: DocsTabId,
    ordinal: int,
) -> TextBlock | None:
    if not isinstance(element, dict):
        raise UnsupportedSourceError
    paragraph = element.get("paragraph")
    if paragraph is None:
        return None
    if not isinstance(paragraph, dict):
        raise UnsupportedSourceError
    paragraph_data: dict[str, Any] = {str(key): value for key, value in paragraph.items()}
    elements = paragraph_data.get("elements", [])
    if not isinstance(elements, list):
        raise UnsupportedSourceError
    captured = _paragraph_runs(elements)
    text = "".join(run[0] for run in captured.runs).removesuffix("\n")
    if not text and captured.contains_non_text:
        text = "\ufffc"
    if not text:
        return None
    start = element.get("startIndex")
    end = element.get("endIndex")
    if not isinstance(start, int) or not isinstance(end, int) or end <= start:
        raise UnsupportedSourceError
    paragraph_style = paragraph_data.get("paragraphStyle", {})
    if not isinstance(paragraph_style, dict):
        raise UnsupportedSourceError
    classification = _classify_block(paragraph_style)
    bullet = paragraph_data.get("bullet")
    if "bullet" in paragraph_data and not isinstance(bullet, dict):
        raise UnsupportedSourceError
    if isinstance(bullet, dict) and classification.kind == BlockKind.PARAGRAPH:
        classification = BlockClassification(BlockKind.LIST_ITEM, None)
    editable = not captured.contains_non_text and _paragraph_is_editable(
        captured.runs, paragraph_data, start=start, end=end
    )
    block = TextBlock(
        id=f"b{ordinal}",
        kind=classification.kind,
        text=text,
        level=classification.level,
        source_range=SourceRange(
            start_index=start,
            end_index=end - 1,
            tab_id=tab_id,
        ),
        editable=editable,
        native_bullet_json=json.dumps(bullet, sort_keys=True) if isinstance(bullet, dict) else None,
        native_content=tuple(captured.native_content),
        authored_emphasis=uniform_authored_emphasis(elements),
        authored_label_end=leading_bold_label_end(paragraph_data),
        authored_highlights=authored_highlight_ranges(paragraph_data),
        authored_colors=authored_color_ranges(paragraph_data),
        authored_bold=authored_bold_ranges(paragraph_data),
        authored_italic=_authored_style_ranges(paragraph_data, "italic"),
        authored_underline=_authored_style_ranges(paragraph_data, "underline"),
        authored_strikethrough=_authored_style_ranges(paragraph_data, "strikethrough"),
        authored_superscript=baseline_marker_ranges(paragraph_data, "SUPERSCRIPT"),
        authored_subscript=baseline_marker_ranges(paragraph_data, "SUBSCRIPT"),
        authored_indent=authored_paragraph_indent(paragraph_data),
        native_space_below_pt=_native_space_below(paragraph_data),
        has_footnote_reference=_has_footnote_reference(paragraph_data),
        source_named_style=(
            paragraph_style["namedStyleType"]
            if isinstance(paragraph_style.get("namedStyleType"), str)
            else None
        ),
        source_style_text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        native_named_style=(
            str(paragraph_style["namedStyleType"])
            if paragraph_style.get("namedStyleType") in {"TITLE", "SUBTITLE"}
            else None
        ),
        font_style_ranges=_safe_font_ranges(
            elements, paragraph_data, SourceRange(start, end - 1, tab_id)
        ),
    )
    return _with_native_prose_tail(block, paragraph_data, start=start, end=end)


def _paragraph_runs(elements: list[JsonValue]) -> _ParagraphRuns:
    runs: list[tuple[str, bool]] = []
    native_content: list[NativeContent] = []
    contains_non_text = False
    for part in elements:
        match part:
            case {"textRun": dict()}:
                pass
            case _:
                contains_non_text = True
        _append_paragraph_run(part, runs, native_content)
    return _ParagraphRuns(runs, native_content, contains_non_text)


def _with_native_prose_tail(
    block: TextBlock, paragraph: object, *, start: int, end: int
) -> TextBlock:
    tail = linked_prose_tail(paragraph, start=start, end=end)
    if tail is None:
        return block
    return replace(
        block,
        editable=block.editable or bool(block.text.removesuffix(tail.text).strip()),
        protected_suffix=tail.text,
        protected_suffix_links_sha256=tail.links_sha256,
        native_prefix_style_json=tail.prefix_style_json,
    )


def uniform_authored_emphasis(elements: list[Any]) -> tuple[tuple[str, bool], ...]:
    styles = [
        part["textRun"].get("textStyle", {})
        for part in elements
        if isinstance(part, dict)
        and isinstance(part.get("textRun"), dict)
        and str(part["textRun"].get("content", "")).strip()
    ]
    return tuple(
        (key, styles[0][key])
        for key in ("bold", "italic", "underline")
        if styles
        and all(isinstance(style, dict) for style in styles)
        and isinstance(styles[0].get(key), bool)
        and all(style.get(key) is styles[0][key] for style in styles)
    )


def leading_bold_label_end(paragraph: dict[str, JsonValue]) -> int | None:
    match paragraph.get("elements"):
        case list() as elements:
            pass
        case _:
            return None
    label: list[str] = []
    rest: list[str] = []
    for part in elements:
        match part:
            case {"textRun": {"content": str() as content, "textStyle": {"bold": True}}} if (
                not rest
            ):
                label.append(content)
            case {"textRun": {"content": str() as content}}:
                rest.append(content)
            case _:
                return None
    text = "".join(label)
    stripped = text.strip()
    if (
        not stripped.endswith(":")
        or text != text.lstrip()
        or "\n" in text
        or len(stripped) > _MAX_AUTHORED_LABEL_LENGTH
        or not "".join(rest).strip()
    ):
        return None
    return utf16_length(text)


def authored_highlight_ranges(paragraph: dict[str, JsonValue]) -> tuple[TextHighlight, ...]:
    return _colored_ranges(paragraph, highlight_hex)


def authored_color_ranges(paragraph: dict[str, JsonValue]) -> tuple[TextHighlight, ...]:
    return _colored_ranges(paragraph, text_color_hex)


def custom_text_colors(block: TextBlock) -> tuple[TextHighlight, ...]:
    default_colors = {_BLACK_TEXT, CURRENT_BRAND_MANIFEST.colors.ink.lower()}
    return tuple(span for span in block.authored_colors if span.color not in default_colors)


def _colored_ranges(
    paragraph: dict[str, JsonValue], read_color: Callable[[JsonValue], str | None]
) -> tuple[TextHighlight, ...]:
    match paragraph.get("elements"):
        case list() as elements:
            pass
        case _:
            return ()
    ranges: list[TextHighlight] = []
    cursor = 0
    for part in elements:
        run = part.get("textRun") if isinstance(part, dict) else None
        content = run.get("content") if isinstance(run, dict) else None
        if not isinstance(run, dict) or not isinstance(content, str):
            return ()
        start = cursor
        visible_end = start + utf16_length(content.removesuffix("\n"))
        cursor = start + utf16_length(content)
        color = read_color(run.get("textStyle"))
        if color is None or visible_end == start:
            continue
        if ranges and ranges[-1].end == start and ranges[-1].color == color:
            start = ranges.pop().start
        ranges.append(TextHighlight(start, visible_end, color))
    return tuple(ranges)


def authored_paragraph_indent(paragraph: dict[str, JsonValue]) -> ParagraphIndent | None:
    style = paragraph.get("paragraphStyle")
    if "bullet" in paragraph or not isinstance(style, dict):
        return None
    return paragraph_indent(
        style.get("indentStart"), style.get("indentEnd"), style.get("indentFirstLine")
    )


def paragraph_indent(start: object, end: object, first_line: object) -> ParagraphIndent | None:
    match (_native_points(start), _native_points(end), _native_points(first_line)):
        case (float() as start_pt, float() as end_pt, float() as first_line_pt) if (
            max(start_pt, end_pt, first_line_pt) > 0
        ):
            return ParagraphIndent(start_pt, end_pt, first_line_pt)
        case _:
            return None


def _has_footnote_reference(paragraph: Mapping[str, JsonValue]) -> bool:
    match paragraph.get("elements"):
        case list() as elements:
            return any(isinstance(part, dict) and "footnoteReference" in part for part in elements)
        case _:
            return False


def _native_space_below(paragraph: Mapping[str, JsonValue]) -> float | None:
    style = paragraph.get("paragraphStyle")
    return _native_points(style.get("spaceBelow")) if isinstance(style, dict) else None


def _native_points(value: object) -> float | None:
    match value:
        case {"unit": "PT", "magnitude": int() | float() as magnitude} if (
            not isinstance(magnitude, bool) and 0 <= magnitude < math.inf
        ):
            return float(magnitude)
        case {"unit": "PT"} if value == {"unit": "PT"}:
            return 0.0
        case None:
            return 0.0
        case _:
            return None


def authored_bold_ranges(paragraph: dict[str, JsonValue]) -> tuple[TextSpan, ...]:
    return _authored_style_ranges(paragraph, "bold")


def _authored_style_ranges(
    paragraph: dict[str, JsonValue], key: Literal["bold", "italic", "underline", "strikethrough"]
) -> tuple[TextSpan, ...]:
    match paragraph.get("elements"):
        case list() as elements:
            pass
        case _:
            return ()
    spans: list[TextSpan] = []
    cursor = 0
    for part in elements:
        run = part.get("textRun") if isinstance(part, dict) else None
        content = run.get("content") if isinstance(run, dict) else None
        if not isinstance(run, dict) or not isinstance(content, str):
            return ()
        start = cursor
        visible_end = start + utf16_length(content.removesuffix("\n"))
        cursor = start + utf16_length(content)
        style = run.get("textStyle")
        if not isinstance(style, dict) or style.get(key) is not True or visible_end == start:
            continue
        if spans and spans[-1].end == start:
            start = spans.pop().start
        spans.append(TextSpan(start, visible_end))
    return tuple(spans)


def baseline_marker_ranges(
    paragraph: dict[str, JsonValue], offset: Literal["SUPERSCRIPT", "SUBSCRIPT"]
) -> tuple[TextSpan, ...]:
    flags = _baseline_marker_flags(paragraph)
    elements = paragraph.get("elements")
    if not any(flags) or not isinstance(elements, list):
        return ()
    spans: list[TextSpan] = []
    cursor = 0
    for part, marker in zip(elements, flags, strict=True):
        if (run := _text_run(part)) is None:
            return ()
        start = cursor
        cursor = start + utf16_length(run.content)
        if marker and run.style.get("baselineOffset") == offset:
            spans.append(TextSpan(start, start + utf16_length(run.content.removesuffix("\n"))))
    return tuple(spans)


@dataclass(frozen=True, slots=True)
class _StyledRun:
    part: dict[str, JsonValue]
    run: dict[str, JsonValue]
    content: str
    style: dict[str, JsonValue]


def _text_run(part: JsonValue) -> _StyledRun | None:
    if not isinstance(part, dict):
        return None
    run = part.get("textRun")
    if not isinstance(run, dict):
        return None
    content, style = run.get("content"), run.get("textStyle", {})
    if not isinstance(content, str) or not isinstance(style, dict):
        return None
    return _StyledRun(part, run, content, style)


def _baseline_marker_flags(paragraph: dict[str, JsonValue]) -> tuple[bool, ...]:
    elements = paragraph.get("elements")
    style = paragraph.get("paragraphStyle", {})
    if (
        "bullet" in paragraph
        or not isinstance(elements, list)
        or not isinstance(style, dict)
        or style.get("namedStyleType", "NORMAL_TEXT") != "NORMAL_TEXT"
    ):
        return ()
    runs = [_text_run(part) for part in elements]
    if any(run is None or _has_suggestion(run) for run in runs):
        return ()
    flags = tuple(run is not None and _is_baseline_marker(run) for run in runs)
    plain_text = any(
        not flag and run is not None and run.content.strip()
        for run, flag in zip(runs, flags, strict=True)
    )
    return flags if plain_text and any(flags) else ()


def _has_suggestion(run: _StyledRun) -> bool:
    return any(
        key.startswith("suggested") and bool(value)
        for item in (run.part, run.run)
        for key, value in item.items()
    )


def _is_baseline_marker(run: _StyledRun) -> bool:
    unshifted = {key: value for key, value in run.style.items() if key != "baselineOffset"}
    return (
        run.style.get("baselineOffset") in _BASELINE_MARKER_OFFSETS
        and font_safe_baseline(run.style, run.content)
        and not _text_run_is_locked(run.part, run.style)
        and _font_run_is_safe(run.part, {**run.run, "textStyle": unshifted})
    )


def has_arabic_letter(text: str) -> bool:
    return any(
        character.isalpha() and "ARABIC" in unicodedata.name(character, "") for character in text
    )


def arabic_letters_only(text: str) -> bool:
    letters = [character for character in text if character.isalpha()]
    return bool(letters) and all("ARABIC" in unicodedata.name(letter, "") for letter in letters)


def highlight_hex(style: JsonValue) -> str | None:
    match style:
        case {"backgroundColor": {"color": {"rgbColor": dict() as rgb}}}:
            return _rgb_hex(rgb)
        case _:
            return None


def text_color_hex(style: JsonValue) -> str | None:
    match style:
        case {"foregroundColor": {"color": {"rgbColor": dict() as rgb}}}:
            return _rgb_hex(rgb)
        case _:
            return None


def _rgb_hex(rgb: dict[str, JsonValue]) -> str | None:
    channels: list[float] = []
    for name in ("red", "green", "blue"):
        value = rgb.get(name, 0)
        if not isinstance(value, int | float) or isinstance(value, bool):
            return None
        channels.append(float(value))
    return "#" + "".join(f"{round(channel * _RGB_CHANNEL_MAX):02x}" for channel in channels)


def _append_paragraph_run(
    part: object, runs: list[tuple[str, bool]], native_content: list[NativeContent]
) -> None:
    if not isinstance(part, dict):
        raise UnsupportedSourceError
    text_run = part.get("textRun")
    if not isinstance(text_run, dict):
        chip = _parse_native_content(part, sum(len(run[0]) for run in runs))
        if chip is not None:
            native_content.append(chip)
            runs.append((chip.display_text, True))
        return
    content = text_run.get("content")
    if not isinstance(content, str):
        raise UnsupportedSourceError
    locked = _text_run_is_locked(part, text_run.get("textStyle", {})) or not _font_run_is_safe(
        part, text_run
    )
    runs.append((content, locked))


def _parse_native_content(part: object, offset: int) -> NativeContent | None:
    if not isinstance(part, dict):
        raise UnsupportedSourceError
    for kind, properties_key, display_keys in (
        ("dateElement", "dateElementProperties", ("displayText",)),
        ("person", "personProperties", ("name", "email")),
        ("richLink", "richLinkProperties", ("title", "uri")),
    ):
        payload = part.get(kind)
        if kind not in part:
            continue
        if not isinstance(payload, dict):
            raise UnsupportedSourceError
        properties = payload.get(properties_key)
        if not isinstance(properties, dict):
            raise UnsupportedSourceError
        display = next((value for key in display_keys if (value := properties.get(key))), None)
        if not isinstance(display, str):
            raise UnsupportedSourceError
        return NativeContent(
            kind,
            offset,
            display,
            _native_chip_payload_json(part, payload, kind),
        )
    return None


def _native_chip_payload_json(
    part: dict[str, JsonValue], payload: dict[str, JsonValue], kind: str
) -> str:
    # Styling can legitimately change; identity, suggestions and all future
    # unknown provider properties must survive byte-equivalently in JSON.
    protected = {key: value for key, value in payload.items() if key != "textStyle"}
    outer = {
        key: value for key, value in part.items() if key not in {"startIndex", "endIndex", kind}
    }
    return json.dumps({"element": protected, "outer": outer}, sort_keys=True, separators=(",", ":"))


def _safe_font_ranges(
    elements: list[Any], paragraph: dict[str, Any], paragraph_range: SourceRange
) -> tuple[SourceRange, ...]:
    if (
        paragraph.get("suggestedParagraphStyleChanges")
        or paragraph.get("suggestedBulletChanges")
        or any(not isinstance(part, dict) or "textRun" not in part for part in elements)
    ):
        return ()
    ranges: list[SourceRange] = []
    for part in elements:
        run = part.get("textRun", {})
        if not isinstance(run, dict):
            continue
        content = run.get("content")
        start = part.get("startIndex")
        end = part.get("endIndex")
        if not isinstance(content, str) or not isinstance(start, int) or not isinstance(end, int):
            continue
        if DOCS_CODE_BLOCK_BOUNDARY in content:
            return ()
        if (
            start < paragraph_range.start_index
            or end > paragraph_range.end_index + 1
            or end - start != utf16_length(content)
            or not _font_run_is_safe(part, run)
        ):
            continue
        # Do not include the paragraph terminator or let the range reach into
        # the next paragraph. Provider offsets count UTF-16 units, not letters.
        length = utf16_length(content.removesuffix("\n"))
        if length:
            ranges.append(SourceRange(start, start + length, paragraph_range.tab_id))
    return tuple(ranges)


def _font_run_is_safe(part: dict[Any, Any], run: dict[Any, Any]) -> bool:
    style = run.get("textStyle", {})
    if not isinstance(style, dict):
        return False
    if any(key.startswith("suggested") and value for key, value in part.items()):
        return False
    if any(key.startswith("suggested") and value for key, value in run.items()):
        return False
    family = style.get("weightedFontFamily", {})
    font = str(family.get("fontFamily", "")) if isinstance(family, dict) else ""
    marker_safe = _shift_is_font_safe(run)
    if (
        any(
            token in font.casefold()
            for token in (
                "mono",
                "courier",
                "consolas",
                "menlo",
                "code",
                "math",
                "symbol",
                "monaco",
                "inconsolata",
                "andale",
                "lucida console",
                "cascadia",
            )
        )
        or not marker_safe
    ):
        return False
    script_text = _NUMERIC_MICROSECOND_UNIT_PATTERN.sub(r"\1us", str(run.get("content", "")))
    latin_letters_only = all(
        not character.isalpha() or "LATIN" in unicodedata.name(character, "")
        for character in script_text
    )
    return DOCS_CODE_BLOCK_BOUNDARY not in script_text and latin_letters_only


def _shift_is_font_safe(run: Mapping[object, object]) -> bool:
    match run:
        case {"textStyle": {"baselineOffset": str() as offset}, "content": str() as content}:
            return font_safe_baseline({"baselineOffset": offset}, content)
        case {"textStyle": {"baselineOffset": object()}}:
            return False
        case _:
            return True


def font_safe_baseline(style: Mapping[str, object], content: str) -> bool:
    offset = style.get("baselineOffset", "NONE")
    if offset == "NONE":
        return True
    visible = content.removesuffix("\n")
    return (
        offset in _BASELINE_MARKER_OFFSETS
        and bool(visible.strip())
        and utf16_length(visible) <= _MAX_BASELINE_MARKER_LENGTH
        and not any(character in visible for character in "\n\r\v\f\u2028\u2029")
    )


def _text_run_is_locked(part: object, style: object) -> bool:
    style_dict = style if isinstance(style, dict) else {}
    weighted_family = style_dict.get("weightedFontFamily", {})
    font_family = weighted_family.get("fontFamily", "") if isinstance(weighted_family, dict) else ""
    has_suggestion = bool(
        isinstance(part, dict)
        and (part.get("suggestedInsertionIds") or part.get("suggestedDeletionIds"))
    )
    return "link" in style_dict or is_code_font_family(str(font_family)) or has_suggestion


def _paragraph_is_editable(
    runs: list[tuple[str, bool]], paragraph: dict[str, Any], *, start: int, end: int
) -> bool:
    has_suggestion = bool(
        paragraph.get("suggestedParagraphStyleChanges") or paragraph.get("suggestedBulletChanges")
    )
    return (
        (
            len(runs) == 1
            or _terminal_text_run_shape(runs, paragraph, start=start, end=end)
            or brandable_prose(paragraph, start=start, end=end)
        )
        and not _has_locked_run(runs, paragraph)
        and not has_suggestion
    )


def _has_locked_run(runs: list[tuple[str, bool]], paragraph: dict[str, JsonValue]) -> bool:
    markers = _baseline_marker_flags(paragraph)
    if len(markers) != len(runs):
        markers = (False,) * len(runs)
    shifted = _shifted_runs(paragraph)
    if len(shifted) != len(runs):
        shifted = (any(shifted),) * len(runs)
    return any(
        (locked or shift) and not marker
        for (_text, locked), marker, shift in zip(runs, markers, shifted, strict=True)
    )


def _shifted_runs(paragraph: dict[str, JsonValue]) -> tuple[bool, ...]:
    elements = paragraph.get("elements")
    if not isinstance(elements, list):
        return ()
    return tuple(
        (run := _text_run(part)) is not None and run.style.get("baselineOffset", "NONE") != "NONE"
        for part in elements
    )


def _terminal_text_run_shape(
    runs: list[tuple[str, bool]], paragraph: dict[str, Any], *, start: int, end: int
) -> bool:
    # A separately styled paragraph terminator is not a second editable text
    # span. Docs may also split the visible text into adjacent, identically
    # styled runs after a formatting request. Accept only that representation;
    # distinct visible styles remain protected rich text.
    if (
        len(runs) < _MIN_TERMINAL_TEXT_RUN_COUNT
        or any(
            not text or any(character in text for character in "\n\r\v\f\u2028\u2029")
            for text, _locked in runs[:-1]
        )
        or runs[-1][0] != "\n"
    ):
        return False
    if isinstance(start, bool) or isinstance(end, bool) or start < 0:
        return False
    elements = paragraph.get("elements")
    if not isinstance(elements, list) or len(elements) != len(runs):
        return False
    visible_styles = [
        element.get("textRun", {}).get("textStyle", {})
        for element in elements[:-1]
        if isinstance(element, dict)
    ]
    if len(visible_styles) != len(elements) - 1 or any(
        style != visible_styles[0] for style in visible_styles[1:]
    ):
        return False
    return _terminal_run_offsets_match(elements, runs, start=start, end=end)


def _terminal_run_offsets_match(
    elements: list[JsonValue], runs: list[tuple[str, bool]], *, start: int, end: int
) -> bool:
    cursor = start
    for element, (text, _) in zip(elements, runs, strict=True):
        if not isinstance(element, dict) or set(element) - {"startIndex", "endIndex", "textRun"}:
            return False
        text_run = element.get("textRun")
        if not isinstance(text_run, dict) or set(text_run) - {"content", "textStyle"}:
            return False
        run_start = element.get("startIndex")
        run_end = element.get("endIndex")
        if (
            not isinstance(run_start, int)
            or isinstance(run_start, bool)
            or not isinstance(run_end, int)
            or isinstance(run_end, bool)
        ):
            return False
        if run_start != cursor or run_end != cursor + utf16_length(text):
            return False
        cursor = run_end
    return cursor == end


def _classify_block(paragraph_style: dict[object, object]) -> BlockClassification:
    named_style = str(paragraph_style.get("namedStyleType", "NORMAL_TEXT"))
    if named_style.startswith("HEADING_"):
        return BlockClassification(
            BlockKind.HEADING,
            int(named_style.rsplit("_", maxsplit=1)[-1]),
        )
    if named_style == "TITLE":
        return BlockClassification(BlockKind.HEADING, 1)
    if named_style == "SUBTITLE":
        return BlockClassification(BlockKind.HEADING, 2)
    return BlockClassification(BlockKind.PARAGRAPH, None)


def is_short_bold_title(text: str) -> bool:
    return (
        0 < len(text.split()) <= _MAX_SHORT_TITLE_WORDS
        and text == text.strip()
        and not any(character in text for character in "\n\r\v\f\u2028\u2029")
        and not text.endswith((".", "!", "?", ";", ",", "\u2026"))
    )
