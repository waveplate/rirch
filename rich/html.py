"""Basic HTML/CSS layout in character cells, with the fork's IRC export.

    from rich.html import HTML, html_to_irc
    irc = html_to_irc(source, width=120)

``HTML(source)`` is also a normal Rich renderable. Images use img2irc's Python API.
See HTML.md in the fork for the supported HTML/CSS subset and CLI usage.
"""

from __future__ import annotations

import argparse
import re
import sys
import warnings
from copy import deepcopy
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

import cssselect2
import html5lib
import tinycss2
from tinycss2.color3 import parse_color

from . import box
from .align import Align
from .color import Color
from .cells import cell_len
from .console import Console, ConsoleOptions, Group, RenderResult
from .image import Image
from .figlet import FigletHeading, HEADING_SIZES
from .measure import Measurement
from .padding import Padding
from .panel import Panel
from .rule import Rule
from .segment import Segment
from .style import Style
from .table import Table
from .text import Text

__all__ = ["HTML", "html_to_irc"]

_BLOCKS = set(
    "html body div section article aside main header footer nav address "
    "p h1 h2 h3 h4 h5 h6 center blockquote pre ul ol li dl dt dd figure "
    "figcaption table tr td th thead tbody tfoot caption hr details summary".split()
)
_HIDDEN = {"head", "title", "style", "script", "link", "meta", "template", "option"}
_INHERITED = {
    "color",
    "font-weight",
    "font-style",
    "text-decoration",
    "text-align",
    "white-space",
    "text-transform",
    "visibility",
    "figlet-size",
    "figlet-font",
    "figlet-overflow",
}
_SPACE = re.compile(r"[ \t\r\n\f]+")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_SVG = "{http://www.w3.org/2000/svg}svg"


def _svg_source(element, css) -> bytes:
    """Keep SVG coordinates separate from the surrounding character-cell layout."""
    svg = deepcopy(element)
    svg.tail = None
    # ElementTree writes namespace declarations from the qualified element names.
    # html5lib also preserves explicit xmlns attributes; don't duplicate those.
    for child in svg.iter():
        for name in list(child.attrib):
            if name == "xmlns" or name.startswith("{http://www.w3.org/2000/xmlns/}"):
                del child.attrib[name]
    viewbox = re.split(r"[\s,]+", svg.get("viewBox", "").strip())
    if len(viewbox) == 4:
        width, height = viewbox[2:]
    else:
        width, height = svg.get("width", "300"), svg.get("height", "150")
    for name, value, default in (("width", width, "300"), ("height", height, "150")):
        svg.set(
            name,
            value if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:px)?", value) else default,
        )
    # CSS width/height size the Rich box, rather than the SVG coordinate system.
    svg.set(
        "style",
        ";".join(
            f"{name}:{value}{' !important' if important else ''}"
            for name, value, important in _declarations(svg.get("style", ""))
            if name not in {"width", "height"}
        ),
    )
    svg.set("color", css.get("color", "black"))
    return ElementTree.tostring(svg, encoding="utf-8")


def _length(value: str, available: int, vertical: bool = False) -> Optional[int]:
    """Use character cells; conventional CSS pixels map to 8x16 cells."""
    match = re.fullmatch(
        r"([0-9]+(?:\.[0-9]+)?|\.[0-9]+)(%|px|ch|em|rem)?", value.strip().lower()
    )
    if not match:
        return None
    number, unit = float(match[1]), match[2]
    if unit == "%":
        number *= available / 100
    elif unit == "px":
        number /= 16 if vertical else 8
    return max(0, round(number))


def _declarations(source):
    for decl in tinycss2.parse_declaration_list(
        source, skip_comments=True, skip_whitespace=True
    ):
        if decl.type != "declaration":
            continue
        name = decl.name if decl.name.startswith("--") else decl.lower_name
        value = tinycss2.serialize(decl.value).strip()
        yield name, value, decl.important


def _resolve_vars(value, variables, resolving=()):
    """Substitute inherited custom properties, including fallbacks and cycles."""
    parts = []
    for token in tinycss2.parse_component_value_list(value):
        if token.type == "function":
            if token.lower_name == "var":
                arguments = token.arguments
                comma = next(
                    (
                        i
                        for i, arg in enumerate(arguments)
                        if arg.type == "literal" and arg.value == ","
                    ),
                    len(arguments),
                )
                name = tinycss2.serialize(arguments[:comma]).strip()
                result = None
                if name in variables and name not in resolving and len(resolving) < 32:
                    result = _resolve_vars(
                        variables[name], variables, (*resolving, name)
                    )
                if result is None and comma < len(arguments):
                    result = _resolve_vars(
                        tinycss2.serialize(arguments[comma + 1 :]), variables, resolving
                    )
                if result is None:
                    return None
                parts.append(result)
            else:
                result = _resolve_vars(
                    tinycss2.serialize(token.arguments), variables, resolving
                )
                if result is None:
                    return None
                parts.append(f"{token.name}({result})")
        else:
            parts.append(tinycss2.serialize([token]))
    return "".join(parts).strip()


def _expand_declaration(name, value):
    """Expand supported shorthands after var() substitution."""
    if name in {"margin", "padding"}:
        parts = value.split()
        if not 1 <= len(parts) <= 4:
            return
        top = parts[0]
        right = parts[1] if len(parts) > 1 else top
        bottom = parts[2] if len(parts) > 2 else top
        left = parts[3] if len(parts) > 3 else right
        for side, part in zip(
            ("top", "right", "bottom", "left"), (top, right, bottom, left)
        ):
            yield f"{name}-{side}", part
    elif name == "gap":
        parts = value.split()
        if 1 <= len(parts) <= 2:
            yield "row-gap", parts[0]
            yield "column-gap", parts[-1]
    elif name == "columns":
        for part in value.split():
            if part.isdigit():
                yield "column-count", part
            elif _length(part, 0) is not None:
                yield "column-width", part
    elif name == "font":
        # Family and pixel size don't change IRC glyphs; weight and italics do.
        yield "font-weight", "normal"
        yield "font-style", "normal"
        for token in tinycss2.parse_component_value_list(value):
            if token.type in {"dimension", "percentage", "function"}:
                break
            part = tinycss2.serialize([token]).lower()
            if part in {"italic", "oblique"}:
                yield "font-style", part
            elif part in {"bold", "bolder", "lighter"} or (
                part.isdigit() and 100 <= int(part) <= 900
            ):
                yield "font-weight", part
    elif name == "background":
        yield name, value
        color = _background_color(value)
        if color:
            yield "background-color", color
    else:
        yield name, value


def _background_color(value):
    """Approximate a layered/gradient background with its first opaque color."""
    for token in tinycss2.parse_component_value_list(value):
        parsed = parse_color(token)
        if parsed is not None and not isinstance(parsed, str) and parsed.alpha == 1:
            return tinycss2.serialize([token])
        if token.type == "function" and "gradient" in token.lower_name:
            color = _background_color(tinycss2.serialize(token.arguments))
            if color:
                return color
    return None


def _media_matches(query, width):
    """Screen/all media with simple min-width and max-width conditions."""
    for part in query.lower().split(","):
        conditions = re.findall(r"\(\s*(min|max)-width\s*:\s*([^()]+)\)", part)
        rest = re.sub(r"\(\s*(?:min|max)-width\s*:\s*[^()]+\)", "", part)
        if any(word not in {"only", "all", "screen", "and"} for word in rest.split()):
            continue
        if all(
            (limit := _length(value, width)) is not None
            and (width >= limit if kind == "min" else width <= limit)
            for kind, value in conditions
        ):
            return True
    return False


def _style_rules(rules, width):
    for rule in rules:
        if rule.type == "qualified-rule":
            yield rule
        elif (
            rule.type == "at-rule"
            and rule.lower_at_keyword == "media"
            and rule.content is not None
            and width is not None
        ):
            if _media_matches(tinycss2.serialize(rule.prelude), width):
                yield from _style_rules(
                    tinycss2.parse_rule_list(
                        rule.content, skip_comments=True, skip_whitespace=True
                    ),
                    width,
                )


def _color(value: str) -> Optional[Color]:
    parsed = parse_color(value)
    if parsed is None or isinstance(parsed, str) or parsed.alpha == 0:
        return None
    return Color.from_rgb(
        *(max(0, min(255, round(component * 255))) for component in parsed[:3])
    )


def _style(css: Dict[str, str]) -> Style:
    weight = css.get("font-weight", "normal")
    decoration = css.get("text-decoration", "")
    return Style(
        color=_color(css.get("color", "")),
        bgcolor=_color(css.get("background-color", css.get("background", ""))),
        bold=weight in {"bold", "bolder"} or (weight.isdigit() and int(weight) >= 600),
        italic=css.get("font-style") in {"italic", "oblique"},
        underline="underline" in decoration,
    )


def _justify(css):
    value = css.get("text-align", "left")
    return (
        "full"
        if value == "justify"
        else value if value in {"left", "center", "right"} else "left"
    )


def _grid_tracks(value):
    """Parse simple grid columns: lengths, percentages, fr, auto and repeat(n, ...)."""
    # Use minmax's preferred track size. Minimums are deliberately allowed to
    # shrink so a browser's pixel minimum cannot overflow a narrow IRC column.
    value = re.sub(r"minmax\(\s*[^(),]+,\s*([^(),]+)\)", r"\1", value.strip().lower())

    def expand(match):
        count = int(match[1])
        if not 1 <= count <= 256:
            return "unsupported"
        return " ".join([match[2]] * count)

    expanded = re.sub(r"repeat\(\s*(\d+)\s*,\s*([^()]*)\)", expand, value)
    tracks = expanded.split()
    if not tracks or any(
        track != "auto"
        and not re.fullmatch(
            r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:fr|%|px|ch|em|rem)?", track
        )
        for track in tracks
    ):
        return None
    return tracks


def _border(css, element) -> bool:
    if "border" in css:
        value = css["border"].lower().split()
        return bool(value) and not set(value).intersection(
            {"0", "0px", "none", "hidden"}
        )
    if "border-style" in css:
        return css["border-style"] not in {"none", "hidden"}
    return element.get("border", "0") not in {"", "0"}


def _background_url(css):
    for token in tinycss2.parse_component_value_list(
        css.get("background-image", css.get("background", ""))
    ):
        if token.type == "url":
            return token.value
        if token.type == "function" and token.lower_name == "url":
            return tinycss2.serialize(token.arguments).strip().strip("\"'")
    return None


def _bar_series(document, children):
    """Recognize simple CSS charts made from empty percentage-height boxes."""
    series = []
    for child in children:
        nodes = [
            node
            for node in child
            if isinstance(node.tag, str)
            and document.styles[node].get("display") != "none"
        ]
        fills = [
            node
            for node in nodes
            if not len(node)
            and not (node.text or "").strip()
            and document.styles[node].get("height", "").endswith("%")
            and document.styles[node].get("background-color")
        ]
        if len(fills) != 1:
            return None
        fill = fills[0]
        try:
            fraction = min(1, max(0, float(document.styles[fill]["height"][:-1]) / 100))
        except ValueError:
            return None
        label = " ".join(
            "".join(node.itertext()).strip()
            for node in nodes
            if node is not fill
            and document.styles[node].get("visibility") not in {"hidden", "collapse"}
        ).strip()
        series.append(
            (fraction, label, _color(document.styles[fill]["background-color"]))
        )
    return series or None


class HTML:
    """Render an HTML document or fragment using Rich's character-cell layout.

    Args:
        markup: HTML source (not a filename or URL).
        css: Additional stylesheet, applied after embedded style elements.
        base_url: Document URL or local filename used to resolve relative images.
        image_options: Options passed to img2irc for images and inline SVG graphics.
        load_stylesheets: Load linked screen/all stylesheets relative to base_url.

    Supports nested tables, block and inline formatting, simple flex rows and grids.
    Width comes from the containing Console or table cell. Images use alt text
    if loading or conversion fails (and emit a warning).
    """

    def __init__(
        self,
        markup: str,
        *,
        css: str = "",
        base_url: Optional[str] = None,
        image_options: Optional[dict] = None,
        load_stylesheets: bool = True,
    ) -> None:
        if base_url is None:
            base_url = Path.cwd().as_uri() + "/"
        elif not urlsplit(str(base_url)).scheme:
            path = Path(base_url).resolve()
            base_url = path.as_uri() + ("/" if path.is_dir() else "")
        self.base_url = str(base_url)
        self.image_options = {"blocks": "all", **(image_options or {})}
        self.images = {}
        self.background_images = {}
        self.root = html5lib.parse(
            markup, treebuilder="etree", namespaceHTMLElements=False
        )
        base = self.root.find(".//base[@href]")
        if base is not None:
            self.base_url = urljoin(self.base_url, base.get("href"))
        self.styles = {}
        sheets = []
        loaded_sheets = {}
        for element in self.root.iter():
            if element.tag == "style":
                sheets.append(element.text or "")
            elif (
                load_stylesheets
                and element.tag == "link"
                and "stylesheet" in element.get("rel", "").lower().split()
                and element.get("href")
                and element.get("media", "all").strip().lower() in {"", "all", "screen"}
                and "disabled" not in element.attrib
            ):
                url = urljoin(self.base_url, element.get("href"))
                if url not in loaded_sheets:
                    try:
                        request = Request(
                            url, headers={"User-Agent": "Rich HTML renderer"}
                        )
                        with urlopen(request, timeout=15) as response:
                            if response.headers.get_content_type() == "text/html":
                                raise ValueError("expected CSS, received an HTML page")
                            loaded_sheets[url] = response.read().decode(
                                response.headers.get_content_charset() or "utf-8",
                                errors="replace",
                            )
                    except (OSError, ValueError) as error:
                        warnings.warn(
                            f"Unable to load stylesheet {url}: {error}", RuntimeWarning
                        )
                        loaded_sheets[url] = ""
                sheets.append(loaded_sheets[url])
        sheets.append(css)
        self._rules = []
        for sheet in sheets:
            self._rules.extend(
                tinycss2.parse_stylesheet(
                    sheet, skip_comments=True, skip_whitespace=True
                )
            )
        self._viewport_width = None
        self._compute_styles(None)

    def _compute_styles(self, width):
        matcher = cssselect2.Matcher()
        for rule in _style_rules(self._rules, width):
            try:
                selectors = cssselect2.compile_selector_list(rule.prelude)
            except cssselect2.SelectorError:
                continue
            declarations = list(_declarations(rule.content))
            for selector in selectors:
                if selector.pseudo_element is None:
                    matcher.add_selector(selector, declarations)

        for wrapper in cssselect2.ElementWrapper.from_html_root(
            self.root
        ).iter_subtree():
            element = wrapper.etree_element
            parent = (
                self.styles.get(wrapper.parent.etree_element, {})
                if wrapper.parent
                else {}
            )
            computed = {
                name: value
                for name, value in parent.items()
                if name in _INHERITED or name.startswith("--")
            }
            tag = element.tag
            computed["display"] = "block" if tag in _BLOCKS else "inline"
            if tag in _HIDDEN or "hidden" in element.attrib:
                computed["display"] = "none"
            if tag == "input" and element.get("type", "text").lower() == "hidden":
                computed["display"] = "none"
            if tag == "table":
                computed["display"] = "table"
                # Legacy <center> centers the table box, not every cell in it.
                computed["text-align"] = "left"
            if tag in {"td", "th"}:
                ancestor = wrapper.parent
                while ancestor is not None and ancestor.etree_element.tag != "table":
                    ancestor = ancestor.parent
                if ancestor is not None and ancestor.etree_element.get("cellpadding"):
                    for side in ("top", "right", "bottom", "left"):
                        computed[f"padding-{side}"] = (
                            ancestor.etree_element.get("cellpadding") + "px"
                        )
            if tag in {"b", "strong", "th", "h1", "h2", "h3", "h4", "h5", "h6"}:
                computed["font-weight"] = "bold"
            if tag in {"i", "em", "cite", "address"}:
                computed["font-style"] = "italic"
            if tag in {"u", "a"}:
                computed["text-decoration"] = "underline"
            if tag == "center":
                computed["text-align"] = "center"
            if tag == "pre":
                computed["white-space"] = "pre-wrap"
            if tag in {"p", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol"}:
                computed["margin-bottom"] = "1"
            if tag in {"blockquote", "dd"}:
                computed["margin-left"] = "2"
            for attr, name in (
                ("width", "width"),
                ("height", "height"),
                ("align", "text-align"),
                ("valign", "vertical-align"),
                ("bgcolor", "background-color"),
                ("color", "color"),
            ):
                if element.get(attr):
                    value = element.get(attr)
                    # Numeric HTML dimensions are pixels, not terminal cells.
                    if attr in {"width", "height"} and re.fullmatch(
                        r"[0-9]+(?:\.[0-9]+)?", value
                    ):
                        value += "px"
                    computed[name] = value

            # Cascade by importance, specificity, source order, declaration order.
            matched = []
            for specificity, order, pseudo, declarations in matcher.match(wrapper):
                matched.extend(
                    ((important, (0,) + specificity, order, index), name, value)
                    for index, (name, value, important) in enumerate(declarations)
                )
            for index, (name, value, important) in enumerate(
                _declarations(element.get("style", ""))
            ):
                rank = (important, (1, 0, 0, 0), 0, index)
                matched.append((rank, name, value))
            variables = {
                name: value for name, value in computed.items() if name.startswith("--")
            }
            for rank, name, value in sorted(matched):
                if name.startswith("--"):
                    if value in {"inherit", "unset"}:
                        if name in parent:
                            variables[name] = parent[name]
                    elif value == "initial":
                        variables.pop(name, None)
                    else:
                        variables[name] = value
            for name, value in variables.items():
                resolved = _resolve_vars(value, variables, (name,))
                if resolved is not None:
                    computed[name] = resolved
                else:
                    computed.pop(name, None)
            winners = {}
            for rank, name, value in matched:
                if name.startswith("--"):
                    continue
                value = _resolve_vars(value, variables)
                if value is None:
                    continue
                for expanded, part in _expand_declaration(name, value):
                    if expanded not in winners or rank >= winners[expanded][0]:
                        winners[expanded] = (rank, part)
            for name, (_, value) in winners.items():
                if value == "inherit" or (value == "unset" and name in _INHERITED):
                    if name in parent:
                        computed[name] = parent[name]
                    else:
                        computed.pop(name, None)
                elif value in {"initial", "unset"}:
                    computed.pop(name, None)
                else:
                    computed[name] = value
            # Composite translucent fills against an explicit ancestor backdrop.
            backdrop = parent.get("_canvas-color", "")
            background = computed.get(
                "background-color", computed.get("background", "")
            )
            parsed, behind = parse_color(background), parse_color(backdrop)
            if parsed is not None and not isinstance(parsed, str) and parsed.alpha:
                if (
                    parsed.alpha < 1
                    and behind is not None
                    and not isinstance(behind, str)
                ):
                    rgb = [
                        round((front * parsed.alpha + back * (1 - parsed.alpha)) * 255)
                        for front, back in zip(parsed[:3], behind[:3])
                    ]
                    background = "#" + "".join(
                        f"{max(0, min(255, channel)):02x}" for channel in rgb
                    )
                    computed["background-color"] = background
                backdrop = background
            if backdrop:
                computed["_canvas-color"] = backdrop
            self.styles[element] = computed

    def __rich_measure__(
        self, console: Console, options: ConsoleOptions
    ) -> Measurement:
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(
        self, console: Console, options: ConsoleOptions
    ) -> RenderResult:
        if self._viewport_width != options.max_width:
            self._compute_styles(options.max_width)
            self._viewport_width = options.max_width
        yield _Block(self, self.root)

    def _append(self, text: Text, value: str, css) -> None:
        value = _CONTROL.sub("", value)
        transform = css.get("text-transform")
        if transform == "uppercase":
            value = value.upper()
        elif transform == "lowercase":
            value = value.lower()
        elif transform == "capitalize":
            value = value.title()
        if css.get("visibility") in {"hidden", "collapse"}:
            value = "".join(char if char.isspace() else " " for char in value)
        if css.get("white-space") not in {"pre", "pre-wrap"}:
            value = _SPACE.sub(" ", value)
            if not text.plain or text.plain.endswith((" ", "\n")):
                value = value.lstrip(" ")
        text.append(value, _style(css))

    def _flow_items(self, element):
        """Flatten inline wrappers while retaining images and block boundaries."""
        css = self.styles[element]
        yield element.text or "", css
        for child in element:
            display = self.styles.get(child, {}).get("display", "none")
            if display != "none":
                if child.tag == "select":
                    yield self._select_text(child), self.styles[child]
                elif child.tag == "input":
                    value = child.get("value") or child.get("placeholder") or " " * 12
                    yield "[" + value + "]", {
                        **self.styles[child],
                        "white-space": "pre",
                    }
                elif display == "inline" and child.tag not in {"img", "br", _SVG}:
                    child_css = self.styles[child]
                    left = sum(
                        _length(child_css.get(f"{kind}-left", "0"), 0) or 0
                        for kind in ("margin", "padding")
                    )
                    right = sum(
                        _length(child_css.get(f"{kind}-right", "0"), 0) or 0
                        for kind in ("margin", "padding")
                    )
                    yield " " * left, css
                    yield from self._flow_items(child)
                    yield " " * right, css
                else:
                    yield child
            yield child.tail or "", css

    def _flow(self, element):
        css = self.styles[element]
        text = Text(justify=_justify(css), overflow="fold")
        for item in self._flow_items(element):
            if isinstance(item, tuple):
                value, item_css = item
                self._append(text, value, item_css)
            elif item.tag == "br":
                text.append("\n")
            else:
                if text.plain.strip() or "\n" in text.plain:
                    text.rstrip()
                    yield text
                text = Text(justify=_justify(css), overflow="fold")
                yield _Block(self, item)
        if text.plain.strip() or "\n" in text.plain:
            text.rstrip()
            yield text

    def _select_text(self, element):
        options = [
            option
            for option in element.iter("option")
            if "disabled" not in option.attrib
        ]
        selected = [option for option in options if "selected" in option.attrib]
        if "multiple" not in element.attrib:
            selected = selected[-1:] or options[:1]
        return (
            "["
            + ", ".join(
                _SPACE.sub(" ", "".join(option.itertext())).strip()
                for option in selected
            )
            + " ▼]"
        )

    def _table(self, element):
        rows = []

        def collect(parent):
            for child in parent:
                if self.styles.get(child, {}).get("display") == "none":
                    continue
                if child.tag == "tr":
                    rows.append(child)
                elif child.tag in {"thead", "tbody", "tfoot"}:
                    collect(child)

        collect(element)
        for caption in element.findall("caption"):
            yield _Block(self, caption)
        if rows:
            yield _HTMLTable(self, element, rows)

    def _preferred_width(self, element, available):
        """Estimate content width without rendering or downloading images."""
        css = self.styles[element]
        requested = _length(css.get("width", ""), available)
        if requested is not None:
            return max(1, requested)
        if element.tag in {"table", "img", _SVG} or css.get("display") in {
            "grid",
            "flex",
        }:
            return available
        preferred = 1
        for item in self._flow(element):
            if isinstance(item, Text):
                preferred = max(
                    preferred,
                    max(
                        (cell_len(line) for line in item.plain.splitlines()), default=0
                    ),
                )
            elif isinstance(item, _Block):
                preferred = max(
                    preferred, self._preferred_width(item.element, available)
                )
        spacing = sum(
            _length(css.get(f"{kind}-{side}", "0"), available) or 0
            for kind in ("padding", "margin")
            for side in ("left", "right")
        )
        return min(available, preferred + spacing)


class _Block:
    def __init__(self, document, element, *, allocated=False):
        self.document, self.element, self.allocated = document, element, allocated

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(self, console, options):
        doc, element = self.document, self.element
        css = doc.styles[element]
        display = css.get("display")
        if display == "none":
            return
        if element.tag in {"img", _SVG} and any(
            _length(css.get(dimension, ""), options.max_width) == 0
            for dimension in ("width", "height")
        ):
            return
        width = max(1, options.max_width)
        if not self.allocated:
            requested = _length(css.get("width", ""), width)
            if requested is not None:
                width = max(1, min(width, requested))
        maximum = _length(css.get("max-width", ""), options.max_width)
        if maximum is not None:
            width = max(1, min(width, maximum))
        margin = self._spacing("margin", width)
        width = max(1, width - margin[1] - margin[3])
        padding = self._spacing("padding", width)
        bordered = (
            display != "table"
            and width >= 3
            and element.tag not in {"td", "th"}
            and _border(css, element)
        )
        content_width = max(1, width - padding[1] - padding[3] - (2 if bordered else 0))

        if element.tag == _SVG:
            height = _length(css.get("height", ""), content_width, vertical=True)
            if element not in doc.images:
                title = element.find("{http://www.w3.org/2000/svg}title")
                alt = element.get("aria-label") or (
                    "".join(title.itertext()) if title is not None else "[SVG graphic]"
                )
                doc.images[element] = Image(
                    _svg_source(element, css),
                    svg=True,
                    width=content_width,
                    height=height or None,
                    options=doc.image_options,
                    alt=_CONTROL.sub("", alt),
                )
            content = doc.images[element]
            content.width = content_width
            content.height = height or None
        elif element.tag == "img":
            height = _length(css.get("height", ""), content_width, vertical=True)
            if element not in doc.images:
                source = element.get("src", "").strip()
                doc.images[element] = (
                    Image(
                        urljoin(doc.base_url, source),
                        width=content_width,
                        height=height or None,
                        options=doc.image_options,
                        alt=_CONTROL.sub("", element.get("alt", "[image]")),
                    )
                    if source
                    else Text(element.get("alt", "[image]"))
                )
            content = doc.images[element]
            if isinstance(content, Image):
                content.width = content_width
                content.height = height or None
                if height and _length(css.get("width", ""), content_width) is None:
                    content.width = content.width_for_height(height, content_width)
        elif (
            not len(element)
            and not (element.text or "").strip()
            and (background := _background_url(css))
        ):
            source = urljoin(doc.base_url, background)
            height = (
                _length(css.get("height", ""), content_width, vertical=True) or None
            )
            key = (source, content_width, height)
            if key not in doc.background_images:
                doc.background_images[key] = Image(
                    source,
                    width=content_width,
                    height=height,
                    options=doc.image_options,
                    alt="",
                )
            content = doc.background_images[key]
        elif element.tag == "select":
            content = Text(doc._select_text(element), style=_style(css))
        elif display == "table":
            content = Group(*doc._table(element))
        elif display == "flex" and css.get("flex-direction", "row") == "row":
            children = [
                child
                for child in element
                if isinstance(child.tag, str)
                and doc.styles[child].get("display") != "none"
            ]
            gap = _length(css.get("column-gap", "2"), content_width) or 0
            content = (
                _Grid(
                    doc,
                    [children],
                    gap=gap,
                    align=css.get("align-items", "start"),
                    justify=css.get("justify-content", ""),
                )
                if children
                else Text("")
            )
        elif display == "flex" and css.get("flex-direction") == "column":
            gap = _length(css.get("row-gap", "0"), content_width, vertical=True) or 0
            items = list(doc._flow(element))
            content = Group(
                *(
                    Padding(item, (0, 0, gap if index < len(items) - 1 else 0, 0))
                    for index, item in enumerate(items)
                )
            )
        elif display == "grid" and (
            tracks := _grid_tracks(css.get("grid-template-columns", ""))
        ):
            children = [
                child
                for child in element
                if isinstance(child.tag, str)
                and doc.styles[child].get("display") != "none"
            ]
            gap = _length(css.get("column-gap", "2"), content_width) or 0
            row_gap = (
                _length(
                    css.get("row-gap", "0"),
                    content_width,
                    vertical=True,
                )
                or 0
            )
            if series := _bar_series(doc, children):
                height = (
                    _length(css.get("height", "110px"), content_width, vertical=True)
                    or 1
                )
                content = _BarChart(series, height, gap)
            else:
                groups, pending = [], []

                def flush():
                    if pending:
                        rows = [
                            pending[start : start + len(tracks)]
                            for start in range(0, len(pending), len(tracks))
                        ]
                        groups.append(
                            _Grid(
                                doc,
                                rows,
                                gap=gap,
                                tracks=tracks,
                                row_gap=row_gap,
                                align=css.get("align-items", "start"),
                            )
                        )
                        pending.clear()

                for child in children:
                    placement = doc.styles[child].get("grid-column", "")
                    if (
                        re.fullmatch(r"1\s*/\s*-1", placement)
                        or placement == f"span {len(tracks)}"
                    ):
                        flush()
                        groups.append(_Block(doc, child, allocated=True))
                    else:
                        pending.append(child)
                flush()
                content = Group(
                    *(
                        Padding(
                            group, (0, 0, row_gap if index < len(groups) - 1 else 0, 0)
                        )
                        for index, group in enumerate(groups)
                    )
                )
        elif (
            css.get("column-count", "1").isdigit()
            and int(css.get("column-count", "1")) > 1
            or css.get("column-width")
        ):
            content = _Columns(doc, element)
        elif element.tag in HEADING_SIZES:
            size_value = css.get("figlet-size", str(HEADING_SIZES[element.tag]))
            size = (
                int(size_value) if size_value.isdigit() else HEADING_SIZES[element.tag]
            )
            font_value = css.get("figlet-font", "auto")
            if font_value == "none":
                size = 0
            fonts = (
                None
                if font_value in {"auto", "none"}
                else [
                    name.strip().strip("\"'")
                    for name in font_value.split(",")
                    if name.strip()
                ]
            )
            content = Group(
                *(
                    (
                        FigletHeading(
                            item,
                            size=size,
                            fonts=fonts,
                            overflow=css.get("figlet-overflow", "shrink"),
                            style=_style(css),
                            justify=_justify(css),
                        )
                        if isinstance(item, Text)
                        else item
                    )
                    for item in doc._flow(element)
                )
            )
        elif element.tag == "hr":
            content = Rule(style=_style(css))
        elif element.tag in {"ul", "ol"}:
            items = []
            try:
                start = int(element.get("start", "1"))
            except ValueError:
                start = 1
            for index, child in enumerate(c for c in element if c.tag == "li"):
                if doc.styles[child].get("display") == "none":
                    continue
                bullet = f"{start + index}." if element.tag == "ol" else "•"
                item = Table.grid(padding=(0, 1))
                item.add_column(width=len(bullet), no_wrap=True)
                item.add_column(ratio=1)
                item.add_row(Text(bullet, style=_style(css)), _Block(doc, child))
                items.append(item)
            content = Group(*items)
        else:
            content = Group(*doc._flow(element))
        if css.get("text-align", "left") in {"center", "right"}:
            content = Align(content, align=_justify(css), width=content_width)
        min_height = _length(
            css.get("height", css.get("min-height", "")), content_width, vertical=True
        )
        if min_height and element.tag not in {"img", _SVG}:
            content = Align(content, height=min_height, vertical="top")
        content = Padding(content, padding, style=_style(css), expand=True)
        if bordered:
            border_color = _color(css.get("border-color", ""))
            content = Panel(
                content,
                box=box.SQUARE,
                padding=0,
                border_style=Style(color=border_color),
                style=_style(css),
            )
        if margin != (0, 0, 0, 0):
            content = Padding(content, margin, expand=True)
        render_width = min(options.max_width, width + margin[1] + margin[3])
        yield from console.render(content, options.update(width=max(1, render_width)))

    def _spacing(self, name, width):
        css = self.document.styles[self.element]
        values = tuple(
            _length(css.get(f"{name}-{side}", "0"), width, vertical=index % 2 == 0) or 0
            for index, side in enumerate(("top", "right", "bottom", "left"))
        )
        # Leave at least one content cell, even at very narrow widths.
        top, right, bottom, left = values
        left = min(left, max(0, (width - 1) // 2))
        right = min(right, max(0, width - left - 1))
        return top, right, bottom, left


class _HTMLTable:
    """Content-sized HTML columns with shared widths and spanning cells."""

    def __init__(self, document, element, rows):
        self.document, self.element, self.rows = document, element, rows

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(self, console, options):
        doc = self.document
        placements = []
        count = 0
        for row in self.rows:
            cells, column = [], 0
            for cell in row:
                if (
                    cell.tag not in {"td", "th"}
                    or doc.styles[cell].get("display") == "none"
                ):
                    continue
                try:
                    span = max(1, min(256, int(cell.get("colspan", "1"))))
                except ValueError:
                    span = 1
                cells.append((cell, column, span))
                column += span
            count = max(count, column)
            placements.append((row, cells))
        if not count:
            return
        bordered = _border(doc.styles[self.element], self.element)
        inner = max(1, options.max_width - (2 if bordered else 0))
        gap = _length(self.element.get("cellspacing", "2") + "px", inner) or 0
        available = inner - gap * (count - 1)
        if available < count:
            for _, cells in placements:
                for cell, _, _ in cells:
                    yield _Block(doc, cell, allocated=True)
            return
        preferred = [1] * count
        fixed = [None] * count
        for _, cells in placements:
            for cell, column, span in cells:
                if span == 1:
                    preferred[column] = max(
                        preferred[column], doc._preferred_width(cell, available)
                    )
                    requested = _length(doc.styles[cell].get("width", ""), available)
                    if requested is not None:
                        fixed[column] = max(fixed[column] or 0, max(1, requested))
        widths = [
            min(available, size if size is not None else preferred[i])
            for i, size in enumerate(fixed)
        ]
        # A spanning heading may need more room than its constituent columns.
        for _, cells in placements:
            for cell, column, span in cells:
                if span > 1:
                    desired = doc._preferred_width(cell, available)
                    shortage = (
                        desired - sum(widths[column : column + span]) - gap * (span - 1)
                    )
                    if shortage > 0:
                        widths[column + span - 1] += shortage
        while sum(widths) > available:
            candidates = [
                i for i, width in enumerate(widths) if width > 1 and fixed[i] is None
            ]
            if not candidates:
                candidates = [i for i, width in enumerate(widths) if width > 1]
            widths[max(candidates, key=lambda i: widths[i])] -= 1
        if sum(widths) < available:
            candidates = [i for i in range(count) if fixed[i] is None] or list(
                range(count)
            )
            widths[max(candidates, key=lambda i: preferred[i])] += available - sum(
                widths
            )

        rendered_rows = []
        for row, cells in placements:
            row_css = doc.styles[row]
            if not cells:
                height = _length(row_css.get("height", "0"), inner, vertical=True) or 0
                if row_css.get("height") and row_css["height"] not in {
                    "0",
                    "0px",
                    "auto",
                }:
                    height = max(1, height)
                if height:
                    rendered_rows.append(
                        Align(
                            Text(""),
                            height=height,
                            vertical="top",
                            style=_style(row_css),
                        )
                    )
                continue
            table = Table.grid(padding=0, expand=True)
            contents = []
            for cell, column, span in cells:
                cell_width = sum(widths[column : column + span]) + gap * (span - 1)
                trailing = gap if column + span < count else 0
                table.add_column(width=cell_width + trailing)
                content = _Block(doc, cell, allocated=True)
                if trailing:
                    content = Padding(content, (0, trailing, 0, 0))
                vertical = doc.styles[cell].get("vertical-align", "top")
                contents.append(
                    Align(
                        content,
                        vertical=(
                            vertical
                            if vertical in {"top", "middle", "bottom"}
                            else "top"
                        ),
                    )
                )
            used = cells[-1][1] + cells[-1][2]
            if used < count:
                table.add_column(width=sum(widths[used:]) + gap * (count - used - 1))
                contents.append(Text(""))
            table.add_row(*contents)
            rendered_rows.append(Padding(table, 0, style=_style(row_css)))
        content = Group(*rendered_rows)
        if bordered:
            content = Panel(content, box=box.SQUARE, padding=0)
        yield content


class _BarChart:
    """Render percentage-height CSS bars on the available character grid."""

    def __init__(self, series, height, gap):
        self.series, self.height, self.gap = series, height, gap

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(self, console, options):
        series, gap = self.series, self.gap
        # Collapse neighboring bars only when a cell per bar cannot fit.
        if len(series) > options.max_width:
            count = options.max_width
            series = [
                (max(item[0] for item in series[start:stop]), "", series[start][2])
                for index in range(count)
                for start, stop in [
                    (index * len(series) // count, (index + 1) * len(series) // count)
                ]
            ]
        count = len(series)
        if count > 1:
            gap = min(gap, max(0, (options.max_width - count) // (count - 1)))
        available = options.max_width - gap * (count - 1)
        widths = [
            available // count + (index < available % count) for index in range(count)
        ]
        blocks = " ▁▂▃▄▅▆▇█"
        for row in range(self.height):
            line = Text(no_wrap=True, overflow="crop")
            for index, (fraction, _, color) in enumerate(series):
                if index:
                    line.append(" " * gap)
                filled = max(
                    0,
                    min(
                        8, round((fraction * self.height - (self.height - row - 1)) * 8)
                    ),
                )
                line.append(blocks[filled] * widths[index], Style(color=color))
            yield line
        labels = [" "] * options.max_width
        position = 0
        for width, (_, label, _) in zip(widths, series):
            start = position + max(0, (width - len(label)) // 2)
            for offset, char in enumerate(label):
                if start + offset < len(labels):
                    labels[start + offset] = char
            position += width + gap
        if any(char != " " for char in labels):
            yield Text("".join(labels), no_wrap=True, overflow="crop")


class _Columns:
    """Balance rendered lines into newspaper columns, preserving styled spans."""

    def __init__(self, document, element):
        self.document, self.element = document, element

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(self, console, options):
        doc, css = self.document, self.document.styles[self.element]
        gap = _length(css.get("column-gap", "2"), options.max_width) or 0
        rule = css.get("column-rule", "")
        if rule and not set(rule.split()).intersection({"0", "0px", "none", "hidden"}):
            gap = max(1, gap)
        else:
            rule = ""
        minimum = _length(css.get("column-width", ""), options.max_width)
        fitting = max(1, (options.max_width + gap) // ((minimum or 1) + gap))
        requested = css.get("column-count", "auto")
        count = min(fitting, int(requested)) if requested.isdigit() else fitting
        count = max(1, min(256, count))
        if count == 1:
            yield Group(*doc._flow(self.element))
            return
        width = max(1, (options.max_width - gap * (count - 1)) // count)
        chunks = []
        for item in doc._flow(self.element):
            lines = console.render_lines(item, options.update(width=width, height=None))
            avoid = isinstance(item, _Block) and doc.styles[item.element].get(
                "break-inside"
            ) in {"avoid", "avoid-column"}
            chunks.append((lines, avoid))
        target = max(1, (sum(len(lines) for lines, _ in chunks) + count - 1) // count)
        columns = [[]]
        for lines, avoid in chunks:
            if avoid:
                if (
                    columns[-1]
                    and len(columns[-1]) + len(lines) > target
                    and len(columns) < count
                ):
                    columns.append([])
                columns[-1].extend(lines)
                continue
            while lines:
                if len(columns[-1]) >= target and len(columns) < count:
                    columns.append([])
                take = (
                    max(1, target - len(columns[-1]))
                    if len(columns) < count
                    else len(lines)
                )
                columns[-1].extend(lines[:take])
                lines = lines[take:]
        columns.extend([] for _ in range(count - len(columns)))
        blank = [Segment(" " * width)]
        gutter = [Segment(" " * gap)]
        if rule:
            color = _background_color(rule)
            gutter = [
                Segment(
                    " " * ((gap - 1) // 2) + "│" + " " * (gap // 2),
                    Style(color=_color(color or "")),
                )
            ]
        for row in range(max(map(len, columns), default=0)):
            for index, column in enumerate(columns):
                if index:
                    yield from gutter
                yield from column[row] if row < len(column) else blank
            yield Segment.line()


class _Grid:
    """Allocate column widths before Rich measures nested content."""

    def __init__(
        self,
        document,
        rows,
        *,
        border=False,
        gap=2,
        tracks=None,
        row_gap=0,
        align="start",
        justify="",
    ):
        self.document, self.rows, self.border, self.gap = document, rows, border, gap
        self.tracks = tracks
        self.row_gap, self.align, self.justify = row_gap, align, justify

    def __rich_measure__(self, console, options):
        return Measurement(1, max(1, options.max_width))

    def __rich_console__(self, console, options):
        count = max(max(map(len, self.rows), default=0), len(self.tracks or []))
        if not count:
            return
        gap = self.gap
        overhead = (count + 1 + 2 * count) if self.border else gap * (count - 1)
        if options.max_width < overhead + count:
            # Stack cells when even a single character per column cannot fit.
            for row in self.rows:
                for cell in row:
                    yield _Block(self.document, cell, allocated=True)
            return
        available = options.max_width - overhead
        requested = []
        for index in range(count):
            if self.tracks is not None:
                if self.tracks[index] == "auto":
                    requested.append(
                        max(
                            (
                                self.document._preferred_width(row[index], available)
                                for row in self.rows
                                if index < len(row)
                            ),
                            default=1,
                        )
                    )
                else:
                    requested.append(_length(self.tracks[index], available))
                continue
            widths = [
                self.document.styles[row[index]].get("width", "")
                for row in self.rows
                if index < len(row)
            ]
            requested.append(
                next(
                    (
                        size
                        for value in widths
                        if (size := _length(value, available)) is not None
                    ),
                    None,
                )
            )
        table_width = options.max_width
        if self.tracks is None and self.justify in {
            "space-between",
            "center",
            "start",
            "flex-start",
            "end",
            "flex-end",
        }:
            preferred = [
                size
                or max(
                    (
                        self.document._preferred_width(row[index], available)
                        for row in self.rows
                        if index < len(row)
                    ),
                    default=1,
                )
                for index, size in enumerate(requested)
            ]
            if sum(preferred) <= available:
                requested = preferred
                if self.justify == "space-between" and count > 1:
                    gap = max(gap, (options.max_width - sum(preferred)) // (count - 1))
                    available = options.max_width - gap * (count - 1)
                else:
                    available = sum(preferred)
                    table_width = available + gap * (count - 1)
        remaining = max(0, available - sum(size or 0 for size in requested))
        fractions = [
            float(track[:-2]) if track.endswith("fr") else 1.0
            for track in (self.tracks or ["auto"] * count)
        ]
        auto = sum(
            fractions[index] for index, size in enumerate(requested) if size is None
        )
        weights = [
            max(
                1,
                (
                    remaining * fractions[index] / auto
                    if size is None and auto
                    else size or 1
                ),
            )
            for index, size in enumerate(requested)
        ]
        # Apportion by largest remainder, without inflating narrow fixed columns.
        total = sum(weights)
        quotas = [available * weight / total for weight in weights]
        widths = [max(1, int(quota)) for quota in quotas]
        while sum(widths) > available:
            index = max(
                range(count),
                key=lambda i: widths[i] - quotas[i] if widths[i] > 1 else -float("inf"),
            )
            widths[index] -= 1
        order = sorted(
            range(count), key=lambda i: quotas[i] - int(quotas[i]), reverse=True
        )
        for index in order[: available - sum(widths)]:
            widths[index] += 1
        table = Table(
            box=box.SQUARE if self.border else None,
            show_header=False,
            show_edge=self.border,
            show_lines=self.border,
            padding=(0, 1) if self.border else 0,
            collapse_padding=False,
            pad_edge=True,
            expand=True,
            width=table_width,
            highlight=False,
        )
        for index, width in enumerate(widths):
            trailing_gap = gap if not self.border and index < count - 1 else 0
            table.add_column(
                width=width + trailing_gap,
                min_width=1,
                overflow="fold",
                vertical={"center": "middle", "end": "bottom"}.get(self.align, "top"),
            )
        for row_index, row in enumerate(self.rows):
            cells = []
            for index, cell in enumerate(row):
                vertical = self.document.styles[cell].get("vertical-align", self.align)
                vertical = {"start": "top", "end": "bottom"}.get(vertical, vertical)
                vertical = "middle" if vertical == "center" else vertical
                content = _Block(self.document, cell, allocated=True)
                if not self.border and index < count - 1:
                    content = Padding(content, (0, gap, 0, 0))
                cells.append(
                    Align(
                        content,
                        vertical=(
                            vertical
                            if vertical in {"top", "middle", "bottom"}
                            else "top"
                        ),
                    )
                )
            table.add_row(*cells)
            if row_index < len(self.rows) - 1:
                for _ in range(self.row_gap):
                    table.add_row(*(Text("") for _ in range(count)))
        if table_width < options.max_width:
            align = (
                "right"
                if self.justify in {"end", "flex-end"}
                else "center" if self.justify == "center" else "left"
            )
            yield Align(table, align=align, width=options.max_width)
        else:
            yield table


def html_to_irc(
    markup: str,
    *,
    width: int = 120,
    css: str = "",
    base_url: Optional[str] = None,
    image_options: Optional[dict] = None,
    load_stylesheets: bool = True,
) -> str:
    """Return newline-separated IRC text, without printing or sending messages.

    Width is measured in visible character cells, not IRC bytes. Transport line
    limits and message pacing remain the caller's responsibility.
    """
    if width < 1:
        raise ValueError("width must be at least 1")
    console = Console(width=width, irc=True, highlight=False, markup=False, emoji=False)
    return console.render_irc(
        HTML(
            markup,
            css=css,
            base_url=base_url,
            image_options=image_options,
            load_stylesheets=load_stylesheets,
        )
    )


def _main() -> None:
    parser = argparse.ArgumentParser(description="Render basic HTML/CSS with Rich.")
    parser.add_argument("path", help="UTF-8 HTML file, or - for stdin")
    parser.add_argument(
        "--width", type=int, default=120, help="width in character cells (default: 120)"
    )
    parser.add_argument("--css", type=Path, help="additional UTF-8 stylesheet")
    parser.add_argument("--format", choices=("irc", "plain", "ansi"), default="irc")
    parser.add_argument(
        "-o", "--output", type=Path, help="write to this file instead of stdout"
    )
    args = parser.parse_args()
    if args.width < 1:
        parser.error("--width must be at least 1")
    source = (
        sys.stdin.read()
        if args.path == "-"
        else Path(args.path).read_text(encoding="utf-8")
    )
    css = args.css.read_text(encoding="utf-8") if args.css else ""
    base_url = Path(args.path).resolve().as_uri() if args.path != "-" else None
    if args.format == "irc":
        output = html_to_irc(source, width=args.width, css=css, base_url=base_url)
    else:
        from io import StringIO

        buffer = StringIO()
        console = Console(
            file=buffer,
            width=args.width,
            force_terminal=args.format == "ansi",
            color_system="truecolor" if args.format == "ansi" else None,
            highlight=False,
            markup=False,
            emoji=False,
        )
        console.print(HTML(source, css=css, base_url=base_url))
        output = buffer.getvalue()
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)


if __name__ == "__main__":
    _main()
