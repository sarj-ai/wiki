from collections.abc import Sequence
import json
import re


_HEADER = re.compile(r"\A﻿?---\r?\n(?P<body>.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_FOLDED_TEXT = re.compile(r"[|>][+-]?")
_MIN_QUOTED = 2


def header_field(text: str, field: str) -> str:
    return _field(_header_lines(text), field)


def skill_owner(text: str) -> str | None:
    lines = _header_lines(text)
    if (span := _metadata_span(lines)) is None:
        return None
    return _field([line.strip() for line in lines[span]], "owner") or None


def with_owner(text: str, owner: str) -> str | None:
    match = _HEADER.match(text)
    if match is None:
        return None
    lines = match["body"].splitlines()
    entry = f"  owner: {json.dumps(owner, ensure_ascii=False)}"
    span = _metadata_span(lines)
    if span is None:
        lines = [*lines, "metadata:", entry]
    else:
        kept = [line for line in lines[span] if not line.strip().startswith("owner:")]
        lines = [*lines[: span.start], entry, *kept, *lines[span.stop :]]
    return "\n".join(["---", *lines, "---", text[match.end() :]])


def _header_lines(text: str) -> list[str]:
    match = _HEADER.match(text)
    return [] if match is None else match["body"].splitlines()


def _metadata_span(lines: Sequence[str]) -> slice[int, int, None] | None:
    start = next((at for at, line in enumerate(lines) if line.rstrip() == "metadata:"), None)
    if start is None:
        return None
    return slice(start + 1, _next_field(lines, start + 1))


def _next_field(lines: Sequence[str], start: int) -> int:
    return next(
        (at for at in range(start, len(lines)) if lines[at] and not lines[at][0].isspace()),
        len(lines),
    )


def _field(lines: list[str], field: str) -> str:
    prefix = f"{field}:"
    start = next((at for at, line in enumerate(lines) if line.startswith(prefix)), None)
    if start is None:
        return ""
    first = lines[start].removeprefix(prefix).strip()
    if _FOLDED_TEXT.fullmatch(first):
        first = ""
    rest = (line.strip() for line in lines[start + 1 : _next_field(lines, start + 1)])
    return _unquote(" ".join(part for part in (first, *rest) if part))


def _unquote(value: str) -> str:
    if len(value) < _MIN_QUOTED or value[0] != value[-1]:
        return value
    match value[0]:
        case '"':
            return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        case "'":
            return value[1:-1].replace("''", "'")
        case _:
            return value
