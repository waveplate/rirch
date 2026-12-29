"""Width-aware Figlet headings for character-cell layouts."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional, Sequence

import pyfiglet

from .align import Align
from .cells import cell_len
from .measure import Measurement
from .style import Style
from .text import Text

DEFAULT_FONTS = {
    2: (
        "phm-minecraft",
        "phm-lcdmatrix",
        "phm-c64",
        "phm-cga",
        "phm-dos-square",
        "phm-vga-square",
    ),
    3: ("phm-shinonome", "phm-largetype", "future"),
    4: ("phm-dos", "phm-dosv", "phm-hdos", "phm-vga", "smblock"),
    6: ("phm-slanted",),
}
HEADING_SIZES = {"h1": 6, "h2": 4, "h3": 3, "h4": 2, "h5": 0, "h6": 0}


def _font_directories():
    paths = []
    if os.environ.get("FIGLET_FONT_DIR"):
        paths.append(Path(os.environ["FIGLET_FONT_DIR"]))
    paths.append(Path("/usr/share/figlet"))
    return tuple(str(path) for path in dict.fromkeys(paths))


@lru_cache(maxsize=128)
def _font(name, directories):
    """Cache read-only renderers; pyfiglet makes a fresh builder per render."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        return None
    candidates = [str(Path(directory) / name) for directory in directories]
    candidates.append(name)  # pyfiglet's packaged fonts
    for candidate in candidates:
        try:
            return pyfiglet.Figlet(font=candidate, width=1_000_000_000, justify="left")
        except (pyfiglet.FigletError, OSError, ValueError, UnicodeError):
            continue
    return None


def _render(font, text):
    # Keep blank rows inside the font's declared height, including the last row.
    return "\n".join(line.rstrip() or " " for line in font.renderText(text).splitlines())


def _width(art):
    return max((cell_len(line) for line in art.splitlines()), default=0)


def _wrap(font, text, width):
    """Wrap source words (or long words by glyph), never rows of Figlet art."""
    blocks = []
    for line in text.split("\n"):
        remaining = line.strip()
        if not remaining:
            blocks.append("")
        while remaining:
            whole = _render(font, remaining)
            if _width(whole) <= width:
                blocks.append(whole)
                break
            # Find the largest prefix that fits. Glyph widths never decrease.
            low, high = 0, len(remaining)
            while low < high:
                middle = (low + high + 1) // 2
                if _width(_render(font, remaining[:middle])) <= width:
                    low = middle
                else:
                    high = middle - 1
            if low == 0:
                return None
            split = remaining.rfind(" ", 0, low + 1)
            split = split if split > 0 else low
            blocks.append(_render(font, remaining[:split].rstrip()))
            remaining = remaining[split:].lstrip()
    return "\n".join(blocks)


class FigletHeading:
    """Render a heading at the largest preferred size that fits its container.

    ``overflow='shrink'`` tries each font in order, then smaller size groups.
    ``overflow='wrap'`` wraps with the preferred font, only trying another when
    glyphs cannot be represented or even one glyph cannot fit. Both modes fall
    back to the original Text, preserving characters unsupported by the fonts.
    """

    def __init__(
        self,
        text: Text,
        *,
        size: int = 6,
        fonts: Optional[Sequence[str]] = None,
        overflow: str = "shrink",
        style: Optional[Style] = None,
        justify: str = "left",
    ):
        self.text = text
        self.size = size
        self.fonts = tuple(fonts) if fonts else None
        self.overflow = overflow
        self.style = style
        self.justify = justify

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def render_text(self, width: int) -> Text:
        """Select and render a font for the actual available content width."""
        if self.size <= 0 or not self.text.plain.strip():
            return self.text
        groups = [
            height
            for height in sorted(DEFAULT_FONTS, reverse=True)
            if height <= self.size
        ]
        if not groups:
            return self.text
        names = list(self.fonts or DEFAULT_FONTS[groups[0]])
        for height in groups[1:]:
            names.extend(DEFAULT_FONTS[height])
        for name in dict.fromkeys(names):
            font = _font(name, _font_directories())
            if font is None:
                continue
            # pyfiglet silently drops unsupported characters. Preserve the text
            # by moving to another font (ultimately plain text) instead.
            if any(
                ord(char) not in font.Font.chars
                for char in self.text.plain
                if not char.isspace()
            ):
                continue
            try:
                if self.overflow == "wrap":
                    art = _wrap(font, self.text.plain, width)
                else:
                    art = _render(font, self.text.plain)
                if art is not None and art.strip() and _width(art) <= width:
                    return Text(
                        art, style=self.style or "", no_wrap=True, overflow="crop"
                    )
            except (pyfiglet.FigletError, ValueError):
                continue
        return self.text

    def __rich_console__(self, console, options):
        text = self.render_text(options.max_width)
        if text is self.text:
            yield text
        else:
            align = (
                self.justify if self.justify in {"left", "center", "right"} else "left"
            )
            yield Align(text, align=align)
