"""Appels FFmpeg / ffprobe (binaire embarqué dans vendor/ffmpeg, sinon PATH)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

from ..config import app_dir

VIDEO_EXTENSIONS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".avi", ".mxf", ".mts", ".m2ts", ".ts", ".mpg", ".mpeg",
    ".wmv", ".webm", ".flv", ".3gp", ".dv", ".vob", ".ogv",
}

_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class FFmpegError(RuntimeError):
    pass


@lru_cache(maxsize=None)
def binary(name: str) -> str:
    exe = name + (".exe" if sys.platform == "win32" else "")
    roots = [app_dir()]
    if hasattr(sys, "_MEIPASS"):                   # exécutable PyInstaller : données dans _internal
        roots.insert(0, Path(sys._MEIPASS))
    for root in roots:
        bundled = root / "vendor" / "ffmpeg" / exe
        if bundled.exists():
            return str(bundled)
    found = shutil.which(name)
    if not found:
        raise FFmpegError(f"{name} introuvable : placez {exe} dans vendor/ffmpeg ou dans le PATH.")
    return found


def _run(args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=_NO_WINDOW,
                          stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise FFmpegError(err[-1] if err else f"Code de sortie {proc.returncode}")
    return proc


@lru_cache(maxsize=None)
def h264_encoder() -> str:
    """Meilleur encodeur disponible : libx264 (builds GPL), h264_mf (Windows Media Foundation, builds LGPL),
    h264_videotoolbox (macOS, puce vidéo du Mac), libopenh264, sinon mpeg4."""
    try:
        out = _run([binary("ffmpeg"), "-hide_banner", "-encoders"], timeout=30).stdout.decode("utf-8", "replace")
    except (FFmpegError, OSError, subprocess.TimeoutExpired):
        return "mpeg4"
    names = {line.split()[1] for line in out.splitlines() if len(line.split()) > 1 and line.startswith(" V")}
    for enc in ("libx264", "h264_mf", "h264_videotoolbox", "libopenh264"):
        if enc in names:
            return enc
    return "mpeg4"


def probe(path: str | Path) -> dict:
    """Renvoie les informations utiles d'un fichier vidéo."""
    proc = _run([binary("ffprobe"), "-v", "error", "-print_format", "json",
                 "-show_format", "-show_streams", str(path)], timeout=120)
    data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audios = [s for s in streams if s.get("codec_type") == "audio"]

    duration = float(fmt.get("duration") or (video or {}).get("duration") or 0)
    fps = None
    if video:
        for key in ("avg_frame_rate", "r_frame_rate"):
            try:
                f = Fraction(video.get(key, "0/1"))
                if f > 0:
                    fps = round(float(f), 3)
                    break
            except (ValueError, ZeroDivisionError):
                continue
    tc = (fmt.get("tags", {}) or {}).get("timecode")
    for s in streams:
        tc = tc or (s.get("tags", {}) or {}).get("timecode")
    return {
        "duration_ms": int(duration * 1000),
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "fps": fps,
        "video_codec": video.get("codec_name") if video else None,
        "audio_codec": audios[0].get("codec_name") if audios else None,
        "audio_tracks": len(audios),
        "start_tc": tc,
        "creation_time": (fmt.get("tags", {}) or {}).get("creation_time"),
        "has_video": video is not None,
    }


def extract_audio(src: str | Path, dst_wav: str | Path, track: int = 0, start_s: float = 0,
                  duration_s: float | None = None) -> None:
    """Piste audio n° `track` -> WAV mono 16 kHz PCM (format attendu par Whisper et la reconnaissance des voix).
    `start_s` / `duration_s` : extrait seulement une partie (échantillon de voix)."""
    cut = (["-ss", f"{start_s:.3f}"] if start_s else []) + (["-t", f"{duration_s:.3f}"] if duration_s else [])
    _run([binary("ffmpeg"), "-nostdin", "-hide_banner", "-y", *cut, "-i", str(src), "-map", f"0:a:{track}",
          "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst_wav)])


def thumbnail(src: str | Path, ts_ms: int, dst: str | Path, width: int = 320) -> None:
    _run([binary("ffmpeg"), "-nostdin", "-hide_banner", "-y", "-ss", f"{ts_ms / 1000:.3f}", "-i", str(src),
          "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)], timeout=120)


def export_clip(src: str | Path, start_ms: int, end_ms: int, dst: str | Path, precise: bool = False) -> None:
    """Extrait [start, end]. precise=False : copie de flux (instantané, coupe à l'image-clé la plus proche).
    precise=True : ré-encodage H.264/AAC exact à l'image."""
    dur = max(0.04, (end_ms - start_ms) / 1000)
    args = [binary("ffmpeg"), "-nostdin", "-hide_banner", "-y", "-ss", f"{start_ms / 1000:.3f}", "-i", str(src),
            "-t", f"{dur:.3f}"]
    if precise:
        enc = h264_encoder()
        vopts = {"libx264": ["-preset", "veryfast", "-crf", "18"],
                 "h264_mf": ["-b:v", "12M"], "h264_videotoolbox": ["-b:v", "12M"], "libopenh264": ["-b:v", "12M"],
                 "mpeg4": ["-q:v", "2"]}[enc]
        args += ["-c:v", enc, *vopts, "-c:a", "aac", "-b:a", "192k"]
    else:
        args += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    _run(args + [str(dst)])


def iter_frames(src: str | Path, every_s: float, width: int, height: int):
    """Décode la vidéo une seule fois et produit (ts_ms, image RGB uint8 HxWx3) toutes les `every_s` secondes.
    `width`/`height` : taille de sortie (paire), calculée par l'appelant à partir de ffprobe."""
    import numpy as np

    cmd = [binary("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src), "-an", "-sn",
           "-vf", f"fps=1/{every_s},scale={width}:{height}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                            creationflags=_NO_WINDOW, bufsize=width * height * 3 * 4)
    size = width * height * 3
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield int(i * every_s * 1000), np.frombuffer(buf, np.uint8).reshape(height, width, 3)
            i += 1
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", "replace").strip()
        proc.stderr.close()
        if proc.wait() != 0 and i == 0:
            raise FFmpegError(err.splitlines()[-1] if err else "Décodage vidéo impossible")


def output_size(width: int | None, height: int | None, max_width: int = 640) -> tuple[int, int]:
    """Taille d'analyse : largeur ≤ max_width, dimensions paires, proportions conservées."""
    if not width or not height:
        return max_width, max_width * 9 // 16 // 2 * 2
    w = min(max_width, width) // 2 * 2
    h = max(2, round(height * w / width / 2) * 2)
    return w, h


def face_crop(src: str | Path, ts_ms: int, box: tuple[float, float, float, float], dst: str | Path,
              size: int = 112) -> None:
    """Vignette carrée d'un visage (boîte normalisée élargie de 30 %) à l'instant ts_ms."""
    x, y, w, h = box
    side = max(w, h) * 1.3
    cx, cy = x + w / 2, y + h / 2
    x0 = min(max(0.0, cx - side / 2), 1 - min(side, 1))
    y0 = min(max(0.0, cy - side / 2), 1 - min(side, 1))
    side_w = min(side, 1.0)
    vf = (f"crop=iw*{side_w:.4f}:ih*{side_w:.4f}:iw*{x0:.4f}:ih*{y0:.4f},"
          f"scale={size}:{size}:force_original_aspect_ratio=decrease")
    _run([binary("ffmpeg"), "-nostdin", "-hide_banner", "-y", "-ss", f"{ts_ms / 1000:.3f}", "-i", str(src),
          "-frames:v", "1", "-vf", vf, "-q:v", "3", str(dst)], timeout=120)
