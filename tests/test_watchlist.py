"""Tests for TOML watchlist loading, validation and defaults."""

import json
import logging

from dashboard.config import default_watchlist_path
from dashboard.watchlist import (
    MAX_NAME_LENGTH,
    AlertRules,
    AssetSpec,
    default_watchlist,
    load_watchlist,
)


def _write(tmp_path, text):
    path = tmp_path / "watchlist.toml"
    path.write_text(text.strip(), encoding="utf-8")
    return path


def test_missing_file_returns_builtin_defaults_without_creating_it(tmp_path):
    path = tmp_path / "missing" / "watchlist.toml"
    watchlist = load_watchlist(path)

    assert watchlist.source == "defaults"
    assert watchlist.error is None
    assert [spec.key for spec in watchlist.crypto] == [
        "bitcoin",
        "ethereum",
        "solana",
        "zcash",
    ]
    assert [spec.key for spec in watchlist.stocks] == [
        "AMD",
        "ANT",
        "NVDA",
        "TSLA",
        "META",
        "SPCX",
        "AAPL",
        "IBM",
        "GOOGL",
        "SNDK",
    ]
    assert watchlist.crypto[0] == AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin")
    ant = next(spec for spec in watchlist.stocks if spec.key == "ANT")
    assert ant.ticker == "ANT" and ant.name == "Anthropic"
    assert watchlist.alerts == AlertRules()
    assert not path.exists()
    assert not path.parent.exists()


def test_default_path_respects_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert default_watchlist_path() == (
        tmp_path / "dashboard-crypto-stocks" / "watchlist.toml"
    )


def test_alert_defaults_are_per_kind_and_shared_with_parser(tmp_path):
    defaults = AlertRules()
    crypto = defaults.for_kind("crypto")
    assert (
        crypto.cooldown_minutes,
        crypto.percent_change_abs,
        crypto.rsi_high,
        crypto.rsi_low,
        crypto.signal_change,
        crypto.ema_cross,
    ) == (120, 10.0, 80.0, 20.0, False, False)
    stock = defaults.for_kind("stock")
    assert (
        stock.cooldown_minutes,
        stock.percent_change_abs,
        stock.rsi_high,
        stock.rsi_low,
        stock.signal_change,
        stock.ema_cross,
    ) == (30, 5.0, 70.0, 30.0, False, False)
    assert defaults.first_cycle_baseline is True
    assert defaults.baseline_max_age_hours == 24.0

    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"
[alerts]
""",
    )
    loaded = load_watchlist(path)
    assert loaded.error is None
    assert loaded.alerts == defaults


def test_alert_kind_tables_override_shared_values(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"
[[stock]]
symbol = "AMD"
[alerts]
cooldown_minutes = 45
percent_change_abs = 6.0
rsi_high = 76
rsi_low = 24
signal_change = true
[alerts.crypto]
cooldown_minutes = 180
rsi_high = 85
[alerts.stock]
ema_cross = true
""",
    )
    loaded = load_watchlist(path)
    assert loaded.error is None
    crypto = loaded.alerts.for_kind("crypto")
    assert (
        crypto.cooldown_minutes,
        crypto.percent_change_abs,
        crypto.rsi_high,
        crypto.rsi_low,
        crypto.signal_change,
        crypto.ema_cross,
    ) == (180, 6.0, 85.0, 24.0, True, False)
    stock = loaded.alerts.for_kind("stock")
    assert (
        stock.cooldown_minutes,
        stock.percent_change_abs,
        stock.rsi_high,
        stock.rsi_low,
        stock.signal_change,
        stock.ema_cross,
    ) == (45, 6.0, 76.0, 24.0, True, True)


def test_alert_kind_tables_keep_other_kind_defaults(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"
[[stock]]
symbol = "AMD"
[alerts.crypto]
percent_change_abs = 12.0
""",
    )
    loaded = load_watchlist(path)
    assert loaded.error is None
    assert loaded.alerts.for_kind("crypto").percent_change_abs == 12.0
    assert loaded.alerts.for_kind("crypto").cooldown_minutes == 120
    assert loaded.alerts.for_kind("stock").percent_change_abs == 5.0
    assert loaded.alerts.for_kind("stock").rsi_high == 70.0


def test_valid_watchlist_custom_order_names_tickers_and_alerts(tmp_path):
    path = _write(
        tmp_path,
        """
[alerts]
cooldown_minutes = 10
percent_change_abs = 3.5
rsi_high = 80
rsi_low = 20
signal_change = false
ema_cross = true
first_cycle_baseline = false
baseline_max_age_hours = 12

[[crypto]]
id = " Solana "
symbol = "solx"
name = "Solana Custom"

[[crypto]]
id = "bitcoin"

[[stock]]
symbol = "amd"
name = "AMD Custom"

[[stock]]
symbol = "nvda"

[[alerts.asset]]
asset = "SOLANA"
price_above = 250
price_below = 100

[[alerts.asset]]
asset = "amd"
price_above = 300
""",
    )
    watchlist = load_watchlist(path)

    assert watchlist.source == "file"
    assert watchlist.error is None
    assert [spec.key for spec in watchlist.crypto] == ["solana", "bitcoin"]
    assert watchlist.crypto[0] == AssetSpec(
        "solana", "crypto", "solx", "Solana Custom"
    )
    assert watchlist.crypto[1] == AssetSpec("bitcoin", "crypto", "BTC", "Bitcoin")
    assert [spec.key for spec in watchlist.stocks] == ["AMD", "NVDA"]
    assert watchlist.stocks[0] == AssetSpec("AMD", "stock", "AMD", "AMD Custom")
    assert watchlist.stocks[1] == AssetSpec("NVDA", "stock", "NVDA", "NVIDIA")

    alerts = watchlist.alerts
    assert alerts.cooldown_minutes == 10
    assert alerts.percent_change_abs == 3.5
    assert alerts.rsi_high == 80.0
    assert alerts.rsi_low == 20.0
    assert alerts.signal_change is False
    assert alerts.ema_cross is True
    assert alerts.first_cycle_baseline is False
    assert alerts.baseline_max_age_hours == 12.0
    assert [(r.asset, r.price_above, r.price_below) for r in alerts.asset_rules] == [
        ("solana", 250.0, 100.0),
        ("AMD", 300.0, None),
    ]


def test_one_empty_asset_section_is_valid(tmp_path):
    path = _write(
        tmp_path,
        """
[[stock]]
symbol = "AMD"
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.crypto == ()
    assert len(watchlist.stocks) == 1


def test_crypto_only_file_is_valid(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"
name = "Digital Gold"
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.stocks == ()
    assert watchlist.crypto[0].name == "Digital Gold"


def test_empty_both_sections_is_invalid_and_returns_defaults(tmp_path):
    path = _write(
        tmp_path,
        """
[alerts]
cooldown_minutes = 15
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "defaults"
    assert watchlist.error
    assert len(watchlist.crypto) == 4
    assert len(watchlist.stocks) == 10
    assert len(watchlist.psi20) == 5


def test_invalid_toml_returns_defaults_with_readable_error(tmp_path, caplog):
    path = _write(tmp_path, "[[crypto]\nid = 'bitcoin'")
    with caplog.at_level(logging.ERROR, logger="dashboard.watchlist"):
        watchlist = load_watchlist(path)
    errors = [r for r in caplog.records if r.name == "dashboard.watchlist"]
    assert len(errors) == 1
    assert watchlist.source == "defaults"
    assert watchlist.error and "não foi possível ler a lista" in watchlist.error
    assert len(watchlist.all_specs()) == 19


def test_unreadable_utf8_file_returns_defaults_with_error(tmp_path):
    path = tmp_path / "watchlist.toml"
    path.write_bytes(b"\xff\xfe\x00")
    watchlist = load_watchlist(path)
    assert watchlist.source == "defaults"
    assert watchlist.error


def test_duplicate_keys_across_sections_fail(tmp_path):
    for text in (
        """
[[crypto]]
id = "amd"
[[stock]]
symbol = "AMD"
""",
        """
[[crypto]]
id = "bitcoin"
[[crypto]]
id = "BITCOIN"
""",
        """
[[stock]]
symbol = "amd"
[[stock]]
symbol = "AMD"
""",
        """
[[stock]]
symbol = "EDP.LS"
[[psi20]]
symbol = "edp.ls"
""",
    ):
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults"
        assert watchlist.error and "chave de ativo duplicada" in watchlist.error


def test_missing_required_asset_key_fails(tmp_path):
    for text in (
        "[[crypto]]\nname = 'No id'",
        "[[stock]]\nname = 'No symbol'",
        "[[crypto]]\nid = '   '",
        "[[stock]]\nsymbol = ''",
    ):
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults"
        assert watchlist.error


def test_invalid_tickers_fail(tmp_path):
    for bad in ("", "TOO-LONG-TICKER", "bad space", "bad/slash", "abcdefghijk"):
        text = f'[[crypto]]\nid = "bitcoin"\nsymbol = "{bad}"'
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults", bad
        assert watchlist.error and "symbol" in watchlist.error


def test_valid_ticker_characters_include_dot_caret_equals_dash(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"
symbol = "^BTC-USD"
name = "Bitcoin USD"
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.crypto[0].ticker == "^BTC-USD"


def test_invalid_names_fail(tmp_path):
    for bad in (
        "",
        "   ",
        "Line\nBreak",
        "Bad\tTab",
        "x" * (MAX_NAME_LENGTH + 1),
    ):
        text = f'[[crypto]]\nid = "bitcoin"\nname = {json.dumps(bad)}'
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults", bad
        assert watchlist.error and "name" in watchlist.error


def test_max_length_name_is_accepted(tmp_path):
    name = "x" * MAX_NAME_LENGTH
    path = _write(tmp_path, f'[[crypto]]\nid = "bitcoin"\nname = "{name}"')
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.crypto[0].name == name


def test_unknown_field_and_wrong_types_fail(tmp_path):
    for text in (
        '[[crypto]]\nid = "bitcoin"\nextra = 1',
        "crypto = [1, 2]",
        "[[stock]]\nsymbol = 123",
        'unknown_top = "x"',
    ):
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults"
        assert watchlist.error


def test_unknown_alert_asset_reference_is_invalid(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"

[[alerts.asset]]
asset = "ethereum"
price_above = 100
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "defaults"
    assert watchlist.error and "não corresponde" in watchlist.error


def test_alert_reference_lookup_is_case_insensitive_for_stocks(tmp_path):
    path = _write(
        tmp_path,
        """
[[stock]]
symbol = "AMD"
name = "AMD Custom"

[[alerts.asset]]
asset = "amd"
price_below = 100
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.alerts.asset_rules[0].asset == "AMD"


def test_duplicate_alert_asset_rules_fail(tmp_path):
    path = _write(
        tmp_path,
        """
[[crypto]]
id = "bitcoin"

[[alerts.asset]]
asset = "bitcoin"
price_above = 100

[[alerts.asset]]
asset = "BITCOIN"
price_below = 50
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "defaults"
    assert watchlist.error and "regra duplicada em alerts.asset" in watchlist.error


def test_invalid_alert_values_fail(tmp_path):
    cases = (
        "cooldown_minutes = 0",
        "cooldown_minutes = 1.5",
        "cooldown_minutes = true",
        "percent_change_abs = -1",
        "rsi_high = 20\nrsi_low = 30",
        "rsi_high = 101\nrsi_low = 30",
        "rsi_high = 70\nrsi_low = -1",
        "signal_change = 'yes'",
        "baseline_max_age_hours = 0",
        "rsi_high = nan",
    )
    for case in cases:
        text = f'[[crypto]]\nid = "bitcoin"\n[alerts]\n{case}'
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults", case
        assert watchlist.error


def test_invalid_alert_kind_tables_fail(tmp_path):
    cases = (
        ("[alerts]\ncrypto = 1", "crypto"),
        ("[alerts]\ncrypto = { unknown = 1 }", "unknown"),
        ("[alerts]\nstock = 1", "stock"),
        ("[alerts.crypto]\ncooldown_minutes = 0", "cooldown_minutes"),
        ("[alerts.crypto]\ncooldown_minutes = 1.5", "cooldown_minutes"),
        ("[alerts.crypto]\npercent_change_abs = -1", "percent_change_abs"),
        ("[alerts.crypto]\nrsi_high = 20", "rsi_high"),
        ("[alerts.crypto]\nrsi_high = 101", "rsi_high"),
        ("[alerts.stock]\nrsi_low = 30\nrsi_high = 30", "rsi_high"),
        ("[alerts.stock]\nsignal_change = 'yes'", "signal_change"),
        ("[alerts.stock]\nbaseline_max_age_hours = 12", "desconhecidos"),
        ("[alerts]\nrsi_high = 24", "rsi_high"),
    )
    for case, detail in cases:
        text = f'[[crypto]]\nid = "bitcoin"\n{case}'
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults", case
        assert watchlist.error and detail in watchlist.error, case


def test_invalid_alert_asset_thresholds_fail(tmp_path):
    for case in (
        "price_above = -5",
        "price_below = 0",
        "price_above = 100\nprice_below = 100",
        "price_above = 100\nprice_below = 120",
        "price_above = 'high'",
        "asset = ''",
    ):
        asset_line = "" if "asset" in case else 'asset = "bitcoin"\n'
        text = (
            '[[crypto]]\nid = "bitcoin"\n[[alerts.asset]]\n'
            f"{asset_line}{case}"
        )
        watchlist = load_watchlist(_write(tmp_path, text))
        assert watchlist.source == "defaults", case
        assert watchlist.error


def test_defaults_match_expected_metadata():
    watchlist = default_watchlist()
    assert len(watchlist.crypto) == 4
    assert len(watchlist.stocks) == 10
    assert len(watchlist.psi20) == 5
    assert watchlist.source == "defaults"
    assert [spec.kind for spec in watchlist.crypto] == ["crypto"] * 4
    assert [spec.kind for spec in watchlist.stocks] == ["stock"] * 10
    assert all(spec.kind == "stock" for spec in watchlist.stocks)
    assert [spec.key for spec in watchlist.psi20] == [
        "CTT.LS",
        "GALP.LS",
        "PHR.LS",
        "RENE.LS",
        "EDP.LS",
    ]
    assert [(spec.ticker, spec.name) for spec in watchlist.psi20] == [
        ("CTT", "CTT"),
        ("GALP", "Galp"),
        ("PHR", "Pharol"),
        ("REN", "REN"),
        ("EDP", "EDP"),
    ]
    assert all(spec.kind == "stock" for spec in watchlist.psi20)
    assert len(watchlist.all_specs()) == 19


def test_psi20_section_parses_as_stock_with_display_ticker(tmp_path):
    path = _write(
        tmp_path,
        """
[[psi20]]
symbol = "edp.ls"
""",
    )
    watchlist = load_watchlist(path)
    assert watchlist.source == "file"
    assert watchlist.crypto == () and watchlist.stocks == ()
    assert len(watchlist.psi20) == 1
    assert watchlist.psi20[0].key == "EDP.LS"
    assert watchlist.psi20[0].kind == "stock"
    assert watchlist.psi20[0].ticker == "EDP"
    assert watchlist.psi20[0].name == "EDP"
    assert watchlist.all_specs() == watchlist.psi20
