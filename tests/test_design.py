"""Sync test: DESIGN.md palette matches code constants and styles.css."""

import re
from pathlib import Path

from dashboard import detail, logos, screens, watchlist_editor, widgets

ROOT = Path(__file__).resolve().parent.parent
DESIGN = ROOT / "DESIGN.md"
STYLES = ROOT / "src" / "dashboard" / "styles.css"


def _design_text() -> str:
    assert DESIGN.is_file(), "DESIGN.md must exist"
    return DESIGN.read_text(encoding="utf-8").lower()


def test_design_lists_every_python_colour_constant():
    text = _design_text()
    colours = set()
    for module in (widgets, screens, detail, watchlist_editor, logos):
        for name in dir(module):
            if "COLOR" not in name.upper():
                continue
            value = getattr(module, name)
            if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                colours.add(value.lower())
    colours.update(value.lower() for value in logos.ASSET_ACCENTS.values())
    assert colours, "no colour constants found in code"
    missing = sorted(colour for colour in colours if colour not in text)
    assert not missing, f"missing in DESIGN.md: {missing}"


def test_design_lists_every_styles_css_colour():
    text = _design_text()
    css_colours = {
        colour.lower()
        for colour in re.findall(r"#[0-9a-fA-F]{6}", STYLES.read_text(encoding="utf-8"))
    }
    assert css_colours
    missing = sorted(colour for colour in css_colours if colour not in text)
    assert not missing, f"missing in DESIGN.md: {missing}"


def test_design_lists_table_widths_and_thresholds():
    text = _design_text()
    for column, width in widgets.PRO_COLUMN_WIDTHS.items():
        assert re.search(rf"{column} {width}\b", text), (column, width)
    for width in (
        widgets.PRO_EXTENDED_MIN_WIDTH,
        widgets.PRO_FULL_MIN_WIDTH,
        widgets.PRO_MID_MIN_WIDTH,
    ):
        assert str(width) in text
    assert "80" in text and "104" in text and "10×8" in text
