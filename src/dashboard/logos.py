"""8-bit pixel-art logos for crypto and stock assets.

Each logo is a 10x8 pixel grid rendered with half-block characters so every
pixel is roughly square in the terminal. Two pixel rows share one text line,
so every logo renders as 10 chars wide by 4 lines tall.
"""

from typing import Optional

from rich.style import Style
from rich.text import Text

LOGO_WIDTH = 10
LOGO_HEIGHT = 8
LOGO_LINES = LOGO_HEIGHT // 2

FALLBACK_COLOR = "#475569"

# Brand-inspired accent colour per asset (used for borders and tickers).
ASSET_ACCENTS = {
    # Crypto
    "bitcoin": "#f7931a",
    "ethereum": "#8b9dff",
    "solana": "#b06cff",
    "zcash": "#f4b728",
    # Stocks
    "amd": "#ff4d5a",
    "ant": "#e9e4d8",
    "nvda": "#8fd400",
    "tsla": "#ff4d4d",
    "meta": "#4d94ff",
    "spcx": "#cbd5e1",
    "aapl": "#d7dde3",
    "ibm": "#6fa8ff",
    "googl": "#fbbc05",
    "sndk": "#e4002b",
    # PSI-20 (Lisbon)
    "ctt.ls": "#e30613",
    "galp.ls": "#ff7a00",
    "phr.ls": "#8b9099",
    "rene.ls": "#b5d327",
    "edp.ls": "#22d3ee",
}

# Pixel maps: rows of 10 chars; '.' (or any unmapped char) is transparent.
_LOGOS: dict[str, dict] = {
    "bitcoin": {
        "palette": {"O": "#f7931a", "W": "#fff7ed"},
        "rows": [
            "..OOOOOO..",
            ".OOOWWOOO.",
            ".OOWOOWOO.",
            ".OOWWWOOO.",
            ".OOWOOWOO.",
            ".OOWWWOOO.",
            ".OOOOOOOO.",
            "..OOOOOO..",
        ],
    },
    "ethereum": {
        "palette": {"L": "#b4c0ff", "M": "#7b8cff", "D": "#4a5fd6"},
        "rows": [
            "....LL....",
            "...LMML...",
            "..LMMMML..",
            ".LMMDDMML.",
            "..LMDDML..",
            "...LMML...",
            "....MM....",
            "....DD....",
        ],
    },
    "solana": {
        "palette": {"P": "#9945ff", "C": "#22e3c2", "G": "#14f195"},
        "rows": [
            "..PPPPPPPP",
            ".PPPPPPPP.",
            "..........",
            "..CCCCCCCC",
            ".CCCCCCCC.",
            "..........",
            "..GGGGGGGG",
            ".GGGGGGGG.",
        ],
    },
    "zcash": {
        "palette": {"A": "#f4b728", "W": "#fff7ed"},
        "rows": [
            "..AAAAAA..",
            ".AAWWWWAA.",
            ".AAAAWAAA.",
            ".AAAWAAAA.",
            ".AAWAAAAA.",
            ".AAWWWWAA.",
            ".AAAAAAAA.",
            "..AAAAAA..",
        ],
    },
    "amd": {
        "palette": {"H": "#ff7d85", "R": "#ed1c24"},
        "rows": [
            "HHHHHHHHH.",
            ".RRRRRRRR.",
            "..RRRRRRR.",
            "...RRRRRR.",
            "....RRRRR.",
            ".....RRRR.",
            "......RRR.",
            ".......RR.",
        ],
    },
    "ant": {
        # Beige circle with black "A" + slanted bar monogram.
        "palette": {"B": "#e9e4d8", "K": "#0b0b0c"},
        "rows": [
            "..BBBBBB..",
            ".BBBBBBBB.",
            "BBBKKBBKKB",
            "BBKBBKBKKB",
            "BBKKKKBKKB",
            "BBKBBKBKKB",
            ".BKBBKBKK.",
            "..BBBBBB..",
        ],
    },
    "nvda": {
        "palette": {"G": "#76b900"},
        "rows": [
            "GGGGGGGGGG",
            "G........G",
            "G.G....G.G",
            "G.GG...G.G",
            "G.G.G..G.G",
            "G.G..G.G.G",
            "G........G",
            "GGGGGGGGGG",
        ],
    },
    "tsla": {
        "palette": {"R": "#e82127"},
        "rows": [
            "RRRRRRRRRR",
            "RRRRRRRRRR",
            ".RRRRRRRR.",
            "...RRRR...",
            "...RRRR...",
            "...RRRR...",
            "....RR....",
            "....RR....",
        ],
    },
    "meta": {
        "palette": {"B": "#0866ff"},
        "rows": [
            "..........",
            ".BBB..BBB.",
            "B...BB...B",
            "B...BB...B",
            "B...BB...B",
            "B...BB...B",
            ".BBB..BBB.",
            "..........",
        ],
    },
    "spcx": {
        # Dark circle with white italic slash + wedge monogram.
        "palette": {"K": "#1b2434", "W": "#f8fafc"},
        "rows": [
            "..KKKKKK..",
            ".KKKKKKWW.",
            "KKWWWKWWKK",
            "KKKKWWWKKK",
            "KKKKWWWWKK",
            "KKKWWKWWWK",
            ".KWWKKKWW.",
            "..KKKKKK..",
        ],
    },
    "aapl": {
        "palette": {"W": "#d7dde3", "L": "#7ed957"},
        "rows": [
            ".....LL...",
            "....LL....",
            "..WWWWWW..",
            ".WWWWWWWW.",
            "WWWWWWWW..",
            "WWWWWWWW..",
            ".WWWWWWWW.",
            "..WW..WW..",
        ],
    },
    "ibm": {
        "palette": {"B": "#4f8ff7", "L": "#2563eb"},
        "rows": [
            "LLLLLLLLLL",
            "..........",
            "BBBBBBBBBB",
            "..........",
            "LLLLLLLLLL",
            "..........",
            "BBBBBBBBBB",
            "..........",
        ],
    },
    "googl": {
        "palette": {
            "R": "#ea4335",
            "B": "#4285f4",
            "Y": "#fbbc05",
            "G": "#34a853",
        },
        "rows": [
            "...RRRR...",
            "..RRRRRR..",
            ".BB....RR.",
            ".BB.......",
            ".BB..YYYY.",
            ".BB....YY.",
            "..GGGGGG..",
            "...GGGG...",
        ],
    },
    "sndk": {
        # Red square with white SanDisk swoosh "S" and small square.
        "palette": {"R": "#e4002b", "W": "#f8fafc"},
        "rows": [
            "RRRRRRRRRR",
            "RRWWWWWWRR",
            "RRWWRRRRRR",
            "RRWWWWWWRR",
            "RRRRRRWWRR",
            "RRRRRRWWRR",
            "RWWRWWWWWR",
            "RWWRRRRRRR",
        ],
    },
    "ctt.ls": {
        # Red lowercase "ctt" wordmark (CTT postal service).
        "palette": {"C": "#e30613", "T": "#e30613"},
        "rows": [
            "..........",
            "....TT.TT.",
            ".CC.TT.TT.",
            "C...TT.TT.",
            "C.........",
            "C...TT.TT.",
            ".CC.TT.TT.",
            "..........",
        ],
    },
    "galp.ls": {
        # Orange energy droplet with a white inner loop.
        "palette": {"O": "#ff7a00", "W": "#f8fafc"},
        "rows": [
            "....OO....",
            "...OOOO...",
            "..OOOOOO..",
            ".OOWWWWOO.",
            ".OOWOOWOO.",
            ".OOWOOWOO.",
            "..OOWWOO..",
            "...OOOO...",
        ],
    },
    "phr.ls": {
        # Grey Pharol wedges above a "P" monogram.
        "palette": {"G": "#6b7280", "L": "#9ca3af"},
        "rows": [
            "LLL....LLL",
            ".LL....LL.",
            "....GG....",
            ".GGGGGGG..",
            ".GG....GG.",
            ".GG....GG.",
            ".GGGGGGG..",
            ".GG.......",
        ],
    },
    "rene.ls": {
        # White tile with navy "REN" and lime/blue bowtie accent (REN).
        "palette": {
            "W": "#f8fafc",
            "A": "#0b1f6f",
            "E": "#0b1f6f",
            "G": "#b5d327",
            "B": "#6ec6e8",
        },
        "rows": [
            "WWGG..BBWW",
            "AAAEEEAAAW",
            "A.AE..A.AW",
            "AA.EEEA.AW",
            "A.AE..A.AW",
            "A.AEEEA.AW",
            "WWWWWWWWWW",
            "WWWWWWWWWW",
        ],
    },
    "edp.ls": {
        # Green/cyan/blue/purple swirl ring (EDP).
        "palette": {
            "G": "#38e07b",
            "B": "#3b82f6",
            "P": "#8b5cf6",
            "C": "#22d3ee",
        },
        "rows": [
            "...GGGG...",
            ".GG....BB.",
            "P..CCCC..B",
            "P.CC..CC.B",
            "P.CC..CC.B",
            "P..CCCC..B",
            ".PP....BB.",
            "...CCCC...",
        ],
    },
}


def _normalize(key: str) -> str:
    return key.strip().lower()


def asset_accent(key: str) -> str:
    """Return the accent hex colour for an asset key (case-insensitive)."""
    return ASSET_ACCENTS.get(_normalize(key), "#64748b")


def logo_lines(key: str) -> list[Text]:
    """Render the pixel-art logo as LOGO_LINES Rich Text lines (10 chars each)."""
    logo = _LOGOS.get(_normalize(key))
    if logo is None:
        return [
            Text("░" * LOGO_WIDTH, style=FALLBACK_COLOR)
            for _ in range(LOGO_LINES)
        ]

    palette: dict[str, str] = logo["palette"]
    rows = [row.ljust(LOGO_WIDTH, ".")[:LOGO_WIDTH] for row in logo["rows"]]

    lines: list[Text] = []
    for i in range(0, LOGO_HEIGHT, 2):
        top, bottom = rows[i], rows[i + 1]
        line = Text()
        for x in range(LOGO_WIDTH):
            top_color: Optional[str] = palette.get(top[x])
            bottom_color: Optional[str] = palette.get(bottom[x])
            if top_color and bottom_color:
                if top_color == bottom_color:
                    line.append("█", style=Style(color=top_color))
                else:
                    line.append("▀", style=Style(color=top_color, bgcolor=bottom_color))
            elif top_color:
                line.append("▀", style=Style(color=top_color))
            elif bottom_color:
                line.append("▄", style=Style(color=bottom_color))
            else:
                line.append(" ")
        lines.append(line)
    return lines
