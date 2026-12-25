"""Tests for market session helpers (hours, holidays, early closes)."""

from datetime import datetime, timezone

import pytest

from dashboard.markets import MARKET_LISBON, MARKET_US, market_for_symbol, market_is_open


def _utc(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_market_for_symbol_uses_ls_suffix_for_lisbon():
    assert market_for_symbol("CTT.LS") == MARKET_LISBON
    assert market_for_symbol("edp.ls") == MARKET_LISBON
    assert market_for_symbol("NVDA") == MARKET_US


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (_utc(2026, 12, 23, 7, 59), False),  # Wednesday before Lisbon open
        (_utc(2026, 12, 23, 8, 0), True),
        (_utc(2026, 12, 23, 16, 29), True),
        (_utc(2026, 12, 23, 16, 30), False),
        (_utc(2026, 12, 26, 12, 0), False),  # Saturday
    ],
)
def test_lisbon_session_hours(now, expected):
    assert market_is_open(MARKET_LISBON, now) is expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (_utc(2026, 12, 23, 14, 29), False),  # Wednesday 09:29 New York (EST)
        (_utc(2026, 12, 23, 14, 30), True),
        (_utc(2026, 12, 23, 20, 59), True),
        (_utc(2026, 12, 23, 21, 0), False),
        (_utc(2026, 12, 27, 15, 0), False),  # Sunday
    ],
)
def test_us_session_hours(now, expected):
    assert market_is_open(MARKET_US, now) is expected


def test_us_session_respects_daylight_saving_time():
    # 2026-07-01 13:00 UTC is 09:00 EDT, 13:30 UTC is 09:30 EDT.
    assert market_is_open(MARKET_US, _utc(2026, 7, 1, 13, 0)) is False
    assert market_is_open(MARKET_US, _utc(2026, 7, 1, 13, 30)) is True


@pytest.mark.parametrize("market", [MARKET_LISBON, MARKET_US])
def test_markets_closed_on_christmas_day_2026(market):
    # Friday 2026-12-25, mid-session in both New York and Lisbon.
    assert market_is_open(market, _utc(2026, 12, 25, 15, 0)) is False


def test_lisbon_early_close_christmas_eve_2026():
    # Thursday 2026-12-24 closes at 13:05 local (WET = UTC).
    assert market_is_open(MARKET_LISBON, _utc(2026, 12, 24, 13, 4)) is True
    assert market_is_open(MARKET_LISBON, _utc(2026, 12, 24, 13, 5)) is False


def test_us_early_close_christmas_eve_2026():
    # Thursday 2026-12-24 closes at 13:00 EST = 18:00 UTC.
    assert market_is_open(MARKET_US, _utc(2026, 12, 24, 17, 59)) is True
    assert market_is_open(MARKET_US, _utc(2026, 12, 24, 18, 0)) is False


def test_lisbon_early_close_new_years_eve_2026():
    # Thursday 2026-12-31 closes at 13:05 local (WET = UTC).
    assert market_is_open(MARKET_LISBON, _utc(2026, 12, 31, 13, 4)) is True
    assert market_is_open(MARKET_LISBON, _utc(2026, 12, 31, 13, 5)) is False


def test_us_early_close_day_after_thanksgiving_2026():
    # Friday 2026-11-27 closes at 13:00 EST = 18:00 UTC.
    assert market_is_open(MARKET_US, _utc(2026, 11, 27, 17, 59)) is True
    assert market_is_open(MARKET_US, _utc(2026, 11, 27, 18, 0)) is False


@pytest.mark.parametrize(
    "now",
    [
        _utc(2026, 1, 1, 15, 0),  # New Year's Day
        _utc(2026, 1, 19, 15, 0),  # MLK Day
        _utc(2026, 2, 16, 15, 0),  # Presidents Day
        _utc(2026, 4, 3, 15, 0),  # Good Friday
        _utc(2026, 5, 25, 15, 0),  # Memorial Day
        _utc(2026, 6, 19, 15, 0),  # Juneteenth
        _utc(2026, 7, 3, 15, 0),  # Independence Day observed (July 4 Saturday)
        _utc(2026, 9, 7, 15, 0),  # Labor Day
        _utc(2026, 11, 26, 15, 0),  # Thanksgiving
        _utc(2026, 12, 25, 15, 0),  # Christmas Day
    ],
)
def test_us_holidays_2026_closed(now):
    assert market_is_open(MARKET_US, now) is False


@pytest.mark.parametrize(
    "now",
    [
        _utc(2026, 1, 1, 12, 0),  # New Year's Day
        _utc(2026, 4, 3, 12, 0),  # Good Friday
        _utc(2026, 4, 6, 12, 0),  # Easter Monday
        _utc(2026, 4, 25, 12, 0),  # Freedom Day (Saturday)
        _utc(2026, 5, 1, 12, 0),  # Labour Day
        _utc(2026, 6, 4, 12, 0),  # Corpus Christi
        _utc(2026, 6, 10, 12, 0),  # Portugal Day
        _utc(2026, 8, 15, 12, 0),  # Assumption (Saturday)
        _utc(2026, 10, 5, 12, 0),  # Republic Day
        _utc(2026, 11, 1, 12, 0),  # All Saints' Day (Sunday)
        _utc(2026, 12, 1, 12, 0),  # Restoration of Independence
        _utc(2026, 12, 8, 12, 0),  # Immaculate Conception
        _utc(2026, 12, 25, 12, 0),  # Christmas Day
    ],
)
def test_lisbon_holidays_2026_closed(now):
    assert market_is_open(MARKET_LISBON, now) is False


def test_us_holiday_observed_rules_2027():
    # Christmas Day 2027 is Saturday, observed Friday 2026-12-24? No:
    # 2027-12-25 is Saturday, observed Friday 2027-12-24.
    assert market_is_open(MARKET_US, _utc(2027, 12, 24, 15, 0)) is False
    # 2027-07-04 is Sunday, observed Monday 2027-07-05; July 3 is a normal day.
    assert market_is_open(MARKET_US, _utc(2027, 7, 5, 15, 0)) is False
    assert market_is_open(MARKET_US, _utc(2027, 7, 2, 15, 0)) is True


def test_us_early_close_before_independence_day_2028():
    # 2028-07-04 is Tuesday; Monday 2028-07-03 closes early at 13:00 EDT (17:00 UTC).
    assert market_is_open(MARKET_US, _utc(2028, 7, 3, 16, 59)) is True
    assert market_is_open(MARKET_US, _utc(2028, 7, 3, 17, 0)) is False
