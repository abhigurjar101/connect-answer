"""A printed page as plain shapes: text at a place, boxes and lines. Billing lays out its
forms (CMS-1500, UB-04), statements and invoices as sheets; the infrastructure turns a
sheet into a PDF. Points are 1/72 inch, measured from the top left corner of a US letter
page (612 by 792 points)."""

from __future__ import annotations

from dataclasses import dataclass, field

WIDTH = 612.0
HEIGHT = 792.0
COLUMN = 7.2
"""One character column of a form printed at 10 characters an inch."""
ROW = 12.0
"""One line of a form printed at 6 lines an inch."""


@dataclass(frozen=True, slots=True)
class Text:
    x: float
    y: float
    """The text's baseline."""
    text: str
    size: float = 9.0
    bold: bool = False
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class Rect:
    x: float
    y: float
    width: float
    height: float
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    width_of_line: float = 0.5


@dataclass(frozen=True, slots=True)
class Rule:
    x1: float
    y1: float
    x2: float
    y2: float
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)
    width_of_line: float = 0.5


@dataclass(frozen=True, slots=True)
class Page:
    texts: tuple[Text, ...] = ()
    rects: tuple[Rect, ...] = ()
    rules: tuple[Rule, ...] = ()


@dataclass(frozen=True, slots=True)
class Sheet:
    title: str
    pages: tuple[Page, ...] = field(default_factory=tuple[Page, ...])


@dataclass
class PageBuilder:
    """Collects one page's shapes, moved by an offset (to fit values on a pre-printed
    form)."""

    dx: float = 0.0
    dy: float = 0.0
    texts: list[Text] = field(default_factory=list[Text])
    rects: list[Rect] = field(default_factory=list[Rect])
    rules: list[Rule] = field(default_factory=list[Rule])

    def text(
        self,
        x: float,
        y: float,
        value: object,
        *,
        size: float = 9.0,
        bold: bool = False,
        color: tuple[float, float, float] = (0.0, 0.0, 0.0),
        limit: int = 0,
    ) -> None:
        shown = "" if value is None else str(value)
        if limit:
            shown = shown[:limit]
        if shown:
            self.texts.append(Text(x + self.dx, y + self.dy, shown, size, bold, color))

    def at(self, column: float, row: float, value: object, *, limit: int = 0) -> None:
        """A value on a form's character grid: column 1 is the left edge, row 1 the top."""
        self.text((column - 1) * COLUMN + 10.0, row * ROW + 6.0, value, size=10.0, limit=limit)

    def rect(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        *,
        color: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        self.rects.append(Rect(x, y, width, height, color))

    def rule(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        color: tuple[float, float, float] = (0.0, 0.0, 0.0),
    ) -> None:
        self.rules.append(Rule(x1, y1, x2, y2, color))

    def page(self) -> Page:
        return Page(tuple(self.texts), tuple(self.rects), tuple(self.rules))
