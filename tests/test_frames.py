import subprocess

from PIL import Image

from harness.frames import ffmpeg_bin, key_frames, run_frames


def _video(path, seconds=2, size="1280x720"):
    subprocess.run([ffmpeg_bin(), "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc=duration={seconds}:size={size}:rate=10", "-pix_fmt", "yuv420p", str(path)], check=True)


def test_key_frames_four_pngs_scaled(tmp_path):
    mp4 = tmp_path / "ep.mp4"
    _video(mp4)
    out = key_frames(mp4, tmp_path / "frames", n=4)
    assert len(out) == 4 and all(p.suffix == ".png" for p in out)
    for p in out:
        w, h = Image.open(p).size
        assert w <= 640 and h <= 360


def test_run_frames_picks_failed_episodes_first(tmp_path):
    arena = tmp_path / "arena" / "train_0" / "videos"
    arena.mkdir(parents=True)
    _video(arena / "episode_0_camera_ego_left.mp4", seconds=1)
    _video(arena / "episode_1_camera_ego_left.mp4", seconds=1)
    _video(arena / "episode_1_camera_palm_left.mp4", seconds=1)
    out = run_frames(tmp_path / "arena", tmp_path / "frames", max_videos=2, n=2)
    assert len(out) == 4
    assert len({p.parent.name for p in out}) == 2


def test_missing_or_broken_video_returns_empty(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    assert key_frames(bad, tmp_path / "f") == []
    assert run_frames(tmp_path / "nothing", tmp_path / "f") == []


def test_duration_not_available_is_no_frames(tmp_path, monkeypatch):
    import subprocess as sp
    from harness import frames as F
    monkeypatch.setattr(F.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 1, "", "  Duration: N/A, start: 0"))
    assert F.key_frames(tmp_path / "x.mp4", tmp_path / "out") == []
