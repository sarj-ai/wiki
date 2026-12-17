from pydantic import JsonValue

from app.document_transform.ir import TextHighlight, authored_highlight_ranges, highlight_hex


_YELLOW: JsonValue = {"backgroundColor": {"color": {"rgbColor": {"red": 1, "green": 1}}}}


def _run(content: str, style: JsonValue) -> JsonValue:
    return {"textRun": {"content": content, "textStyle": style}}


def test_adjacent_runs_with_one_highlight_merge_and_exclude_the_terminator() -> None:
    paragraph: dict[str, JsonValue] = {
        "elements": [_run("Ship ", {}), _run("on ", _YELLOW), _run("12 Jan\n", _YELLOW)]
    }

    assert authored_highlight_ranges(paragraph) == (TextHighlight(5, 14, "#ffff00"),)


def test_non_text_elements_disable_highlight_preservation() -> None:
    paragraph: dict[str, JsonValue] = {
        "elements": [_run("See ", _YELLOW), {"inlineObjectElement": {}}, _run(".\n", {})]
    }

    assert authored_highlight_ranges(paragraph) == ()


def test_highlight_colour_needs_numeric_channels() -> None:
    assert highlight_hex(_YELLOW) == "#ffff00"
    assert highlight_hex({"backgroundColor": {}}) is None
    assert highlight_hex({"backgroundColor": {"color": {"rgbColor": {"red": "1"}}}}) is None
