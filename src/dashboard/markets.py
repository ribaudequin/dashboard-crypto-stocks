"""Market session helpers for Lisbon (PSI-20) and US stocks.

Includes regular session hours, market holidays and early close days.
"""

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo

MARKET_LISBON = "lisbon"
MARKET_US = "us"

_MARKETS = {
    MARKET_LISBON: (ZoneInfo("Europe/Lisbon"), time(8, 0), time(16, 30)),
    MARKET_US: (ZoneInfo("America/New_York"), time(9, 30), time(16, 0)),
}

# Early closing times in exchange local time.
_EARLY_CLOSE_TIME = {
    MARKET_LISBON: time(13, 5),
    MARKET_US: time(13, 0),
}


def market_for_symbol(symbol: str) -> str:
    """Return the market for a Yahoo symbol (Lisbon for .LS, US otherwise)."""
    return MARKET_LISBON if symbol.upper().endswith(".LS") else MARKET_US


def _easter_sunday(year: int) -> date:
    """Return Easter Sunday (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day: date, *, saturday_to_friday: bool) -> Optional[date]:
    if day.weekday() == 5:
        return day - timedelta(days=1) if saturday_to_friday else None
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


@lru_cache(maxsize=None)
def _us_holidays(year: int) -> frozenset[date]:
    """NYSE/Nasdaq full-day closures for a year."""
    easter = _easter_sunday(year)
    holidays = {
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        easter - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),  # Memorial Day
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving Day
    }
    fixed = (
        (date(year, 1, 1), False),  # Saturday New Year's Day is not observed
        (date(year, 6, 19), True),  # Juneteenth
        (date(year, 7, 4), True),  # Independence Day
        (date(year, 12, 25), True),  # Christmas Day
    )
    for day, saturday_to_friday in fixed:
        observed = _observed(day, saturday_to_friday=saturday_to_friday)
        if observed is not None:
            holidays.add(observed)
    return frozenset(holidays)


@lru_cache(maxsize=None)
def _lisbon_holidays(year: int) -> frozenset[date]:
    """Euronext Lisbon closures: Euronext holidays plus Portuguese public holidays."""
    easter = _easter_sunday(year)
    return frozenset(
        {
            date(year, 1, 1),  # New Year's Day
            easter - timedelta(days=2),  # Good Friday
            easter + timedelta(days=1),  # Easter Monday (Euronext)
            date(year, 4, 25),  # Freedom Day
            date(year, 5, 1),  # Labour Day
            easter + timedelta(days=60),  # Corpus Christi
            date(year, 6, 10),  # Portugal Day
            date(year, 8, 15),  # Assumption of Mary
            date(year, 10, 5),  # Republic Day
            date(year, 11, 1),  # All Saints' Day
            date(year, 12, 1),  # Restoration of Independence
            date(year, 12, 8),  # Immaculate Conception
            date(year, 12, 25),  # Christmas Day
        }
    )


@lru_cache(maxsize=None)
def _us_early_closes(year: int) -> frozenset[date]:
    """NYSE/Nasdaq early closes at 13:00 ET."""
    holidays = _us_holidays(year)
    candidates = {
        _nth_weekday(year, 11, 3, 4) + timedelta(days=1),  # Day after Thanksgiving
        date(year, 7, 3),  # Day before Independence Day
        date(year, 12, 24),  # Christmas Eve
    }
    return frozenset(
        day for day in candidates if day.weekday() < 5 and day not in holidays
    )


@lru_cache(maxsize=None)
def _lisbon_early_closes(year: int) -> frozenset[date]:
    """Euronext Lisbon early closes at 13:05 local time."""
    holidays = _lisbon_holidays(year)
    candidates = {
        date(year, 12, 24),  # Christmas Eve
        date(year, 12, 31),  # New Year's Eve
    }
    return frozenset(
        day for day in candidates if day.weekday() < 5 and day not in holidays
    )


def _session_close_time(market: str, day: date) -> Optional[time]:
    """Return the closing time for a day, or None when fully closed."""
    if market == MARKET_US:
        holidays = _us_holidays(day.year)
        early = _us_early_closes(day.year)
    else:
        holidays = _lisbon_holidays(day.year)
        early = _lisbon_early_closes(day.year)
    if day in holidays:
        return None
    if day in early:
        return _EARLY_CLOSE_TIME[market]
    return _MARKETS[market][2]


def market_is_open(market: str, now: Optional[datetime] = None) -> bool:
    """Return whether a market is in session (weekday, holiday and early-close aware)."""
    tz, start, _ = _MARKETS[market]
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    if local.weekday() >= 5:
        return False
    close = _session_close_time(market, local.date())
    if close is None:
        return False
    return start <= local.time() < close
