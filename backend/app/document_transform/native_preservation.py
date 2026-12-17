from typing import Any

from pydantic import JsonValue

from app.document_transform.ir import BlockKind, DocumentIR, SourceRange, TextBlock
from app.document_transform.readability_json import array, bodies, content, integer, obj
from app.document_transform.safety import REPAIRABLE_REWRITE_CODES
from app.document_transform.schemas import FindingSeverity, TransformFinding, TransformMode


_EDITORIAL_REVIEW_CODES = REPAIRABLE_REWRITE_CODES | {
    "contextual_unslop_review_required",
    "unslop_block_too_large",
}


def preserved_native_findings(
    *,
    original: DocumentIR,
    transformed: DocumentIR,
    findings: tuple[TransformFinding, ...],
    native_document: dict[str, Any] | None,
    mode: TransformMode,
) -> tuple[TransformFinding, ...] | None:
    if not findings:
        return ()
    if (
        original.source_format != "google_doc"
        or native_document is None
        or len(original.blocks) != len(transformed.blocks)
    ):
        return None
    unchanged = {
        before.id: before
        for before, after in zip(original.blocks, transformed.blocks, strict=True)
        if before == after and not before.editable
    }
    result: list[TransformFinding] = []
    source_ids = {block.id for block in original.blocks}
    for finding in findings:
        if finding.code in _EDITORIAL_REVIEW_CODES and finding.block_id in source_ids:
            # Rejected proposals and unmet editorial targets remain review
            # findings. They do not invalidate separately validated/reviewed
            # edits; native revision, content and structure checks still gate
            # every mutation. Unknown findings remain fail-closed below.
            result.append(finding)
            continue
        block = unchanged.get(finding.block_id or "")
        if (
            finding.code != "google_doc_text_target_unsupported"
            or block is None
            or not _preservation_is_verified(block, native_document)
        ):
            return None
        result.append(_preserved_finding(block, finding=finding, mode=mode))
    return tuple(result)


def _preserved_finding(
    block: TextBlock, *, finding: TransformFinding, mode: TransformMode
) -> TransformFinding:
    if mode is TransformMode.UNSLOP:
        return finding
    return TransformFinding(
        code="native_rich_text_preserved",
        block_id=block.id,
        detail=(
            "Rich text wording and native structure were preserved; supported font formatting was checked."
            if block.font_style_ranges and not block.preserved_font_family
            else "Text and protected native elements in this paragraph were preserved without modification"
        ),
        severity=FindingSeverity.INFORMATIONAL,
    )


def _preservation_is_verified(block: TextBlock, document: dict[str, Any]) -> bool:
    source = block.source_range
    if source is None or source.segment_id is not None:
        return False
    tab_id, start_index, end_index = source.tab_id, source.start_index, source.end_index
    if (
        type(start_index) is not int
        or type(end_index) is not int
        or not 0 <= start_index < end_index
    ):
        return False
    paragraphs: list[dict[str, Any]] = []

    def visit(tabs: list[dict[str, Any]]) -> None:
        for tab in tabs:
            if tab.get("tabProperties", {}).get("tabId") == tab_id:
                paragraphs.extend(
                    element
                    for element in tab.get("documentTab", {}).get("body", {}).get("content", [])
                    if isinstance(element, dict)
                    and element.get("startIndex") == start_index
                    and element.get("endIndex") == end_index + 1
                )
            visit(tab.get("childTabs", []))

    visit(document.get("tabs", []))
    if len(paragraphs) != 1 or not isinstance(paragraphs[0].get("paragraph"), dict):
        return False
    parts = paragraphs[0]["paragraph"].get("elements", [])
    if not isinstance(parts, list):
        return False
    plain = all(isinstance(part, dict) and isinstance(part.get("textRun"), dict) for part in parts)
    if not block.font_style_ranges:
        return not plain or block.preserved_font_family
    if not plain:
        return False
    if block.preserved_font_family:
        return True
    return _font_ranges_tile(block, source)


def _font_ranges_tile(block: TextBlock, source: SourceRange) -> bool:
    cursor = source.start_index
    for span in block.font_style_ranges:
        if type(span.start_index) is not int or type(span.end_index) is not int:
            return False
        if (
            span.tab_id != source.tab_id
            or span.segment_id is not None
            or span.start_index != cursor
            or span.end_index <= span.start_index
            or span.end_index > source.end_index
        ):
            return False
        cursor = span.end_index
    return cursor == source.end_index


def exactly_preserved_plain_blocks(
    original: DocumentIR, native_document: dict[str, JsonValue] | None
) -> tuple[str, ...]:
    if original.source_format != "google_doc" or native_document is None:
        return ()
    plain_ranges = _plain_paragraph_ranges(native_document)
    return tuple(
        block.id
        for block in original.blocks
        if not block.editable
        and not (
            block.font_style_ranges
            and block.source_range is not None
            and _font_ranges_tile(block, block.source_range)
        )
        and not block.preserved_visual_authority
        and block.kind is not BlockKind.BLANK
        and block.text.strip()
        and block.source_range is not None
        and block.source_range.segment_id is None
        and (
            block.source_range.tab_id,
            block.source_range.start_index,
            block.source_range.end_index + 1,
        )
        in plain_ranges
    )


def _plain_paragraph_ranges(document: dict[str, JsonValue]) -> frozenset[tuple[str, int, int]]:
    try:
        return frozenset(
            (str(tab_id), integer(element["startIndex"]), integer(element["endIndex"]))
            for tab_id, tab in bodies(document)
            for element in map(obj, content(tab))
            if isinstance(element.get("paragraph"), dict)
            and all(
                isinstance(part, dict) and isinstance(part.get("textRun"), dict)
                for part in array(obj(element["paragraph"]).get("elements", []))
            )
        )
    except KeyError, TypeError, ValueError:
        return frozenset()
