"""Teletext pages for the matchday live stream."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .data import LeagueDay, Match
from .pages import fastext, score_text, short_name, title_band
from .teletext import (BLACK, BLUE, COLS, CYAN, GREEN, MAGENTA, RED, WHITE, YELLOW,
                       Page, big_text_bitmap, draw_pixels)

NAME_W = 13
PER_PAGE = 13  # rows 6-18


@dataclass
class Goal:
    at: dt.datetime  # when we saw it (UTC)
    league: str
    match: Match  # snapshot after the goal
    side: str  # "home" or "away"


def kickoff_dt(m: Match) -> dt.datetime | None:
    if not m.kickoff:
        return None
    try:
        k = dt.datetime.fromisoformat(m.kickoff.replace("Z", "+00:00"))
    except ValueError:
        return None
    return k if k.tzinfo else k.replace(tzinfo=dt.timezone.utc)


def status_text(m: Match, tz) -> tuple[str, tuple]:
    """Right-hand column: kick-off time, match clock, HT or FT."""
    if m.status == "NS":
        k = kickoff_dt(m)
        return (k.astimezone(tz).strftime("%H:%M") if k else ""), CYAN
    if m.status == "LIVE":
        c = (m.clock or "LIVE").replace(" ", "")
        return c[:6], (CYAN if c == "HT" else GREEN)
    if m.status in ("PP", "AB"):
        return ("PP" if m.status == "PP" else "ABD"), RED
    return {"AET": "AET", "PEN": "PENS"}.get(m.status, "FT"), WHITE


def match_key(league: str, m: Match) -> tuple[str, str, str]:
    return league, m.home, m.away


def league_pages(number: int, ld: LeagueDay, now: dt.datetime, tz, recent: dict,
                 updated: dt.datetime | None) -> list[Page]:
    """One page per 13 matches. `recent` maps match_key -> side that just scored."""
    matches = ld.matches
    chunks = [matches[i:i + PER_PAGE] for i in range(0, len(matches), PER_PAGE)] or [[]]
    flash_on = now.second % 2 == 0
    pages = []
    for i, chunk in enumerate(chunks):
        p = Page()
        sub = f"{i + 1}/{len(chunks)}" if len(chunks) > 1 else None
        title_band(p, ld.name, sub=sub)
        live = sum(1 for m in ld.matches if m.status == "LIVE")
        p.put(4, 1, "LIVE SCORES" if live else "TODAY'S SCORES", RED if live else CYAN)
        p.put(4, 34, "STATUS", GREEN)
        row = 6
        for m in chunk:
            side = recent.get(match_key(ld.key, m))
            home_fg, away_fg, home_bg, away_bg = WHITE, WHITE, BLACK, BLACK
            sc_fg, sc_bg = YELLOW, BLACK
            if m.status in ("PP", "AB"):
                sc_fg = RED
            if side:
                # Teletext "flash": the scorer and the score blink.
                if flash_on:
                    sc_fg, sc_bg = BLACK, YELLOW
                    if side == "home":
                        home_fg, home_bg = BLACK, YELLOW
                    else:
                        away_fg, away_bg = BLACK, YELLOW
                else:
                    sc_fg = YELLOW
            p.put(row, 0, short_name(m.home, NAME_W).ljust(NAME_W), home_fg, home_bg)
            p.put(row, 14, score_text(m).center(5), sc_fg, sc_bg)
            p.put(row, 20, short_name(m.away, NAME_W).ljust(NAME_W), away_fg, away_bg)
            st, colour = status_text(m, tz)
            p.put(row, 34, st.rjust(6) if st else "", colour)
            row += 1
        footer(p, tz, updated)
        pages.append(p)
    return pages


def footer(p: Page, tz, updated: dt.datetime | None):
    if updated:
        p.put(21, 1, f"Updated {updated.astimezone(tz):%H:%M}", GREEN)
    p.put(21, 16, "Scores refresh every min", CYAN)
    fastext(p, ["Live", "Goals", "Index", "Next"])


def goals_page(goals: list[Goal], tz, updated: dt.datetime | None) -> Page:
    """The latest goals, newest first: a vidiprinter for the afternoon."""
    p = Page()
    title_band(p, "LATEST GOALS", band=RED, fg=WHITE)
    if not goals:
        p.centre(9, "No goals yet today.", WHITE)
        p.centre(11, "Goals appear here as", CYAN)
        p.centre(12, "they go in.", CYAN)
    row = 4
    for g in goals[:16]:
        m = g.match
        p.put(row, 0, g.at.astimezone(tz).strftime("%H:%M"), CYAN)
        home = short_name(m.home, 12)
        away = short_name(m.away, 12)
        p.put(row, 6, home.rjust(12), YELLOW if g.side == "home" else WHITE)
        p.put(row, 19, score_text(m).center(5), YELLOW)
        p.put(row, 25, away, YELLOW if g.side == "away" else WHITE)
        row += 1
    footer(p, tz, updated)
    return p


def goal_flash_page(g: Goal, league_name: str, now: dt.datetime, tz) -> Page:
    """Full-screen GOAL! newsflash shown the moment a goal comes in."""
    p = Page()
    band = YELLOW if now.second % 2 == 0 else RED
    fg = BLUE if band == YELLOW else WHITE
    for r in range(1, 9):
        p.fill(r, band)
    bmp = big_text_bitmap("GOAL", scale=2)
    width_cells = (max(len(r) for r in bmp) + 1) // 2
    draw_pixels(p, 2, (COLS - width_cells) // 2, bmp, fg, band)
    m = g.match
    p.centre(10, league_name, CYAN)
    scorer = m.home if g.side == "home" else m.away
    p.centre(12, short_name(scorer, 18).upper(), YELLOW, dh=True)
    home = short_name(m.home, 15)
    away = short_name(m.away, 15)
    line = f"{home} {score_text(m)} {away}"
    p.centre(16, line[:COLS], WHITE, dh=True)
    st, colour = status_text(m, tz)
    if st:
        p.centre(19, st, colour)
    fastext(p, ["Live", "Goals", "Index", "Next"])
    return p


def index_page(days: list[LeagueDay], service: str, now: dt.datetime, tz,
               entries: list[tuple[str, int]], updated: dt.datetime | None) -> Page:
    p = Page()
    for r in range(1, 6):
        p.fill(r, BLUE)
    bmp = big_text_bitmap("LIVE", scale=1)
    width_cells = (max(len(r) for r in bmp) + 1) // 2
    draw_pixels(p, 2, 6, bmp, YELLOW, BLUE)
    p.put_dh(2, 6 + width_cells + 2, "FOOTBALL SCORES", WHITE, BLUE)
    p.put(4, 6 + width_cells + 2, service[:12], CYAN, BLUE)
    for c in range(COLS):
        p.sixel(6, c, 0b000011 if c % 2 == 0 else 0b001100, CYAN)
    p.centre(8, now.astimezone(tz).strftime("%A %d %B %Y").upper(), YELLOW, dh=True)
    row = 11
    for name, no in entries:
        ld = next((d for d in days if d.name.title() == name), None)
        info = ""
        if ld:
            live = sum(1 for m in ld.matches if m.status == "LIVE")
            done = sum(1 for m in ld.matches if m.status not in ("LIVE", "NS"))
            if live:
                info = f"{live} live"
            elif done == len(ld.matches):
                info = "full time"
            else:
                first = min((kickoff_dt(m) for m in ld.matches if m.status == "NS" and kickoff_dt(m)),
                            default=None)
                info = f"from {first.astimezone(tz):%H:%M}" if first else ""
        p.put(row, 2, name.ljust(22, "."), CYAN)
        p.put(row, 25, info[:10], GREEN if "live" in info else WHITE)
        p.put(row, 36, str(no), WHITE)
        row += 1
    footer(p, tz, updated)
    return p


def closing_page(service: str, tz, back_at: dt.datetime | None = None) -> Page:
    p = Page()
    title_band(p, service[:20], band=MAGENTA, fg=WHITE)
    p.centre(7, "THAT'S FULL TIME", YELLOW, dh=True)
    if back_at:
        p.centre(11, "More games kick off later today.", WHITE)
        p.centre(13, f"Back live from {back_at.astimezone(tz):%H:%M} for", CYAN)
        p.centre(14, "the evening matches.", CYAN)
    else:
        p.centre(11, "All of today's games are over.", WHITE)
        p.centre(13, "Final scores and tables in the", CYAN)
        p.centre(14, "morning round-up video.", CYAN)
    p.centre(17, "Subscribe for live scores", GREEN)
    p.centre(18, "every matchday.", GREEN)
    fastext(p, ["Live", "Goals", "Index", "Next"])
    return p
