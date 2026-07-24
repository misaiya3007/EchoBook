from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable


ProgressCallback = Callable[[str, int, str], None]
ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "models"
BIN_DIR = ROOT / "engine" / "bin"


def _windows_creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def resolve_ffmpeg() -> str | None:
    bundled = BIN_DIR / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if bundled.exists():
        return str(bundled)
    return shutil.which("ffmpeg")


def _run(command: list[str], update: ProgressCallback, stage: str, progress: int) -> None:
    env = os.environ.copy()
    env["TORCH_HOME"] = str(MODEL_DIR / "torch")
    if BIN_DIR.exists():
        env["PATH"] = str(BIN_DIR) + os.pathsep + env.get("PATH", "")
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=_windows_creation_flags(),
    )
    tail: list[str] = []
    assert process.stdout is not None
    for raw_line in process.stdout:
        line = raw_line.strip()
        if not line:
            continue
        tail.append(line)
        tail = tail[-12:]
        match = re.search(r"(\d{1,3})%", line)
        if match:
            value = min(100, int(match.group(1)))
            update(stage, progress + int(value * 0.5), line[-120:])
    code = process.wait()
    if code:
        raise RuntimeError("\n".join(tail) or f"命令执行失败，退出码 {code}")


def run_separation_pipeline(
    input_path: Path,
    job_dir: Path,
    update: ProgressCallback,
) -> dict[str, Any]:
    """Separate a local track without loading a speech-recognition model."""
    if not resolve_ffmpeg():
        raise RuntimeError("未找到 FFmpeg，请先运行 scripts/install-engine.ps1")
    if BIN_DIR.exists() and str(BIN_DIR) not in os.environ.get("PATH", ""):
        os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    separation_root = job_dir / "separated"
    update("preparing", 5, "正在读取本地音乐")
    _run(
        [sys.executable, "-m", "engine.demucs_runner", "--two-stems=vocals", "-n", "htdemucs", "--out", str(separation_root), str(input_path)],
        update,
        "separating",
        12,
    )

    vocals_candidates = list(separation_root.glob("**/vocals.wav"))
    accompaniment_candidates = list(separation_root.glob("**/no_vocals.wav"))
    if not vocals_candidates or not accompaniment_candidates:
        raise RuntimeError("分离完成但没有找到输出音轨")
    vocals_path = job_dir / "vocals.wav"
    accompaniment_path = job_dir / "accompaniment.wav"
    shutil.copy2(vocals_candidates[0], vocals_path)
    shutil.copy2(accompaniment_candidates[0], accompaniment_path)

    import soundfile

    duration = float(soundfile.info(str(accompaniment_path)).duration)
    update("separated", 72, "伴奏与人声音轨已生成")
    return {
        "title": input_path.stem,
        "artist": "",
        "album": "",
        "duration": duration,
        "language": None,
        "model": "htdemucs",
        "device": "local",
        "lines": [],
        "lyrics_source": None,
    }
