import time

import pytest

from app.files.html_viewer import open_outside_links_in_new_tab


@pytest.mark.parametrize(
    ("start", "rest"),
    [
        (b"<!doctype html>", b"<p>page</p><!-- never closed"),
        (b"\xef\xbb\xbf\n<!-- saved --> <!DOCTYPE html PUBLIC 'x'>", b"<html lang=ar>"),
        (b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>', b"<html>"),
        (b"<!--><!---><!-- odd --!><!doctype html>", b"<p>page</p><!-- later -->"),
        (b"", b"<p>no doctype</p>"),
        (b"\xef\xbb\xbf", b"<p>no doctype</p>"),
        (b"", b"<!-- never closed <!doctype html>"),
    ],
)
def test_the_script_goes_right_after_the_doctype_and_the_page_stays_intact(
    start: bytes, rest: bytes
) -> None:
    served = open_outside_links_in_new_tab(start + rest)

    script = served.removeprefix(start).removesuffix(rest)
    assert served == start + script + rest
    assert script.startswith(b"<script>")
    assert script.endswith(b"</script>")
    assert script.count(b"</script>") == 1


def test_a_utf_16_page_is_served_as_utf_8() -> None:
    served = open_outside_links_in_new_tab("<!doctype html><p>سلام</p>".encode("utf-16"))

    assert served.startswith(b"<!doctype html><script>")
    assert served.decode().endswith("<p>سلام</p>")


def test_many_comments_before_the_page_do_not_slow_it_down() -> None:
    started = time.perf_counter()

    open_outside_links_in_new_tab(b"<!---->" * 100_000 + b"<p>page</p>")

    assert time.perf_counter() - started < 1
