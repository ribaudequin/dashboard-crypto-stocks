# DESIGN — Dashboard Visual System

This file is the reference for the dashboard look and feel. It must match the
code. When a colour, width or threshold changes in code, update this file in
the same change. `tests/test_design.py` checks that the palette below matches
the code constants and `src/dashboard/styles.css`.

## Palette

### Surfaces

| Token | Hex | Use |
|---|---|---|
| Screen background | `#05070d` | `Screen`, `#board`, `#asset-detail`, `#detail-body`, editor inputs/selects |
| Panel background | `#0b1220` | `#top-bar`, `#summary-bar`, `#filter-input`, `#status-bar`, `Footer`, `AssetCard`, table header/rows, editor container, `#detail-back` |
| Key cap / grid | `#1e293b` | `Footer` key caps, detail chart grid lines |
| Selection tint | `#102a3a` | Selected table row/card, card border, filter focus, editor input focus, `#detail-back:hover` |
| Alert tint (row) | `#3a2410` | Table row with active alert |
| Alert tint (card) | `#2f1d10` | Card with active alert |
| Alert + selected tint | `#33291a` | Row/card that is both alerted and selected |
| Recent alert tint | `#241a12` | Row/card alerted in an older cycle inside the fade window |
| Recent alert + selected tint | `#1a2226` | Row/card that is both recent-alerted and selected |

### Text and semantics

| Token | Hex | Use |
|---|---|---|
| Text | `#e2e8f0` | Primary values, normal RSI, headers of selected items |
| Muted | `#94a3b8` | Labels, secondary text, timestamps, table header, footer descriptions |
| Accent (cyan) | `#22d3ee` | App title, crypto section title, selection border/tint, footer key caps, editor border/title, filter focus, oversold RSI |
| Stocks (blue) | `#38bdf8` | US stocks section title |
| PSI-20 (amber) | `#f59e0b` | PSI-20 section title |
| Up / live / buy | `#00ffa3` | Positive change, live status dot, COMPRA/BUY signal, open market hint |
| Down / offline / sell | `#ff3b5c` | Negative change, offline marker, VENDA/SELL signal |
| Flat / warn / stale / hold | `#ffd166` | Zero change, stale/cached marker, MANTER/HOLD signal, warnings, read-only banner, overbought RSI, closed market hint |
| Editor error | `#ff6b6b` | Watchlist editor validation and save errors |

### Asset accents (`logos.ASSET_ACCENTS`)

Used for borders, tickers, card beams and asset names.

| Asset key | Hex | Asset key | Hex |
|---|---|---|---|
| `bitcoin` | `#f7931a` | `tsla` | `#ff4d4d` |
| `ethereum` | `#8b9dff` | `meta` | `#4d94ff` |
| `solana` | `#b06cff` | `spcx` | `#cbd5e1` |
| `zcash` | `#f4b728` | `aapl` | `#d7dde3` |
| `amd` | `#ff4d5a` | `ibm` | `#6fa8ff` |
| `ant` | `#e9e4d8` | `googl` | `#fbbc05` |
| `nvda` | `#8fd400` | `sndk` | `#e4002b` |
| `ctt.ls` | `#e30613` | `galp.ls` | `#ff7a00` |
| `phr.ls` | `#8b9099` | `rene.ls` | `#b5d327` |
| `edp.ls` | `#22d3ee` | fallback | `#475569` |

## Rules

- Colour is never the only cue. Status uses a dot plus a tag (`●`, `◐`, `○`;
  `direto`/`live`, `antigo`/`stale`, `cache`/`cached`, `offline`). RSI extremes
  add a `!` marker. Summary counts use `▲`, `▼`, `■` plus words.
- Status bar layout: refresh/idle text and countdown first, then the data
health segment (`dados: 16 direto · 1 cache · 1 falha` / `data: 16 live ·
1 cached · 1 failed`) when quotes exist, then sort and filter. Live count is
green, cached amber, failed (stale + offline) red. On narrow terminals the
health segment is dropped first when the line would not fit; sort and filter
stay visible.

Use the existing tokens and constants; do not add raw hex values in code or
  CSS. `widgets.COLOR_*`, `screens.COLOR_*`, `detail.COLOR_GRID` and
  `watchlist_editor.EDITOR_COLOR_*` are the Python sources of truth.
- Labels and UI text come from `i18n.py` in PT-PT and English. Keep room for
  both languages; PT-PT strings are often longer.
- Uppercase section titles; no decorative icons in professional table mode.

## Layout anatomy

Minimum supported terminal: 80×24. All three layouts must fit 80–160 columns.

| Region | Height | Notes |
|---|---|---|
| Top bar `#top-bar` | 1 | App title (accent) + live clock/countdown; padding `0 1` |
| Summary bar `#summary-bar` | 1 | Whole-watchlist 24h summary; padding `0 1`; hidden in detail view |
| Filter input `#filter-input` | 3 | Hidden until `/`; margin `0 1`; round cyan focus border |
| Board `#board` | flexible | Padding `1 1 0 1`; sections with 1-line titles |
| Status bar `#status-bar` | 1 | Countdown, sort and filter; padding `0 1` |
| Footer | 1 | Textual key bindings |

The full-screen detail view (`Screen.detail-open`) hides the top bar, summary
bar, filter input, board, status bar and footer, and shows `#asset-detail`
(back bar + body). The watchlist editor is a centered modal: width 76,
max-width 100%, max-height 22, round cyan border, padding `1 2`. Its read-only
`#editor-preview` line uses muted text, `height: auto`, `max-height: 2`, and
is hidden in read-only mode or when the preview has no valid input.

### Professional table (default layout)

One dense line per asset inside `#board`, filling the full width. Base column
widths (`widgets.PRO_COLUMN_WIDTHS`):

`asset 16 · price 11 · percent 7 · signal 6 · rsi 5 · ema 7 · macd 8 ·
vol 7 · spark 14 · source 9 · updated 8 · status 12`

Two spaces separate columns; extra width is shared equally by all columns.
Minimum screen widths are the sum of widths plus gaps plus 4 cells of board
and row padding: narrow 80, mid 96, full 117, extended 136.

- Narrow: asset, price, percent, signal, rsi, ema, status.
- Loading: when a quote is absent (`None`, no cache yet), the price, percent
  and signal cells show a muted `…` (one cell, no width change). An error
  quote keeps the normal `N/D`/`—`/offline presentation.
- Mid (96+): adds spark.
- Full (117+): adds source, updated.
- Extended (136+): adds macd, vol.

The asset cell starts with `▌ ` in the asset accent, then bold ticker and a
muted-accent name. Numeric values are right-aligned. RSI values use one
decimal: neutral plain text, overbought `!72.4` (bold amber, `>= 70`),
oversold `!28.1` (bold cyan, `<= 30`); `100.0` is shown as `!100` to keep the
5-character column. Missing RSI is a muted `—`. Alert rows use the alert
tint; selected rows use the selection tint with bold text; both tints combine.
A fresh alert (current cycle) uses `.alert`; assets alerted in the previous
`ALERT_HIGHLIGHT_CYCLES - 1` cycles (constant `3`, about 3 minutes) use the
softer `.alert-recent` tint, then clear. The fade state is in memory only.

### Cards (`AssetCard`, `widgets.build_card_text`)

Both card layouts use an 8-bit pixel logo of 10×8 pixels rendered as 10
characters wide × 4 lines tall (`LOGO_LINES = 4`), followed by two spaces and
four text lines. Inner text width is `card width - 16`
(10 logo + 2 gap + 2 padding + 2 border or accent bar).

- **Comfortable (icon cards):** 2 columns; card height 6 inside a 7-line row;
  round border in the asset accent (cyan when selected). Title in the border:
  ticker; subtitle: update time. Lines: (0) status dot + ticker + name,
  (1) price, (2) 24h arrow + % + signal icon/label + status tag, (3) sparkline
  + RSI + EMA gap when width allows.
- **Compact:** 3 columns at width >= 104, otherwise 2; height 4 inside a
  5-line row; left accent bar `▌ ` instead of a border; first line includes
  the clock; line 3 is sparkline + short time, plus RSI only when spare width
  exists after the 16-character block.

Sparkline and indicator fitting on line 3: comfortable sparkline is 14 cells
(compact 10); a shorter sparkline (minimum 6) makes room for RSI, then for the
gap. At 80 columns the sparkline shortens to keep RSI visible; the EMA gap
joins from about 120 columns; at 160 everything fits with the full sparkline.
The EMA gap label is `GAP EMA` (PT) / `EMA GAP` (EN). Missing history shows
`RSI —` and no gap. The EMA gap value is coloured like the table (`up`/`down`
tokens). While a quote is absent (`None`), lines 1 and 2 show a muted `…`
and the rest of the card stays neutral; an error quote keeps its status tag
and dashes.

### Alert history view (`alert_history.py`)

Full-screen read-only view under `.history-open`, built like the detail view:
back bar `← Voltar [Esc]` + hint `h fechar · ↑↓ rolar` (`← Back [Esc]` /
`h close · ↑↓ scroll`), hidden top/summary/filter/board/status/footer/detail.
Background `#05070d`, back bar `#0b1220`, accent title in `#22d3ee`, muted
time and `#e2e8f0` messages; no new colours. Rows are newest first (up to
`ALERT_HISTORY_LIMIT = 50`), wrapped to the body width (no ellipsis), with
local time `HH:MM:SS` or `DD/MM HH:MM`, ticker/name in accent, or the
uppercased key for removed assets. Empty and persistence-disabled states use
muted text.

### Detail view (`detail.py`)

- Header: pixel logo, ticker/name/kind, price, 24h change, signal, source,
  status, and an explicit period line `Período 60 barras` (`Period 60 bars`;
  `80/240 barras` when fewer bars are stored than the selected period).
  At 80×24 the compact stacked report must keep every field visible inside 78
  columns without ellipsis for normal price values.
- Braille line/area chart: 2×4 dots per cell, up to `DETAIL_MAX_BARS` (240)
  closes; periods 60/120/240 cycled with `t`. Grid and price labels use the
  grid/muted tokens; chart line and area use up/down colours by direction;
  baseline and time labels are muted.
- Report: wide side-by-side at width >= 100 and height >= 39; stacked
  otherwise. Fields: signal score and reasons, RSI(14) with zone name and
  zone colour, EMA(9)/EMA(21), GAP, MACD/signal/histogram, Bollinger, ATR,
  volume/range (source-aware), min/max, source, status and disclaimer.
- Back bar: `← Voltar [Esc]` (EN `← Back [Esc]`) with the navigation hint,
  accent label and muted hint.

## Spacing and geometry

- Heights: bars 1; filter input 3; compact card 4 / row 5; comfortable card
  6 / row 7; editor buttons 3; editor rows 1.
- Padding: horizontal `0 1` for bars, rows and cards; board `1 1 0 1`;
  editor container `1 2`.
- Margins: section titles `0 0 0 1`; cards `0 1 1 0`; filter input `0 1`.
- Borders: round, 1 cell, accent or asset colour. Selected comfortable card
  changes its border to the accent colour.
- Logos: 10 columns wide, 4 text lines tall, drawn with half-blocks in the
  asset palette; unknown assets use the fallback accent and a generic logo.
