from collections.abc import Mapping
from typing import Final
import unicodedata


_UNITS_PER_EM = 1000
_NUNITO_BOLD_CHARACTERS_BY_ADVANCE: Final[Mapping[int, str]] = {
    243: "'",
    248: "!,.:;",
    255: "i",
    259: "j",
    271: " ",
    282: "I",
    288: "|",
    313: "/\\",
    319: "l",
    354: "J[]",
    358: "()",
    364: "f",
    377: "`",
    384: "t",
    391: "{}",
    392: "r",
    434: "-",
    448: '"',
    453: "*",
    459: "?",
    472: "c",
    474: "z",
    488: "s",
    500: "_",
    526: "y",
    527: "v",
    536: "k",
    542: "e",
    546: "x",
    547: "a",
    562: "FL",
    576: "o",
    579: "u",
    585: "hn",
    597: "E",
    600: "#$+0123456789<=>^bdpq~",
    604: "g",
    605: "Z",
    618: "Y",
    621: "T",
    631: "S",
    652: "P",
    665: "K",
    672: "X",
    680: "C",
    686: "R",
    688: "B",
    713: "V",
    726: "&",
    736: "G",
    738: "U",
    744: "A",
    748: "N",
    762: "D",
    773: "H",
    785: "OQ",
    853: "w",
    868: "M",
    877: "m",
    945: "%",
    950: "@",
    1000: "—→←",
    1113: "W",
}
_ADVANCES: Final[Mapping[str, int]] = {
    character: advance
    for advance, characters in _NUNITO_BOLD_CHARACTERS_BY_ADVANCE.items()
    for character in characters
}
_OTHER_ADVANCE = 700
_WIDE_ADVANCE = 1300
_EMOJI_JOINERS = frozenset("\u200d\ufe0f")


def nunito_bold_width_em(text: str) -> float:
    return (
        sum(
            _advance(character)
            for character in unicodedata.normalize("NFKD", text)
            if not unicodedata.combining(character) and character not in _EMOJI_JOINERS
        )
        / _UNITS_PER_EM
    )


def _advance(character: str) -> int:
    wide = unicodedata.east_asian_width(character) in {"W", "F"}
    fallback = _WIDE_ADVANCE if wide or unicodedata.category(character) == "So" else _OTHER_ADVANCE
    return _ADVANCES.get(character, fallback)
