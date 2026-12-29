# html to irc

`rich.html` renders basic HTML and CSS using this fork's Rich layout and IRC
formatting. It keeps nested newspaper columns as text, wrapping each cell at its
allocated width. It is a Python library; nothing is sent to IRC automatically.

```python
from pathlib import Path
from rich.html import HTML, html_to_irc
from rich.console import Console

source = Path("/tmp/newspaper.html").read_text()
irc_text = html_to_irc(source, width=140, base_url="/tmp/newspaper.html")
# Feed irc_text.splitlines() to your existing IRC output helper.

# HTML can also be nested in other Rich renderables or previewed in a terminal.
Console(width=140).print(HTML(source, base_url="/tmp/newspaper.html"))
```

Run `python -m pip install .` from this repository to install Rich and the
HTML parsing dependencies html5lib, tinycss2, and cssselect2. The CSS parsers are also
used by [WeasyPrint](https://github.com/Kozea/WeasyPrint/blob/main/pyproject.toml).
The layout implementation here uses Rich; no WeasyPrint code is vendored.

## try the newspaper

Run these examples from the repository root after installing the package.

```sh
python -m rich.html examples/html_newspaper.html --width 140 --format plain
python -m rich.html examples/html_newspaper.html --width 140 -o /tmp/newspaper.irc
```

The first command is a plain-text layout preview. The second writes real IRC
formatting codes. `--format ansi` gives a colored terminal preview. `--css path.css`
adds a stylesheet after embedded styles, and `-` reads HTML from stdin.

Try widths of 100, 140 and 180 to choose how much space the nested article columns
need in your IRC client. Width counts visible character cells, including borders
and gaps. IRC codes and UTF-8 bytes add to the actual message length. Use the bot's
normal transport for byte limits and pacing; splitting a rendered line also splits
the newspaper layout.

## supported formatting

### figlet headings

Headings select fonts using their available content width, after column layout,
borders and padding. The default is to shrink through these groups in order:

| Heading | Height | Font preference |
| --- | --- | --- |
| h1 | 6 | phm-slanted |
| h2 | 4 | phm-dos, phm-dosv, phm-hdos, phm-vga, smblock |
| h3 | 3 | phm-shinonome, phm-largetype, future |
| h4 | 2 | phm-minecraft, phm-lcdmatrix, phm-c64, phm-cga, phm-dos-square, phm-vga-square |
| h5, h6 | ordinary text | bold text |

Each font in a group is tried before moving to a smaller group. Missing fonts and
fonts without the required characters are skipped. If no font fits, the original
text wraps normally. These custom CSS properties can be inherited from containers:

```html
<h1 style="figlet-overflow: wrap">A long masthead</h1>
<h2 style="figlet-size: 2; figlet-font: phm-lcdmatrix, phm-c64">A compact title</h2>
<h3 style="figlet-font: none">Plain subheading</h3>
```

`figlet-size` sets the starting group (6, 4, 3, 2; 0 disables). `figlet-font` replaces
that group's preferred fonts, with smaller groups still available. `figlet-overflow`
defaults to `shrink`; `wrap` keeps the preferred font and wraps source words into
multiple art blocks, splitting a long word between glyphs when necessary. Art rows
are never wrapped halfway through their glyphs. A font is still skipped if an
individual glyph cannot fit. Heading color/background and alignment apply to the
whole Figlet block; inline span colors apply only to the plain-text fallback.

Font lookup checks `FIGLET_FONT_DIR`, `/usr/share/figlet`, then pyfiglet's
packaged fonts. The configured
default groups are also available as `rich.figlet.DEFAULT_FONTS`.

### HTML and CSS

- Nested HTML tables with percentage or fixed widths, optional borders, captions,
  horizontal alignment and `valign`. Columns size to their content, leaving narrow
  rank/icon columns beside wide content columns. `colspan` shares column widths
  across rows. `cellpadding`, `cellspacing` and empty spacer row heights work.
- Headings, paragraphs, semantic blocks (`section`, `article`, `aside`, `main`,
  `header`, `footer`, `nav`), center, horizontal rules, blockquotes, definition
  lists (`dl`, `dt`, `dd`), ordered/unordered lists, breaks and preformatted text.
  Inline wrappers such as `label`, `span`, `strong`, `em`, `i` and `cite` retain
  their text and styles. Unknown tags also retain their contents as inline text.
  Metadata, scripts, styles and templates are not displayed.
- Bold, italic, underline, link labels, HTML entities and images via img2irc. HTML
  text is literal: Rich markup and emoji aliases are not interpreted.
- Linked screen/all stylesheets, embedded `<style>` and inline `style` attributes,
  plus the `css=` argument. Relative resources use `base_url` and HTML `<base>`.
  Selectors, specificity, inheritance of text properties and `!important` are
  handled by the CSS cascade. Custom properties (`--ink`, etc.) and `var()`
  fallbacks work, including in shorthands. Linked asset requests identify the
  renderer; HTML error pages returned as stylesheets/images are rejected.
- `display: none`, `block`, `inline`, `table`, and simple `flex` rows;
  `flex-direction: column` follows vertical flow with gaps. Flex children can have
  percentage widths. One/two-value `gap`, `row-gap` and `column-gap` work, with
  basic `align-items` and `justify-content` alignment.
- Simple `display: grid` layouts with `grid-template-columns`, `fr`, lengths,
  percentages, `auto`, integer `repeat()`, and column/row gaps. `minmax()` uses
  its second argument; minimums may shrink to fit IRC. Children fill rows in order.
- `grid-column: 1 / -1` (or `span N` for an N-column grid) starts a full-width row.
  Other explicit grid placement is ignored.
- Newspaper `column-count`, `column-width` and `columns` flow text down balanced
  columns with `column-gap` and a basic `column-rule`. `break-inside: avoid` keeps
  whole child blocks together, useful for obituaries and classified ads.
- Screen/all `@media` rules with `min-width` and `max-width` use the console width
  as the viewport (8 approximate pixels per character). Other conditions are ignored.
- `color`, `background-color` (or a single-color `background`), `font-weight`,
  `font-style`, underline `text-decoration`, `text-align`, `white-space: pre` /
  `pre-wrap`, `width`, `max-width`, margin and padding shorthands or individual sides.
  Font shorthands supply weight/italics; `text-transform` and `visibility` work.
- Simple CSS bar charts made from empty colored boxes with percentage heights
  become character bars, retaining visible labels. Narrow charts combine adjacent
  bars using the highest value in each group.
- `border` / `border-style` enable a single-character box around blocks or tables;
  `border-color` applies to block boxes. HTML `width`, `align`, `valign`, `bgcolor`
  and `border` attributes work without CSS.

Widths and horizontal spacing are character cells; vertical spacing is lines.
Unitless values, `ch`, `em` and `rem` all map to cells/lines. Percentages are relative
to the containing width (table/flex percentages divide the space left after gaps
and borders). `px` uses an approximate 8 pixels per character and 16 per line.
Numeric HTML `width` and `height` attributes also use pixels; percentages remain
relative to the container. Use CSS `width:30ch` for exactly 30 character columns.
Oversubscribed columns shrink proportionally. Extremely narrow rows stack their
cells when the borders/gaps and one character per column will not fit.

This is a small layout subset. Font sizes do not enlarge glyphs, margins do not
collapse, and CSS floats, arbitrary grid placement/spanning, positioning,
flex wrapping/grow/shrink/basis and pseudo-elements are unsupported.
`rowspan` is ignored. Preformatted text wraps to fit. Links show their labels.
CSS imports and scripts are not loaded. Unknown properties are ignored. Linked
stylesheets load by default; pass `load_stylesheets=False` to `HTML` or
`html_to_irc` to disable fetching them.
Inputs show a static value/placeholder box; selects show the selected option
(or the first option). Forms are not interactive.

## colors and images

Foreground and background colors accept CSS names, hex and `rgb()` values. IRC
output maps them to the fork's IRC palette. Backgrounds cover the block and its
padding; margins remain outside the background. Layered/gradient backgrounds use
a representative solid color; translucent fills blend against a known ancestor
background. Textures, shadows and gradient direction are not reproduced.

```html
<div style="color: white; background-color: navy; padding: 1ch">
  White text on navy, with <span style="color: yellow">yellow text</span>.
</div>
<p style="background: #ffeecc; color: #222222">Another colored block.</p>
<img src="photo.png" width="100%" alt="Campus photograph">
```

Images use the installed **img2irc 2.x Python wheel**, through `Advanced.generate()`.
The optional `images` package extra declares this dependency. Install a
compatible wheel for your platform to enable image rendering.

`<img>` accepts local files, HTTP(S) URLs, and data URLs. Pass the document filename
or URL as `base_url=` to resolve relative images. The CLI does this automatically
for input files; without a base URL, paths resolve from the working directory.
Images occupy their own lines, including when nested inside links or paragraphs.
Their width defaults to the containing column. Numeric HTML image `width` and
`height` attributes are pixels, using the same 8-by-16 pixel approximation as CSS
`px`: `width="272" height="92"` becomes 34 columns by 6 lines. Use CSS
`width:30ch` for 30 characters or `width:100%` to fill the column. Height is
automatic by default. Height-only raster images retain their aspect ratio when
Pillow is available. The allocated content width, after column layout, padding
and borders, is explicitly passed to `img2irc` in characters.
`image_options` passes additional settings to img2irc; glyph groups default to
`all`, and explicit options override that default. Layout width and height take
precedence over dimensions in `image_options`.
Failed images produce a warning and show alt text. Hidden images are not loaded.
Zero-sized spacer images are omitted. SVG image files are rasterized like inline
SVG. Empty boxes with CSS background image URLs can render icons; backgrounds
behind text and tiling are not implemented. `<center>` and inherited
text alignment also apply to images; nested tables default to left-aligned cells.

You can also use the image renderable independently of HTML:

```python
from rich.console import Console
from rich.image import Image

image = Image("photo.png", width=40, options={"font_size": 14})
irc_text = Console(width=80, irc=True).render_irc(image)
# Image also accepts encoded image bytes, paths, HTTP(S), file and data URLs.
```

`image_options={"font_size": 14}` on `HTML()` or `html_to_irc()` configures all
images in that document. Options use the native Python API's underscore names.
Width is controlled by layout and output mode is controlled by Rich. Each image
instance caches its source bytes and most recent conversion. Standalone `Image`
raises load/conversion errors unless you supply `alt=`.

[examples/html_colors_images.html](examples/html_colors_images.html) is a
self-contained sample of text colors, background colors and embedded images.
Render it from the repository root.

```sh
python -m rich.html examples/html_colors_images.html \
  --width 80 -o /tmp/html-colors-images.irc
```

## inline svg graphics

Embed `<svg>` directly in HTML. It becomes a graphic in its containing column,
including inside paragraphs, links and nested tables. No image file or URL is
needed. CairoSVG converts it to PNG bytes in memory, and the existing img2irc
Python binding converts those bytes to styled character art.

```html
<svg viewBox="0 0 240 100" style="width: 100%" aria-label="Three bars">
  <rect width="240" height="100" fill="#eeeeee"/>
  <rect x="20" y="60" width="50" height="30" fill="#999999"/>
  <rect x="95" y="35" width="50" height="55" fill="#666666"/>
  <rect x="170" y="10" width="50" height="80" fill="#333333"/>
</svg>
```

Use `viewBox` for the drawing coordinates and CSS `width` for its size in the
page (`100%` fills the column; `40ch` caps it at 40 characters). Like HTML image
attributes, numeric SVG `width` and `height` attributes are pixels. With no explicit
height, the graphic keeps its aspect ratio. Without a viewBox, numeric dimensions
define its canvas, defaulting to 300 by 150 pixels.

Rectangles, circles, paths, lines, polygons, fills, strokes, groups and transforms
are useful for charts, diagrams and simple illustrations. Keep detail coarse and
put small labels in HTML outside the SVG, where they remain readable IRC text.
Set the graphic's background with an SVG rectangle if it should match the page.
SVG presentation attributes, element styles and `<style>` inside the SVG are
handled by CairoSVG. Outer HTML stylesheets control the SVG box and its `color`
(for `currentColor`); selectors targeting shapes should go inside the SVG itself.
Scripts, animation and HTML `foreignObject` content are not supported.

Install `CairoSVG>=2.7` alongside the img2irc wheel, or use this fork's `svg` extra.
CairoSVG also needs the system Cairo library.
SVG load/conversion errors warn and fall back to `aria-label`, `<title>`, or
`[SVG graphic]`. The standalone image API also accepts SVG bytes with
`Image(svg_bytes, svg=True, width=40)`.

Try [examples/html_inline_svg.html](examples/html_inline_svg.html):

```sh
python -m rich.html examples/html_inline_svg.html \
  --width 120 -o /tmp/inline-svg.irc
```

## css sidebars and nested sections

See [examples/html_newspaper.html](examples/html_newspaper.html) for a complete
CSS example. Its main layout is:

```html
<style>
  .page, .sections { display: flex; gap: 2ch; }
  aside { width: 22%; }
  main { width: 56%; }
  .sections section { width: 50%; }
  h1 { text-align: center; color: navy; }
</style>
<h1>The Daily</h1>
<div class="page">
  <aside><h2>Weather</h2><p>Sunny today.</p></aside>
  <main>
    <h2>Today's lead story</h2>
    <div class="sections">
      <section><p>First section…</p></section>
      <section><p>Second section…</p></section>
    </div>
  </main>
  <aside><h2>In brief</h2><p>More news.</p></aside>
</div>
```
