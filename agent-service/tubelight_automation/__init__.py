"""Schedule evaluation and stable occurrence identifiers. No scheduler is started."""
from dataclasses import dataclass
from datetime import datetime
import json
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

API_VERSION = 1
GRACE_SECONDS = 120
MAX_CATCHUP_SECONDS = 21600


@dataclass(frozen=True)
class Occurrence:
    slot: datetime
    late: bool


def due(cron: str, now: datetime, zone: str = "UTC", active_from: str | None = None) -> Occurrence | None:
    """Latest elapsed slot, only within half an interval and never before activation."""
    if now.utcoffset() is None:
        raise ValueError("Expected an aware clock")
    if not cron or not croniter.is_valid(cron):
        return None
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    it = croniter(cron, now.astimezone(tz))
    slot = it.get_prev(datetime)
    interval = slot.timestamp() - it.get_prev(datetime).timestamp()
    age = now.timestamp() - slot.timestamp()
    if age < 0 or age > min(max(GRACE_SECONDS, interval / 2), MAX_CATCHUP_SECONDS):
        return None
    if active_from:
        start = datetime.fromisoformat(active_from.removesuffix("Z") + ("+00:00" if active_from.endswith("Z") else ""))
        if start.utcoffset() is None:
            raise ValueError("Expected an aware activation time")
        if slot.timestamp() < start.timestamp():
            return None
    return Occurrence(slot, age > GRACE_SECONDS)


def receipt(owner: str, rule: str, kind: str, key: str) -> str:
    """Stable v1 identity for an occurrence. The caller enforces uniqueness."""
    if not all((owner, rule, kind, key)):
        raise ValueError("Missing receipt component")
    return str(uuid5(NAMESPACE_URL, json.dumps(["tubelight/v1", owner, rule, kind, key])))
