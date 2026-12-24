"""Tests for desktop summary notifications via notify-send."""

import asyncio
import time

import pytest

from dashboard import notifications
from dashboard.alerts import Alert
from dashboard.notifications import format_summary, send_desktop


def _alerts(count):
    return [
        Alert("bitcoin", "percent_change_abs", f"BTC: alerta {i}", 1000 + i)
        for i in range(1, count + 1)
    ]


def test_format_summary_title_and_body_truncated_to_five_lines():
    title, body = format_summary(_alerts(7))
    assert title == "Dashboard: 7 alerta(s)"
    lines = body.splitlines()
    assert len(lines) == 5
    assert lines[0] == "BTC: alerta 1"
    assert lines[-1] == "BTC: alerta 5"

    empty_title, empty_body = format_summary([])
    assert empty_title == "Dashboard: 0 alerta(s)"
    assert empty_body == ""


@pytest.mark.asyncio
async def test_send_desktop_missing_notify_send_returns_false(monkeypatch):
    monkeypatch.setattr(notifications.shutil, "which", lambda name: None)
    assert await send_desktop("Dashboard: 1 alerta(s)", "BTC: teste") is False


@pytest.mark.asyncio
async def test_send_desktop_timeout_kills_and_waits(tmp_path):
    script = tmp_path / "slow-notify"
    script.write_text("#!/bin/sh\nexec sleep 5\n", encoding="utf-8")
    script.chmod(0o755)

    started = time.monotonic()
    result = await send_desktop(
        "title", "body", executable=str(script), timeout=0.1
    )
    elapsed = time.monotonic() - started

    assert result is False
    assert elapsed < 3.0


@pytest.mark.asyncio
async def test_send_desktop_passes_title_and_body(tmp_path, monkeypatch):
    out = tmp_path / "args.txt"
    monkeypatch.setenv("ALERT_OUT", str(out))
    script = tmp_path / "fake-notify"
    script.write_text(
        '#!/bin/sh\nprintf "%s\\n%s" "$1" "$2" > "$ALERT_OUT"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)

    result = await send_desktop(
        "Dashboard: 1 alerta(s)",
        "BTC: +5.00% em 24h",
        executable=str(script),
    )

    assert result is True
    assert out.read_text(encoding="utf-8") == (
        "Dashboard: 1 alerta(s)\nBTC: +5.00% em 24h"
    )


@pytest.mark.asyncio
async def test_send_desktop_nonzero_exit_and_missing_executable_no_crash(tmp_path):
    failing = tmp_path / "failing-notify"
    failing.write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
    failing.chmod(0o755)
    assert await send_desktop("t", "b", executable=str(failing)) is False

    missing = tmp_path / "does-not-exist"
    assert await send_desktop("t", "b", executable=str(missing)) is False
