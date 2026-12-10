"""Code 128 (set B) bar patterns, worked out in code so no barcode package is needed.

A pattern is a string of modules: "1" is a bar, "0" is a space. Drawing it is the
printer's job; which modules make the code is decided here.

Shared by every module that prints a barcode: Intake's order status form and the order
forms and labels of `orders`. Moved here from Intake's domain on 2 December 2026.
"""

from __future__ import annotations

from collections.abc import Sequence

from connect.platform.common.errors import ValidationError

# The width of each bar and space, bar first, for the values 0 to 106. 103 to 105 start
# the code in sets A, B and C; 106 stops it (it has a seventh, final bar).
WIDTHS: tuple[str, ...] = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
)  # fmt: skip
START_B = 104
STOP = 106
QUIET = 10
"""Blank modules on each side, so a reader finds where the code begins."""


def modules(widths: str) -> str:
    """Bar and space widths as modules: "211214" becomes "11010010000"."""
    return "".join(
        ("1" if index % 2 == 0 else "0") * int(width) for index, width in enumerate(widths)
    )


PATTERNS: tuple[str, ...] = tuple(modules(widths) for widths in WIDTHS)


def code128_values(text: str) -> tuple[int, ...]:
    """The symbol values for `text` in set B: start, the characters, the check value and
    stop. Set B holds the printable ASCII characters, space to tilde."""
    if not text:
        raise ValidationError("a barcode needs some text")
    values: list[int] = [START_B]
    for character in text:
        code = ord(character)
        if not 32 <= code <= 126:
            raise ValidationError("a barcode holds printable ASCII characters only")
        values.append(code - 32)
    check = (START_B + sum(position * value for position, value in enumerate(values[1:], 1))) % 103
    return (*values, check, STOP)


def code128(text: str, *, quiet: int = QUIET) -> str:
    """The whole barcode for `text` as modules, with a quiet zone on each side."""
    blank = "0" * quiet
    return blank + "".join(PATTERNS[value] for value in code128_values(text)) + blank


def decode128(pattern: str) -> str:
    """Read modules back to text. Used to prove a printed code says what it should."""
    bars = pattern.strip("0")
    by_pattern = {found: value for value, found in enumerate(PATTERNS)}
    values: list[int] = []
    at = 0
    while at < len(bars):
        size = 13 if bars[at:].startswith(PATTERNS[STOP]) else 11
        value = by_pattern.get(bars[at : at + size])
        if value is None:
            raise ValidationError("not a Code 128 pattern")
        values.append(value)
        at += size
    return _text(values)


def _text(values: Sequence[int]) -> str:
    if len(values) < 3 or values[0] != START_B or values[-1] != STOP:
        raise ValidationError("not a Code 128 set B barcode")
    data, check = values[1:-2], values[-2]
    if (START_B + sum(position * value for position, value in enumerate(data, 1))) % 103 != check:
        raise ValidationError("the barcode's check value is wrong")
    return "".join(chr(value + 32) for value in data)
