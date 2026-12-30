#!/usr/bin/env python3
"""Build a stable Apple Calendar subscription, and monitor official game pages."""
import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "tracked.json"
STATE = ROOT / "data" / "state.json"
ICS = ROOT / "calendar.ics"
REPORT = ROOT / "latest-check.md"
UA = "PersonalGameCalendar/1.0 (github.com/RicardoZhangFan/loon-rules)"

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json,text/html,*/*"})
    with urllib.request.urlopen(req, timeout=22) as r:
        return r.read(1500000).decode("utf-8", errors="replace")

def esc(v):
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")

def folded(line):
    # RFC 5545 75 octet max; continuation begins with one space
    parts = []
    current = ""
    for ch in line:
        if len((current + ch).encode("utf-8")) > 73 and current:
            parts.append(current)
            current = " " + ch
        else:
            current += ch
    parts.append(current)
    return parts

def build_ics(cfg):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    games = {g["id"]: g for g in cfg["games"]}
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Personal Game Calendar//ZH", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:" + esc(cfg["calendar"]["name"]),
             "X-WR-TIMEZONE:Asia/Shanghai"]
    groups = {}
    for event in cfg["events"]:
        if event["game_id"] not in games:
            continue
        date = dt.date.fromisoformat(event["date"])
        if event.get("start_at"):
            start = dt.datetime.fromisoformat(event["start_at"])
            if start.utcoffset() is None:
                raise ValueError("Timed events require timezone offset")
            date = start.astimezone(dt.timezone(dt.timedelta(hours=8))).date()
        groups.setdefault(date, []).append(event)
    for date, events in sorted(groups.items()):
        events.sort(key=lambda e: (e.get("start_at", ""), e["id"]))
        title = "；".join(e["title"] for e in events)
        details = []
        reminders = set()
        for e in events:
            detail = e["title"]
            if e.get("start_at"):
                detail += "\n北京时间：" + dt.datetime.fromisoformat(e["start_at"]).astimezone(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
            detail += "\n" + (e.get("description") or ("平台：" + games[e["game_id"]]["platform"]))
            if e.get("source_url"):
                detail += "\n来源：" + e["source_url"]
            details.append(detail)
            reminders.update(e.get("reminder_days", cfg["calendar"]["reminder_days"]))
        key = date.strftime("%Y%m%d")
        lines.extend(["BEGIN:VEVENT", "UID:daily-" + key + "@ricardozhangfan.game-calendar",
                      "DTSTAMP:" + now, "DTSTART;VALUE=DATE:" + key,
                      "DTEND;VALUE=DATE:" + (date + dt.timedelta(days=1)).strftime("%Y%m%d"),
                      "SUMMARY:" + esc(title), "DESCRIPTION:" + esc("\n\n".join(details)),
                      "STATUS:CONFIRMED", "TRANSP:TRANSPARENT"])
        for days in sorted(reminders, reverse=True):
            lines.extend(["BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:" + esc(title),
                          "TRIGGER;RELATED=START:" + ("PT0S" if days == 0 else "-P" + str(days) + "D"), "END:VALARM"])
        lines.append("END:VEVENT")
    assert lines.count("BEGIN:VEVENT") == len(groups)
    lines.append("END:VCALENDAR")
    out = "\r\n".join(part for line in lines for part in folded(line)) + "\r\n"
    # Don't force re-commit if nothing materially changed: remove dynamic DTSTAMP
    if ICS.exists():
        previous = ICS.read_bytes().decode("utf-8")
        cleaned = lambda s: re.sub(r"DTSTAMP:\d{8}T\d{6}Z", "DTSTAMP:TIMESTAMP", s)
        if cleaned(previous) == cleaned(out):
            return False
    ICS.write_bytes(out.encode("utf-8"))
    return True

def monitor(cfg):
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    previous = state.get("page_hashes", {})
    updated = dict(previous)
    findings = []
    reports = []
    for g in cfg["games"]:
        if g.get("monitor") == "manual":
            continue
        urls = [g["source_url"]]
        if g.get("steam_app_id"):
            urls.insert(0, "https://store.steampowered.com/api/appdetails?appids=" + str(g["steam_app_id"]) + "&cc=us&l=english")
        for url in urls:
            try:
                body = get(url)
                # Avoid flagging random changes to highly dynamic HTML pages: extract stable text where possible.
                if "api/appdetails" in url:
                    obj = json.loads(body)
                    details = obj.get(str(g["steam_app_id"]), {}).get("data") or {}
                    if not details:
                        raise ValueError("Steam API has no game data")
                    marker = json.dumps({"release_date": details.get("release_date"),
                                         "coming_soon": details.get("release_date", {}).get("coming_soon")}, sort_keys=True)
                else:
                    # Public pages can vary each request; monitor title, canonical dates and first 3000 clean chars.
                    title = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
                    meta = re.findall(r'<meta[^>]+(?:description|published_time|release_date)[^>]+>', body[:120000], re.I)
                    marker = (title.group(1).strip() if title else "") + "\n" + "\n".join(meta[:5])
                    if not marker.strip():
                        marker = re.sub(r"\\s+", " ", re.sub("<[^>]+>", " ", body[:3000]))
                digest = hashlib.sha256(marker.encode("utf-8")).hexdigest()
                if url in previous and previous[url] != digest:
                    findings.append({"game": g["name"], "url": url, "change": "官方页面的日期/标题元信息变化，请人工核实后修改 data/tracked.json"})
                updated[url] = digest
                reports.append((g["name"], "OK", url))
            except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as err:
                reports.append((g["name"], "CHECK FAILED: " + str(err)[:100], url))
    state["page_hashes"] = updated
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = ["# 游戏日历每周核查", "", "核查时间：" + stamp, "",
             "日期必须来自可靠官方公告；网页变化不会直接改写发售日。", "",
             "| 游戏 | 结果 | 官方来源 |", "|---|---|---|"]
    lines += ["| " + n + " | " + s.replace("|", "/") + " | " + u + " |" for n, s, u in reports]
    lines += ["", "## 值得人工核实的变化", ""]
    lines += ["- " + f["game"] + "：" + f["change"] + " " + f["url"] for f in findings] or ["本次没有识别到官方页面变化。"]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # GitHub Actions can use this structured output to create an issue, including on manual dispatch.
    (ROOT / "data" / "changes.json").write_text(json.dumps(findings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Checked", len(reports), "sources; changes:", len(findings))

def main():
    cfg = json.loads(DATA.read_text(encoding="utf-8"))
    monitor(cfg)
    print("Calendar updated:", build_ics(cfg))

if __name__ == "__main__":
    main()
