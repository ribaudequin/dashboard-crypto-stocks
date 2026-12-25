"""Market session helpers for Lisbon (PSI-20) and US stocks.

Includes regular session hours, market holidays, early close days and a
`market_status` snapshot (open/closed, reason and next change time).
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo

MARKET_LISBON = "lisbon"
MARKET_US = "us"

REASON_OPEN = "open"
REASON_WEEKEND = "weekend"
REASON_HOLIDAY = "holiday"
REASON_OUTSIDE_HOURS = "outside_hours"
REASON_EARLY_CLOSE = "early_close"

_MARKETS = {
    MARKET_LISBON: (ZoneInfo("Europe/Lisbon"), time(8, 0), time(16, 30)),
    MARKET_US: (ZoneInfo("America/New_York"), time(9, 30), time(16, 0)),
}

# Early closing times in exchange local time.
_EARLY_CLOSE_TIME = {
    MARKET_LISBON: time(13, 5),
    MARKET_US: time(13, 0),
}


def _market_spec(market: str) -> tuple[ZoneInfo, time, time]:
    """Return the timezone, open time and regular close time for a market."""
    spec = _MARKETS.get(market)
    if spec is None:
        raise ValueError(f"Unknown market: {market!r}")
    return spec


@dataclass(frozen=True)
class MarketStatus:
    """Snapshot of a market's session state at one moment.

    `next_change` is UTC; `open_time`/`close_time` are exchange local times.
    `holiday_id` is set for full-day holidays and `holiday_name_key` maps it
    to an i18n catalog key.
    """

    market: str
    is_open: bool
    reason: str
    next_change: Optional[datetime]
    open_time: time
    close_time: Optional[time] = None
    early_close: bool = False
    holiday_id: Optional[str] = None


def market_for_symbol(symbol: str) -> str:
    """Return the market for a Yahoo symbol (Lisbon for .LS, US otherwise)."""
    return MARKET_LISBON if symbol.upper().endswith(".LS") else MARKET_US


def holiday_name_key(market: str, holiday_id: str) -> str:
    """Return the i18n catalog key for a market holiday id."""
    _market_spec(market)
    return f"holiday_{market}_{holiday_id}"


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
def _us_holidays(year: int) -> dict[date, str]:
    """NYSE/Nasdaq full-day closures for a year, keyed by date to holiday id."""
    easter = _easter_sunday(year)
    holidays = {
        _nth_weekday(year, 1, 0, 3): "mlk_day",
        _nth_weekday(year, 2, 0, 3): "washington_birthday",
        easter - timedelta(days=2): "good_friday",
        _last_weekday(year, 5, 0): "memorial_day",
        _nth_weekday(year, 9, 0, 1): "labor_day",
        _nth_weekday(year, 11, 3, 4): "thanksgiving",
    }
    fixed = [
        (date(year, 1, 1), False, "new_year"),
        (date(year, 7, 4), True, "independence"),
        (date(year, 12, 25), True, "christmas"),
    ]
    if year >= 2022:
        fixed.append((date(year, 6, 19), True, "juneteenth"))
    for day, saturday_to_friday, holiday_id in fixed:
        observed = _observed(day, saturday_to_friday=saturday_to_friday)
        if observed is not None:
            holidays[observed] = holiday_id
    return holidays


@lru_cache(maxsize=None)
def _lisbon_holidays(year: int) -> dict[date, str]:
    """Euronext Lisbon closures: Euronext holidays plus Portuguese holidays."""
    easter = _easter_sunday(year)
    return {
        date(year, 1, 1): "new_year",
        easter - timedelta(days=2): "good_friday",
        easter + timedelta(days=1): "easter_monday",
        date(year, 4, 25): "freedom_day",
        date(year, 5, 1): "labour_day",
        easter + timedelta(days=60): "corpus_christi",
        date(year, 6, 10): "portugal_day",
        date(year, 8, 15): "assumption",
        date(year, 10, 5): "republic_day",
        date(year, 11, 1): "all_saints",
        date(year, 12, 1): "restoration",
        date(year, 12, 8): "immaculate_conception",
        date(year, 12, 25): "christmas",
    }


@lru_cache(maxsize=None)
def _us_early_closes(year: int) -> frozenset[date]:
    """NYSE/Nasdaq early closes at 13:00 ET."""
    holidays = _us_holidays(year)
    candidates = {
        _nth_weekday(year, 11, 3, 4) + timedelta(days=1),
        date(year, 7, 3),
        date(year, 12, 24),
    }
    return frozenset(
        day for day in candidates if day.weekday() < 5 and day not in holidays
    )


@lru_cache(maxsize=None)
def _lisbon_early_closes(year: int) -> frozenset[date]:
    """Euronext Lisbon early closes at 13:05 local time."""
    holidays = _lisbon_holidays(year)
    candidates = {
        date(year, 12, 24),
        date(year, 12, 31),
    }
    return frozenset(
        day for day in candidates if day.weekday() < 5 and day not in holidays
    )


def _holidays_for(market: str, year: int) -> dict[date, str]:
    if market == MARKET_US:
        return _us_holidays(year)
    return _lisbon_holidays(year)


def _early_closes_for(market: str, year: int) -> frozenset[date]:
    if market == MARKET_US:
        return _us_early_closes(year)
    return _lisbon_early_closes(year)


def _session_close_time(market: str, day: date) -> Optional[time]:
    """Return the closing time for a day, or None when fully closed."""
    if day.weekday() >= 5:
        return None
    if day in _holidays_for(market, day.year):
        return None
    if day in _early_closes_for(market, day.year):
        return _EARLY_CLOSE_TIME[market]
    return _MARKETS[market][2]


def market_is_open(market: str, now: Optional[datetime] = None) -> bool:
    """Return whether a market is in session (weekday, holiday and early-close aware)."""
    tz, start, _ = _market_spec(market)
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    close = _session_close_time(market, local.date())
    if close is None:
        return False
    return start <= local.time() < close


def _local_datetime(day: date, at: time, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, at, tzinfo=tz)


def _next_open(
    market: str, day: date, tz: ZoneInfo, start: time, *, include_today: bool
) -> Optional[datetime]:
    """Return the next trading-day open as a UTC datetime."""
    candidate = day if include_today else day + timedelta(days=1)
    for _ in range(60):
        if candidate.weekday() < 5 and candidate not in _holidays_for(
            market, candidate.year
        ):
            return _local_datetime(candidate, start, tz).astimezone(timezone.utc)
        candidate += timedelta(days=1)
    return None


def exchange_local_date(market: str, now: Optional[datetime] = None) -> date:
    """Return the exchange-local calendar date for a UTC instant."""
    tz, _, _ = _market_spec(market)
    return (now or datetime.now(timezone.utc)).astimezone(tz).date()


def market_status(market: str, now: Optional[datetime] = None) -> MarketStatus:
    """Return whether a market is open, why it is closed and when it changes."""
    tz, start, regular_close = _market_spec(market)
    local = (now or datetime.now(timezone.utc)).astimezone(tz)
    day = local.date()
    early = day in _early_closes_for(market, day.year)

    if local.weekday() >= 5:
        return MarketStatus(
            market=market,
            is_open=False,
            reason=REASON_WEEKEND,
            next_change=_next_open(market, day, tz, start, include_today=False),
            open_time=start,
            early_close=early,
        )

    holiday_id = _holidays_for(market, day.year).get(day)
    if holiday_id is not None:
        return MarketStatus(
            market=market,
            is_open=False,
            reason=REASON_HOLIDAY,
            next_change=_next_open(market, day, tz, start, include_today=False),
            open_time=start,
            early_close=False,
            holiday_id=holiday_id,
        )

    close_time = _EARLY_CLOSE_TIME[market] if early else regular_close
    if start <= local.time() < close_time:
        next_change = _local_datetime(day, close_time, tz).astimezone(timezone.utc)
        return MarketStatus(
            market=market,
            is_open=True,
            reason=REASON_OPEN,
            next_change=next_change,
            open_time=start,
            close_time=close_time,
            early_close=early,
        )

    if local.time() < start:
        next_change = _local_datetime(day, start, tz).astimezone(timezone.utc)
        return MarketStatus(
            market=market,
            is_open=False,
            reason=REASON_OUTSIDE_HOURS,
            next_change=next_change,
            open_time=start,
            close_time=close_time,
            early_close=early,
        )

    reason = REASON_EARLY_CLOSE if early else REASON_OUTSIDE_HOURS
    return MarketStatus(
        market=market,
        is_open=False,
        reason=reason,
        next_change=_next_open(market, day, tz, start, include_today=False),
        open_time=start,
        close_time=close_time,
        early_close=early,
    )
