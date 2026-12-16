"""A small teletext-style page model and rasteriser.

A page is a 40x24 grid of cells. Each cell holds a character (or a 2x3
"sixel" mosaic block), a foreground and a background colour from the
classic 8-colour palette, and an optional double-height flag.

The page is drawn into a 4:3 area (1440x1080 by default) and centred on
a 16:9 black canvas (1920x1080), which is how a 40x24 page looked on a
4:3 television.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COLS, ROWS = 40, 24

# The classic 8-colour teletext palette.
BLACK = (0, 0, 0)
RED = (255, 0, 0)
GREEN = (0, 255, 0)
YELLOW = (255, 255, 0)
BLUE = (0, 0, 255)
MAGENTA = (255, 0, 255)
CYAN = (0, 255, 255)
WHITE = (255, 255, 255)

FONT_PATH = Path(__file__).resolve().parent.parent / "assets" / "bedstead.otf"

# Size the glyphs are drawn at before being scaled into a cell.
_RENDER_SIZE = 100  # Bedstead: advance 60, ascent 80, descent 20 at this size


@dataclass
class Cell:
    ch: str = " "
    fg: tuple = WHITE
    bg: tuple = BLACK
    sixel: int | None = None  # 6-bit mask, bit0=top-left ... bit5=bottom-right
    dh: str | None = None  # None, "top" or "bottom" for double height


class Page:
    def __init__(self):
        self.cells = [[Cell() for _ in range(COLS)] for _ in range(ROWS)]

    def put(self, row, col, text, fg=WHITE, bg=BLACK):
        for i, ch in enumerate(text):
            c = col + i
            if 0 <= c < COLS and 0 <= row < ROWS:
                self.cells[row][c] = Cell(ch, fg, bg)

    def put_dh(self, row, col, text, fg=WHITE, bg=BLACK):
        """Double-height text on `row` and `row + 1`."""
        for i, ch in enumerate(text):
            c = col + i
            if 0 <= c < COLS:
                self.cells[row][c] = Cell(ch, fg, bg, dh="top")
                self.cells[row + 1][c] = Cell(ch, fg, bg, dh="bottom")

    def fill(self, row, bg, col=0, width=COLS, fg=WHITE):
        for c in range(col, min(COLS, col + width)):
            self.cells[row][c] = Cell(" ", fg, bg)

    def sixel(self, row, col, mask, fg, bg=BLACK):
        if 0 <= row < ROWS and 0 <= col < COLS:
            self.cells[row][col] = Cell(" ", fg, bg, sixel=mask)

    def centre(self, row, text, fg=WHITE, bg=BLACK, dh=False):
        col = max(0, (COLS - len(text)) // 2)
        (self.put_dh if dh else self.put)(row, col, text, fg, bg)

    def copy(self) -> "Page":
        p = Page()
        p.cells = [[Cell(c.ch, c.fg, c.bg, c.sixel, c.dh) for c in r] for r in self.cells]
        return p


# --- mosaic helpers -------------------------------------------------------

def draw_pixels(page: Page, row: int, col: int, bitmap: list[str], fg, bg=BLACK):
    """Draw a bitmap ('#' = on) using 2x3 sixel cells starting at row, col."""
    h = len(bitmap)
    w = max(len(r) for r in bitmap)
    for cy in range((h + 2) // 3):
        for cx in range((w + 1) // 2):
            mask = 0
            for sy in range(3):
                for sx in range(2):
                    y, x = cy * 3 + sy, cx * 2 + sx
                    if y < h and x < len(bitmap[y]) and bitmap[y][x] == "#":
                        mask |= 1 << (sy * 2 + sx)
            page.sixel(row + cy, col + cx, mask, fg, bg)


# A tiny 3x5 pixel font for big mosaic headlines.
_BIG = {
    "A": ["###", "#.#", "###", "#.#", "#.#"], "B": ["##.", "#.#", "##.", "#.#", "##."],
    "C": ["###", "#..", "#..", "#..", "###"], "D": ["##.", "#.#", "#.#", "#.#", "##."],
    "E": ["###", "#..", "##.", "#..", "###"], "F": ["###", "#..", "##.", "#..", "#.."],
    "G": ["###", "#..", "#.#", "#.#", "###"], "H": ["#.#", "#.#", "###", "#.#", "#.#"],
    "I": ["###", ".#.", ".#.", ".#.", "###"], "J": ["..#", "..#", "..#", "#.#", "###"],
    "K": ["#.#", "#.#", "##.", "#.#", "#.#"], "L": ["#..", "#..", "#..", "#..", "###"],
    "M": ["#.#", "###", "###", "#.#", "#.#"], "N": ["##.", "#.#", "#.#", "#.#", "#.#"],
    "O": ["###", "#.#", "#.#", "#.#", "###"], "P": ["###", "#.#", "###", "#..", "#.."],
    "Q": ["###", "#.#", "#.#", "###", "..#"], "R": ["###", "#.#", "##.", "#.#", "#.#"],
    "S": ["###", "#..", "###", "..#", "###"], "T": ["###", ".#.", ".#.", ".#.", ".#."],
    "U": ["#.#", "#.#", "#.#", "#.#", "###"], "V": ["#.#", "#.#", "#.#", "#.#", ".#."],
    "W": ["#.#", "#.#", "###", "###", "#.#"], "X": ["#.#", "#.#", ".#.", "#.#", "#.#"],
    "Y": ["#.#", "#.#", "###", ".#.", ".#."], "Z": ["###", "..#", ".#.", "#..", "###"],
    "0": ["###", "#.#", "#.#", "#.#", "###"], "1": [".#.", "##.", ".#.", ".#.", "###"],
    "2": ["###", "..#", "###", "#..", "###"], "3": ["###", "..#", ".##", "..#", "###"],
    "4": ["#.#", "#.#", "###", "..#", "..#"], "5": ["###", "#..", "###", "..#", "###"],
    "6": ["###", "#..", "###", "#.#", "###"], "7": ["###", "..#", "..#", "..#", "..#"],
    "8": ["###", "#.#", "###", "#.#", "###"], "9": ["###", "#.#", "###", "..#", "###"],
    " ": ["...", "...", "...", "...", "..."], "-": ["...", "...", "###", "...", "..."],
}


def big_text_bitmap(text: str, scale: int = 2) -> list[str]:
    """Bitmap of `text` in the 3x5 font, each pixel scaled to scale x scale."""
    rows = [""] * 5
    for i, ch in enumerate(text.upper()):
        g = _BIG.get(ch, _BIG[" "])
        for r in range(5):
            rows[r] += ("." if i else "") + g[r]
    out = []
    for r in rows:
        line = "".join(px * scale for px in r)
        out.extend([line] * scale)
    return out


# --- rasteriser -----------------------------------------------------------

class Rasteriser:
    def __init__(self, width=1920, height=1080, page_width=1440):
        self.width, self.height = width, height
        self.page_w = page_width
        self.cell_w = page_width // COLS
        self.cell_h = height // ROWS
        self.x0 = (width - self.cell_w * COLS) // 2
        self.y0 = (height - self.cell_h * ROWS) // 2
        self.font = ImageFont.truetype(str(FONT_PATH), _RENDER_SIZE)

    @lru_cache(maxsize=4096)
    def _glyph(self, ch: str, fg, bg, dh: str | None) -> Image.Image:
        adv = int(self.font.getlength("█")) or 60
        asc, desc = self.font.getmetrics()
        img = Image.new("RGB", (adv, asc + desc), bg)
        ImageDraw.Draw(img).text((0, 0), ch, font=self.font, fill=fg)
        if dh:
            full = img.resize((self.cell_w, self.cell_h * 2), Image.LANCZOS)
            top = 0 if dh == "top" else self.cell_h
            return full.crop((0, top, self.cell_w, top + self.cell_h))
        return img.resize((self.cell_w, self.cell_h), Image.LANCZOS)

    @lru_cache(maxsize=1024)
    def _sixel(self, mask: int, fg, bg) -> Image.Image:
        img = Image.new("RGB", (self.cell_w, self.cell_h), bg)
        d = ImageDraw.Draw(img)
        xs = [0, self.cell_w // 2, self.cell_w]
        ys = [0, round(self.cell_h / 3), round(2 * self.cell_h / 3), self.cell_h]
        for sy in range(3):
            for sx in range(2):
                if mask & (1 << (sy * 2 + sx)):
                    d.rectangle([xs[sx], ys[sy], xs[sx + 1] - 1, ys[sy + 1] - 1], fill=fg)
        return img

    def render(self, page: Page, size: tuple[int, int] | None = None) -> Image.Image:
        canvas = Image.new("RGB", (self.width, self.height), BLACK)
        for r, row in enumerate(page.cells):
            for c, cell in enumerate(row):
                if cell.sixel is not None:
                    tile = self._sixel(cell.sixel, cell.fg, cell.bg)
                elif cell.ch == " " and cell.bg == BLACK:
                    continue
                else:
                    tile = self._glyph(cell.ch, cell.fg, cell.bg, cell.dh)
                canvas.paste(tile, (self.x0 + c * self.cell_w, self.y0 + r * self.cell_h))
        if size and size != canvas.size:
            canvas = canvas.resize(size, Image.LANCZOS)
        return canvas
