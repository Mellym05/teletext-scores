"""Daily run: fetch results, render the teletext video, upload to YouTube.

  python -m scorechannel                      # yesterday's results, upload
  python -m scorechannel --date 2026-12-13 --no-upload
  python -m scorechannel --provider sample --date 2026-12-13 --no-upload
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from .data import LEAGUES, fetch_day, save_json
from .pages import build_pages, score_text
from .video import render_video

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "uploaded.json"
LONDON = ZoneInfo("Europe/London")


def env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def fmt_ts(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}" if sec < 3600 else f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def describe(days, day: dt.date, chapters, service: str) -> tuple[str, str, list[str]]:
    played = [d for d in days if d.matches]
    names = [d.name.title() for d in played]
    league_list = ", ".join(names[:-1]) + (" & " + names[-1] if len(names) > 1 else names[0] if names else "")
    title = f"Football Results {day.strftime('%A')} {day.day} {day.strftime('%B %Y')} | {league_list}"
    if len(title) > 100:
        title = f"Football Results {day.strftime('%a')} {day.day} {day.strftime('%b %Y')} | English League Scores"
    lines = [f"All of {day.strftime('%A')}'s English football results, teletext style.", ""]
    if len(chapters) >= 3:
        lines += [f"{fmt_ts(t)} {name}" for t, name in chapters] + [""]
    for d in played:
        lines.append(d.name.title())
        for m in d.matches:
            lines.append(f"{m.home} {score_text(m)} {m.away}")
        lines.append("")
    lines += [f"{service}: final scores from the Premier League, Championship, League One, "
              "League Two and National League every morning.",
              "#football #results #teletext #PremierLeague #EFL"]
    tags = ["football results", "football scores", "teletext", "retro", "premier league",
            "championship", "league one", "league two", "national league", "EFL", "final scores"]
    return title, "\n".join(lines), tags


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYY-MM-DD (default: yesterday, UK time)")
    ap.add_argument("--provider", default=env("SCORES_PROVIDER", "espn"))
    ap.add_argument("--leagues", default=env("LEAGUES", "PL,CH,L1,L2,NL"))
    ap.add_argument("--no-tables", action="store_true", default=env("TABLES", "1") == "0")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--force", action="store_true", help="upload even if already done")
    ap.add_argument("--out", default=str(ROOT / "out"))
    a = ap.parse_args(argv)

    service = env("CHANNEL_NAME", "TELESCORES")
    day = dt.date.fromisoformat(a.date) if a.date else dt.datetime.now(LONDON).date() - dt.timedelta(days=1)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    if day.isoformat() in state and not a.force and not a.no_upload:
        print(f"{day} already uploaded: {state[day.isoformat()]}")
        return 0

    keys = [k.strip() for k in a.leagues.split(",") if k.strip()]
    try:
        days = fetch_day(day, a.provider, keys, with_tables=not a.no_tables, sample_dir=ROOT / "samples")
    except Exception as e:
        if a.provider == "espn" and env("API_FOOTBALL_KEY"):
            print(f"warning: ESPN failed ({e}); falling back to API-Football")
            days = fetch_day(day, "apifootball", keys, with_tables=not a.no_tables)
        else:
            raise
    save_json(days, out / f"{day}.json")
    for d in days:
        print(f"{d.name.title()}: {len(d.matches)} matches, table {len(d.table)} rows")
        for m in d.matches:
            print(f"  {m.home} {m.home_score}-{m.away_score} {m.away} [{m.status}]")
    finished = [m for d in days for m in d.matches if m.status != "NS"]
    if not finished:
        print(f"No matches on {day}; nothing to post.")
        return 0

    specs = build_pages(days, day, service, with_tables=not a.no_tables)
    start = dt.datetime.combine(day, dt.time(22, 30), LONDON)
    video, thumb = out / f"results-{day}.mp4", out / f"thumb-{day}.jpg"
    chapters, total = render_video(specs, service, start, video, thumb)
    print(f"rendered {video} ({total:.0f}s, {len(specs)} pages)")

    title, desc, tags = describe(days, day, chapters, service)
    (out / f"{day}.txt").write_text(title + "\n\n" + desc)
    if a.no_upload:
        print(title)
        return 0

    from .youtube import upload
    vid = upload(video, title, desc, tags, privacy=env("YT_PRIVACY", "public"),
                 thumbnail=thumb, playlist_id=env("YT_PLAYLIST_ID"))
    state[day.isoformat()] = vid
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
