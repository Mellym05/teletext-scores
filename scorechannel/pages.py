"""Builds the teletext pages for one day of results."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .data import LeagueDay, Match
from .teletext import (BLACK, BLUE, COLS, CYAN, GREEN, MAGENTA, RED, WHITE, YELLOW,
                       Page, big_text_bitmap, draw_pixels)

NAME_W = 15

# Shorter forms for long club names, so they fit the 40-column grid.
SHORT_NAMES = {
    "Wolverhampton Wanderers": "Wolves", "Wolverhampton": "Wolves",
    "Brighton & Hove Albion": "Brighton", "Brighton and Hove Albion": "Brighton",
    "Manchester United": "Man Utd", "Manchester City": "Man City",
    "Man United": "Man Utd", "Nottingham Forest": "Nott'm Forest",
    "Tottenham Hotspur": "Tottenham", "West Ham United": "West Ham",
    "Newcastle United": "Newcastle", "Sheffield Wednesday": "Sheff Wed",
    "Sheffield United": "Sheff Utd", "Sheffield Utd": "Sheff Utd",
    "Queens Park Rangers": "QPR", "West Bromwich Albion": "West Brom",
    "Peterborough United": "Peterborough", "Wycombe Wanderers": "Wycombe",
    "Bristol Rovers": "Bristol Rov", "Cheltenham Town": "Cheltenham",
    "Accrington Stanley": "Accrington", "Milton Keynes Dons": "MK Dons",
    "Forest Green Rovers": "Forest Green", "Huddersfield Town": "Huddersfield",
    "AFC Wimbledon": "AFC Wimbledon", "Crawley Town": "Crawley",
    "Leyton Orient": "Leyton Orient", "Tranmere Rovers": "Tranmere",
    "Doncaster Rovers": "Doncaster", "Harrogate Town": "Harrogate",
    "Shrewsbury Town": "Shrewsbury", "Northampton Town": "Northampton",
    "Stockport County": "Stockport", "Blackburn Rovers": "Blackburn",
    "Middlesbrough": "Middlesbro", "Plymouth Argyle": "Plymouth",
    "Wolverhampton Wanderers FC": "Wolves", "Dagenham & Redbridge": "Dag & Red",
    "Boreham Wood": "Boreham Wood", "Crewe Alexandra": "Crewe", "Maidenhead United": "Maidenhead",
}
_SUFFIXES = (" FC", " AFC", " Town", " City", " United", " Rovers", " Athletic", " County")


def short_name(name: str, width: int = NAME_W) -> str:
    name = SHORT_NAMES.get(name, name)
    if len(name) <= width:
        return name
    for suf in _SUFFIXES:
        if name.endswith(suf) and len(name) - len(suf) <= width:
            return name[: -len(suf)]
    return name[:width]


def score_text(m: Match) -> str:
    if m.status == "PP":
        return "P-P"
    if m.status == "AB":
        return "A-A"
    if m.home_score is None or m.away_score is None:
        return "v"
    return f"{m.home_score}-{m.away_score}"


@dataclass
class PageSpec:
    number: int
    title: str  # used for YouTube chapters
    page: Page
    seconds: int
    sub: tuple[int, int] = (1, 1)


def header(page: Page, number: int, service: str, when: dt.datetime, searching: int | None = None):
    """Row 0: page number, service name, date and clock."""
    p = searching if searching is not None else number
    # 40 columns: " P302  TELESCORES 302  Sat 12 Dec 22:30/14"
    page.put(0, 1, f"P{p}", GREEN if searching is not None else WHITE)
    page.put(0, 6, f"{service[:10]:<10} {number}", WHITE)
    page.put(0, 21, when.strftime("%a %d %b"), WHITE)
    page.put(0, 32, when.strftime("%H:%M/%S"), YELLOW)


def fastext(page: Page, labels: list[str]):
    """Row 23: the four coloured prompts."""
    colours = [RED, GREEN, YELLOW, CYAN]
    col = 0
    width = COLS // 4
    for label, colour in zip(labels, colours):
        page.put(23, col, label[:width - 1].ljust(width), colour)
        col += width


def title_band(page: Page, text: str, band=BLUE, fg=YELLOW, sub=None):
    for r in (1, 2):
        page.fill(r, band)
    page.put_dh(1, 2, text, fg, band)
    if sub:
        page.put_dh(1, COLS - len(sub) - 2, sub, WHITE, band)


def results_pages(start_no: int, ld: LeagueDay, day: dt.date, per_page: int = 14) -> list[PageSpec]:
    matches = ld.matches
    chunks = [matches[i:i + per_page] for i in range(0, len(matches), per_page)] or [[]]
    specs = []
    for i, chunk in enumerate(chunks):
        p = Page()
        sub = f"{i + 1}/{len(chunks)}" if len(chunks) > 1 else None
        title_band(p, ld.name, sub=sub)
        p.put(4, 1, day.strftime("%A %d %B").upper(), CYAN)
        p.put(4, 33, "RESULTS", GREEN)
        row = 6
        for m in chunk:
            sc = score_text(m)
            p.put(row, 1, short_name(m.home).ljust(NAME_W), WHITE)
            p.put(row, 17, sc.center(5), YELLOW if m.status not in ("PP", "AB") else RED)
            p.put(row, 23, short_name(m.away), WHITE)
            if m.status in ("AET", "PEN"):
                p.put(row, 39, "*", MAGENTA)
            row += 1
        if any(m.status in ("AET", "PEN") for m in chunk):
            p.put(21, 1, "* after extra time", MAGENTA)
        fastext(p, ["Results", "Tables", "Index", "Next"])
        specs.append(PageSpec(start_no, f"{ld.name.title()} results", p,
                              seconds=max(10, 4 + len(chunk)), sub=(i + 1, len(chunks))))
    return specs


def table_pages(start_no: int, ld: LeagueDay, per_page: int = 12) -> list[PageSpec]:
    rows = ld.table
    if not rows:
        return []
    chunks = [rows[i:i + per_page] for i in range(0, len(rows), per_page)]
    specs = []
    for i, chunk in enumerate(chunks):
        p = Page()
        sub = f"{i + 1}/{len(chunks)}" if len(chunks) > 1 else None
        title_band(p, ld.name, band=RED, fg=WHITE, sub=sub)
        p.put(4, 1, "TABLE", YELLOW)
        p.put(4, 25, "P", CYAN)
        p.put(4, 30, "GD", CYAN)
        p.put(4, 35, "PTS", CYAN)
        row = 6
        for t in chunk:
            colour = WHITE
            p.put(row, 1, f"{t.pos:>2}", GREEN)
            p.put(row, 4, short_name(t.team, 19), colour)
            p.put(row, 24, f"{t.played:>2}", colour)
            p.put(row, 29, f"{t.gd:+d}".rjust(3) if t.gd else "  0", colour)
            p.put(row, 35, f"{t.points:>3}", YELLOW)
            row += 1
        fastext(p, ["Results", "Tables", "Index", "Next"])
        specs.append(PageSpec(start_no, f"{ld.name.title()} table", p, seconds=10, sub=(i + 1, len(chunks))))
    return specs


def index_page(number: int, service: str, day: dt.date, entries: list[tuple[str, int]]) -> PageSpec:
    p = Page()
    # Mosaic headline, in the style of a teletext front page.
    for r in range(1, 6):
        p.fill(r, BLUE)
    bmp = big_text_bitmap("FOOTBALL", scale=1)
    width_cells = (max(len(r) for r in bmp) + 1) // 2
    draw_pixels(p, 2, (COLS - width_cells) // 2 - 6, bmp, YELLOW, BLUE)
    p.put_dh(2, 27, "RESULTS", WHITE, BLUE)
    p.put(4, 27, service[:12], CYAN, BLUE)
    # Sixel stripe under the headline.
    for c in range(COLS):
        p.sixel(6, c, 0b000011 if c % 2 == 0 else 0b001100, CYAN)
    p.centre(8, day.strftime("%A %d %B %Y").upper(), YELLOW, dh=True)
    row = 11
    for name, no in entries:
        p.put(row, 3, name.ljust(30, "."), CYAN)
        p.put(row, 34, str(no), WHITE)
        row += 1
    p.centre(21, "Full time scores, every day", GREEN)
    fastext(p, ["Results", "Tables", "Index", "Next"])
    return PageSpec(number, "Index", p, seconds=8)


def end_page(number: int, service: str) -> PageSpec:
    p = Page()
    title_band(p, service[:20], band=MAGENTA, fg=WHITE)
    p.centre(8, "THAT'S ALL FOR TODAY", YELLOW, dh=True)
    p.centre(12, "New results every morning.", WHITE)
    p.centre(14, "Subscribe so you never miss", CYAN)
    p.centre(15, "a final score.", CYAN)
    fastext(p, ["Results", "Tables", "Index", "Next"])
    return PageSpec(number, "Goodbye", p, seconds=6)


def build_pages(days: list[LeagueDay], day: dt.date, service: str, with_tables=True) -> list[PageSpec]:
    played = [ld for ld in days if ld.matches]
    results, tables, index = [], [], []
    for i, ld in enumerate(played):
        r_no, t_no = 302 + i, 322 + i
        results += results_pages(r_no, ld, day)
        index.append((f"{ld.name.title()} results", r_no))
        if with_tables:
            tp = table_pages(t_no, ld)
            if tp:
                tables += tp
                index.append((f"{ld.name.title()} table", t_no))
    index.sort(key=lambda e: e[1])
    return [index_page(301, service, day, index)] + results + tables + [end_page(399, service)]
