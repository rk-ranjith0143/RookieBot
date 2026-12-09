import datetime
import re
import time
from typing import Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None
    ZoneInfoNotFoundError = Exception


TIMEZONE_PRESETS: List[Tuple[str, str, int]] = [
    ("UTC", "UTC (+00:00)", 0),
    ("Asia/Kolkata", "IST — India (Asia/Kolkata, +05:30)", 330),
    ("America/New_York", "EST/EDT — US Eastern (America/New_York)", -300),
    ("America/Chicago", "CST/CDT — US Central (America/Chicago)", -360),
    ("America/Los_Angeles", "PST/PDT — US Pacific (America/Los_Angeles)", -480),
    ("Europe/London", "GMT/BST — UK (Europe/London)", 0),
    ("Europe/Paris", "CET/CEST — Central Europe (Europe/Paris)", 60),
    ("Asia/Dubai", "GST — Dubai (Asia/Dubai, +04:00)", 240),
    ("Asia/Singapore", "SGT — Singapore (Asia/Singapore, +08:00)", 480),
    ("Asia/Tokyo", "JST — Japan (Asia/Tokyo, +09:00)", 540),
    ("Australia/Sydney", "AEST — Sydney (Australia/Sydney)", 600),
]

_ALIAS_MAP: Dict[str, Tuple[str, int, str]] = {
    "utc": ("UTC", 0, "UTC"),
    "gmt": ("Europe/London", 0, "GMT"),
    "z": ("UTC", 0, "UTC"),
    "ist": ("Asia/Kolkata", 330, "IST"),
    "india": ("Asia/Kolkata", 330, "IST"),
    "asia/kolkata": ("Asia/Kolkata", 330, "IST"),
    "asia/calcutta": ("Asia/Kolkata", 330, "IST"),
    "est": ("America/New_York", -300, "EST"),
    "edt": ("America/New_York", -240, "EDT"),
    "america/new_york": ("America/New_York", -300, "NY"),
    "cst": ("America/Chicago", -360, "CST"),
    "america/chicago": ("America/Chicago", -360, "CHI"),
    "pst": ("America/Los_Angeles", -480, "PST"),
    "pdt": ("America/Los_Angeles", -420, "PDT"),
    "america/los_angeles": ("America/Los_Angeles", -480, "LA"),
    "europe/london": ("Europe/London", 0, "UK"),
    "cet": ("Europe/Paris", 60, "CET"),
    "europe/paris": ("Europe/Paris", 60, "CET"),
    "gst": ("Asia/Dubai", 240, "GST"),
    "asia/dubai": ("Asia/Dubai", 240, "DXB"),
    "sgt": ("Asia/Singapore", 480, "SGT"),
    "asia/singapore": ("Asia/Singapore", 480, "SGT"),
    "jst": ("Asia/Tokyo", 540, "JST"),
    "asia/tokyo": ("Asia/Tokyo", 540, "JST"),
    "aest": ("Australia/Sydney", 600, "AEST"),
    "australia/sydney": ("Australia/Sydney", 600, "SYD"),
}

_OFFSET_RE = re.compile(r"^(?:UTC|GMT)?\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?$", re.IGNORECASE)
_CLOCK_RE = re.compile(r"^(\d{1,2}):(\d{2})(?:\s*(AM|PM))?$", re.IGNORECASE)


def parse_timezone(raw: Optional[str]) -> Tuple[str, datetime.tzinfo, str]:
    """Resolve an IANA zone, common abbreviation, or UTC+/-offset into (canonical, tzinfo, badge)."""
    cleaned = (raw or "UTC").strip()
    if not cleaned:
        cleaned = "UTC"

    lowered = cleaned.lower()
    if lowered in _ALIAS_MAP:
        canonical, fallback_mins, badge = _ALIAS_MAP[lowered]
        # Prefer system ZoneInfo for DST-aware IANA zones when tzdata is available
        if "/" in canonical and lowered not in ("est", "edt", "cst", "pst", "pdt") and ZoneInfo is not None:
            try:
                return canonical, ZoneInfo(canonical), badge
            except ZoneInfoNotFoundError:
                pass
        return canonical, datetime.timezone(datetime.timedelta(minutes=fallback_mins)), badge

    m = _OFFSET_RE.match(cleaned)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        hrs = int(m.group(2))
        mins = int(m.group(3) or 0)
        if hrs > 14 or mins >= 60 or (hrs == 14 and mins > 0):
            raise ValueError(f"Timezone offset out of range: {cleaned}")
        total_mins = sign * (hrs * 60 + mins)
        label = f"UTC{m.group(1)}{hrs:02d}:{mins:02d}"
        return label, datetime.timezone(datetime.timedelta(minutes=total_mins)), label

    if ZoneInfo is not None:
        try:
            zi = ZoneInfo(cleaned)
            badge = cleaned.split("/")[-1].replace("_", " ")[:10]
            return cleaned, zi, badge
        except ZoneInfoNotFoundError:
            pass

    raise ValueError(f"Unknown timezone: {cleaned}")


def parse_clock_time(raw: str) -> Tuple[int, int, str]:
    """Parse 'HH:MM' (24h) or 'HH:MM AM/PM' into (hour24, minute, 'HH:MM')."""
    text = (raw or "").strip()
    m = _CLOCK_RE.match(text)
    if not m:
        raise ValueError("Time must be formatted as HH:MM (e.g. 09:00, 18:30, or 09:00 PM).")
    hour = int(m.group(1))
    minute = int(m.group(2))
    ampm = (m.group(3) or "").upper()
    if minute < 0 or minute > 59:
        raise ValueError("Minutes must be between 00 and 59.")
    if ampm:
        if hour < 1 or hour > 12:
            raise ValueError("12-hour clock hours must be between 1 and 12.")
        if ampm == "AM":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    elif hour < 0 or hour > 23:
        raise ValueError("24-hour clock hours must be between 0 and 23.")
    return hour, minute, f"{hour:02d}:{minute:02d}"


def compute_next_daily_timestamp(
    hhmm: str,
    tz_str: str = "UTC",
    after_ts: Optional[float] = None,
) -> float:
    """Return the next Unix timestamp at or after after_ts matching daily HH:MM in tz_str."""
    hour, minute, _ = parse_clock_time(hhmm)
    _, tzinfo, _ = parse_timezone(tz_str)
    ref_ts = after_ts if after_ts is not None else time.time()
    ref_dt = datetime.datetime.fromtimestamp(ref_ts, tz=tzinfo)
    candidate = ref_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate.timestamp() <= ref_ts:
        candidate = (candidate + datetime.timedelta(days=1)).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
    return candidate.timestamp()


def format_clock_channel_name(tz_str: str = "UTC", now: Optional[float] = None) -> str:
    """Format a locked voice channel name displaying the current local time for tz_str."""
    _, tzinfo, badge = parse_timezone(tz_str)
    ts = now if now is not None else time.time()
    local_dt = datetime.datetime.fromtimestamp(ts, tz=tzinfo)
    return f"🕒 {local_dt.strftime('%I:%M %p').lstrip('0')} {badge}"
