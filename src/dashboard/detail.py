"""Full-screen asset detail: pixel chart, indicator report and layout."""

import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from rich.text import Text

from dashboard.analysis import (
    EMA_FAST,
    EMA_SLOW,
    MIN_HISTORY,
    ema,
)
from dashboard.config import DETAIL_DEFAULT_PERIOD, DETAIL_MAX_BARS
from dashboard.i18n import signal_label, t
from dashboard.logos import LOGO_LINES, LOGO_WIDTH, asset_accent, logo_lines
from dashboard.watchlist import currency_symbol
from dashboard.widgets import (
    COLOR_ACCENT,
    COLOR_DOWN,
    COLOR_FLAT,
    COLOR_MUTED,
    COLOR_STALE,
    COLOR_TEXT,
    COLOR_UP,
    PRO_SOURCE_LABELS,
    SIGNAL_COLORS,
    _display_metadata,
    _quote_status,
    change_color,
    format_percent_only,
    format_price,
    format_updated_at,
    format_volume,
    rsi_zone,
)

DETAIL_WIDE_MIN_WIDTH = 100
DETAIL_WIDE_MIN_HEIGHT = 39
COLOR_GRID = "#1e293b"
BRAILLE_BASE = 0x2800


@dataclass(frozen=True)
class _DetailContext:
    key: str
    currency: str
    ticker: str
    name: str
    accent: str
    is_crypto: bool
    quote: Any
    bars: list[Any]
    indicators: Any
    closes: list[float]
    period: int
    last_successful_age_seconds: Optional[float] = None


def _dash_price(value: Optional[float], currency: str) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    return format_price(value, currency)


def _signed_number(value: Optional[float]) -> str:
    if value is None or not math.isfinite(value):
        return "—"
    if abs(value) >= 1:
        return f"{value:+,.2f}"
    return f"{value:+.4f}"


def _is_finite(value: Any) -> bool:
    return (
        value is not None
        and isinstance(value, (int, float))
        and math.isfinite(float(value))
    )


def _detail_context(data) -> _DetailContext:
    spec = getattr(data, "spec", None)
    quote = getattr(data, "quote", None)
    bars = list(getattr(data, "bars", ()) or ())[-DETAIL_MAX_BARS:]
    indicators = getattr(data, "indicators", None)
    raw_period = getattr(data, "period", DETAIL_DEFAULT_PERIOD)
    raw_age = getattr(data, "last_successful_age_seconds", None)
    age_seconds = (
        float(raw_age)
        if isinstance(raw_age, (int, float)) and math.isfinite(float(raw_age))
        else None
    )
    try:
        period = max(1, int(raw_period))
    except (TypeError, ValueError):
        period = DETAIL_DEFAULT_PERIOD
    closes = [bar.close for bar in bars]
    if spec is not None:
        key = spec.key
        ticker, name = _display_metadata(key, spec)
        is_crypto = spec.kind == "crypto"
    elif quote is not None:
        key = (quote.symbol or "").lower()
        ticker = quote.symbol or "—"
        name = quote.name or ticker
        is_crypto = quote.source == "coingecko"
    else:
        key, ticker, name = "", "—", ""
        is_crypto = False
    accent = asset_accent(key) if key else COLOR_TEXT
    return _DetailContext(
        key=key,
        currency=currency_symbol(key),
        ticker=ticker,
        name=name,
        accent=accent,
        is_crypto=is_crypto,
        quote=quote,
        bars=bars,
        indicators=indicators,
        closes=closes,
        period=period,
        last_successful_age_seconds=age_seconds,
    )


def _bars_label(count: int, period: int) -> str:
    """Bar count text; shows count/period when fewer bars than requested."""
    if period > count:
        return t("detail_bars_of", count=count, period=period)
    return t("detail_bars", count=count)


def _clip_line(line: Text, width: int) -> Text:
    result = Text()
    result.append_text(line)
    if width <= 0:
        return Text()
    result.truncate(width, overflow="ellipsis")
    return result


def _join_lines(lines: list[Text]) -> Text:
    result = Text()
    for index, line in enumerate(lines):
        if index:
            result.append("\n")
        result.append_text(line)
    return result


def _field_line(label: str, value: str, *, value_style: str = COLOR_TEXT) -> Text:
    line = Text()
    line.append(f"  {label:<13} ", style=COLOR_MUTED)
    line.append(value, style=value_style)
    return line


def _bars_are_ohlc(bars: list[Any]) -> bool:
    return bool(bars) and all(
        getattr(bar, "has_ohlc", False)
        and _is_finite(getattr(bar, "high", None))
        and _is_finite(getattr(bar, "low", None))
        for bar in bars
    )


def _build_detail_header(ctx: _DetailContext, width: int) -> list[Text]:
    quote = ctx.quote
    indicators = ctx.indicators
    signal = indicators.signal if indicators is not None else None
    show_logo = width >= LOGO_WIDTH + 38
    text_width = max(1, width - (LOGO_WIDTH + 2 if show_logo else 0))

    line0 = Text()
    line0.append(ctx.ticker, style=f"bold {ctx.accent}")
    if ctx.name and ctx.name != ctx.ticker:
        line0.append(f" {ctx.name}", style=ctx.accent)
    if ctx.key:
        kind = t("detail_kind_crypto" if ctx.is_crypto else "detail_kind_stock")
        line0.append(f" · {kind}", style=COLOR_MUTED)

    line1 = Text()
    price = quote.price if quote is not None else None
    percent = quote.change_percent_24h if quote is not None else None
    change_abs = quote.change_24h if quote is not None else None
    line1.append(_dash_price(price, ctx.currency), style=f"bold {COLOR_TEXT}")
    line1.append("  24h ", style=COLOR_MUTED)
    if percent is None:
        line1.append("—", style=COLOR_MUTED)
    else:
        change_text = format_percent_only(percent)
        if _is_finite(change_abs):
            change_text += f" ({change_abs:+,.2f})"
        line1.append(change_text, style=f"bold {change_color(percent)}")
    line1.append("  ")
    if signal is None:
        line1.append(t("detail_signal"), style=COLOR_MUTED)
        line1.append("—", style=COLOR_MUTED)
    else:
        line1.append(
            f"{signal.icon} {signal_label(signal.label)}",
            style=f"bold {SIGNAL_COLORS[signal.label]}",
        )
        line1.append(f" ({signal.score:+d})", style=COLOR_TEXT)

    line2 = Text()
    source_label = "—"
    if quote is not None and quote.source:
        source_label = PRO_SOURCE_LABELS.get(quote.source, quote.source)
    status_text, status_color = _quote_status(
        quote, age_seconds=ctx.last_successful_age_seconds
    )
    updated_text = format_updated_at(quote.updated_at if quote is not None else None)
    line2.append(source_label, style=COLOR_MUTED)
    line2.append(" · ", style=COLOR_MUTED)
    line2.append(status_text, style=status_color)
    line2.append(" · ", style=COLOR_MUTED)
    line2.append(updated_text, style=COLOR_MUTED)

    line3 = Text()
    line3.append(
        t(
            "detail_period_label",
            bars=_bars_label(len(ctx.bars), ctx.period),
        ),
        style=COLOR_MUTED,
    )
    if ctx.bars:
        mode = t(
            "detail_mode_ohlc"
            if _bars_are_ohlc(ctx.bars)
            else "detail_mode_close_only"
        )
        line3.append(f" · {mode}", style=COLOR_MUTED)
    if any(getattr(bar, "synthetic_ts", False) for bar in ctx.bars):
        line3.append(
            " · " + t("detail_synthetic_timestamps"), style=COLOR_STALE
        )

    text_lines = [_clip_line(line, text_width) for line in (line0, line1, line2, line3)]
    logos = (
        logo_lines(ctx.key)
        if show_logo and ctx.key
        else [Text(" " * LOGO_WIDTH) for _ in range(LOGO_LINES)]
    )
    lines: list[Text] = []
    for index, text_line in enumerate(text_lines):
        if show_logo:
            combined = Text()
            combined.append_text(logos[index])
            combined.append("  ")
            combined.append_text(text_line)
            lines.append(_clip_line(combined, width))
        else:
            lines.append(text_line)
    return lines


def _format_bar_time(ts: int, span: int) -> str:
    moment = datetime.fromtimestamp(int(ts), tz=timezone.utc)
    return moment.strftime("%d/%m %H:%M") if span >= 86400 else moment.strftime("%H:%M")


def _bar_interval_label(bars: list[Any]) -> str:
    diffs = [
        int(later.ts) - int(earlier.ts)
        for earlier, later in zip(bars, bars[1:])
        if int(later.ts) > int(earlier.ts)
    ]
    if not diffs:
        return ""
    step = min(diffs)
    if step >= 86400 and step % 86400 == 0:
        return f"{step // 86400}d"
    if step >= 3600 and step % 3600 == 0:
        return f"{step // 3600}h"
    return f"{max(1, step // 60)}min"


def _build_detail_chart(ctx: _DetailContext, width: int, height: int) -> list[Text]:
    width = max(1, int(width))
    height = max(1, int(height))
    bars = [
        bar
        for bar in ctx.bars[-DETAIL_MAX_BARS:]
        if _is_finite(getattr(bar, "close", None))
    ]
    use_ohlc = _bars_are_ohlc(bars)

    title = Text()
    title.append(t("chart_title"), style=f"bold {ctx.accent}")
    title.append(
        " · " + _bars_label(len(bars), ctx.period), style=COLOR_MUTED
    )
    if bars:
        mode = t("detail_mode_ohlc" if use_ohlc else "detail_mode_close_only")
        title.append(f" · {mode}", style=COLOR_MUTED)
        interval = _bar_interval_label(bars)
        if interval:
            title.append(f" · {interval}", style=COLOR_MUTED)
        if any(getattr(bar, "synthetic_ts", False) for bar in bars):
            title.append(
                " · " + t("detail_synthetic_timestamps"), style=COLOR_STALE
            )
    if height == 1:
        return [_clip_line(title, width)]
    if not bars:
        placeholder = Text(t("chart_empty"), style=f"italic {COLOR_MUTED}")
        return [_clip_line(title, width), _clip_line(placeholder, width)][:height]

    closes = [float(bar.close) for bar in bars]
    top, bottom = max(closes), min(closes)
    if bottom == top:
        pad = max(abs(top) * 0.01, 1.0) if top != 0 else 1.0
        top += pad
        bottom -= pad

    show_axis = height >= 3
    show_labels = height >= 4
    plot_rows = max(
        1,
        height - 1 - (1 if show_axis else 0) - (1 if show_labels else 0),
    )
    if plot_rows == 1:
        level_rows = [0]
        level_values = [(top + bottom) / 2.0]
    else:
        level_rows = sorted(
            {
                0,
                round((plot_rows - 1) / 4),
                round((plot_rows - 1) / 2),
                round(3 * (plot_rows - 1) / 4),
                plot_rows - 1,
            }
        )
        level_values = [
            top - (top - bottom) * row / (plot_rows - 1) for row in level_rows
        ]
    labels = {
        row: _dash_price(value, ctx.currency)
        for row, value in zip(level_rows, level_values)
    }
    label_width = min(max(len(label) for label in labels.values()), max(4, width // 3))
    interior_w = max(1, width - label_width - 4)
    dot_cols = interior_w * 2
    dot_rows = plot_rows * 4

    if len(closes) == 1:
        samples = [closes[0]] * dot_cols
    elif dot_cols == 1:
        samples = [closes[-1]]
    else:
        samples = []
        last_index = len(closes) - 1
        for column in range(dot_cols):
            position = column * last_index / (dot_cols - 1)
            low = int(math.floor(position))
            high = min(last_index, low + 1)
            fraction = position - low
            samples.append(closes[low] + (closes[high] - closes[low]) * fraction)

    def value_to_y(value: float) -> int:
        ratio = (top - value) / (top - bottom)
        return max(0, min(dot_rows - 1, int(round(ratio * (dot_rows - 1)))))

    ys = [value_to_y(value) for value in samples]
    braille_bits = (
        (0x01, 0x02, 0x04, 0x40),
        (0x08, 0x10, 0x20, 0x80),
    )

    def add_dot(store: dict[tuple[int, int], int], x: int, y: int) -> None:
        if 0 <= x < dot_cols and 0 <= y < dot_rows:
            key = (x // 2, y // 4)
            store[key] = store.get(key, 0) | braille_bits[x % 2][y % 4]

    line_masks: list[dict[tuple[int, int], int]] = [{}, {}, {}]
    fill_masks: list[dict[tuple[int, int], int]] = [{}, {}, {}]
    grid_masks: dict[tuple[int, int], int] = {}

    def change_index(column: int) -> int:
        if column == 0:
            return 2
        if samples[column] > samples[column - 1]:
            return 0
        if samples[column] < samples[column - 1]:
            return 1
        return 2

    for level_row in level_rows:
        grid_y = min(dot_rows - 1, level_row * 4 + 1)
        for dot_x in range(0, dot_cols, 4):
            add_dot(grid_masks, dot_x, grid_y)

    for column in range(dot_cols):
        y = ys[column]
        index = change_index(column)
        if column > 0:
            previous_y = ys[column - 1]
            for line_y in range(min(previous_y, y), max(previous_y, y) + 1):
                add_dot(line_masks[index], column, line_y)
        add_dot(line_masks[index], column, y)
        add_dot(line_masks[index], column, min(dot_rows - 1, y + 1))
        for fill_y in range(y + 1, dot_rows):
            add_dot(fill_masks[index], column, fill_y)

    colors = (COLOR_UP, COLOR_DOWN, COLOR_FLAT)
    cell_masks: dict[tuple[int, int], int] = {}
    cell_colors: dict[tuple[int, int], str] = {}

    def merge_layer(
        store: dict[tuple[int, int], int], color: str, *, override: bool = False
    ) -> None:
        for key, mask in store.items():
            cell_masks[key] = cell_masks.get(key, 0) | mask
            if override or key not in cell_colors:
                cell_colors[key] = color

    for index, color in enumerate(colors):
        merge_layer(fill_masks[index], color)
    for index, color in enumerate(colors):
        merge_layer(line_masks[index], color, override=True)
    merge_layer(grid_masks, COLOR_GRID)

    lines = [_clip_line(title, width)]
    for row in range(plot_rows):
        row_text = Text()
        row_text.append(labels.get(row, "").rjust(label_width), style=COLOR_MUTED)
        row_text.append(" │ ", style=COLOR_MUTED)
        for column in range(interior_w):
            key = (column, row)
            mask = cell_masks.get(key, 0)
            if mask:
                row_text.append(
                    chr(BRAILLE_BASE | mask), style=cell_colors[key]
                )
            else:
                row_text.append(" ")
        lines.append(_clip_line(row_text, width))

    if show_axis:
        axis = Text()
        axis.append(" " * (label_width + 1) + "└", style=COLOR_MUTED)
        axis.append("─" * max(0, width - label_width - 2), style=COLOR_MUTED)
        lines.append(_clip_line(axis, width))

    if show_labels:
        span = int(bars[-1].ts) - int(bars[0].ts)
        start_label = _format_bar_time(int(bars[0].ts), span)
        middle_label = _format_bar_time(int(bars[len(bars) // 2].ts), span)
        end_label = _format_bar_time(int(bars[-1].ts), span)
        label_chars = [" "] * interior_w

        def put_label(position: int, label: str) -> None:
            clipped = label[:interior_w]
            position = max(0, min(interior_w - len(clipped), position))
            for offset, character in enumerate(clipped):
                label_chars[position + offset] = character

        put_label(0, start_label)
        put_label((interior_w - len(middle_label)) // 2, middle_label)
        put_label(interior_w - len(end_label), end_label)
        x_axis = Text()
        x_axis.append(" " * (label_width + 4), style=COLOR_MUTED)
        x_axis.append("".join(label_chars), style=COLOR_MUTED)
        lines.append(_clip_line(x_axis, width))
    return lines[:height]


def _rsi_zone(value: Optional[float]) -> Optional[str]:
    zone = rsi_zone(value)
    return t(f"zone_{zone}") if zone else None


def _rsi_style(value: Optional[float]) -> str:
    zone = rsi_zone(value)
    if zone == "overbought":
        return f"bold {COLOR_FLAT}"
    if zone == "oversold":
        return f"bold {COLOR_ACCENT}"
    return COLOR_TEXT


def _build_detail_report(
    ctx: _DetailContext,
    width: int,
    height: int,
    *,
    compact: bool,
) -> list[Text]:
    if height <= 0:
        return []
    quote = ctx.quote
    indicators = ctx.indicators
    closes = ctx.closes
    signal = indicators.signal if indicators is not None else None
    price = quote.price if quote is not None else None
    percent = quote.change_percent_24h if quote is not None else None
    change_abs = quote.change_24h if quote is not None else None
    high = quote.day_high if quote is not None else None
    low = quote.day_low if quote is not None else None
    volume = quote.volume if quote is not None else None

    rsi_value = indicators.rsi if indicators is not None else None
    rsi_text = (
        f"{rsi_value:.1f}"
        if rsi_value is not None and math.isfinite(rsi_value)
        else "—"
    )
    ema_fast_text = "—"
    ema_slow_text = "—"
    if len(closes) >= MIN_HISTORY:
        ema_fast_text = _dash_price(ema(closes, EMA_FAST), ctx.currency)
        ema_slow_text = _dash_price(ema(closes, EMA_SLOW), ctx.currency)
    gap = indicators.ema_gap if indicators is not None else None
    macd_result = indicators.macd if indicators is not None else None
    macd_text = _signed_number(macd_result.macd if macd_result else None)
    macd_signal_text = _signed_number(macd_result.signal if macd_result else None)
    macd_hist_text = _signed_number(macd_result.histogram if macd_result else None)
    histogram_pct = macd_result.histogram_pct if macd_result else None
    bollinger = indicators.bollinger if indicators is not None else None
    bollinger_mid = _dash_price(bollinger.mid if bollinger else None, ctx.currency)
    bollinger_upper = _dash_price(bollinger.upper if bollinger else None, ctx.currency)
    bollinger_lower = _dash_price(bollinger.lower if bollinger else None, ctx.currency)
    atr_result = indicators.atr if indicators is not None else None
    atr_label = (
        t("atr_proxy") if atr_result is not None and atr_result.is_proxy else "ATR%"
    )
    atr_text = (
        f"{atr_result.value_percent:.2f}%"
        if atr_result is not None and math.isfinite(atr_result.value_percent)
        else "—"
    )

    finite_closes = [value for value in closes if math.isfinite(value)]
    min_price = min(finite_closes) if finite_closes else None
    max_price = max(finite_closes) if finite_closes else None
    source_label = "—"
    if quote is not None and quote.source:
        source_label = PRO_SOURCE_LABELS.get(quote.source, quote.source)
    status_text, status_color = _quote_status(
        quote, age_seconds=ctx.last_successful_age_seconds
    )
    updated_text = format_updated_at(quote.updated_at if quote is not None else None)
    volume_label = t("volume_24h" if ctx.is_crypto else "volume_day")
    range_label = t("range_24h" if ctx.is_crypto else "range_day")
    bars_mode = t(
        "detail_mode_ohlc"
        if _bars_are_ohlc(ctx.bars)
        else "detail_mode_close_only"
    )
    timestamps = (
        t("timestamps_synthetic")
        if any(getattr(bar, "synthetic_ts", False) for bar in ctx.bars)
        else t("timestamps_real")
    )

    signal_line = Text()
    signal_line.append(t("detail_signal").rstrip() + "  ", style=COLOR_MUTED)
    if signal is None:
        signal_line.append("—", style=COLOR_MUTED)
    else:
        signal_line.append(
            f"{signal.icon} {signal_label(signal.label)}",
            style=f"bold {SIGNAL_COLORS[signal.label]}",
        )
        signal_line.append(f" ({signal.score:+d})", style=COLOR_TEXT)

    if compact:
        lines: list[Text] = [signal_line]
        reasons_line = Text()
        reasons_line.append(t("reasons"), style=COLOR_MUTED)
        if signal is not None and signal.reasons:
            reasons_line.append(" · ".join(signal.reasons), style=COLOR_TEXT)
        else:
            reasons_line.append("—", style=COLOR_MUTED)
        lines.append(reasons_line)

        averages = Text()
        averages.append("RSI(14) ", style=COLOR_MUTED)
        averages.append(rsi_text, style=COLOR_TEXT)
        averages.append(" · EMA(9) ", style=COLOR_MUTED)
        averages.append(ema_fast_text, style=COLOR_TEXT)
        averages.append(" · EMA(21) ", style=COLOR_MUTED)
        averages.append(ema_slow_text, style=COLOR_TEXT)
        averages.append(" · GAP ", style=COLOR_MUTED)
        averages.append(format_percent_only(gap), style=f"bold {change_color(gap)}")
        lines.append(averages)

        macd_line = Text()
        macd_line.append("MACD ", style=COLOR_MUTED)
        macd_line.append(macd_text, style=COLOR_TEXT)
        macd_line.append(" · " + t("macd_signal").removeprefix("MACD ") + " ", style=COLOR_MUTED)
        macd_line.append(macd_signal_text, style=COLOR_TEXT)
        macd_line.append(" · hist ", style=COLOR_MUTED)
        macd_line.append(macd_hist_text, style=COLOR_TEXT)
        macd_line.append(" (", style=COLOR_MUTED)
        macd_line.append(format_percent_only(histogram_pct), style=COLOR_TEXT)
        macd_line.append(")", style=COLOR_MUTED)
        lines.append(macd_line)

        bollinger_line = Text()
        bollinger_line.append(t("bollinger_mid") + " ", style=COLOR_MUTED)
        bollinger_line.append(bollinger_mid, style=COLOR_TEXT)
        bollinger_line.append(" · " + t("bollinger_upper") + " ", style=COLOR_MUTED)
        bollinger_line.append(bollinger_upper, style=COLOR_TEXT)
        bollinger_line.append(" · " + t("bollinger_lower") + " ", style=COLOR_MUTED)
        bollinger_line.append(bollinger_lower, style=COLOR_TEXT)
        lines.append(bollinger_line)

        risk_line = Text()
        risk_line.append(atr_label + " ", style=COLOR_MUTED)
        risk_line.append(atr_text, style=COLOR_TEXT)
        risk_line.append(f" · {volume_label} ", style=COLOR_MUTED)
        risk_line.append(format_volume(volume), style=COLOR_TEXT)
        lines.append(risk_line)

        range_line = Text()
        range_line.append(f"{range_label} ", style=COLOR_MUTED)
        range_line.append(
            f"{_dash_price(high, ctx.currency)} / {_dash_price(low, ctx.currency)}",
            style=COLOR_TEXT,
        )
        range_line.append(" · min ", style=COLOR_MUTED)
        range_line.append(_dash_price(min_price, ctx.currency), style=COLOR_TEXT)
        range_line.append(" · max ", style=COLOR_MUTED)
        range_line.append(_dash_price(max_price, ctx.currency), style=COLOR_TEXT)
        lines.append(range_line)

        lines.append(Text(t("disclaimer"), style=f"italic {COLOR_MUTED}"))
    else:
        lines = [Text(t("report_title"), style=f"bold {ctx.accent}"), signal_line]
        if signal is not None and signal.reasons:
            for reason in signal.reasons:
                reason_line = Text()
                reason_line.append("  · ", style=COLOR_MUTED)
                reason_line.append(reason, style=COLOR_TEXT)
                lines.append(reason_line)
        else:
            lines.append(Text("  · —", style=COLOR_MUTED))
        lines.append(Text())
        lines.append(Text(t("price_session"), style=f"bold {COLOR_MUTED}"))
        lines.append(_field_line(t("price"), _dash_price(price, ctx.currency)))
        if percent is None:
            change_value, change_style = "—", COLOR_MUTED
        else:
            change_value = format_percent_only(percent)
            if _is_finite(change_abs):
                change_value += f" ({change_abs:+,.2f})"
            change_style = f"bold {change_color(percent)}"
        lines.append(_field_line("24h", change_value, value_style=change_style))
        lines.append(
            _field_line(
                range_label,
                f"{_dash_price(high, ctx.currency)} / {_dash_price(low, ctx.currency)}",
            )
        )
        lines.append(_field_line(volume_label, format_volume(volume)))
        lines.append(
            _field_line(
                t("range_period_bars", count=len(ctx.bars)),
                f"min {_dash_price(min_price, ctx.currency)} · max {_dash_price(max_price, ctx.currency)}",
            )
        )
        lines.append(Text())
        lines.append(Text(t("indicators"), style=f"bold {COLOR_MUTED}"))
        zone = _rsi_zone(rsi_value)
        rsi_value_text = f"{rsi_text} ({zone})" if zone else rsi_text
        lines.append(
            _field_line(
                "RSI(14)", rsi_value_text, value_style=_rsi_style(rsi_value)
            )
        )
        lines.append(_field_line("EMA(9)", ema_fast_text))
        lines.append(_field_line("EMA(21)", ema_slow_text))
        lines.append(
            _field_line(
                "GAP", format_percent_only(gap), value_style=f"bold {change_color(gap)}"
            )
        )
        lines.append(_field_line("MACD", macd_text))
        lines.append(_field_line(t("macd_signal"), macd_signal_text))
        lines.append(
            _field_line(
                t("macd_hist"),
                f"{macd_hist_text} ({format_percent_only(histogram_pct)})",
            )
        )
        lines.append(_field_line(t("bollinger_mid"), bollinger_mid))
        lines.append(_field_line(t("bollinger_upper"), bollinger_upper))
        lines.append(_field_line(t("bollinger_lower"), bollinger_lower))
        lines.append(_field_line(atr_label, atr_text))
        lines.append(Text())
        lines.append(Text(t("data"), style=f"bold {COLOR_MUTED}"))
        lines.append(_field_line(t("source"), source_label))
        state_line = Text()
        state_line.append(f"  {t('state'):<13} ", style=COLOR_MUTED)
        state_line.append(status_text, style=status_color)
        state_line.append(" · ", style=COLOR_MUTED)
        state_line.append(updated_text, style=COLOR_MUTED)
        lines.append(state_line)
        lines.append(_field_line(t("bars"), f"{len(ctx.bars)} · {bars_mode}"))
        lines.append(_field_line(t("timestamps"), timestamps))
        lines.append(Text())
        lines.append(Text(t("disclaimer"), style=f"italic {COLOR_MUTED}"))

    return [_clip_line(line, width) for line in lines[:height]]


def build_detail_screen(data, width: int, height: int) -> Text:
    """Render the full-screen asset detail view for the given terminal size."""
    width = max(1, int(width))
    height = max(1, int(height))
    ctx = _detail_context(data)
    lines = _build_detail_header(ctx, width)[:height]
    if len(lines) >= height:
        return _join_lines(lines)
    lines.append(Text("─" * width, style=COLOR_GRID))
    remaining = height - len(lines)
    if remaining <= 0:
        return _join_lines(lines[:height])

    wide = width >= DETAIL_WIDE_MIN_WIDTH and height >= DETAIL_WIDE_MIN_HEIGHT
    if wide:
        report_width = max(42, min(46, width // 3))
        chart_width = width - report_width - 2
        wide = chart_width >= 30

    if wide:
        chart_lines = _build_detail_chart(ctx, chart_width, remaining)
        report_lines = _build_detail_report(
            ctx, report_width, remaining, compact=False
        )
        for index in range(remaining):
            left = chart_lines[index] if index < len(chart_lines) else Text()
            right = report_lines[index] if index < len(report_lines) else Text()
            combined = Text()
            combined.append_text(left)
            padding = chart_width - len(left.plain)
            if padding > 0:
                combined.append(" " * padding)
            combined.append("  ")
            combined.append_text(right)
            lines.append(_clip_line(combined, width))
    else:
        report_height = min(8, max(1, remaining - 5))
        report_lines = _build_detail_report(ctx, width, report_height, compact=True)
        chart_height = max(0, remaining - len(report_lines))
        if chart_height > 0:
            lines.extend(_build_detail_chart(ctx, width, chart_height))
        lines.extend(report_lines)
    return _join_lines(lines[:height])
