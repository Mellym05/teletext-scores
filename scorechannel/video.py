"""Turns a list of pages into an MP4 with ffmpeg."""
from __future__ import annotations

import datetime as dt
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

from .pages import PageSpec, header
from .teletext import Rasteriser

MUSIC_DIR = Path(__file__).resolve().parent.parent / "assets" / "music"


def _frames(specs: list[PageSpec], service: str, start: dt.datetime, raster: Rasteriser, out: Path):
    """Write frames and an ffmpeg concat list. Returns (list path, chapters)."""
    lines, chapters = [], []
    clock = start
    t = 0.0
    n = 0
    prev = None

    def emit(page, dur):
        nonlocal n, t
        path = out / f"f{n:05d}.png"
        raster.render(page).save(path, compress_level=1)
        lines.append(f"file '{path.name}'\nduration {dur:.3f}")
        n += 1
        t += dur

    for spec in specs:
        if spec.sub[0] == 1:
            chapters.append((t, spec.title))
        # "Page search": the header rolls through page numbers in green while
        # the previous page stays on screen, then the new page appears.
        if prev is not None:
            base = prev.page.copy()
            last_no = prev.number
            steps = [last_no + 1 + i for i in range(5) if last_no + 1 + i < spec.number]
            if spec.number != last_no:
                steps.append(spec.number)
            for no in steps:
                frame = base.copy()
                header(frame, prev.number, service, clock, searching=no)
                emit(frame, 0.12)
        for s in range(spec.seconds):
            frame = spec.page.copy()
            header(frame, spec.number, service, clock)
            emit(frame, 1.0)
            clock += dt.timedelta(seconds=1)
        prev = spec
    # The concat demuxer ignores the last duration unless the file repeats.
    lines.append(f"file 'f{n - 1:05d}.png'")
    concat = out / "frames.txt"
    concat.write_text("\n".join(lines) + "\n")
    return concat, chapters, t


def _pick_music() -> Path | None:
    if not MUSIC_DIR.exists():
        return None
    tracks = [p for p in MUSIC_DIR.iterdir() if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg", ".flac")]
    return random.choice(tracks) if tracks else None


def render_video(specs: list[PageSpec], service: str, start: dt.datetime, out_path: Path,
                 thumb_path: Path | None = None, workdir: Path | None = None):
    """Render the MP4. Returns a list of (seconds, title) chapters."""
    raster = Rasteriser()
    tmp = Path(workdir or tempfile.mkdtemp(prefix="frames_"))
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        concat, chapters, total = _frames(specs, service, start, raster, tmp)
        if thumb_path:
            first = specs[0].page.copy()
            header(first, specs[0].number, service, start)
            raster.render(first, size=(1280, 720)).save(thumb_path, quality=92)

        music = _pick_music()
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat)]
        if music:
            cmd += ["-stream_loop", "-1", "-i", str(music)]
            afilter = f"afade=t=out:st={max(0, total - 3):.2f}:d=3"
            cmd += ["-af", afilter]
        else:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd += ["-map", "0:v", "-map", "1:a", "-t", f"{total:.2f}",
                "-vf", "fps=25,format=yuv420p", "-c:v", "libx264", "-preset", "medium",
                "-tune", "stillimage", "-crf", "18", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", str(out_path)]
        subprocess.run(cmd, check=True)
        return chapters, total
    finally:
        if workdir is None:
            shutil.rmtree(tmp, ignore_errors=True)
