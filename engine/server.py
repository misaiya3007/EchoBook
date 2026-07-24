from __future__ import annotations

import argparse
import importlib.util
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from urllib.parse import urlencode

if __package__:
    from .pipeline import resolve_ffmpeg, run_separation_pipeline
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from engine.pipeline import resolve_ffmpeg, run_separation_pipeline


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data" / "jobs"
OUTPUT_DIR = ROOT / "outputs"
MAX_UPLOAD = 1_500_000_000
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
ENGINE_LOCK = threading.Semaphore(1)
ALLOWED_ORIGINS = {"null", "http://127.0.0.1:4173", "http://localhost:4173"}


def _module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _gpu_info() -> dict:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return {"available": False, "name": None, "memory_mb": 0}
    try:
        output = subprocess.check_output(
            [executable, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            timeout=5,
        ).strip().splitlines()[0]
        name, memory = [part.strip() for part in output.rsplit(",", 1)]
        return {"available": True, "name": name, "memory_mb": int(memory)}
    except Exception:
        return {"available": False, "name": None, "memory_mb": 0}


def engine_health() -> dict:
    components = {
        "ffmpeg": bool(resolve_ffmpeg()),
        "torch": _module_available("torch"),
        "demucs": _module_available("demucs"),
        "soundfile": _module_available("soundfile"),
    }
    ready = all(components.values())
    return {
        "service": "ready",
        "engine_ready": ready,
        "mode": "local-separation",
        "workflow": "separation-online-lyrics",
        "lyrics_provider": "LRCLIB",
        "components": components,
        "missing": [name for name, available in components.items() if not available],
        "gpu": _gpu_info(),
    }


def _safe_filename(name: str) -> str:
    decoded = unquote(name).strip()
    stem = re.sub(r"[^\w\-. ()（）\[\]【】]+", "_", Path(decoded).name, flags=re.UNICODE)
    return stem[:180] or "input-audio.bin"


def _save_job(job: dict) -> None:
    job_dir = DATA_DIR / job["id"]
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "job.json").write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")


def _update_job(job_id: str, stage: str, progress: int, detail: str) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        job.update({"status": "completed" if stage == "completed" else "processing", "stage": stage, "progress": max(job.get("progress", 0), progress), "detail": detail, "updated_at": time.time()})
        _save_job(job)


def _parse_synced_lyrics(raw: str) -> list[dict]:
    lines: list[dict] = []
    for source_line in raw.splitlines():
        stamps = list(re.finditer(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]", source_line))
        if not stamps:
            continue
        text = re.sub(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]", "", source_line).strip()
        if not text:
            continue
        for stamp in stamps:
            fraction = float(f"0.{stamp.group(3)}") if stamp.group(3) else 0.0
            lines.append({"time": round(int(stamp.group(1)) * 60 + int(stamp.group(2)) + fraction, 3), "text": text})
    lines.sort(key=lambda item: item["time"])
    for index, line in enumerate(lines):
        line["end"] = lines[index + 1]["time"] if index + 1 < len(lines) else line["time"] + 5
    return lines


def _lrclib_json(path: str, params: dict) -> object:
    url = f"https://lrclib.net{path}?{urlencode({key: value for key, value in params.items() if value not in (None, '')})}"
    request = Request(url, headers={"User-Agent": "EchoBook/0.3 (http://localhost:4173)", "Accept": "application/json"})
    with urlopen(request, timeout=18) as response:
        return json.loads(response.read().decode("utf-8"))


def _text_key(value: str) -> str:
    return re.sub(r"[^\w]", "", value.casefold(), flags=re.UNICODE)


def _match_online_lyrics(title: str, artist: str, album: str, duration: float) -> dict:
    if not title.strip():
        return {"status": "missing", "message": "请填写准确的歌曲名称"}
    candidates: list[dict] = []
    try:
        if artist.strip() and album.strip() and duration > 0:
            try:
                exact = _lrclib_json("/api/get", {"track_name": title, "artist_name": artist, "album_name": album, "duration": round(duration)})
                if isinstance(exact, dict):
                    candidates.append(exact)
            except HTTPError as error:
                if error.code != 404:
                    raise
        if not candidates:
            found = _lrclib_json("/api/search", {"track_name": title, "artist_name": artist})
            if isinstance(found, list):
                candidates.extend(item for item in found if isinstance(item, dict))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        return {"status": "error", "message": f"歌词服务暂不可用：{error}"}

    synced = [item for item in candidates if item.get("syncedLyrics")]
    if not synced:
        return {"status": "missing", "message": "没有找到带时间轴的歌词，请检查歌名和歌手"}

    title_key, artist_key = _text_key(title), _text_key(artist)
    def score(item: dict) -> float:
        remote_title = _text_key(str(item.get("trackName", "")))
        remote_artist = _text_key(str(item.get("artistName", "")))
        value = 100 if title_key and remote_title == title_key else 45 if title_key in remote_title or remote_title in title_key else 0
        if artist_key:
            value += 50 if artist_key == remote_artist else 25 if artist_key in remote_artist or remote_artist in artist_key else -20
        if duration > 0 and item.get("duration"):
            value += max(-30, 30 - abs(float(item["duration"]) - duration) * 3)
        return value

    best = max(synced, key=score)
    if duration > 0 and best.get("duration") and abs(float(best["duration"]) - duration) > 12:
        return {"status": "missing", "message": "找到同名歌曲，但版本时长相差超过 12 秒，请补充专辑或确认版本"}
    raw = str(best["syncedLyrics"]).strip() + "\n"
    lines = _parse_synced_lyrics(raw)
    if not lines:
        return {"status": "missing", "message": "找到的歌词没有可用时间标签"}
    return {
        "status": "matched",
        "message": "已通过 LRCLIB 匹配同步歌词",
        "provider": "LRCLIB",
        "remote_id": best.get("id"),
        "track_name": best.get("trackName"),
        "artist_name": best.get("artistName"),
        "album_name": best.get("albumName"),
        "duration": best.get("duration"),
        "synced_lyrics": raw,
        "lines": lines,
    }


def _apply_lyrics(job_dir: Path, result: dict, metadata: dict, match: dict) -> dict:
    result.update({"title": metadata.get("title") or result.get("title"), "artist": metadata.get("artist", ""), "album": metadata.get("album", "")})
    result["lyrics_match"] = {key: value for key, value in match.items() if key not in {"synced_lyrics", "lines"}}
    if match.get("status") == "matched":
        result["lines"] = match["lines"]
        result["lyrics_source"] = "LRCLIB"
        (job_dir / "lyrics.lrc").write_text(match["synced_lyrics"], encoding="utf-8")
    else:
        result["lines"] = []
        result["lyrics_source"] = None
    (job_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def _publish_result(job_id: str, source_name: str, job_dir: Path, result: dict) -> Path:
    song_name = _safe_filename(Path(source_name).stem).strip(" ._") or "未命名歌曲"
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_dir = OUTPUT_DIR / f"{song_name}-{stamp}-{job_id[:8]}"
    output_dir.mkdir(parents=True, exist_ok=False)

    shutil.copy2(job_dir / "accompaniment.wav", output_dir / "伴奏.wav")
    shutil.copy2(job_dir / "vocals.wav", output_dir / "人声.wav")
    if (job_dir / "lyrics.lrc").exists():
        shutil.copy2(job_dir / "lyrics.lrc", output_dir / "歌词.lrc")
    lyric_text = "\n".join(line.get("text", "").strip() for line in result.get("lines", []) if line.get("text", "").strip())
    if lyric_text:
        (output_dir / "歌词.txt").write_text(lyric_text, encoding="utf-8")
    else:
        (output_dir / "歌词未匹配.txt").write_text(result.get("lyrics_match", {}).get("message", "未匹配到同步歌词"), encoding="utf-8")
    (output_dir / "制作结果.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_dir


def _process_job(job_id: str, input_path: Path, metadata: dict) -> None:
    job_dir = DATA_DIR / job_id
    try:
        with ENGINE_LOCK:
            result = run_separation_pipeline(input_path, job_dir, partial(_update_job, job_id))
        _update_job(job_id, "matching", 80, "仅发送歌曲信息，正在联网匹配同步歌词")
        match = _match_online_lyrics(metadata["title"], metadata["artist"], metadata["album"], float(result.get("duration", 0)))
        result = _apply_lyrics(job_dir, result, metadata, match)
        output_dir = _publish_result(job_id, input_path.name, job_dir, result)
        with JOBS_LOCK:
            job = JOBS[job_id]
            job["result"] = {
                **result,
                "accompaniment_url": f"/api/jobs/{job_id}/accompaniment.wav",
                "vocals_url": f"/api/jobs/{job_id}/vocals.wav",
                "lrc_url": f"/api/jobs/{job_id}/lyrics.lrc" if result.get("lines") else None,
                "output_dir": str(output_dir.resolve()),
            }
            matched = result.get("lyrics_match", {}).get("status") == "matched"
            detail = "伴奏与联网歌词已生成" if matched else "伴奏已生成，歌词未匹配，可修改歌曲信息后重试"
            job.update({"status": "completed", "stage": "completed", "progress": 100, "detail": detail, "updated_at": time.time()})
            _save_job(job)
    except Exception as error:
        with JOBS_LOCK:
            job = JOBS[job_id]
            job.update({"status": "failed", "stage": "failed", "detail": str(error)[-1200:], "updated_at": time.time()})
            _save_job(job)


class EchoHandler(SimpleHTTPRequestHandler):
    server_version = "EchoBook/0.2"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def _json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Content-Length, X-File-Name")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._json(engine_health())
            return
        match = re.fullmatch(r"/api/jobs/([a-f0-9-]+)", parsed.path)
        if match:
            with JOBS_LOCK:
                job = JOBS.get(match.group(1))
            self._json(job or {"error": "任务不存在"}, 200 if job else 404)
            return
        asset = re.fullmatch(r"/api/jobs/([a-f0-9-]+)/(accompaniment\.wav|vocals\.wav|lyrics\.lrc)", parsed.path)
        if asset:
            path = DATA_DIR / asset.group(1) / asset.group(2)
            if not path.exists():
                self._json({"error": "文件尚未生成"}, 404)
                return
            content_type = "audio/wav" if path.suffix == ".wav" else "text/plain; charset=utf-8"
            file_size = path.stat().st_size
            range_header = self.headers.get("Range") if path.suffix == ".wav" else None
            start, end = 0, file_size - 1
            if range_header:
                match_range = re.match(r"bytes=(\d*)-(\d*)", range_header)
                if match_range:
                    if match_range.group(1):
                        start = int(match_range.group(1))
                    if match_range.group(2):
                        end = min(file_size - 1, int(match_range.group(2)))
            partial = bool(range_header and 0 <= start <= end < file_size)
            self.send_response(206 if partial else 200)
            self._cors()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(end - start + 1 if partial else file_size))
            self.send_header("Accept-Ranges", "bytes")
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.end_headers()
            with path.open("rb") as handle:
                if partial:
                    handle.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        chunk = handle.read(min(1024 * 1024, remaining))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                else:
                    shutil.copyfileobj(handle, self.wfile)
            return
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        retry_match = re.fullmatch(r"/api/jobs/([a-f0-9-]+)/match-lyrics", parsed.path)
        if retry_match:
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 32_768)
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
                self._json({"error": "歌曲信息格式无效"}, 400)
                return
            with JOBS_LOCK:
                job = JOBS.get(retry_match.group(1))
                current_result = dict(job.get("result", {})) if job else {}
            if not job or not current_result:
                self._json({"error": "任务或分离结果不存在"}, 404)
                return
            metadata = {
                "title": str(payload.get("title", "")).strip()[:180],
                "artist": str(payload.get("artist", "")).strip()[:180],
                "album": str(payload.get("album", "")).strip()[:180],
            }
            match = _match_online_lyrics(metadata["title"], metadata["artist"], metadata["album"], float(current_result.get("duration", 0)))
            job_dir = DATA_DIR / job["id"]
            current_result = _apply_lyrics(job_dir, current_result, metadata, match)
            output_dir = Path(current_result["output_dir"])
            if match.get("status") == "matched":
                shutil.copy2(job_dir / "lyrics.lrc", output_dir / "歌词.lrc")
                (output_dir / "歌词.txt").write_text("\n".join(line["text"] for line in current_result["lines"]), encoding="utf-8")
                unmatched = output_dir / "歌词未匹配.txt"
                if unmatched.exists():
                    unmatched.unlink()
            (output_dir / "制作结果.json").write_text(json.dumps(current_result, ensure_ascii=False, indent=2), encoding="utf-8")
            with JOBS_LOCK:
                job = JOBS[job["id"]]
                job["result"] = current_result
                job["detail"] = match.get("message", "歌词匹配完成")
                job["updated_at"] = time.time()
                _save_job(job)
            self._json(job)
            return
        open_folder = re.fullmatch(r"/api/jobs/([a-f0-9-]+)/open-folder", parsed.path)
        if open_folder:
            with JOBS_LOCK:
                job = JOBS.get(open_folder.group(1))
                output_dir = job.get("result", {}).get("output_dir") if job else None
            if not output_dir:
                self._json({"error": "结果目录尚未生成"}, 404)
                return
            resolved = Path(output_dir).resolve()
            if OUTPUT_DIR.resolve() not in resolved.parents or not resolved.is_dir():
                self._json({"error": "结果目录无效"}, 400)
                return
            try:
                if os.name == "nt":
                    subprocess.Popen(["explorer.exe", str(resolved)], creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    subprocess.Popen(["xdg-open", str(resolved)])
                self._json({"opened": True, "output_dir": str(resolved)})
            except Exception as error:
                self._json({"error": f"无法打开结果目录：{error}"}, 500)
            return
        if parsed.path != "/api/jobs":
            self._json({"error": "接口不存在"}, 404)
            return
        health = engine_health()
        if not health["engine_ready"]:
            self._json({"error": "本地 AI 引擎尚未安装", "health": health}, 503)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_UPLOAD:
            self._json({"error": "音频文件为空或超过 1.5GB"}, 413)
            return

        query = parse_qs(parsed.query)
        mode = query.get("mode", ["separate"])[0]
        if mode != "separate":
            self._json({"error": "不支持的处理模式"}, 400)
            return
        filename = _safe_filename(self.headers.get("X-File-Name", "input-audio.bin"))
        metadata = {
            "title": query.get("title", [Path(filename).stem])[0].strip()[:180] or Path(filename).stem,
            "artist": query.get("artist", [""])[0].strip()[:180],
            "album": query.get("album", [""])[0].strip()[:180],
        }
        job_id = str(uuid.uuid4())
        job_dir = DATA_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / filename
        remaining = length
        with input_path.open("wb") as output:
            while remaining:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                output.write(chunk)
                remaining -= len(chunk)
        if remaining:
            self._json({"error": "音频上传中断"}, 400)
            return

        job = {
            "id": job_id,
            "filename": filename,
            "status": "queued",
            "stage": "queued",
            "progress": 1,
            "detail": "等待本地伴奏分离引擎",
            "mode": mode,
            "metadata": metadata,
            "model": "htdemucs",
            "language": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        with JOBS_LOCK:
            JOBS[job_id] = job
            _save_job(job)
        threading.Thread(target=_process_job, args=(job_id, input_path, metadata), daemon=True).start()
        self._json(job, HTTPStatus.CREATED)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")


def load_existing_jobs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for path in DATA_DIR.glob("*/job.json"):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
            if job.get("status") == "processing":
                job.update({"status": "failed", "stage": "failed", "detail": "应用上次运行时处理被中断"})
            JOBS[job["id"]] = job
        except Exception:
            continue


def main() -> None:
    parser = argparse.ArgumentParser(description="Echo Book local AI service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=4173, type=int)
    args = parser.parse_args()
    load_existing_jobs()
    server = ThreadingHTTPServer((args.host, args.port), EchoHandler)
    health = engine_health()
    print(f"回声簿本地服务：http://{args.host}:{args.port}")
    print(f"分离引擎：{'已就绪' if health['engine_ready'] else '待安装'}；GPU：{health['gpu'].get('name') or 'CPU'}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
