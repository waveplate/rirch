"""Images as colored character art, using the img2irc 2.x Python bindings."""

from __future__ import annotations

import base64
import re
import warnings
from io import BytesIO
from pathlib import Path
from typing import Any, Mapping, Optional, Union
from urllib.parse import unquote, unquote_to_bytes, urlsplit
from urllib.request import Request, urlopen

from .console import Console, ConsoleOptions, RenderResult
from .measure import Measurement
from .text import Text

__all__ = ["Image"]


class Image:
    """A Rich image renderable backed by img2irc's native Python API.

    Args:
        source: Image file path, HTTP(S)/file/data URL, or encoded image bytes.
        width: Maximum width in character cells; defaults to the available width.
        height: Optional height in character rows (otherwise preserve aspect ratio).
        options: Native img2irc Advanced options, such as font_size or blocks.
        alt: Fallback text on load/conversion errors. None propagates errors.
        svg: Rasterize SVG source with CairoSVG before converting to character art.

    Source bytes and the last conversion are cached for this instance. Conversion
    happens during rendering, never measurement. Rich handles both terminal and
    IRC output, including foreground and background colors.
    """

    def __init__(
        self,
        source: Union[str, Path, bytes],
        *,
        width: Optional[int] = None,
        height: Optional[int] = None,
        options: Optional[Mapping[str, Any]] = None,
        alt: Optional[str] = None,
        svg: bool = False,
    ) -> None:
        if width is not None and width < 1:
            raise ValueError("image width must be at least 1")
        if height is not None and height < 1:
            raise ValueError("image height must be at least 1")
        self.source = source
        self.width = width
        self.height = height
        self.options = dict(options or {})
        self.alt = alt
        self.svg = svg
        self._data: Optional[bytes] = None
        self._cached_width: Optional[int] = None
        self._cached_height: Optional[int] = None
        self._cached_text: Optional[Text] = None

    def __rich_measure__(
        self, console: Console, options: ConsoleOptions
    ) -> Measurement:
        width = min(self.width or options.max_width, options.max_width)
        return Measurement(1, max(1, width))

    def _read(self) -> bytes:
        if self._data is None:
            if isinstance(self.source, bytes):
                self._data = self.source
            elif isinstance(self.source, Path):
                self._data = self.source.read_bytes()
            else:
                parsed = urlsplit(self.source)
                if parsed.scheme in {"http", "https"}:
                    request = Request(
                        self.source, headers={"User-Agent": "Rich HTML renderer"}
                    )
                    with urlopen(request, timeout=30) as response:
                        if response.headers.get_content_type() == "text/html":
                            raise ValueError("expected an image, received an HTML page")
                        self._data = response.read()
                elif parsed.scheme == "data":
                    header, payload = self.source.split(",", 1)
                    data = unquote_to_bytes(payload)
                    self._data = (
                        base64.b64decode(data, validate=True)
                        if header.lower().endswith(";base64")
                        else data
                    )
                elif parsed.scheme == "file":
                    if parsed.netloc not in {"", "localhost"}:
                        raise ValueError("only local file URLs are supported")
                    self._data = Path(unquote(parsed.path)).read_bytes()
                elif not parsed.scheme:
                    self._data = Path(self.source).read_bytes()
                else:
                    raise ValueError(f"unsupported image URL scheme: {parsed.scheme}")
        return self._data

    def width_for_height(self, height: int, maximum: int) -> int:
        """Fit height-only raster images without stretching across the column."""
        try:
            from PIL import Image as PILImage

            with PILImage.open(BytesIO(self._read())) as image:
                width = round(height * 2 * image.width / image.height)
            return max(1, min(maximum, width))
        except (ImportError, OSError, ValueError):
            return maximum

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        width = max(1, min(self.width or options.max_width, options.max_width))
        if (
            self._cached_width != width
            or self._cached_height != self.height
            or self._cached_text is None
        ):
            try:
                try:
                    from img2irc import Advanced
                except ImportError as error:
                    raise ImportError(
                        "rich.image requires the img2irc 2.x Python wheel"
                    ) from error
                native_options = dict(self.options)
                if native_options.get("blocks") == "all":
                    from img2irc import glyph_groups

                    native_options["blocks"] = list(glyph_groups())
                data = self._read()
                if self.svg or re.search(rb"<(?:\w+:)?svg[\s>]", data[:1024]):
                    from cairosvg import svg2png

                    requested_height = self.height or native_options.get("height")
                    data = svg2png(
                        bytestring=data,
                        parent_width=width * 8,
                        parent_height=(
                            requested_height * 16 if requested_height else width * 4
                        ),
                        output_width=width * 8,
                        output_height=(
                            requested_height * 16 if requested_height else None
                        ),
                    )
                # Apply layout dimensions at the conversion boundary, in cells.
                # They must take precedence over native defaults and user options.
                layout = {"width": width, "render": "ansi24"}
                if self.height is not None:
                    layout["height"] = self.height
                output = Advanced(native_options, include_preview=False).generate(
                    data, **layout
                )
                # Parse into styled spans so Rich can lay out/crop the image and
                # export it to IRC, ANSI, plain text, etc. No external executable.
                text = Text.from_ansi(
                    output.content.rstrip("\r\n"), no_wrap=True, overflow="crop"
                )
                # Some native glyph modes round tiny images to whole tiles.
                # Keep explicit HTML heights from adding extra table rows.
                if self.height is not None:
                    text = Text("\n", no_wrap=True, overflow="crop").join(
                        text.split("\n")[: self.height]
                    )
            except (ImportError, OSError, ValueError, RuntimeError) as error:
                if self.alt is None:
                    raise
                warnings.warn(
                    f"Unable to render image: {error}", RuntimeWarning, stacklevel=2
                )
                text = Text(self.alt, overflow="fold")
            self._cached_width, self._cached_height, self._cached_text = (
                width,
                self.height,
                text,
            )
        yield self._cached_text
