"""Structured logging, bounded command telemetry, and rate-limited Discord error alerts."""

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import aiohttp


class JsonLogFormatter(logging.Formatter):
    """Render log records as single-line JSON objects for container log collectors."""

    def __init__(self, service_name: str = "rookiebot"):
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, separators=(",", ":"))


def configure_logging(service_name: str = "rookiebot", force: bool = False) -> logging.Logger:
    """Configure process-wide logging using LOG_LEVEL and LOG_FORMAT (text|json)."""
    level_name = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
    level = getattr(logging, level_name, logging.INFO)
    log_format = os.getenv("LOG_FORMAT", "text").strip().lower()

    handler = logging.StreamHandler()
    if log_format == "json":
        handler.setFormatter(JsonLogFormatter(service_name=service_name))
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))

    root = logging.getLogger()
    if force or not root.handlers:
        logging.basicConfig(level=level, handlers=[handler], force=force)
    else:
        root.setLevel(level)

    return logging.getLogger(service_name)


class RuntimeMetrics:
    """Thread-safe counters for command executions and unhandled failures."""

    def __init__(self):
        self._lock = threading.Lock()
        self.commands_total = 0
        self.command_errors_total = 0

    def record_command(self):
        with self._lock:
            self.commands_total += 1

    def record_error(self):
        with self._lock:
            self.command_errors_total += 1

    def snapshot(self) -> Dict[str, int]:
        with self._lock:
            return {
                "commands_total": self.commands_total,
                "command_errors_total": self.command_errors_total,
            }


RUNTIME_METRICS = RuntimeMetrics()


class ErrorAlertLimiter:
    """Bounded cooldown tracker that prevents Discord webhook floods during error storms."""

    def __init__(self, cooldown_seconds: float = 60.0, max_keys: int = 256):
        self.cooldown_seconds = cooldown_seconds
        self.max_keys = max_keys
        self._sent_at: Dict[str, float] = {}

    def should_send(self, key: str, now: Optional[float] = None) -> bool:
        ts = time.monotonic() if now is None else now
        last = self._sent_at.get(key)
        if last is not None and (ts - last) < self.cooldown_seconds:
            return False
        if len(self._sent_at) >= self.max_keys:
            self._sent_at.clear()
        self._sent_at[key] = ts
        return True


_ALERT_LIMITER = ErrorAlertLimiter(cooldown_seconds=60.0)


async def send_error_alert(
    http_session: Optional[aiohttp.ClientSession],
    title: str,
    detail: str,
    key: str = "default",
    webhook_url: Optional[str] = None,
) -> bool:
    """Post a rate-limited diagnostic embed to ERROR_ALERT_WEBHOOK_URL without raising."""
    url = (webhook_url if webhook_url is not None else os.getenv("ERROR_ALERT_WEBHOOK_URL", "")).strip()
    if not url or not http_session or http_session.closed:
        return False
    if not _ALERT_LIMITER.should_send(key):
        return False

    payload = {
        "embeds": [
            {
                "title": str(title)[:200],
                "description": f"```py\n{str(detail)[:1800]}\n```",
                "color": 0xED4245,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ]
    }
    try:
        async with http_session.post(url, json=payload) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False
