from copy import deepcopy

from pydantic import JsonValue

from app.document_transform.readability_json import bodies


def created_header_ids(replies: JsonValue) -> frozenset[str]:
    created: set[str] = set()
    for reply in replies if isinstance(replies, list) else []:
        creation = reply.get("createHeader") if isinstance(reply, dict) else None
        header_id = creation.get("headerId") if isinstance(creation, dict) else None
        if isinstance(header_id, str) and header_id:
            created.add(header_id)
    return frozenset(created)


def without_marker_ranges_docs_copied_into_created_headers(
    document: dict[str, JsonValue], marker_name: str, header_ids: frozenset[str]
) -> dict[str, JsonValue]:
    if not header_ids:
        return document
    trimmed = deepcopy(document)
    for _, document_tab in bodies(trimmed):
        named_ranges = document_tab.get("namedRanges")
        entry = named_ranges.get(marker_name) if isinstance(named_ranges, dict) else None
        definitions = entry.get("namedRanges") if isinstance(entry, dict) else None
        for definition in definitions if isinstance(definitions, list) else []:
            if isinstance(definition, dict):
                definition["ranges"] = _ranges_outside(definition.get("ranges"), header_ids)
    return trimmed


def _ranges_outside(ranges: JsonValue, segment_ids: frozenset[str]) -> JsonValue:
    if not isinstance(ranges, list):
        return ranges
    return [
        item
        for item in ranges
        if not isinstance(item, dict) or item.get("segmentId") not in segment_ids
    ]
