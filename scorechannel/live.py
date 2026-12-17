"""Matchday live stream: a teletext page of live scores, pushed to YouTube Live.

  python -m scorechannel.live --check          # is there anything to stream now?
  python -m scorechannel.live                  # stream until today's games are over
  python -m scorechannel.live --simulate samples/2026-12-12.json --output out/live-test.mp4 --minutes 3 --fast

The page rotates through an index, the latest goals and one page per league.
Scores are fetched every POLL seconds. When a goal goes in, a GOAL! newsflash
interrupts the rotation and the scorer blinks on the league page for a few
minutes, like teletext's flashing text.

GitHub Actions jobs stop after 6 hours, so a run streams for at most
--max-minutes and leaves the YouTube broadcast live; the next scheduled run
reconnects to the same broadcast. The broadcast is ended once every game is
over and nothing kicks off within the next hour.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

from .data import LeagueDay, fetch_day, load_json
from .livepages import (Goal, closing_page, goal_flash_page, goals_page, index_page, kickoff_dt,
                        league_pages, match_key)
from .pages import header, score_text
from .teletext import Rasteriser

ROOT = Path(__file__).resolve().parent.parent
LONDON = ZoneInfo("Europe/London")
UTC = dt.timezone.utc

LEAD = dt.timedelta(minutes=35)    # start this long before the first kick-off
GAP = dt.timedelta(minutes=60)     # stay on air through a gap this short between games
STALE = dt.timedelta(hours=3, minutes=30)  # a "live" game this old is treated as over
CLOSE_SECONDS = 300                # show the full-time page this long before ending
FLASH_SECONDS = 180                # how long a scorer keeps blinking
SIZE = (1280, 720)
FPS_IN = 10                        # frames we feed ffmpeg per second; it outputs 30


def env(name, default=None):
    v = os.environ.get(name)
    return v if v not in (None, "") else default


# --- what's happening today -----------------------------------------------------

def day_state(days: list[LeagueDay], now: dt.datetime) -> tuple[str, dt.datetime | None]:
    """'live', 'soon' (kick-off within LEAD), 'gap' (next kick-off within GAP
    after earlier games), 'later' or 'done'. Also returns the next kick-off."""
    matches = [m for d in days for m in d.matches]
    live = [m for m in matches if m.status == "LIVE"
            and (kickoff_dt(m) is None or now - kickoff_dt(m) < STALE)]
    upcoming = [k for m in matches if m.status == "NS" and (k := kickoff_dt(m))
                and now - k < dt.timedelta(hours=2)]  # NS long after kick-off: bad data
    next_ko = min(upcoming, default=None)
    if live:
        return "live", next_ko
    if next_ko and next_ko - now <= LEAD:
        return "soon", next_ko
    if next_ko and next_ko - now <= GAP and any(m.status not in ("NS",) for m in matches):
        return "gap", next_ko
    return ("later" if next_ko else "done"), next_ko


# --- data feed ---------------------------------------------------------------------

class Feed:
    """Latest scores plus goal detection between polls."""

    def __init__(self, fetch):
        self.fetch = fetch
        self.days: list[LeagueDay] = []
        self.updated: dt.datetime | None = None
        self.goals: list[Goal] = []            # newest first
        self.flashes: list[Goal] = []           # goals not yet shown as a newsflash
        self.recent: dict = {}                  # match key -> (side, until)
        self.lock = threading.Lock()
        self._busy = False

    def poll(self, now: dt.datetime):
        try:
            days = self.fetch(now)
        except Exception as e:
            print(f"warning: score fetch failed: {e}", flush=True)
            return
        finally:
            self._busy = False
        with self.lock:
            old = {match_key(d.key, m): m for d in self.days for m in d.matches}
            first = not self.days
            for d in days:
                for m in d.matches:
                    o = old.get(match_key(d.key, m))
                    if first or o is None or m.home_score is None:
                        continue
                    for side, new, prev in (("home", m.home_score, o.home_score),
                                            ("away", m.away_score, o.away_score)):
                        if new is not None and new > (prev or 0):
                            g = Goal(now, d.name, replace(m), side)
                            self.goals.insert(0, g)
                            self.flashes.append(g)
                            self.recent[match_key(d.key, m)] = (side, now + dt.timedelta(seconds=FLASH_SECONDS))
                            print(f"GOAL {d.name}: {m.home} {score_text(m)} {m.away} ({side})", flush=True)
            self.days = days
            self.updated = now
            del self.goals[40:]
            self.flashes = self.flashes[-3:]  # a burst of goals: only flash the latest three

    def poll_async(self, now):
        if self._busy:
            return
        self._busy = True
        threading.Thread(target=self.poll, args=(now,), daemon=True).start()

    def recent_sides(self, now) -> dict:
        with self.lock:
            self.recent = {k: v for k, v in self.recent.items() if v[1] > now}
            return {k: v[0] for k, v in self.recent.items()}


# --- what's on screen ----------------------------------------------------------------

class Presenter:
    def __init__(self, feed: Feed, service: str):
        self.feed, self.service = feed, service
        self.queue: list[tuple[int, object, int]] = []  # (page number, builder, seconds)
        self.current = None
        self.left = 0
        self.closing = False
        self.back_at = None

    def _numbers(self, days):
        played = [d for d in days if d.matches]
        return played, {d.key: 302 + i for i, d in enumerate(played)}

    def _rotation(self):
        with self.feed.lock:
            days = list(self.feed.days)
        played, nums = self._numbers(days)
        q = [(300, lambda now, f: index_page(f.days, self.service, now, LONDON, self._entries(f.days),
                                             f.updated), 8)]
        for d in played:
            n_pages = max(1, (len(d.matches) + 12) // 13)
            for i in range(n_pages):
                q.append((nums[d.key], self._league_builder(d.key, i), 14))
        q.append((301, lambda now, f: goals_page(f.goals, LONDON, f.updated), 10))
        return q

    def _entries(self, days):
        played, nums = self._numbers(days)
        return [("Latest goals", 301)] + [(d.name.title(), nums[d.key]) for d in played]

    def _league_builder(self, key, i):
        def build(now, f):
            d = next((x for x in f.days if x.key == key), None)
            if d is None:
                return goals_page(f.goals, LONDON, f.updated)
            pages = league_pages(0, d, now, LONDON, f.recent_sides(now), f.updated)
            return pages[min(i, len(pages) - 1)]
        return build

    def close(self, back_at: dt.datetime | None = None):
        self.closing = True
        self.back_at = back_at
        self.queue = self._close_loop()
        self.left = 0

    def page_for(self, now: dt.datetime):
        f = self.feed
        with f.lock:
            flash = f.flashes.pop(0) if f.flashes else None
        if flash:
            _, nums = self._numbers(f.days)
            key = next((d.key for d in f.days if d.name == flash.league), None)
            idx = 0
            if key:
                d = next(x for x in f.days if x.key == key)
                names = [(m.home, m.away) for m in d.matches]
                pos = names.index((flash.match.home, flash.match.away)) if (flash.match.home, flash.match.away) in names else 0
                idx = pos // 13
            front = [(299, lambda now, ff, g=flash: goal_flash_page(g, g.league, now, LONDON), 7)]
            if key:
                front.append((nums.get(key, 302), self._league_builder(key, idx), 12))
            if self.current:
                self.queue.insert(0, (self.current[0], self.current[1], max(self.left, 4)))
            self.queue = front + self.queue
            self.left = 0
        if self.left <= 0:
            if not self.queue:
                self.queue = self._close_loop() if self.closing else self._rotation()
            self.current = self.queue.pop(0)
            self.left = self.current[2]
        self.left -= 1
        number, build, _ = self.current
        page = build(now, f)
        header(page, number, self.service, now.astimezone(LONDON))
        return page

    def _close_loop(self):
        return [(399, lambda now, f: closing_page(self.service, LONDON, self.back_at), 15)] + self._rotation()


# --- encoder -------------------------------------------------------------------------

def _music() -> Path | None:
    d = ROOT / "assets" / "music"
    tracks = [p for p in d.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg", ".flac")] \
        if d.exists() else []
    return random.choice(tracks) if tracks else None


class Encoder:
    def __init__(self, target: str):
        self.target = target
        self.proc = None

    def start(self):
        w, h = SIZE
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-y",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-framerate", str(FPS_IN),
               "-thread_queue_size", "64", "-i", "pipe:0"]
        music = _music()
        if music:
            cmd += ["-stream_loop", "-1", "-i", str(music)]
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
        cmd += ["-map", "0:v", "-map", "1:a",
                "-vf", "fps=30,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                "-tune", "stillimage", "-b:v", "2500k", "-maxrate", "2500k", "-bufsize", "5000k",
                "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100"]
        if self.target.startswith("rtmp"):
            cmd += ["-f", "flv", self.target]
        else:
            cmd += ["-movflags", "+faststart", "-shortest", self.target]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, frame: bytes) -> bool:
        try:
            self.proc.stdin.write(frame)
            return True
        except (BrokenPipeError, OSError):
            return False

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if not self.proc:
            return
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.proc.kill()


# --- data sources ----------------------------------------------------------------------

def real_fetch(provider: str, keys: list[str]):
    def fetch(now):
        day = now.astimezone(LONDON).date()
        try:
            return fetch_day(day, provider, keys, with_tables=False)
        except Exception as e:
            if provider == "espn" and env("API_FOOTBALL_KEY"):
                print(f"warning: ESPN failed ({e}); trying API-Football", flush=True)
                return fetch_day(day, "apifootball", keys, with_tables=False)
            raise
    return fetch


def simulated_fetch(sample: Path, start: dt.datetime, speed: float, seed: int = 1):
    """Replays a sample day as if live: kick-off one minute after `start`, then
    `speed` match minutes per real minute. The final scores are the sample's."""
    base = load_json(sample)
    rng = random.Random(seed)
    plan = {}
    for d in base:
        for m in d.matches:
            goals = [("home", rng.randint(1, 94)) for _ in range(m.home_score or 0)] + \
                    [("away", rng.randint(1, 94)) for _ in range(m.away_score or 0)]
            plan[(d.key, m.home)] = goals
    kickoff = start + dt.timedelta(minutes=1)

    def fetch(now):
        minute = (now - kickoff).total_seconds() / 60 * speed
        out = []
        for d in base:
            ms = []
            for m in d.matches:
                if m.status in ("PP", "AB"):
                    ms.append(replace(m, kickoff=kickoff.isoformat()))
                    continue
                if minute < 0:
                    ms.append(replace(m, home_score=None, away_score=None, status="NS",
                                      kickoff=kickoff.isoformat()))
                    continue
                goals = plan[(d.key, m.home)]
                h = sum(1 for s, t in goals if s == "home" and t <= minute)
                a = sum(1 for s, t in goals if s == "away" and t <= minute)
                if minute >= 95:
                    ms.append(replace(m, home_score=h, away_score=a, status="FT", kickoff=kickoff.isoformat()))
                else:
                    clock = "HT" if 45 <= minute < 50 else f"{int(minute if minute < 45 else minute - 5) + 1}'"
                    ms.append(replace(m, home_score=h, away_score=a, status="LIVE", clock=clock,
                                      kickoff=kickoff.isoformat()))
            out.append(LeagueDay(d.key, d.name, ms))
        return out
    return fetch


# --- YouTube ------------------------------------------------------------------------------

def titles(days: list[LeagueDay], day: dt.date) -> tuple[str, str]:
    date = f"{day.strftime('%A')} {day.day} {day.strftime('%B %Y')}"
    names = [d.name.title() for d in days if d.matches]
    leagues = "Premier League & EFL" if len(names) > 2 else " & ".join(names)
    return f"LIVE Football Scores {date} | {leagues} | Teletext", date


def description(days: list[LeagueDay], day: dt.date, service: str, final: bool = False) -> str:
    lines = [f"{'Final scores' if final else 'Live scores'} from today's English football, teletext style."
             + ("" if final else " Scores update every minute and goals flash up as they go in."), ""]
    for d in days:
        if not d.matches:
            continue
        lines.append(d.name.title())
        for m in d.matches:
            k = kickoff_dt(m)
            mid = score_text(m) if final or m.status != "NS" else (k.astimezone(LONDON).strftime("%H:%M") if k else "v")
            lines.append(f"{m.home} {mid} {m.away}")
        lines.append("")
    lines += [f"{service}: live scores every matchday, and a full results round-up every morning.",
              "#football #livescores #teletext #PremierLeague #EFL"]
    return "\n".join(lines)


# --- main ---------------------------------------------------------------------------------

def write_output(name, value):
    path = env("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as fh:
            fh.write(f"{name}={value}\n")


def check(fetch, now) -> int:
    days = fetch(now)
    state, next_ko = day_state(days, now)
    n = sum(len(d.matches) for d in days)
    print(f"{n} matches today; state={state}; next kick-off "
          f"{next_ko.astimezone(LONDON):%H:%M} UK" if next_ko else f"{n} matches today; state={state}")
    go = state in ("live", "soon")
    write_output("go", "true" if go else "false")
    if not go and state in ("done", "later") and n and env("YT_REFRESH_TOKEN"):
        # Tidy up a broadcast left on air by a run that died.
        try:
            from .youtube import end_broadcast, find_broadcast, live_client
            yt = live_client()
            _, date = titles(days, now.astimezone(LONDON).date())
            b = find_broadcast(yt, date)
            if b and b["snippet"]["title"].startswith("LIVE Football Scores"):
                print(f"ending leftover broadcast {b['id']}")
                end_broadcast(yt, b["id"], description(days, now.astimezone(LONDON).date(),
                                                       env("CHANNEL_NAME", "TELESCORES"), final=True))
        except Exception as e:
            print(f"note: leftover check skipped: {e}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="only decide whether to stream now")
    ap.add_argument("--provider", default=env("SCORES_PROVIDER", "espn"))
    ap.add_argument("--leagues", default=env("LEAGUES", "PL,CH,L1,L2,NL"))
    ap.add_argument("--poll", type=int, default=int(env("LIVE_POLL_SECONDS", "45")))
    ap.add_argument("--max-minutes", type=float, default=340, help="stop this run after this long")
    ap.add_argument("--output", help="write to this file instead of YouTube (testing)")
    ap.add_argument("--simulate", help="replay a sample JSON day as if live (testing)")
    ap.add_argument("--sim-speed", type=float, default=30, help="match minutes per real minute")
    ap.add_argument("--minutes", type=float, help="stop after this many minutes (testing)")
    ap.add_argument("--test", action="store_true",
                    help="stream a replay of the sample day to an unlisted YouTube broadcast, then end it")
    ap.add_argument("--fast", action="store_true", help="don't wait for real time (file output only)")
    a = ap.parse_args(argv)

    service = env("CHANNEL_NAME", "TELESCORES")
    keys = [k.strip() for k in a.leagues.split(",") if k.strip()]
    start = dt.datetime.now(UTC).replace(microsecond=0)
    if a.test and not a.simulate:
        a.simulate = str(sorted((ROOT / "samples").glob("*.json"))[-1])
        a.minutes = a.minutes or 10
    fetch = simulated_fetch(Path(a.simulate), start, a.sim_speed) if a.simulate else real_fetch(a.provider, keys)

    if a.check:
        return check(fetch, start)
    if a.fast and not a.output:
        ap.error("--fast needs --output")

    feed = Feed(fetch)
    feed.poll(start)
    day = start.astimezone(LONDON).date()
    state, _ = day_state(feed.days, start)
    print(f"state at start: {state}", flush=True)
    if state not in ("live", "soon") and not a.simulate:
        print("Nothing to stream right now.")
        return 0

    raster = Rasteriser(*SIZE, page_width=SIZE[0] * 3 // 4)
    presenter = Presenter(feed, service)
    yt = broadcast_id = None
    if a.output:
        target = a.output
    else:
        from .youtube import (LiveNotEnabled, bind, create_broadcast, find_broadcast,
                              get_or_create_stream, live_client)
        try:
            yt = live_client()
            title, date = titles(feed.days, day)
            privacy = env("LIVE_PRIVACY", env("YT_PRIVACY", "public"))
            if a.test:
                title, privacy = "TEST " + title, "unlisted"
            stream_id, target = get_or_create_stream(yt)
            existing = None if a.test else find_broadcast(yt, date)
            if existing and existing["snippet"]["title"].startswith("LIVE Football Scores"):
                broadcast_id = existing["id"]
                print(f"carrying on broadcast https://youtu.be/{broadcast_id}", flush=True)
            else:
                thumb = ROOT / "out" / "live-thumb.jpg"
                thumb.parent.mkdir(exist_ok=True)
                tp = index_page(feed.days, service, start, LONDON, presenter._entries(feed.days), feed.updated)
                header(tp, 300, service, start.astimezone(LONDON))
                raster.render(tp).save(thumb, quality=92)
                broadcast_id = create_broadcast(yt, title, description(feed.days, day, service),
                                                privacy,
                                                start.isoformat().replace("+00:00", "Z"), thumb)
                print(f"new broadcast https://youtu.be/{broadcast_id}", flush=True)
            bind(yt, broadcast_id, stream_id)
        except LiveNotEnabled as e:
            print("::warning::Live streaming is not enabled on this YouTube channel yet. "
                  "Turn it on at https://www.youtube.com/features (it takes 24 hours).")
            print(e)
            return 0

    enc = Encoder(target)
    enc.start()
    frame_dt = 1 / FPS_IN
    clock = start  # virtual clock in --fast mode
    t0 = time.monotonic()
    n = 0
    next_poll = start + dt.timedelta(seconds=a.poll)
    last_sec = None
    frame = None
    end_at = start + dt.timedelta(minutes=a.minutes) if a.minutes else None
    deadline = start + dt.timedelta(minutes=a.max_minutes)
    close_until = None
    went_live_checked = False
    finished = False

    while True:
        now = clock if a.fast else dt.datetime.now(UTC)
        if now >= next_poll:
            next_poll = now + dt.timedelta(seconds=a.poll)
            if a.fast:
                feed.poll(now)
            else:
                feed.poll_async(now)
            if close_until is None and not a.minutes:
                state, next_ko = day_state(feed.days, now)
                if state in ("later", "done"):
                    print(f"{now:%H:%M} no games on ({state}); closing", flush=True)
                    presenter.close(next_ko if state == "later" else None)
                    close_until = now + dt.timedelta(seconds=CLOSE_SECONDS)
        if close_until and now >= close_until:
            finished = True
            break
        if (end_at and now >= end_at) or now >= deadline:
            break
        if yt and not went_live_checked and now - start > dt.timedelta(seconds=90):
            went_live_checked = True
            _ensure_live(yt, broadcast_id)

        sec = now.replace(microsecond=0)
        if sec != last_sec:
            last_sec = sec
            frame = raster.render(presenter.page_for(sec)).tobytes()
        if not enc.write(frame) or not enc.alive():
            print("warning: encoder stopped; restarting in 5s", flush=True)
            enc.stop()
            time.sleep(5)
            enc = Encoder(target)
            enc.start()
            t0, n = time.monotonic(), 0
            continue
        n += 1
        if a.fast:
            clock = start + dt.timedelta(seconds=n * frame_dt)
        else:
            delay = t0 + n * frame_dt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -2:  # fell behind; don't try to catch up
                t0, n = time.monotonic(), 0

    enc.stop()
    if yt and broadcast_id:
        if finished or a.test:
            from .youtube import end_broadcast
            if not a.test:
                feed.poll(dt.datetime.now(UTC))
            end_broadcast(yt, broadcast_id, description(feed.days, day, service, final=True))
            print(f"broadcast ended: https://youtu.be/{broadcast_id}")
        else:
            print("time limit reached; leaving the broadcast live for the next run")
    return 0


def _ensure_live(yt, broadcast_id):
    from .youtube import broadcast_status, go_live
    try:
        status = broadcast_status(yt, broadcast_id)
        print(f"broadcast status: {status}", flush=True)
        if status in ("ready", "created", "testing"):
            go_live(yt, broadcast_id)
            print("moved broadcast to live", flush=True)
    except Exception as e:
        print(f"warning: could not check broadcast status: {e}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
