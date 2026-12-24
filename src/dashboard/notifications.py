"""Desktop notifications: one notify-send summary per alerting cycle."""

import asyncio
import logging
import shutil
from typing import Optional, Sequence

from dashboard.alerts import Alert
from dashboard.i18n import t

NOTIFY_TIMEOUT_SECONDS = 3.0
SUMMARY_MAX_LINES = 5

logger = logging.getLogger(__name__)


def format_summary(alerts: Sequence[Alert]) -> tuple[str, str]:
    """Return (title, body) for one cycle's alerts; body has up to 5 lines."""
    title = t("notify_title", count=len(alerts))
    body = "\n".join(
        alert.message for alert in alerts[:SUMMARY_MAX_LINES]
    )
    return title, body


async def send_desktop(
    title: str,
    body: str,
    *,
    executable: Optional[str] = None,
    timeout: float = NOTIFY_TIMEOUT_SECONDS,
) -> bool:
    """Send one desktop notification; never raises, returns True on success."""
    exe = executable if executable is not None else shutil.which("notify-send")
    if not exe:
        logger.info("notify-send not available; desktop notification skipped")
        return False
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            title,
            body,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            logger.warning("notify-send timed out after %.1fs", timeout)
            return False
        if proc.returncode != 0:
            logger.warning("notify-send exited with code %s", proc.returncode)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 - notifications are optional
        logger.warning("notify-send failed: %s", exc)
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
        return False
