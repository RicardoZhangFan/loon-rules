#!/usr/bin/env python3
"""Generate one transparent all-day summary per date from seasonal evidence."""
import datetime as dt
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
cfg = json.loads((ROOT / "seasons.json").read_text())
def esc(s):
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")
def fold(s):
    parts, cur = [], ""
    for ch in s:
        if len((cur + ch).encode()) > 75:
            parts.append(cur)
            cur = " "
        cur += ch
    return "\r\n".join(parts + [cur])
groups = {}
one = dt.timedelta(days=1)
for year in range(cfg["horizon"]["first_season_year"], cfg["horizon"]["last_season_year"] + 1):
    for item in cfg["baseline"]:
        override = cfg["overrides"].get(f'{item["id"]}-{year}', {})
        start = dt.date.fromisoformat(override.get("start", f'{year}-{item["start_mmdd"]}'))
        endyear = year + (item["end_mmdd"] < item["start_mmdd"])
        end = dt.date.fromisoformat(override.get("end", f'{endyear}-{item["end_mmdd"]}'))
        detail = item["title"] + "\n预计窗口，置信度：" + item["confidence"] + "。 " + item["note"]
        if override.get("note"):
            detail += "\n本季观察：" + override["note"]
        detail += "\n参考资料：\n" + "\n".join(cfg["sources"][k] for k in dict.fromkeys(item.get("refs", []) + override.get("refs", [])))
        name = re.sub(r"^[^\w]+", "", item["title"])
        name = re.sub(r"（[^）]*）", "", name)
        while start <= end:
            groups.setdefault(start, []).append((name, detail))
            start += one
lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Shanghai Fruit Calendar//ZH-CN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:🍓 上海时令水果", "X-WR-TIMEZONE:Asia/Shanghai", "REFRESH-INTERVAL;VALUE=DURATION:P1D", "X-PUBLISHED-TTL:P1D"]
stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
for day, items in sorted(groups.items()):
    key = day.strftime("%Y%m%d")
    lines += ["BEGIN:VEVENT", "UID:daily-" + key + "@shanghai-fruit-calendar", "DTSTAMP:" + stamp, "DTSTART;VALUE=DATE:" + key, "DTEND;VALUE=DATE:" + (day + one).strftime("%Y%m%d"), "SUMMARY:" + esc("🍓 " + "、".join(n for n, _ in items)), "DESCRIPTION:" + esc("\n\n".join(d for _, d in items)), "TRANSP:TRANSPARENT", "END:VEVENT"]
assert lines.count("BEGIN:VEVENT") == len(groups)
lines.append("END:VCALENDAR")
(ROOT / "shanghai-fruit.ics").write_bytes(("\r\n".join(map(fold, lines)) + "\r\n").encode())
