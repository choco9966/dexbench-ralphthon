"""Key frames (PNG) from episode videos, so the coding agent can look at what happened."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

MAX_W, MAX_H = 640, 360


def ffmpeg_bin() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _duration(mp4: Path) -> float | None:
    try:
        proc = subprocess.run([ffmpeg_bin(), "-nostdin", "-i", str(mp4)], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return None
    for line in proc.stderr.splitlines():
        if "Duration:" in line:
            try:  # "Duration: N/A" for a video cut short
                h, m, s = line.split("Duration:")[1].split(",")[0].strip().split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
            except ValueError:
                return None
    return None


def key_frames(mp4: Path, out_dir: Path, n: int = 4) -> list[Path]:
    """``n`` frames spread from start to end (start, ..., last), at most 640x360. Empty list if unreadable."""
    duration = _duration(mp4)
    if not duration:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(n):
        t = min(duration * i / max(n - 1, 1), max(duration - 0.3, 0))
        path = out_dir / f"{mp4.stem}_{i}.png"
        try:
            proc = subprocess.run([ffmpeg_bin(), "-nostdin", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i",
                                   str(mp4), "-frames:v", "1", "-vf",
                                   f"scale='min({MAX_W},iw)':'min({MAX_H},ih)':force_original_aspect_ratio=decrease",
                                   str(path)], capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            continue
        if proc.returncode == 0 and path.is_file():
            out.append(path)
    return out


def run_frames(arena_dir: Path, out_dir: Path, max_videos: int = 6, n: int = 4,
               episodes: list[str] | None = None) -> list[Path]:
    """Frames from up to ``max_videos`` episode videos under ``arena_dir`` (ego cameras first; ``episodes`` names
    the episode stems to prefer, e.g. failed ones)."""
    if not arena_dir.is_dir():
        return []
    videos = sorted(arena_dir.rglob("*.mp4"))
    prefer = tuple(episodes or ())
    videos.sort(key=lambda p: (not p.stem.startswith(prefer) if prefer else False, "ego" not in p.stem, str(p)))
    out = []
    for mp4 in videos[:max_videos]:
        out += key_frames(mp4, out_dir / mp4.stem, n=n)
    return out
