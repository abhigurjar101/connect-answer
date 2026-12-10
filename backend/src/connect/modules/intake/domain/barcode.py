"""Code 128 (set B) bar patterns. They moved to `connect.platform.common.barcode` so every
module that prints a barcode shares them; the names stay here for Intake's code."""

from connect.platform.common.barcode import (
    PATTERNS,
    QUIET,
    START_B,
    STOP,
    WIDTHS,
    code128,
    code128_values,
    decode128,
    modules,
)

__all__ = [
    "PATTERNS",
    "QUIET",
    "START_B",
    "STOP",
    "WIDTHS",
    "code128",
    "code128_values",
    "decode128",
    "modules",
]
