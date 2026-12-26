"""Tests for system/manual language selection, PT-PT/EN output and Ctrl+P."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from dashboard import i18n, main as main_module
from dashboard.alerts import Alert, AlertRules, AssetAlertRule, evaluate
from dashboard.backtest import format_json, format_text, build_parser, MetricRow, BacktestResult
from dashboard.detail import build_detail_screen
from dashboard.notifications import format_summary
from dashboard.screens import DashboardScreen
from dashboard.service import DetailData
from dashboard.analysis import compute_indicators
from dashboard.models import Quote
from dashboard.series import Bar
from dashboard.widgets import build_table_header, build_table_row, pro_column_widths, PRO_FULL_COLUMNS


def _quote(**overrides):
    data = dict(
        symbol="BTC",
        name="Bitcoin",
        price=50000.0,
        change_24h=1000.0,
        change_percent_24h=2.0,
        updated_at=None,
        source="coingecko",
        volume=1000.0,
        day_high=51000.0,
        day_low=49000.0,
    )
    data.update(overrides)
    return Quote(**data)


def _detail_data(**overrides):
    bars = [
        Bar(
            ts=1_767_225_600 + i * 3600,
            close=100.0 + i,
            high=101.0 + i,
            low=99.0 + i,
            has_ohlc=True,
            synthetic_ts=False,
        )
        for i in range(60)
    ]
    data = dict(
        spec=SimpleNamespace(key="bitcoin", kind="crypto", ticker="BTC", name="Bitcoin"),
        quote=_quote(),
        bars=[
            Bar(
                ts=bar.ts,
                close=bar.close,
                high=bar.high,
                low=bar.low,
                has_ohlc=bar.has_ohlc,
                synthetic_ts=True,
            )
            for bar in bars
        ],
        indicators=compute_indicators(bars),
    )
    data.update(overrides)
    return DetailData(**data)


def _backtest_result():
    row = MetricRow(
        asset="bitcoin",
        signal="COMPRA",
        n=3,
        hit_rate=0.667,
        ci_low=0.2,
        ci_high=0.9,
        avg_return_pct=1.5,
        median_return_pct=1.0,
        best_return_pct=3.0,
        worst_return_pct=-1.0,
        max_adverse_excursion_pct=-2.0,
        threshold=None,
    )
    return BacktestResult(
        rows=[row],
        points=[object()],
        assets=["bitcoin"],
    )


@pytest.mark.parametrize(
    ("locale_value", "expected"),
    [
        ("pt_PT.UTF-8", "pt-PT"),
        ("pt_BR.UTF-8", "pt-PT"),
        ("pt", "pt-PT"),
        ("en_US.UTF-8", "en"),
        ("C.UTF-8", "en"),
        ("fr_FR.UTF-8", "en"),
    ],
)
def test_detect_system_language(locale_value, expected):
    env = {"LANG": locale_value}
    assert i18n.detect_system_language(env) == expected


def test_saved_language_overrides_system_locale(tmp_path, monkeypatch):
    settings = tmp_path / "settings.toml"
    monkeypatch.setenv("LC_ALL", "pt_PT.UTF-8")
    assert i18n.configure_language(settings) == "pt-PT"
    assert i18n.save_language("en", settings) is True
    assert 'language = "en"' in settings.read_text(encoding="utf-8")
    assert i18n.configure_language(settings) == "en"

    settings.write_text("language = 'pt-PT'\n", encoding="utf-8")
    assert i18n.configure_language(settings) == "pt-PT"

    settings.write_text("not = [valid", encoding="utf-8")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    assert i18n.configure_language(settings) == "en"


def test_error_reason_key_maps_technical_errors():
    assert i18n.error_reason_key(None) is None
    assert i18n.error_reason_key("timeout") == "timeout"
    assert i18n.error_reason_key("Timeout: read timed out") == "timeout"
    assert i18n.error_reason_key("Rate limited (429) — retry after 60s") == "rate_limit"
    assert i18n.error_reason_key("Unauthorized — crumb/cookies") == "auth"
    assert i18n.error_reason_key("Request error: connection reset") == "network"
    assert i18n.error_reason_key("Parse error: bad JSON") == "parse"
    assert i18n.error_reason_key("No price data returned") == "parse"
    assert i18n.error_reason_key("unexpected internal detail") == "network"
    i18n.set_language(i18n.LANGUAGE_PT_PT)
    assert i18n.error_reason_label("Rate limited (429)") == "limite de pedidos"
    i18n.set_language(i18n.LANGUAGE_EN)
    try:
        assert i18n.error_reason_label("Rate limited (429)") == "rate limit"
    finally:
        i18n.set_language(i18n.LANGUAGE_PT_PT)


def test_english_tui_detail_notifications_and_backtest():
    i18n.set_language("en")
    try:
        quote = _quote()
        history = [100.0 + i for i in range(30)]
        columns = PRO_FULL_COLUMNS
        widths = pro_column_widths(columns, 116)
        header = build_table_header(columns, widths).plain
        row = build_table_row("bitcoin", quote, history, columns, widths).plain
        assert "ASSET" in header and "PRICE" in header and "SIGNAL" in header
        assert "TREND" in header and "SOURCE" in header and "STATUS" in header
        assert "BUY" in row and "live" in row
        assert "COMPRA" not in row

        detail = build_detail_screen(_detail_data(), 118, 39).plain
        for expected in (
            "CHART",
            "ASSET REPORT",
            "Signal",
            "Trend:",
            "BUY",
            "PRICE & SESSION",
            "Price",
            "INDICATORS",
            "DATA",
            "Source",
            "Status",
            "not financial advice",
            "synthetic timestamps",
        ):
            assert expected in detail, expected
        assert "GRÁFICO" not in detail
        assert "RELATÓRIO" not in detail
        assert "COMPRA" not in detail
        assert "Sinal" not in detail

        rules = AlertRules(
            percent_change_abs=5.0,
            signal_change=False,
            ema_cross=False,
            first_cycle_baseline=False,
            cooldown_minutes=0,
            asset_rules=(AssetAlertRule("bitcoin", price_above=100.0),),
        )
        result = evaluate(
            "bitcoin",
            SimpleNamespace(
                symbol="BTC",
                price=112.0,
                change_percent_24h=10.0,
                error=None,
            ),
            [],
            {"ts": 100, "signal": "MANTER"},
            None,
            rules,
            1000,
        )
        messages = [alert.message for alert in result.alerts]
        assert "BTC: price $112.00 above $100.00" in messages
        assert "BTC: +10.00% in 24h" in messages
        title, body = format_summary([Alert("bitcoin", "x", "BTC: +10.00% in 24h", 1)])
        assert title == "Dashboard: 1 alert(s)"
        assert body == "BTC: +10.00% in 24h"

        text = format_text(_backtest_result())
        assert "Signal performance" in text
        assert "Asset" in text and "Signal" in text and "BUY" in text
        assert "Warning: past performance is not predictive" in text
        assert "Desempenho" not in text
        assert "COMPRA" not in text
        assert "past performance is not predictive" in format_json(_backtest_result())
        assert "Offline signal backtest" in build_parser().format_help()
        assert i18n.t("section_psi20") == "PSI-20 · LISBON"
    finally:
        i18n.set_language("pt-PT")


def test_portuguese_labels_are_consistent_in_tui_and_detail():
    i18n.set_language("pt-PT")
    quote = _quote()
    history = [100.0 + i for i in range(30)]
    columns = PRO_FULL_COLUMNS
    widths = pro_column_widths(columns, 116)
    header = build_table_header(columns, widths).plain
    row = build_table_row("bitcoin", quote, history, columns, widths).plain
    assert "ATIVO" in header and "PREÇO" in header and "SINAL" in header
    assert "TENDÊNCIA" in header and "FONTE" in header and "ESTADO" in header
    assert "ASSET" not in header and "PRICE" not in header and "TREND" not in header
    assert "COMPRA" in row and "direto" in row

    detail = build_detail_screen(_detail_data(), 118, 39).plain
    for expected in (
        "GRÁFICO",
        "RELATÓRIO DO ATIVO",
        "Sinal",
        "PREÇO & SESSÃO",
        "INDICADORES",
        "DADOS",
        "não é aconselhamento financeiro",
        "tempos sintéticos",
    ):
        assert expected in detail, expected
    for forbidden in (
        "CHART",
        "ASSET REPORT",
        "live",
        "not financial advice",
        "close-only",
        "Bollinger mid",
        "ATR% (proxy)",
    ):
        assert forbidden not in detail, forbidden
    assert i18n.t("section_psi20") == "PSI-20 · LISBOA"


@pytest.mark.asyncio
async def test_ctrl_p_command_palette_switches_language_and_persists(monkeypatch):
    app = main_module.DashboardApp()

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(app._service, "start", noop)
    monkeypatch.setattr(app._service, "stop", noop)
    monkeypatch.setattr(app._service, "refresh_all", noop)

    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "dashboard-crypto-stocks" / "settings.toml"

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, DashboardScreen)
        assert i18n.get_language() == "pt-PT"
        assert screen.active_bindings["r"].binding.description == "Atualizar"
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Idioma: English" in commands

        await pilot.press("ctrl+p")
        await pilot.pause()
        await pilot.press(*"english")
        await pilot.pause()
        await pilot.press("enter")
        for _ in range(20):
            await pilot.pause()
            if i18n.get_language() == "en":
                break

        assert i18n.get_language() == "en"
        assert settings.exists()
        assert 'language = "en"' in settings.read_text(encoding="utf-8")
        assert app.title == "Crypto & Stocks Terminal"
        assert "…" in screen._cards["bitcoin"].renderable.plain
        assert "N/A" not in screen._cards["bitcoin"].renderable.plain
        assert screen.active_bindings["r"].binding.description == "Refresh"
        assert "CRYPTOCURRENCIES" in screen.query_one("#crypto-title").renderable.plain
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Language: Português (Portugal)" in commands

        await app.action_set_language("pt-PT")
        await pilot.pause()
        assert i18n.get_language() == "pt-PT"
        assert 'language = "pt-PT"' in settings.read_text(encoding="utf-8")
        assert "…" in screen._cards["bitcoin"].renderable.plain
        assert "N/D" not in screen._cards["bitcoin"].renderable.plain


def test_notifications_setting_defaults_off_and_persists_with_language(tmp_path):
    settings = tmp_path / "settings.toml"
    assert i18n.load_notifications_enabled(settings) is False
    assert i18n.save_notifications_enabled(True, settings) is True
    assert i18n.load_notifications_enabled(settings) is True
    assert i18n.save_language("en", settings) is True
    text = settings.read_text(encoding="utf-8")
    assert 'language = "en"' in text
    assert "notifications_enabled = true" in text
    assert i18n.load_saved_language(settings) == "en"
    assert i18n.load_notifications_enabled(settings) is True

    assert i18n.save_notifications_enabled(False, settings) is True
    text = settings.read_text(encoding="utf-8")
    assert 'language = "en"' in text
    assert "notifications_enabled = false" in text
    assert i18n.load_notifications_enabled(settings) is False
    assert i18n.save_notifications_enabled("yes", settings) is False

    settings.write_text("not = [valid", encoding="utf-8")
    assert i18n.load_notifications_enabled(settings) is False


def test_dashboard_app_loads_saved_notifications_setting():
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "dashboard-crypto-stocks" / "settings.toml"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text("notifications_enabled = true\n", encoding="utf-8")
    app = main_module.DashboardApp()
    assert app._service.notifications_enabled is True


@pytest.mark.asyncio
async def test_palette_toggles_notifications_off_by_default_and_persists(monkeypatch):
    app = main_module.DashboardApp()

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(app._service, "start", noop)
    monkeypatch.setattr(app._service, "stop", noop)
    monkeypatch.setattr(app._service, "refresh_all", noop)
    settings = Path(os.environ["XDG_CONFIG_HOME"]) / "dashboard-crypto-stocks" / "settings.toml"

    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert app._service.notifications_enabled is False
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Ativar notificações" in commands
        assert "Desativar notificações" not in commands

        await app.action_toggle_notifications()
        await pilot.pause()
        assert app._service.notifications_enabled is True
        assert "notifications_enabled = true" in settings.read_text(encoding="utf-8")
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Desativar notificações" in commands

        await app.action_set_language(i18n.LANGUAGE_EN)
        await pilot.pause()
        text = settings.read_text(encoding="utf-8")
        assert 'language = "en"' in text
        assert "notifications_enabled = true" in text
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Disable notifications" in commands

        await app.action_toggle_notifications()
        await pilot.pause()
        assert app._service.notifications_enabled is False
        text = settings.read_text(encoding="utf-8")
        assert 'language = "en"' in text
        assert "notifications_enabled = false" in text
        commands = [cmd.title for cmd in app.get_system_commands(screen)]
        assert "Enable notifications" in commands
    i18n.set_language(i18n.LANGUAGE_PT_PT)
