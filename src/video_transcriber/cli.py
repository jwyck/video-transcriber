"""transcribe-videos: batch-transcribe video and audio files with Whisper.

Point it at files or folders. For every media file found it pulls the audio
track out with ffmpeg (no playback), runs Whisper locally, and writes
transcripts next to the source file:

    interview_01.mov  ->  interview_01.txt  +  interview_01.srt

Files that already have transcripts are skipped, so re-running on a folder
only picks up new footage.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import __version__

VIDEO_EXTS = {
    ".mp4", ".mov", ".m4v", ".mkv", ".avi", ".mxf", ".mts", ".m2ts", ".ts",
    ".webm", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".braw", ".r3d",
}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff", ".wma"}
ALL_FORMATS = ("txt", "srt", "vtt", "json", "md")

# Containers ffmpeg can't decode without vendor SDKs.
UNSUPPORTED_EXTS = {".braw", ".r3d"}


class NoAudio(Exception):
    pass


@dataclass
class Segment:
    start: float
    end: float
    text: str


# --------------------------------------------------------------------------- #
# Finding files
# --------------------------------------------------------------------------- #

def find_media(paths: list[str], recursive: bool, include_audio: bool) -> list[Path]:
    exts = VIDEO_EXTS | (AUDIO_EXTS if include_audio else set())
    found: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        p = Path(raw).expanduser()
        if not p.exists():
            print(f"!! not found: {p}", file=sys.stderr)
            continue
        if p.is_file():
            candidates = [p]
        else:
            it = p.rglob("*") if recursive else p.glob("*")
            candidates = sorted(c for c in it if c.is_file())
        for c in candidates:
            # Skip macOS resource forks (._clip.mov) and hidden files.
            if c.name.startswith("."):
                continue
            if c.suffix.lower() not in exts and not (p.is_file() and c == p):
                continue
            r = c.resolve()
            if r not in seen:
                seen.add(r)
                found.append(c)
    return found


def output_paths(media: Path, out_dir: Path | None, formats: list[str], root: Path | None) -> dict[str, Path]:
    if out_dir is None:
        base_dir = media.parent
    elif root is not None and root.is_dir():
        # Mirror the source folder structure inside the output folder.
        try:
            base_dir = out_dir / media.parent.relative_to(root)
        except ValueError:
            base_dir = out_dir
    else:
        base_dir = out_dir
    return {fmt: base_dir / f"{media.stem}.{fmt}" for fmt in formats}


# --------------------------------------------------------------------------- #
# Audio extraction
# --------------------------------------------------------------------------- #

def probe_audio_streams(media: Path) -> int | None:
    """Number of audio streams, or None if ffprobe isn't available."""
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(media)],
            capture_output=True, text=True, timeout=120,
        )
        return len([l for l in out.stdout.splitlines() if l.strip()])
    except Exception:
        return None


def probe_duration(path: Path) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=120,
        )
        return float(out.stdout.strip())
    except Exception:
        return None


def extract_audio(media: Path, dest: Path, track: int, channel: str) -> None:
    """Pull one audio track out as 16 kHz mono WAV. Reads the file, never plays it."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(media), "-map", f"0:a:{track}", "-vn"]
    if channel == "left":
        cmd += ["-af", "pan=mono|c0=c0"]
    elif channel == "right":
        cmd += ["-af", "pan=mono|c0=c1"]
    else:
        cmd += ["-ac", "1"]
    cmd += ["-ar", "16000", "-c:a", "pcm_s16le", str(dest)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {res.stderr.strip()[-500:]}")


def decode_audio_pyav(media: Path, track: int, channel: str):
    """Decode one audio track to a 16 kHz mono float32 array with PyAV (no ffmpeg CLI needed)."""
    import av
    import numpy as np

    with av.open(str(media)) as container:
        streams = container.streams.audio
        if len(streams) == 0:
            raise NoAudio()
        if track >= len(streams):
            raise RuntimeError(f"asked for audio track {track} but file has {len(streams)}")
        stream = streams[track]
        stream.thread_type = "AUTO"
        pick = {"left": 0, "right": 1}.get(channel)
        resampler = av.AudioResampler(format="fltp" if pick is not None else "flt",
                                      layout="stereo" if pick is not None else "mono", rate=16000)
        chunks = []
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                arr = out.to_ndarray()
                chunks.append(arr[pick] if pick is not None else arr.reshape(-1))
        for out in resampler.resample(None):
            arr = out.to_ndarray()
            chunks.append(arr[pick] if pick is not None else arr.reshape(-1))
    if not chunks:
        raise NoAudio()
    return np.concatenate(chunks).astype(np.float32)


# --------------------------------------------------------------------------- #
# Whisper engines
# --------------------------------------------------------------------------- #

def is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine() == "arm64"


def pick_engine(requested: str) -> str:
    if requested != "auto":
        return requested
    if is_apple_silicon():
        try:
            import mlx_whisper  # noqa: F401
            return "mlx"
        except ImportError:
            pass
    return "faster"


MLX_MODELS = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "turbo": "mlx-community/whisper-large-v3-turbo",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
}


class Transcriber:
    def __init__(self, engine: str, model: str, model_dir: str | None, threads: int):
        self.engine = engine
        self.model_name = model
        self._model = None
        self.model_dir = model_dir
        self.threads = threads

    def load(self) -> None:
        """Load (and on first use, download) the model before touching any files."""
        if self.engine == "faster" and self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(
                self.model_name, device="auto", compute_type="auto",
                download_root=self.model_dir, cpu_threads=self.threads,
            )

    def describe(self) -> str:
        return f"{self.engine} / {self.model_name}"

    def transcribe(self, audio, language: str | None, prompt: str | None,
                   vad: bool) -> tuple[list[Segment], str | None]:
        if self.engine == "mlx":
            import mlx_whisper
            repo = MLX_MODELS.get(self.model_name, self.model_name)
            result = mlx_whisper.transcribe(
                audio if not isinstance(audio, Path) else str(audio), path_or_hf_repo=repo, language=language,
                initial_prompt=prompt, condition_on_previous_text=False,
            )
            segs = [Segment(s["start"], s["end"], s["text"].strip()) for s in result["segments"]]
            return segs, result.get("language")

        self.load()
        seg_iter, info = self._model.transcribe(
            audio if not isinstance(audio, Path) else str(audio), language=language, initial_prompt=prompt,
            vad_filter=vad, beam_size=5, condition_on_previous_text=False,
        )
        segs = []
        for s in seg_iter:
            segs.append(Segment(s.start, s.end, s.text.strip()))
            print(f"\r   … {fmt_clock(s.end)}", end="", flush=True)
        print("\r" + " " * 30 + "\r", end="", flush=True)
        return segs, info.language


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def fmt_clock(t: float) -> str:
    t = max(0, int(t))
    return f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def fmt_ts(t: float, sep: str) -> str:
    ms = max(0, int(round(t * 1000)))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def paragraphs(segs: list[Segment], gap: float = 2.0) -> list[tuple[float, str]]:
    """Group segments into paragraphs, breaking on pauses longer than `gap` seconds."""
    paras: list[tuple[float, list[str]]] = []
    last_end = None
    for s in segs:
        if not s.text:
            continue
        if last_end is None or s.start - last_end > gap:
            paras.append((s.start, []))
        paras[-1][1].append(s.text)
        last_end = s.end
    return [(start, " ".join(words)) for start, words in paras]


def render(fmt: str, segs: list[Segment], media: Path, meta: dict) -> str:
    if fmt == "txt":
        return "\n\n".join(text for _, text in paragraphs(segs)) + "\n"
    if fmt == "md":
        lines = [f"# {media.name}", ""]
        for start, text in paragraphs(segs):
            lines += [f"**[{fmt_clock(start)}]** {text}", ""]
        return "\n".join(lines)
    if fmt == "srt":
        out = []
        for i, s in enumerate((s for s in segs if s.text), 1):
            out.append(f"{i}\n{fmt_ts(s.start, ',')} --> {fmt_ts(s.end, ',')}\n{s.text}\n")
        return "\n".join(out)
    if fmt == "vtt":
        out = ["WEBVTT", ""]
        for s in segs:
            if s.text:
                out.append(f"{fmt_ts(s.start, '.')} --> {fmt_ts(s.end, '.')}\n{s.text}\n")
        return "\n".join(out)
    if fmt == "json":
        return json.dumps({
            **meta,
            "segments": [{"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text}
                         for s in segs],
        }, indent=2, ensure_ascii=False) + "\n"
    raise ValueError(fmt)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.part")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="transcribe-videos",
        description="Batch-transcribe video/audio files with Whisper. Writes transcripts next to each file.",
    )
    p.add_argument("paths", nargs="+", help="Video/audio files or folders to transcribe")
    p.add_argument("-m", "--model", default=None,
                   help="Whisper model: tiny, base, small, medium, large-v3, turbo "
                        "(default: turbo on Apple Silicon with mlx, small otherwise)")
    p.add_argument("-l", "--language", default=None,
                   help="Language code, e.g. en (default: auto-detect)")
    p.add_argument("-f", "--formats", default="txt,srt",
                   help=f"Comma-separated outputs from {','.join(ALL_FORMATS)} (default: txt,srt)")
    p.add_argument("-o", "--output-dir", default=None,
                   help="Write transcripts here instead of next to each video (mirrors subfolders)")
    p.add_argument("--prompt", default=None,
                   help="Names/terms to help spelling, e.g. 'MichieHamlett, MRCOOL, Star Tannery'")
    p.add_argument("--audio-track", type=int, default=0,
                   help="Which audio track to use (0 = first). Useful when the lav is on track 2.")
    p.add_argument("--channel", choices=["mix", "left", "right"], default="mix",
                   help="Use only the left or right channel (e.g. lav on ch1, camera mic on ch2)")
    p.add_argument("--overwrite", action="store_true", help="Redo files that already have transcripts")
    p.add_argument("--no-recursive", action="store_true", help="Don't look inside subfolders")
    p.add_argument("--no-audio-files", action="store_true", help="Only video files, skip .wav/.mp3/etc.")
    p.add_argument("--no-vad", action="store_true",
                   help="Turn off silence skipping (faster-whisper engine only)")
    p.add_argument("--engine", choices=["auto", "mlx", "faster"], default="auto",
                   help="auto = mlx-whisper on Apple Silicon if installed, else faster-whisper")
    p.add_argument("--model-dir", default=os.environ.get("TRANSCRIBE_MODEL_DIR"),
                   help="Where to store downloaded models (faster-whisper engine)")
    p.add_argument("--threads", type=int, default=0, help="CPU threads (0 = automatic)")
    p.add_argument("--dry-run", action="store_true", help="List what would be transcribed and exit")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]
    bad = [f for f in formats if f not in ALL_FORMATS]
    if bad or not formats:
        print(f"Unknown format(s): {', '.join(bad)}. Choose from {', '.join(ALL_FORMATS)}.", file=sys.stderr)
        return 2

    have_ffmpeg = shutil.which("ffmpeg") is not None
    out_dir = Path(args.output_dir).expanduser() if args.output_dir else None
    root = Path(args.paths[0]).expanduser() if len(args.paths) == 1 else None

    media = find_media(args.paths, not args.no_recursive, not args.no_audio_files)
    if not media:
        print("No video or audio files found.")
        return 1

    todo, skipped = [], 0
    for m in media:
        outs = output_paths(m, out_dir, formats, root)
        if not args.overwrite and all(p.exists() for p in outs.values()):
            skipped += 1
            continue
        todo.append((m, outs))

    print(f"Found {len(media)} file(s): {len(todo)} to transcribe, {skipped} already done.")
    if args.dry_run:
        for m, _ in todo:
            print(f"  {m}")
        return 0
    if not todo:
        return 0

    engine = pick_engine(args.engine)
    model = args.model or ("turbo" if engine == "mlx" else "small")
    tr = Transcriber(engine, model, args.model_dir, args.threads)
    print(f"Engine: {tr.describe()}"
          + ("" if have_ffmpeg else "  (ffmpeg not found: decoding audio with PyAV)"))

    try:
        tr.load()
    except Exception as e:
        print(f"\nCouldn't load the Whisper model '{model}': {e}", file=sys.stderr)
        print("The first run downloads the model from Hugging Face (huggingface.co). "
              "Check your internet connection or firewall/proxy, or point --model-dir at a "
              "folder that already has the model.", file=sys.stderr)
        return 3

    ok, failed, no_audio = 0, [], 0
    t_all = time.time()
    for i, (m, outs) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {m.name}")
        if m.suffix.lower() in UNSUPPORTED_EXTS:
            print("   skipped: BRAW/R3D need a proxy or exported audio first")
            failed.append((m, "unsupported raw format"))
            continue
        t0 = time.time()
        try:
            with tempfile.TemporaryDirectory(prefix="transcribe-") as td:
                if have_ffmpeg:
                    n_audio = probe_audio_streams(m)
                    if n_audio == 0:
                        raise NoAudio()
                    if n_audio is not None and args.audio_track >= n_audio:
                        raise RuntimeError(f"asked for audio track {args.audio_track} but file has {n_audio}")
                    audio = Path(td) / "audio.wav"
                    extract_audio(m, audio, args.audio_track, args.channel)
                    duration = probe_duration(audio)
                else:
                    # No ffmpeg: decode with PyAV (installed with faster-whisper) into memory.
                    audio = decode_audio_pyav(m, args.audio_track, args.channel)
                    duration = audio.size / 16000
                segs, lang = tr.transcribe(audio, args.language, args.prompt, not args.no_vad)

            meta = {
                "source": str(m), "language": lang, "model": tr.describe(),
                "duration": round(duration, 2) if duration else None,
                "tool": f"transcribe-videos {__version__}",
            }
            for fmt, path in outs.items():
                write_atomic(path, render(fmt, segs, m, meta))
            elapsed = time.time() - t0
            speed = f", {duration / elapsed:.1f}x realtime" if duration else ""
            words = sum(len(s.text.split()) for s in segs)
            print(f"   done: {words} words, {fmt_clock(duration or 0)} of audio in {elapsed:.0f}s{speed}"
                  f"  -> {', '.join(p.name for p in outs.values())}")
            ok += 1
        except NoAudio:
            print("   skipped: no audio track (b-roll?)")
            no_audio += 1
        except KeyboardInterrupt:
            print("\nStopped.")
            break
        except Exception as e:  # keep going on bad files
            print(f"   FAILED: {e}")
            failed.append((m, str(e)))

    print(f"\nFinished in {fmt_clock(time.time() - t_all)}: {ok} transcribed, "
          f"{skipped} already done, {no_audio} without audio, {len(failed)} failed.")
    for m, err in failed:
        print(f"  ✗ {m}: {err}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
