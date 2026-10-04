# Design

<!-- impeccable:design-schema 1 -->

## Mode

Read — producers scanning exact tool contracts mid-session, often on a second
screen with the DAW open. Structure for comprehension first; the reading
experience should feel like a patched instrument panel, not a dashboard.

## World

**"Cracktro queue"** — a demoscene cracktro's order queue: an emissive void
with one amber signal reading its way down the panel. The page is the void
(`#000000`); the reader's eye is the signal (amber); everything else holds
still and stays legible (ivory on near-black, silver for metadata, ash for
furniture). Depth is ranked, not boxed: no cards, no panels — rules, borders
on code blocks, and color temperature carry hierarchy.

One moving signal per view. The logo's amber pulse is the identity's motion;
the reading plane itself only blinks a caret and pulses a 7px status dot.
Under `prefers-reduced-motion: reduce`, all page animation stops and the logo
serves its static keyframe projection.

## Tokens

### Color

| Token | Value | Role |
|---|---|---|
| `--black` | `#000000` | Page void, pure emissive black |
| `--dust-1` | `#17130c` | Code block background |
| `--dust-2` | `#221b10` | Raised fill (nodes, inline code, hover) |
| `--ash` | `#7d7a70` | Muted labels, captions, caret history |
| `--silver` | `#a8a49a` | Secondary text, quiet links |
| `--ivory` | `#f2ead8` | Primary text |
| `--amber` / `--signal` | `#ffb257` | THE signal: caret, CTAs, current nav, active tabs, syntax strings |
| `--amber-deep` | `#f5a63c` | Pulse tail gradient partner |
| `--caret` | `#ffd9a0` | Inline code, function names |
| `--cyan` | `#6ee8e0` | Auxiliary links (external/cross-reference) |
| `--rule` | `rgba(242,234,216,.16)` | Hairline separators |
| `--rule-strong` | `rgba(242,234,216,.4)` | Code-block borders, table heads |

Signal discipline: amber = interactive/active/alive; cyan = "go read
somewhere else" links; nothing else gets saturated hue. Error states keep
`#e0485a`, additions `#86e3a5` (Pygments diff tokens only).

### Type

- **Display/headings:** Silkscreen (self-hosted WOFF2, OFL) — bitmap demoscene
  letterforms, `font-weight: 700` for h1/h2/h3, 400 for h4 (amber).
- **Body/code:** IBM Plex Mono 400, self-hosted. Everything is monospace: this
  is a tool contract surface, not an essay.
- Scale: h1 `clamp(1.6rem, 3.4vw, 2.5rem)`; h2 1.3rem; h3 1.05rem; body 16px/1.7;
  code blocks 12.8px/1.65; tables 12.5px with tabular numerals.

### Space & layout

Reading column max 80rem with `clamp(1rem, 3vw, 3rem)` gutters; sidebar
15rem sticky at 1.25rem; section rhythm: h2 +2.75rem with a hairline rule
above (the "queue line"); code blocks and tables separated by strong rules,
not backgrounds-of-backgrounds. Grid lanes in diagrams: primary y=2,
modulation y=4–5, secondary voices y=7.

### Motion

| Animation | Duration | Easing | Reduced motion |
|---|---|---|---|
| Logo pulse (in SVG) | 5.6s linear infinite | head 8/100 dash + 26/100 tail | static keyframe |
| h1 caret blink | 1.2s `steps(2)` | — | off |
| Badge dot pulse | 2.6s ease-in-out | opacity 1 → .35 | off |
| Everything else | — | — | none (no transitions on the reading plane) |

## Components

- **Wordmark** (`site/templates/base.html`): animated `bridge-logo.svg` 128×72
  + bitmap brand-name; static projection published at
  `public/brand/bridge-logo-static.svg` and favicon `bridge-mark.svg`.
- **Badges** (`transform_badges` in `tools/prepare_docs.py`): shields.io
  images → typed text chips (`.badge-local`) with amber dot; links preserved.
- **CTAs** (`transform_buttons`): `{ .md-button }` → `.cta` (amber border) /
  `.cta--quiet` (silver); 46px hit height.
- **Flow figures** (`parse_flow`/`render_flow_svg`): mermaid → static layered
  SVG (`.bridge-flow`, boxes `--dust-2`, labels mono 11px, edge labels amber
  10px); caption marks it a static projection.
- **Syntax depth grammar**: comments silver → keywords ivory bold → functions
  caret → strings amber → names/types cyan. Silver keeps comments above AA
  contrast on code-block backgrounds; ash remains page furniture. No rainbow.
- **Search dialog**: single `<dialog>`, amber focus ring, all-words filter,
  Enter opens first result.
- **Nav**: sidebar TOC + grouped docs menu; `aria-current="page"` with amber
  `▮` caret; mobile `<details>` disclosure.

## Accessibility

WCAG AA on near-black: ivory 15.7:1, silver 8.9:1, amber 10.3:1, cyan 12.4:1
against #000. 46/44px hit targets, visible 2px amber focus rings with 4px
offset, `aria-current="page"`, dialog with labelled heading + live status
region, skip link, reduced-motion kill switch. Diagrams carry `role="img"`
with aria-label plus text equivalents in surrounding prose.

## Signature

The h1 caret + the logo's traveling pulse: the page reads itself the way the
bridge reads a Grid — one amber signal, exact and unhurried.

## Anti-references

- MkDocs Material's card-everywhere box soup; no cards anywhere.
- Rainbow syntax highlighting; neon floods.
- Ruler-spaced Grid diagrams with dead whitespace.
- Third-party image requests (shields.io, Google Fonts) — everything self-hosted.
