"""Replay one missed slot with a caller-owned fake clock and receipt store."""
from datetime import datetime, timedelta, timezone
from tubelight_automation import API_VERSION, due, receipt

assert API_VERSION == 1
start = datetime(2026, 1, 2, 2, 30, tzinfo=timezone.utc)
seen = set()
for minutes in (10, 15, 359):
    hit = due("0 8 * * *", start + timedelta(minutes=minutes), "Asia/Kolkata")
    assert hit and hit.late and hit.slot == start
    seen.add(receipt("owner", "rule", "schedule", hit.slot.isoformat()))
assert len(seen) == 1
assert due("0 8 * * *", start + timedelta(hours=7), "Asia/Kolkata") is None
assert due("0 8 * * *", start + timedelta(minutes=30), "Asia/Kolkata",
           (start + timedelta(minutes=5)).isoformat()) is None
print("PASS missed slot, bounded catch-up, stable receipt and pause boundary")
