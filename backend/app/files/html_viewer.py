import codecs
from importlib.resources import files
import re


_OPEN_OUTSIDE_LINKS = files("app.files").joinpath("open_outside_links.html").read_bytes().strip()
_COMMENT = rb"<!--(?:-?>|.*?--!?>)"
_OTHER_DECLARATION = rb"<[?!](?!--|doctype)[^>]*>"
_UP_TO_DOCTYPE = re.compile(
    rb"\A(?:\xef\xbb\xbf)?"
    rb"(?:(?>\s+|" + _COMMENT + rb"|" + _OTHER_DECLARATION + rb")*+<!doctype[^>]*>)?",
    re.IGNORECASE | re.DOTALL,
)


def open_outside_links_in_new_tab(html: bytes) -> bytes:
    if html.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        html = html.decode("utf-16", errors="replace").encode()
    return _UP_TO_DOCTYPE.sub(lambda start: start.group() + _OPEN_OUTSIDE_LINKS, html, count=1)
