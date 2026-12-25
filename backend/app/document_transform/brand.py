from __future__ import annotations

from dataclasses import dataclass, replace
from difflib import SequenceMatcher
import hashlib
from itertools import accumulate, pairwise
import json
import re
from typing import Any, Literal

from pydantic import JsonValue

from app.document_transform.brand_manifest import (
    CURRENT_BRAND_MANIFEST,
    HEADER_TITLE_SEPARATOR,
    DocumentHeaderBrandTokens,
    fitted_title_size,
    normalize_header_title,
)
from app.document_transform.custom_furniture import CustomHeaderTitleTarget
from app.document_transform.errors import SourceTooLargeError, UnsupportedSourceError
from app.document_transform.gateway import TabHeader
from app.document_transform.ir import (
    ARABIC_FONT_FAMILY,
    LISTED_BLOCK_KINDS,
    PROSE_BLOCK_KINDS,
    BlockKind,
    DocumentIR,
    ParagraphIndent,
    SourceRange,
    TextBlock,
    TextHighlight,
    TextSpan,
    arabic_letters_only,
    custom_text_colors,
    has_arabic_letter,
    utf16_length,
)
from app.document_transform.native_code import plan_native_code_styles
from app.document_transform.native_prose import NATIVE_TEXT_STYLE_FIELDS
from app.document_transform.native_terminal import terminal_blank_requests
from app.document_transform.ruled_headings import HeadingAnchor, RuledHeadingStyle
from app.document_transform.table_contrast import table_text_has_readable_contrast
from app.identifiers import DocsTabId


SARJ_PURPLE = CURRENT_BRAND_MANIFEST.colors.primary


def _current_header_tokens() -> DocumentHeaderBrandTokens:
    tokens = CURRENT_BRAND_MANIFEST.document.header
    if tokens is None:  # pragma: no cover - immutable manifest invariant
        msg = "Current Sarj brand profile must define document header tokens"
        raise RuntimeError(msg)
    return tokens


CURRENT_HEADER_TOKENS = _current_header_tokens()
MAX_DOCS_MUTATION_REQUESTS = 2_500
MAX_DOCS_MUTATION_BYTES = 5 * 1024 * 1024
_MIN_NATIVE_STYLE_SPLIT_CODEPOINTS = 2

type DocsRequest = dict[str, Any]


@dataclass(frozen=True, slots=True)
class SarjBrandProfile:
    version: str = CURRENT_BRAND_MANIFEST.profile_id
    sha256: str = CURRENT_BRAND_MANIFEST.sha256
    primary_color: str = CURRENT_BRAND_MANIFEST.colors.primary
    ink_color: str = CURRENT_BRAND_MANIFEST.colors.ink
    muted_color: str = CURRENT_BRAND_MANIFEST.colors.muted
    border_color: str = CURRENT_BRAND_MANIFEST.colors.border
    subtle_color: str = CURRENT_BRAND_MANIFEST.colors.subtle
    font_family: str = CURRENT_BRAND_MANIFEST.document.font_family
    body_size_pt: int = CURRENT_BRAND_MANIFEST.document.body_size_pt
    h1_size_pt: int = CURRENT_BRAND_MANIFEST.document.h1_size_pt
    h2_size_pt: int = CURRENT_BRAND_MANIFEST.document.h2_size_pt
    h3_size_pt: int = CURRENT_BRAND_MANIFEST.document.h3_size_pt
    caption_size_pt: int = CURRENT_BRAND_MANIFEST.document.caption_size_pt
    line_spacing_percent: int = CURRENT_BRAND_MANIFEST.document.line_spacing_percent
    paragraph_space_above_pt: int = CURRENT_BRAND_MANIFEST.document.paragraph_space_above_pt
    paragraph_space_below_pt: int = CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt
    horizontal_margin_pt: int = CURRENT_BRAND_MANIFEST.document.horizontal_margin_pt
    vertical_margin_pt: int = CURRENT_BRAND_MANIFEST.document.vertical_margin_pt
    header_font_family: str = CURRENT_HEADER_TOKENS.font_family
    header_size_pt: int = CURRENT_HEADER_TOKENS.size_pt
    header_color: str = CURRENT_HEADER_TOKENS.color
    header_bold: bool = CURRENT_HEADER_TOKENS.bold
    header_alignment: str = CURRENT_HEADER_TOKENS.alignment
    header_line_spacing_percent: int = CURRENT_HEADER_TOKENS.line_spacing_percent
    header_space_above_pt: int = CURRENT_HEADER_TOKENS.space_above_pt
    header_space_below_pt: int = CURRENT_HEADER_TOKENS.space_below_pt
    header_logo_width_pt: int = CURRENT_HEADER_TOKENS.logo_width_pt
    header_logo_height_pt: int = CURRENT_HEADER_TOKENS.logo_height_pt
    header_max_title_chars: int = CURRENT_HEADER_TOKENS.max_title_chars

    def __post_init__(self) -> None:
        expected = (
            (lambda: self.version, CURRENT_BRAND_MANIFEST.profile_id),
            (lambda: self.sha256, CURRENT_BRAND_MANIFEST.sha256),
            (lambda: self.primary_color, CURRENT_BRAND_MANIFEST.colors.primary),
            (lambda: self.ink_color, CURRENT_BRAND_MANIFEST.colors.ink),
            (lambda: self.muted_color, CURRENT_BRAND_MANIFEST.colors.muted),
            (lambda: self.border_color, CURRENT_BRAND_MANIFEST.colors.border),
            (lambda: self.subtle_color, CURRENT_BRAND_MANIFEST.colors.subtle),
            (lambda: self.font_family, CURRENT_BRAND_MANIFEST.document.font_family),
            (lambda: self.body_size_pt, CURRENT_BRAND_MANIFEST.document.body_size_pt),
            (lambda: self.h1_size_pt, CURRENT_BRAND_MANIFEST.document.h1_size_pt),
            (lambda: self.h2_size_pt, CURRENT_BRAND_MANIFEST.document.h2_size_pt),
            (lambda: self.h3_size_pt, CURRENT_BRAND_MANIFEST.document.h3_size_pt),
            (lambda: self.caption_size_pt, CURRENT_BRAND_MANIFEST.document.caption_size_pt),
            (
                lambda: self.line_spacing_percent,
                CURRENT_BRAND_MANIFEST.document.line_spacing_percent,
            ),
            (
                lambda: self.paragraph_space_above_pt,
                CURRENT_BRAND_MANIFEST.document.paragraph_space_above_pt,
            ),
            (
                lambda: self.paragraph_space_below_pt,
                CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt,
            ),
            (
                lambda: self.horizontal_margin_pt,
                CURRENT_BRAND_MANIFEST.document.horizontal_margin_pt,
            ),
            (lambda: self.vertical_margin_pt, CURRENT_BRAND_MANIFEST.document.vertical_margin_pt),
            (lambda: self.header_font_family, CURRENT_HEADER_TOKENS.font_family),
            (lambda: self.header_size_pt, CURRENT_HEADER_TOKENS.size_pt),
            (lambda: self.header_color, CURRENT_HEADER_TOKENS.color),
            (lambda: self.header_bold, CURRENT_HEADER_TOKENS.bold),
            (lambda: self.header_alignment, CURRENT_HEADER_TOKENS.alignment),
            (lambda: self.header_line_spacing_percent, CURRENT_HEADER_TOKENS.line_spacing_percent),
            (lambda: self.header_space_above_pt, CURRENT_HEADER_TOKENS.space_above_pt),
            (lambda: self.header_space_below_pt, CURRENT_HEADER_TOKENS.space_below_pt),
            (lambda: self.header_logo_width_pt, CURRENT_HEADER_TOKENS.logo_width_pt),
            (lambda: self.header_logo_height_pt, CURRENT_HEADER_TOKENS.logo_height_pt),
            (lambda: self.header_max_title_chars, CURRENT_HEADER_TOKENS.max_title_chars),
        )
        if any(read() != value for read, value in expected):
            msg = "Sarj brand tokens must match the pinned manifest"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class MaterializedMarkdown:
    text: str
    document: DocumentIR


@dataclass(frozen=True, slots=True)
class ParagraphSpacing:
    above: int
    below: int


def build_copy_mutations(
    original: DocumentIR,
    transformed: DocumentIR,
    *,
    profile: SarjBrandProfile,
    headers: tuple[TabHeader, ...],
    logo_uri: str,
    header_title: str | None = None,
    source_document: dict[str, JsonValue] | None = None,
) -> list[DocsRequest]:
    requests = build_copy_text_mutations(original, transformed)
    located = _post_edit_locations(original, transformed)
    requests.extend(
        _brand_shell_requests(
            transformed.title if header_title is None else header_title,
            profile=profile,
            tab_ids=_tab_ids(transformed),
            headers=headers,
            logo_uri=logo_uri,
        )
    )
    # Check provider widths before post-edit locations reconstruct them from text.
    split_native_ids = frozenset(
        block.id
        for block in original.blocks
        if block.source_range is not None
        and block.source_range.end_index - block.source_range.start_index
        == utf16_length(block.text)
    )
    requests.extend(
        _style_requests(located, profile=profile, branded=True, split_native_ids=split_native_ids)
    )
    if source_document is not None:
        requests.extend(plan_native_code_styles(source_document, original, transformed).requests)
        requests.extend(terminal_blank_requests(source_document, transformed))
    return requests


def build_copy_text_mutations(
    original: DocumentIR,
    transformed: DocumentIR,
) -> list[DocsRequest]:
    transformed_by_id = {block.id: block for block in transformed.blocks}
    requests: list[DocsRequest] = []
    changed = [
        block
        for block in original.blocks
        if block.source_range is not None
        and transformed_by_id.get(block.id) is not None
        and transformed_by_id[block.id].text != block.text
    ]
    for block in sorted(
        changed,
        key=lambda item: (
            item.source_range.tab_id if item.source_range is not None else "",
            item.source_range.start_index if item.source_range is not None else -1,
        ),
        reverse=True,
    ):
        source_range = block.source_range
        if source_range is None:  # pragma: no cover - filtered above
            continue
        replacement = _copy_prose_replacement(block, transformed_by_id[block.id].text)
        end_index = source_range.end_index - utf16_length(block.protected_suffix or "")
        prose = (
            block.text
            if block.protected_suffix is None
            else block.text.removesuffix(block.protected_suffix)
        )
        range_value: dict[str, Any] = {
            "startIndex": source_range.start_index,
            "endIndex": end_index,
            "tabId": source_range.tab_id,
        }
        if source_range.segment_id is not None:
            range_value["segmentId"] = source_range.segment_id
        requests.extend(_text_edit_requests(range_value, prose=prose, replacement=replacement))
        if block.protected_suffix is not None:
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {
                            **range_value,
                            "endIndex": source_range.start_index + utf16_length(replacement),
                        },
                        "textStyle": json.loads(block.native_prefix_style_json or "{}"),
                        "fields": ",".join(sorted(NATIVE_TEXT_STYLE_FIELDS)),
                    }
                }
            )
    return requests


_WORD_TOKENS = re.compile(r"\w+|\s+|[^\w\s]")


def _text_edit_requests(
    range_value: DocsRequest, *, prose: str, replacement: str
) -> list[DocsRequest]:
    # Rewrite only the changed words, last first so earlier offsets stay valid.
    # Untouched text keeps its authored run styles (e.g. a bold list label).
    start, end = range_value["startIndex"], range_value["endIndex"]
    before, after = _WORD_TOKENS.findall(prose), _WORD_TOKENS.findall(replacement)
    offsets = list(accumulate((utf16_length(token) for token in before), initial=start))
    if offsets[-1] != end:
        before, after, offsets = [prose], [replacement], [start, end]
    location = {key: value for key, value in range_value.items() if key in {"tabId", "segmentId"}}
    requests: list[DocsRequest] = []
    for tag, first, last, inserted_first, inserted_last in reversed(
        SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    ):
        if tag in {"replace", "delete"}:
            deleted = {**range_value, "startIndex": offsets[first], "endIndex": offsets[last]}
            requests.append({"deleteContentRange": {"range": deleted}})
        if tag in {"replace", "insert"}:
            text = "".join(after[inserted_first:inserted_last])
            at = {**location, "index": offsets[first]}
            requests.append({"insertText": {"location": at, "text": text}})
    return requests


def _copy_prose_replacement(block: TextBlock, replacement: str) -> str:
    if block.protected_suffix is None:
        return replacement
    if not replacement.endswith(block.protected_suffix):
        msg = "Native citation suffix cannot change"
        raise ValueError(msg)
    prose = replacement.removesuffix(block.protected_suffix)
    if not prose.strip():
        msg = "Native citation prose cannot become empty"
        raise ValueError(msg)
    return prose


def mutation_sha256(requests: list[DocsRequest]) -> str:
    payload = json.dumps(requests, sort_keys=True, separators=(",", ":"))
    if (
        len(requests) > MAX_DOCS_MUTATION_REQUESTS
        or len(payload.encode()) > MAX_DOCS_MUTATION_BYTES
    ):
        raise SourceTooLargeError
    return hashlib.sha256(payload.encode()).hexdigest()


def build_custom_header_title_requests(
    title: str,
    *,
    profile: SarjBrandProfile,
    headers: tuple[CustomHeaderTitleTarget, ...],
) -> list[DocsRequest]:
    header_text = (
        normalize_header_title(title, max_chars=profile.header_max_title_chars)
        + HEADER_TITLE_SEPARATOR
    )
    end_index = utf16_length(header_text)
    requests: list[DocsRequest] = []
    for header in headers:
        location = {
            "index": 0,
            "segmentId": header.header_id,
            "tabId": header.tab_id,
        }
        requests.extend(
            [
                {"insertText": {"location": location, "text": header_text}},
                {
                    "updateTextStyle": {
                        "range": {
                            "startIndex": 0,
                            "endIndex": end_index,
                            "segmentId": header.header_id,
                            "tabId": header.tab_id,
                        },
                        "textStyle": {
                            "weightedFontFamily": {"fontFamily": profile.header_font_family},
                            "fontSize": {"magnitude": profile.header_size_pt, "unit": "PT"},
                            "foregroundColor": {
                                "color": {"rgbColor": _rgb_color(profile.header_color)}
                            },
                            "bold": profile.header_bold,
                        },
                        "fields": "weightedFontFamily,fontSize,foregroundColor,bold",
                    }
                },
            ]
        )
        if header.terminal_newline is not None:
            newline_index = end_index + header.terminal_newline.index
            requests.append(
                {
                    "updateTextStyle": {
                        "range": {
                            "startIndex": newline_index,
                            "endIndex": newline_index + 1,
                            "segmentId": header.header_id,
                            "tabId": header.tab_id,
                        },
                        "textStyle": json.loads(header.terminal_newline.text_style_json),
                        "fields": "*",
                    }
                }
            )
    return requests


def preserve_in_place_native_list_text_styles(
    requests: list[DocsRequest], *, original: DocumentIR, transformed: DocumentIR
) -> list[DocsRequest]:
    located = _post_edit_locations(original, transformed)
    native_list_ranges = tuple(
        block.source_range
        for block in located.blocks
        if block.native_bullet_json is not None and block.source_range is not None
    )
    if not native_list_ranges:
        return requests

    def intersects_native_list(request: DocsRequest) -> bool:
        update = request.get("updateTextStyle")
        if not isinstance(update, dict):
            return False
        target = update.get("range")
        if not isinstance(target, dict) or target.get("segmentId") is not None:
            return False
        start, end, tab_id = (
            target.get("startIndex"),
            target.get("endIndex"),
            target.get("tabId"),
        )
        if not isinstance(start, int) or not isinstance(end, int) or not isinstance(tab_id, str):
            return False
        return any(
            source.segment_id is None
            and source.tab_id == tab_id
            and start < source.end_index + 1
            and end > source.start_index
            for source in native_list_ranges
        )

    return [request for request in requests if not intersects_native_list(request)]


def _materialize_markdown(
    document: DocumentIR,
    *,
    tab_id: DocsTabId,
) -> MaterializedMarkdown:
    chunks: list[str] = []
    blocks: list[TextBlock] = []
    index = 1
    for block in document.blocks:
        prefix = ""
        if block.kind == BlockKind.QUOTE:
            prefix = "› "
        text = f"{prefix}{block.text}\n"
        chunks.append(text)
        length = utf16_length(text)
        blocks.append(
            TextBlock(
                id=block.id,
                kind=block.kind,
                text=block.text,
                level=block.level,
                source_range=SourceRange(index, index + length, tab_id),
                editable=block.editable,
                native_named_style=block.native_named_style,
                native_bullet_json=block.native_bullet_json,
                authored_emphasis=block.authored_emphasis,
            )
        )
        index += length
    return MaterializedMarkdown(
        "".join(chunks),
        DocumentIR(document.title, tuple(blocks), document.source_format),
    )


def _style_requests(
    document: DocumentIR,
    *,
    profile: SarjBrandProfile,
    branded: bool,
    split_native_ids: frozenset[str] = frozenset(),
) -> list[DocsRequest]:
    requests: list[DocsRequest] = []
    for block in with_list_closers(document).blocks:
        source_range = block.source_range
        if (
            branded
            and source_range is not None
            and block.kind is BlockKind.BLANK
            and source_range.start_index == source_range.end_index
        ):
            requests.extend(_removed_paragraph_requests(source_range, profile))
            continue
        if (
            source_range is None
            or block.kind == BlockKind.BLANK
            or block.preserved_visual_authority
        ):
            continue
        if block.requires_font_only_format:
            if branded:
                requests.extend(_font_only_requests(block, profile))
            continue
        range_value = {
            "startIndex": source_range.start_index,
            "endIndex": source_range.end_index,
            "tabId": source_range.tab_id,
        }
        requests.extend(_bullet_requests(block, range_value))
        preserve_native_style = (
            block.kind in LISTED_BLOCK_KINDS
            and block.native_bullet_json is not None
            and block.source_named_style == _named_style(block)
            and block.source_style_text_sha256 == block.sha256
        )
        paragraph_request = _paragraph_style_request(
            block,
            range_value,
            profile=profile,
            branded=branded,
            preserve_native_style=preserve_native_style,
        )
        if block.preserved_paragraph_style_sha256 is None:
            requests.append(paragraph_request)
        # Named styles can affect inherited text appearance. Apply the explicit
        # brand overrides after selecting the paragraph's named style.
        if branded:
            requests.extend(
                _block_text_style_requests(
                    block,
                    range_value,
                    profile=profile,
                    preserve_native_style=preserve_native_style,
                    split_native_ids=split_native_ids,
                )
            )
    return requests


def _removed_paragraph_requests(
    source: SourceRange, profile: SarjBrandProfile
) -> list[DocsRequest]:
    # Text deletion leaves the provider-owned paragraph terminator in place.
    # Compact that empty paragraph without joining protected neighboring text.
    range_value = {
        "startIndex": source.start_index,
        "endIndex": source.start_index + 1,
        "tabId": source.tab_id,
    }
    return [
        {
            "updateParagraphStyle": {
                "range": range_value,
                "paragraphStyle": {
                    "namedStyleType": "NORMAL_TEXT",
                    "alignment": "JUSTIFIED",
                    "lineSpacing": 100,
                    "spaceAbove": {"magnitude": 0, "unit": "PT"},
                    "spaceBelow": {"magnitude": 0, "unit": "PT"},
                    "keepWithNext": False,
                },
                "fields": "namedStyleType,alignment,lineSpacing,spaceAbove,spaceBelow,keepWithNext",
            }
        },
        {
            "updateTextStyle": {
                "range": range_value,
                "textStyle": {
                    "fontSize": {"magnitude": 1, "unit": "PT"},
                    "weightedFontFamily": {"fontFamily": profile.font_family, "weight": 400},
                    "bold": False,
                },
                "fields": "fontSize,weightedFontFamily,bold",
            }
        },
    ]


def _bullet_requests(block: TextBlock, range_value: DocsRequest) -> list[DocsRequest]:
    if block.kind not in LISTED_BLOCK_KINDS or block.native_bullet_json is not None:
        return []
    return [
        {
            "createParagraphBullets": {
                "range": range_value,
                "bulletPreset": (
                    "BULLET_CHECKBOX"
                    if block.kind == BlockKind.CHECKLIST
                    else "BULLET_DISC_CIRCLE_SQUARE"
                ),
            }
        }
    ]


def _paragraph_style_request(
    block: TextBlock,
    range_value: DocsRequest,
    *,
    profile: SarjBrandProfile,
    branded: bool,
    preserve_native_style: bool,
) -> DocsRequest:
    indent = authored_indent(block)
    return {
        "updateParagraphStyle": {
            "range": range_value,
            "paragraphStyle": {
                "alignment": paragraph_alignment(block) if branded else "START",
                "lineSpacing": paragraph_line_spacing(block, profile) if branded else 100,
                "spaceAbove": {
                    "magnitude": paragraph_spacing(block, profile).above if branded else 0,
                    "unit": "PT",
                },
                "spaceBelow": {
                    "magnitude": paragraph_spacing(block, profile).below if branded else 0,
                    "unit": "PT",
                },
                "keepWithNext": paragraph_keep_with_next(block),
                **({"keepLinesTogether": True} if paragraph_keep_lines_together(block) else {}),
                **({} if preserve_native_style else {"namedStyleType": _named_style(block)}),
                **(_indent_style(indent) if branded and indent is not None else {}),
            },
            "fields": (
                "alignment,lineSpacing,spaceAbove,spaceBelow,keepWithNext"
                + (",keepLinesTogether" if paragraph_keep_lines_together(block) else "")
                + ("" if preserve_native_style else ",namedStyleType")
                + (
                    ",indentStart,indentEnd,indentFirstLine"
                    if branded and indent is not None
                    else ""
                )
            ),
        }
    }


def _indent_style(indent: ParagraphIndent) -> dict[str, JsonValue]:
    return {
        "indentStart": {"magnitude": indent.start, "unit": "PT"},
        "indentEnd": {"magnitude": indent.end, "unit": "PT"},
        "indentFirstLine": {"magnitude": indent.first_line, "unit": "PT"},
    }


def _block_text_style_requests(
    block: TextBlock,
    range_value: DocsRequest,
    *,
    profile: SarjBrandProfile,
    preserve_native_style: bool,
    split_native_ids: frozenset[str],
) -> list[DocsRequest]:
    text_style: dict[str, JsonValue] = {
        "weightedFontFamily": {"fontFamily": profile.font_family},
        "fontSize": {"magnitude": _font_size(block, profile), "unit": "PT"},
        "foregroundColor": {"color": {"rgbColor": {**_rgb_color(paragraph_color(block, profile))}}},
    }
    fields = "weightedFontFamily,fontSize,foregroundColor,bold"
    text_style["bold"] = paragraph_bold(block)
    if block.kind != BlockKind.HEADING and not preserve_native_style:
        emphasis = {key: value for key, value in block.authored_emphasis if key != "bold"}
        text_style.update(emphasis)
        fields += "".join(f",{key}" for key in emphasis)
    ranges = [range_value]
    if preserve_native_style and block.id in split_native_ids:
        ranges = _native_text_style_ranges(block, range_value)
    requests: list[DocsRequest] = [
        {
            "updateTextStyle": {
                "range": text_range,
                "textStyle": text_style,
                "fields": fields,
            }
        }
        for text_range in ranges
    ]
    if not preserve_native_style:
        requests.extend(_emphasis_requests(block, range_value))
        requests.extend(_highlight_requests(block, range_value))
        requests.extend(_text_color_requests(block, range_value))
    return requests


def _emphasis_requests(block: TextBlock, range_value: DocsRequest) -> list[DocsRequest]:
    match range_value:
        case {"startIndex": int() as start, "endIndex": int() as end} if end - start == (
            utf16_length(block.text)
        ):
            pass
        case _:
            return []
    return [
        {
            "updateTextStyle": {
                "range": {
                    **range_value,
                    "startIndex": start + span.start,
                    "endIndex": start + span.end,
                },
                "textStyle": {key: True},
                "fields": key,
            }
        }
        for key, spans in (
            ("bold", authored_bold_spans(block)),
            ("italic", authored_italic_spans(block)),
            ("underline", authored_underline_spans(block)),
            ("strikethrough", authored_strikethrough_spans(block)),
        )
        for span in spans
    ] + [
        {
            "updateTextStyle": {
                "range": {
                    **range_value,
                    "startIndex": start + span.start,
                    "endIndex": start + span.end,
                },
                "textStyle": {"baselineOffset": offset},
                "fields": "baselineOffset",
            }
        }
        for offset, spans in authored_baseline_spans(block).items()
        for span in spans
    ]


def _highlight_requests(block: TextBlock, range_value: DocsRequest) -> list[DocsRequest]:
    return _colored_span_requests(block, range_value, authored_highlights(block), "backgroundColor")


def _text_color_requests(block: TextBlock, range_value: DocsRequest) -> list[DocsRequest]:
    return _colored_span_requests(
        block, range_value, authored_text_colors(block), "foregroundColor"
    )


def _colored_span_requests(
    block: TextBlock,
    range_value: DocsRequest,
    spans: tuple[TextHighlight, ...],
    field: Literal["backgroundColor", "foregroundColor"],
) -> list[DocsRequest]:
    match range_value:
        case {"startIndex": int() as start, "endIndex": int() as end} if end - start == (
            utf16_length(block.text)
        ):
            pass
        case _:
            return []
    return [
        {
            "updateTextStyle": {
                "range": {
                    **range_value,
                    "startIndex": start + span.start,
                    "endIndex": start + span.end,
                },
                "textStyle": {field: {"color": {"rgbColor": _rgb_color(span.color)}}},
                "fields": field,
            }
        }
        for span in spans
    ]


def _native_text_style_ranges(block: TextBlock, range_value: DocsRequest) -> list[DocsRequest]:
    # Full-paragraph text styling may also update its bullet. Two proper
    # subranges are a bounded avoidance hypothesis, not a verifier relaxation.
    # Split at a Unicode codepoint boundary, never inside a UTF-16 surrogate pair.
    if (
        len(block.text) < _MIN_NATIVE_STYLE_SPLIT_CODEPOINTS
        or "\n" in block.text
        or "\r" in block.text
        or range_value["endIndex"] - range_value["startIndex"] != utf16_length(block.text)
    ):
        return [range_value]
    midpoint = range_value["startIndex"] + utf16_length(block.text[: len(block.text) // 2])
    return [
        {**range_value, "endIndex": midpoint},
        {**range_value, "startIndex": midpoint},
    ]


def font_only_pagination_style(block: TextBlock) -> dict[str, bool]:
    if (
        not block.requires_font_only_format
        or block.preserved_visual_authority
        or block.pagination_keep_with_next is None
    ):
        return {}
    return {"keepWithNext": block.pagination_keep_with_next, "keepLinesTogether": True}


def _font_only_requests(block: TextBlock, profile: SarjBrandProfile) -> list[DocsRequest]:
    # Preserve links, emphasis and object payloads while styling safe prose runs.
    requests: list[DocsRequest] = []
    if (grouping := font_only_pagination_style(block)) and block.source_range is not None:
        requests.append(
            {
                "updateParagraphStyle": {
                    "range": {
                        "startIndex": block.source_range.start_index,
                        "endIndex": block.source_range.end_index,
                        "tabId": block.source_range.tab_id,
                    },
                    "paragraphStyle": grouping,
                    "fields": "keepWithNext,keepLinesTogether",
                }
            }
        )
    if block.preserved_font_family:
        return requests
    return requests + [
        {
            "updateTextStyle": {
                "range": {
                    "startIndex": source.start_index,
                    "endIndex": source.end_index,
                    "tabId": source.tab_id,
                    **({"segmentId": source.segment_id} if source.segment_id else {}),
                },
                "textStyle": {"weightedFontFamily": {"fontFamily": profile.font_family}},
                "fields": "weightedFontFamily.fontFamily",
            }
        }
        for source in block.font_style_ranges
    ]


def _rgb_color(value: str) -> dict[str, float]:
    normalized = value.removeprefix("#")
    return {
        "red": int(normalized[0:2], 16) / 255,
        "green": int(normalized[2:4], 16) / 255,
        "blue": int(normalized[4:6], 16) / 255,
    }


def _font_size(block: TextBlock, profile: SarjBrandProfile) -> int:
    if block.native_named_style == "TITLE":
        return fitted_title_size(block.text, profile.h1_size_pt + profile.paragraph_space_below_pt)
    if block.native_named_style == "SUBTITLE":
        return profile.h3_size_pt
    if block.kind != BlockKind.HEADING:
        return profile.body_size_pt
    heading_sizes = {
        1: profile.h1_size_pt,
        2: profile.h2_size_pt,
        3: profile.h3_size_pt,
    }
    size = (
        heading_sizes.get(block.level, profile.body_size_pt)
        if block.level
        else profile.body_size_pt
    )
    return fitted_title_size(block.text, size) if block.level == 1 else size


def _named_style(block: TextBlock) -> str:
    if block.native_named_style in {"TITLE", "SUBTITLE"}:
        return block.native_named_style
    if block.kind == BlockKind.HEADING and block.level in {1, 2, 3, 4, 5, 6}:
        return f"HEADING_{block.level}"
    return "NORMAL_TEXT"


def paragraph_spacing(block: TextBlock, profile: SarjBrandProfile) -> ParagraphSpacing:
    spacing = _role_paragraph_spacing(block, profile)
    below = (
        max(spacing.below, profile.paragraph_space_below_pt) if block.closes_list else spacing.below
    )
    above = (
        max(spacing.above, profile.paragraph_space_below_pt)
        if block.follows_unstyled_paragraph
        else spacing.above
    )
    return ParagraphSpacing(
        0 if block.suppress_space_above else above,
        0 if block.suppress_space_below else below,
    )


def with_list_closers(document: DocumentIR) -> DocumentIR:
    blocks = list(document.blocks)
    for index, (block, following) in enumerate(pairwise(document.blocks)):
        if _closes_list_before_prose(block, following):
            blocks[index] = replace(blocks[index], closes_list=True)
        if _unstyled_before_styled_prose(block, following):
            blocks[index + 1] = replace(following, follows_unstyled_paragraph=True)
    if blocks and _final_list_item_has_body_gap(blocks[-1]):
        blocks[-1] = replace(blocks[-1], closes_list=True)
    return replace(document, blocks=tuple(blocks))


def _final_list_item_has_body_gap(block: TextBlock) -> bool:
    return (
        block.kind in LISTED_BLOCK_KINDS
        and block.native_space_below_pt == CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt
    )


def _unstyled_before_styled_prose(block: TextBlock, following: TextBlock) -> bool:
    return (
        block.kind not in {BlockKind.HEADING, BlockKind.BLANK, BlockKind.TABLE}
        and block.requires_font_only_format
        and not script_font_paragraph(block)
        and not _native_paragraph_has_body_gap(block)
        and not _keeps_source_layout(following)
        and _adjacent_body_paragraph(block, following)
    )


def _native_paragraph_has_body_gap(block: TextBlock) -> bool:
    return (
        (
            block.has_footnote_reference
            or any(chip.kind == "dateElement" for chip in block.native_content)
        )
        and block.native_space_below_pt is not None
        and block.native_space_below_pt >= CURRENT_BRAND_MANIFEST.document.paragraph_space_below_pt
    )


def script_font_paragraph(block: TextBlock) -> bool:
    return (
        block.kind is BlockKind.PARAGRAPH
        and block.preserved_font_family
        and block.native_bullet_json is None
        and has_arabic_letter(block.text)
    )


def ruled_heading_styles(
    document: DocumentIR, profile: SarjBrandProfile
) -> dict[HeadingAnchor, RuledHeadingStyle]:
    styles: dict[HeadingAnchor, RuledHeadingStyle] = {}
    for block in document.blocks:
        source = block.source_range
        body = _ruled_body_candidate(block)
        if source is None or source.segment_id is not None:
            continue
        if not (body or _ruled_heading_candidate(block)):
            continue
        spacing = paragraph_spacing(block, profile)
        styles[HeadingAnchor(source.tab_id, source.start_index)] = RuledHeadingStyle(
            family=ARABIC_FONT_FAMILY if arabic_letters_only(block.text) else profile.font_family,
            size_pt=_font_size(block, profile),
            color=paragraph_color(block, profile),
            space_above_pt=spacing.above,
            space_below_pt=spacing.below,
            line_spacing=paragraph_line_spacing(block, profile),
            body=body,
        )
    return styles


def _ruled_body_candidate(block: TextBlock) -> bool:
    return (
        block.kind is BlockKind.PARAGRAPH
        and _unstyled_rule_line(block)
        and (arabic_letters_only(block.text) or not has_arabic_letter(block.text))
    )


def _ruled_heading_candidate(block: TextBlock) -> bool:
    return (
        block.kind is BlockKind.HEADING
        and block.level in {1, 2, 3, 4, 5, 6}
        and _unstyled_rule_line(block)
    )


def _unstyled_rule_line(block: TextBlock) -> bool:
    return (
        not block.editable
        and block.native_named_style is None
        and not block.native_content
        and not block.font_style_ranges
        and block.protected_suffix is None
        and block.pagination_keep_with_next is None
        and not block.preserved_visual_authority
        and block.preserved_paragraph_style_sha256 is None
    )


def _keeps_source_layout(block: TextBlock) -> bool:
    return (
        block.requires_font_only_format
        or block.preserved_visual_authority
        or block.preserved_paragraph_style_sha256 is not None
    )


def _closes_list_before_prose(block: TextBlock, following: TextBlock) -> bool:
    return block.kind in LISTED_BLOCK_KINDS and _adjacent_body_paragraph(block, following)


def _adjacent_body_paragraph(block: TextBlock, following: TextBlock) -> bool:
    return (
        following.kind is BlockKind.PARAGRAPH
        and block.source_range is not None
        and following.source_range is not None
        and block.source_range.tab_id == following.source_range.tab_id
        and block.source_range.segment_id == following.source_range.segment_id
        and following.source_range.start_index - block.source_range.end_index in {0, 1}
    )


def _role_paragraph_spacing(block: TextBlock, profile: SarjBrandProfile) -> ParagraphSpacing:
    above = profile.paragraph_space_above_pt
    below = profile.paragraph_space_below_pt
    if block.native_named_style == "TITLE":
        return ParagraphSpacing(0, below * 2)
    if block.native_named_style == "SUBTITLE":
        return ParagraphSpacing(0, below * 2)
    if block.kind == BlockKind.HEADING:
        return ParagraphSpacing(above + below * 2, below)
    if block.kind in LISTED_BLOCK_KINDS:
        return ParagraphSpacing(0, CURRENT_BRAND_MANIFEST.document.list_space_below_pt or above)
    return ParagraphSpacing(above, below)


def paragraph_named_style(block: TextBlock) -> str:
    return _named_style(block)


def paragraph_alignment(block: TextBlock) -> str:
    if block.kind is BlockKind.PARAGRAPH and block.native_named_style not in {"TITLE", "SUBTITLE"}:
        return CURRENT_BRAND_MANIFEST.document.body_alignment or "START"
    return "START"


def font_only_paragraph_alignment(block: TextBlock) -> str | None:
    if (
        block.kind is not BlockKind.PARAGRAPH
        or not block.requires_font_only_format
        or not block.font_style_ranges
    ):
        return None
    if any(
        (
            block.preserved_font_family,
            block.preserved_visual_authority,
            block.preserved_paragraph_style_sha256,
            block.native_content,
        )
    ):
        return None
    return paragraph_alignment(block)


def paragraph_line_spacing(block: TextBlock, profile: SarjBrandProfile) -> int:
    if block.kind in LISTED_BLOCK_KINDS:
        return (
            CURRENT_BRAND_MANIFEST.document.list_line_spacing_percent
            or profile.line_spacing_percent
        )
    return profile.line_spacing_percent


def paragraph_keep_with_next(block: TextBlock) -> bool:
    return (
        block.keeps_with_next_by_default
        if block.pagination_keep_with_next is None
        else block.pagination_keep_with_next
    )


def paragraph_keep_lines_together(block: TextBlock) -> bool:
    return (
        block.keeps_with_next_by_default
        or block.pagination_keep_with_next is not None
        or block.is_short_line_broken_block
    )


def paragraph_font_size(block: TextBlock, profile: SarjBrandProfile) -> int:
    return _font_size(block, profile)


def paragraph_bold(block: TextBlock) -> bool:
    if block.kind is BlockKind.HEADING:
        return block.native_named_style != "SUBTITLE"
    return block.is_bold_label_line


def authored_indent(block: TextBlock) -> ParagraphIndent | None:
    if (
        block.kind is not BlockKind.PARAGRAPH
        or block.requires_font_only_format
        or block.source_style_text_sha256 != block.sha256
        or block.preserved_paragraph_style_sha256 is not None
    ):
        return None
    return block.authored_indent


def authored_highlights(block: TextBlock) -> tuple[TextHighlight, ...]:
    if (
        block.kind not in PROSE_BLOCK_KINDS
        or block.requires_font_only_format
        or block.source_style_text_sha256 != block.sha256
        or (block.kind is BlockKind.HEADING and not _heading_stays_readable(block))
    ):
        return ()
    return block.authored_highlights


def _heading_stays_readable(block: TextBlock) -> bool:
    text = _rgb_color(paragraph_color(block, SarjBrandProfile()))
    return all(
        table_text_has_readable_contrast(
            {"foregroundColor": {"color": {"rgbColor": {**text}}}},
            {"color": {"rgbColor": {**_rgb_color(span.color)}}},
        )
        for span in block.authored_highlights
    )


def authored_text_colors(block: TextBlock) -> tuple[TextHighlight, ...]:
    if (
        block.kind is not BlockKind.PARAGRAPH
        or block.native_named_style is not None
        or block.requires_font_only_format
        or block.source_style_text_sha256 != block.sha256
    ):
        return ()
    return custom_text_colors(block)


def authored_bold_spans(block: TextBlock) -> tuple[TextSpan, ...]:
    if (
        block.kind is not BlockKind.PARAGRAPH
        or block.requires_font_only_format
        or paragraph_bold(block)
        or block.source_style_text_sha256 != block.sha256
    ):
        return ()
    if block.authored_bold or block.authored_label_end is None:
        return block.authored_bold
    return (TextSpan(0, block.authored_label_end),)


def authored_italic_spans(block: TextBlock) -> tuple[TextSpan, ...]:
    if not checks_run_mark(block, "italic"):
        return ()
    return block.authored_italic


def authored_underline_spans(block: TextBlock) -> tuple[TextSpan, ...]:
    if not checks_run_mark(block, "underline"):
        return ()
    return block.authored_underline


def authored_strikethrough_spans(block: TextBlock) -> tuple[TextSpan, ...]:
    if not checks_run_mark(block, "strikethrough"):
        return ()
    return block.authored_strikethrough


def authored_baseline_spans(block: TextBlock) -> dict[str, tuple[TextSpan, ...]]:
    if not checks_run_mark(block, "baselineOffset"):
        return {}
    return {"SUPERSCRIPT": block.authored_superscript, "SUBSCRIPT": block.authored_subscript}


def checks_run_mark(block: TextBlock, key: str) -> bool:
    return (
        block.kind is BlockKind.PARAGRAPH
        and not block.requires_font_only_format
        and block.source_style_text_sha256 == block.sha256
        and key not in dict(block.authored_emphasis)
    )


def authored_label_end(block: TextBlock) -> int | None:
    if (
        block.kind is not BlockKind.PARAGRAPH
        or paragraph_bold(block)
        or block.source_style_text_sha256 != block.sha256
    ):
        return None
    return block.authored_label_end


def paragraph_color(block: TextBlock, profile: SarjBrandProfile) -> str:
    if block.native_named_style == "SUBTITLE":
        return profile.muted_color
    return profile.primary_color if block.kind == BlockKind.HEADING else profile.ink_color


def _brand_shell_requests(
    title: str,
    *,
    profile: SarjBrandProfile,
    tab_ids: tuple[DocsTabId, ...],
    headers: tuple[TabHeader, ...],
    logo_uri: str,
) -> list[DocsRequest]:
    margin = {"magnitude": profile.horizontal_margin_pt, "unit": "PT"}
    vertical_margin = {"magnitude": profile.vertical_margin_pt, "unit": "PT"}
    requests: list[DocsRequest] = [
        {
            "updateDocumentStyle": {
                "documentStyle": {
                    "marginLeft": margin,
                    "marginRight": margin,
                    "marginTop": vertical_margin,
                    "marginBottom": vertical_margin,
                },
                "fields": "marginLeft,marginRight,marginTop,marginBottom",
                "tabId": tab_id,
            }
        }
        for tab_id in tab_ids
    ]
    for header in headers:
        location = {
            "segmentId": header.header_id,
            "tabId": header.tab_id,
        }
        header_text = (
            normalize_header_title(title, max_chars=profile.header_max_title_chars)
            + HEADER_TITLE_SEPARATOR
        )
        requests.append(
            {
                "insertText": {
                    "endOfSegmentLocation": location,
                    "text": header_text,
                }
            }
        )
        if logo_uri:
            requests.append(
                {
                    "insertInlineImage": {
                        "endOfSegmentLocation": location,
                        "uri": logo_uri,
                        "objectSize": {
                            "width": {
                                "magnitude": profile.header_logo_width_pt,
                                "unit": "PT",
                            },
                            "height": {
                                "magnitude": profile.header_logo_height_pt,
                                "unit": "PT",
                            },
                        },
                    }
                }
            )
        header_text_end = utf16_length(header_text)
        text_range = {
            "startIndex": 0,
            "endIndex": header_text_end,
            **location,
        }
        paragraph_range = {
            **text_range,
            "endIndex": header_text_end + (1 if logo_uri else 0),
        }
        requests.extend(
            [
                {
                    "updateParagraphStyle": {
                        "range": paragraph_range,
                        "paragraphStyle": {
                            "alignment": profile.header_alignment,
                            "lineSpacing": profile.header_line_spacing_percent,
                            "spaceAbove": {
                                "magnitude": profile.header_space_above_pt,
                                "unit": "PT",
                            },
                            "spaceBelow": {
                                "magnitude": profile.header_space_below_pt,
                                "unit": "PT",
                            },
                            "keepWithNext": False,
                            "namedStyleType": "NORMAL_TEXT",
                        },
                        "fields": (
                            "alignment,lineSpacing,spaceAbove,spaceBelow,"
                            "keepWithNext,namedStyleType"
                        ),
                    }
                },
                {
                    "updateTextStyle": {
                        "range": text_range,
                        "textStyle": {
                            "weightedFontFamily": {"fontFamily": profile.header_font_family},
                            "fontSize": {
                                "magnitude": profile.header_size_pt,
                                "unit": "PT",
                            },
                            "foregroundColor": {
                                "color": {"rgbColor": _rgb_color(profile.header_color)}
                            },
                            "bold": profile.header_bold,
                        },
                        "fields": "weightedFontFamily,fontSize,foregroundColor,bold",
                    }
                },
            ]
        )
    return requests


def _tab_ids(document: DocumentIR) -> tuple[DocsTabId, ...]:
    located = tuple(
        dict.fromkeys(
            block.source_range.tab_id for block in document.blocks if block.source_range is not None
        )
    )
    return located or document.tab_ids


def copy_style_locations(original: DocumentIR, transformed: DocumentIR) -> DocumentIR:
    return _post_edit_locations(original, transformed)


def _post_edit_locations(original: DocumentIR, transformed: DocumentIR) -> DocumentIR:
    transformed_by_id = {block.id: block for block in transformed.blocks}
    deltas: dict[str, int] = {}
    located: list[TextBlock] = []
    for block in sorted(
        original.blocks,
        key=lambda item: (
            item.source_range.tab_id if item.source_range is not None else "",
            item.source_range.start_index if item.source_range is not None else -1,
        ),
    ):
        target = transformed_by_id[block.id]
        source_range = block.source_range
        if source_range is None:
            located.append(target)
            continue
        delta = deltas.get(source_range.tab_id, 0)
        start = source_range.start_index + delta
        old_length = source_range.end_index - source_range.start_index
        if block.native_content and (
            target.native_content != block.native_content or target.text != block.text
        ):
            raise UnsupportedSourceError
        semantic_length = utf16_length(block.text)
        if target.text == block.text and not block.editable and old_length != semantic_length:
            # Unchanged blocks are never deleted/reinserted, so their provider
            # width remains authoritative. A protected paragraph can mix text
            # with an inline object that is intentionally absent from semantic
            # text; recomputing that width from ``target.text`` would shift all
            # later style requests into the preceding character.
            new_length = old_length
        elif not block.editable:
            if target.text != block.text:
                raise UnsupportedSourceError
            new_length = semantic_length
        else:
            new_length = utf16_length(target.text)
        located.append(
            replace(
                target,
                source_range=SourceRange(
                    start,
                    start + new_length,
                    source_range.tab_id,
                    source_range.segment_id,
                ),
                font_style_ranges=_post_edit_font_ranges(block, target, delta=delta),
            )
        )
        deltas[source_range.tab_id] = delta + new_length - old_length
    return replace(transformed, blocks=tuple(located))


def _post_edit_font_ranges(
    original: TextBlock, target: TextBlock, *, delta: int
) -> tuple[SourceRange, ...]:
    source = original.source_range
    if source is None:
        return ()
    if original.protected_suffix is None or original.text == target.text:
        return tuple(
            replace(item, start_index=item.start_index + delta, end_index=item.end_index + delta)
            for item in target.font_style_ranges
        )
    old_prefix_end = source.end_index - utf16_length(original.protected_suffix)
    text_delta = utf16_length(target.text) - utf16_length(original.text)
    ranges = [
        replace(
            item,
            start_index=max(item.start_index, old_prefix_end) + text_delta + delta,
            end_index=item.end_index + text_delta + delta,
        )
        for item in original.font_style_ranges
        if item.end_index > old_prefix_end
    ]
    if _font_prefix_is_covered(original, end=old_prefix_end):
        ranges.insert(
            0,
            replace(
                source,
                start_index=source.start_index + delta,
                end_index=old_prefix_end + text_delta + delta,
            ),
        )
    return tuple(ranges)


def _font_prefix_is_covered(block: TextBlock, *, end: int) -> bool:
    if block.source_range is None:
        return False
    cursor = block.source_range.start_index
    for source in block.font_style_ranges:
        if source.start_index > cursor:
            return False
        cursor = max(cursor, source.end_index)
        if cursor >= end:
            return True
    return False
