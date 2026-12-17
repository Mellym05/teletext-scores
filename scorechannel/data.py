"""Football results data: models and providers.

Providers:
  espn         Free, no key. ESPN's public (unofficial, undocumented) JSON
               endpoints. Covers all five English leagues.
  apifootball  API-Football (api-sports.io). Needs API_FOOTBALL_KEY. The
               free plan does not include the current season, so this needs
               a paid plan (Pro, about $16/month).
  sample       Reads samples/<date>.json. For testing.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

import requests

LEAGUES = [
    # key, display name, ESPN slug, API-Football id
    ("PL", "PREMIER LEAGUE", "eng.1", 39),
    ("CH", "CHAMPIONSHIP", "eng.2", 40),
    ("L1", "LEAGUE ONE", "eng.3", 41),
    ("L2", "LEAGUE TWO", "eng.4", 42),
    ("NL", "NATIONAL LEAGUE", "eng.5", 43),
]
LEAGUE_BY_KEY = {k: (k, n, e, a) for k, n, e, a in LEAGUES}


@dataclass
class Match:
    home: str
    away: str
    home_score: int | None
    away_score: int | None
    status: str  # FT, AET, PEN, PP (postponed), AB (abandoned), LIVE, NS
    kickoff: str | None = None  # ISO 8601 UTC, e.g. "2026-12-20T15:00Z"
    clock: str | None = None  # match clock while live, e.g. "67'" or "HT"


@dataclass
class TableRow:
    pos: int
    team: str
    played: int
    gd: int
    points: int


@dataclass
class LeagueDay:
    key: str
    name: str
    matches: list[Match] = field(default_factory=list)
    table: list[TableRow] = field(default_factory=list)


def _get(url, params=None, headers=None, tries=4):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, params=params, headers=headers, timeout=30)
            if r.status_code == 200:
                return r.json()
            last = RuntimeError(f"{url} -> HTTP {r.status_code}: {r.text[:200]}")
        except requests.RequestException as e:
            last = e
        time.sleep(2 ** i * 3)
    raise last


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# --- ESPN -------------------------------------------------------------------

_ESPN_STATUS = {
    "STATUS_FULL_TIME": "FT", "STATUS_FINAL": "FT", "STATUS_FINAL_AET": "AET",
    "STATUS_FINAL_PEN": "PEN", "STATUS_POSTPONED": "PP", "STATUS_ABANDONED": "AB",
    "STATUS_CANCELED": "PP", "STATUS_SUSPENDED": "AB", "STATUS_SCHEDULED": "NS",
}


def _espn_matches(slug: str, day: dt.date) -> list[Match]:
    url = f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
    data = _get(url, params={"dates": day.strftime("%Y%m%d"), "limit": 100})
    out = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        teams = {c.get("homeAway"): c for c in comp.get("competitors", [])}
        if "home" not in teams or "away" not in teams:
            continue
        st = (comp.get("status") or ev.get("status") or {}).get("type", {})
        status = _ESPN_STATUS.get(st.get("name", ""), None)
        if status is None:
            status = {"post": "FT", "in": "LIVE", "pre": "NS"}.get(st.get("state"), "NS")
        def name(c):
            t = c.get("team", {})
            return t.get("shortDisplayName") or t.get("displayName") or t.get("name", "?")
        hs, as_ = _int(teams["home"].get("score")), _int(teams["away"].get("score"))
        if status in ("PP", "NS"):
            hs = as_ = None
        clock = None
        if status == "LIVE":
            clock = "HT" if st.get("name") == "STATUS_HALFTIME" else (
                st.get("shortDetail") or (comp.get("status") or {}).get("displayClock"))
        out.append(Match(name(teams["home"]), name(teams["away"]), hs, as_, status,
                         kickoff=ev.get("date"), clock=clock))
    return out


def _espn_table(slug: str) -> list[TableRow]:
    url = f"https://site.api.espn.com/apis/v2/sports/soccer/{slug}/standings"
    data = _get(url)
    groups = data.get("children") or [data]
    entries = (groups[0].get("standings") or {}).get("entries", [])
    rows = []
    for e in entries:
        stats = {s.get("name") or s.get("type"): s.get("value") for s in e.get("stats", [])}
        t = e.get("team", {})
        rows.append(TableRow(
            pos=_int(stats.get("rank")) or 0,
            team=t.get("shortDisplayName") or t.get("displayName", "?"),
            played=_int(stats.get("gamesPlayed")) or 0,
            gd=_int(stats.get("pointDifferential")) or 0,
            points=_int(stats.get("points")) or 0,
        ))
    rows.sort(key=lambda r: (r.pos or 999, -r.points))
    for i, r in enumerate(rows, 1):
        r.pos = r.pos or i
    return rows


# --- API-Football --------------------------------------------------------------

_AF_STATUS = {"FT": "FT", "AET": "AET", "PEN": "PEN", "PST": "PP", "CANC": "PP",
              "ABD": "AB", "SUSP": "AB", "AWD": "FT", "WO": "FT"}


def _season_for(day: dt.date) -> int:
    return day.year if day.month >= 7 else day.year - 1


def _af_headers():
    key = os.environ.get("API_FOOTBALL_KEY")
    if not key:
        raise RuntimeError("API_FOOTBALL_KEY is not set")
    return {"x-apisports-key": key}


def _af_matches(league_id: int, day: dt.date) -> list[Match]:
    data = _get("https://v3.football.api-sports.io/fixtures",
                params={"date": day.isoformat(), "league": league_id,
                        "season": _season_for(day), "timezone": "Europe/London"},
                headers=_af_headers())
    out = []
    for f in data.get("response", []):
        short = f["fixture"]["status"]["short"]
        status = _AF_STATUS.get(short, "LIVE" if short in ("1H", "HT", "2H", "ET", "P", "BT") else "NS")
        g = f.get("goals", {})
        hs, as_ = (g.get("home"), g.get("away")) if status not in ("PP", "NS") else (None, None)
        st = f["fixture"]["status"]
        clock = None
        if status == "LIVE":
            clock = "HT" if short == "HT" else (f"{st['elapsed']}'" if st.get("elapsed") else short)
        out.append(Match(f["teams"]["home"]["name"], f["teams"]["away"]["name"], hs, as_, status,
                         kickoff=f["fixture"].get("date"), clock=clock))
    return out


def _af_table(league_id: int, day: dt.date) -> list[TableRow]:
    data = _get("https://v3.football.api-sports.io/standings",
                params={"league": league_id, "season": _season_for(day)},
                headers=_af_headers())
    resp = data.get("response") or []
    if not resp:
        return []
    standings = resp[0]["league"]["standings"][0]
    return [TableRow(s["rank"], s["team"]["name"], s["all"]["played"], s["goalsDiff"], s["points"])
            for s in standings]


# --- public API ----------------------------------------------------------------

def fetch_day(day: dt.date, provider: str, league_keys: list[str],
              with_tables: bool = True, sample_dir: Path | None = None) -> list[LeagueDay]:
    if provider == "sample":
        path = (sample_dir or Path("samples")) / f"{day.isoformat()}.json"
        return load_json(path)

    result = []
    for key in league_keys:
        k, name, slug, af_id = LEAGUE_BY_KEY[key]
        if provider == "espn":
            matches = _espn_matches(slug, day)
        elif provider == "apifootball":
            matches = _af_matches(af_id, day)
        else:
            raise ValueError(f"unknown provider {provider}")
        ld = LeagueDay(k, name, matches)
        if with_tables and matches:
            try:
                ld.table = _espn_table(slug) if provider == "espn" else _af_table(af_id, day)
            except Exception as e:  # a missing table should not stop the video
                print(f"warning: no table for {name}: {e}")
        result.append(ld)
    return result


def save_json(days: list[LeagueDay], path: Path):
    path.write_text(json.dumps([asdict(d) for d in days], indent=1))


def load_json(path: Path) -> list[LeagueDay]:
    raw = json.loads(Path(path).read_text())
    return [LeagueDay(d["key"], d["name"], [Match(**m) for m in d["matches"]],
                      [TableRow(**t) for t in d.get("table", [])]) for d in raw]
