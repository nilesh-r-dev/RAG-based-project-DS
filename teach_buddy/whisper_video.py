"""Bounded CPU speech transcription for the free-tier API.

Use Whisper.cpp's multilingual quantized tiny model, not the much heavier
PyTorch runtime. FFmpeg is supplied by an installed wheel. Never retain media.
"""
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Lock
import wave

import httpx

from .ingest import InputError

MODEL_SHA256 = "818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7"
MODEL_URL = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/"
             "c521a4b02f422512d734391fdf08bb08c0862f68/ggml-tiny-q5_1.bin")
MODEL_SIZE_LIMIT = 34 * 1024 * 1024
MAX_SPEECH_SECONDS = 180
WORKER_TIMEOUT = 210
SPEECH_SUFFIXES = frozenset({".mp4", ".mov", ".webm", ".mpeg", ".mpg", ".avi",
                             ".mkv", ".m4v", ".3gp", ".wmv", ".flv"})
_FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpeg,mpegvideo,avi,asf,flv"
_MODEL = Path(__file__).resolve().parent.parent / "data" / "whisper" / "ggml-tiny-q5_1.bin"
_speech_lock = Lock()
logger = logging.getLogger(__name__)


def model_path():
    return Path(os.environ.get("TEACH_BUDDY_WHISPER_MODEL", str(_MODEL))).resolve()


def capabilities():
    """Health check does not import a model or disclose machine paths."""
    whisper = importlib.util.find_spec("pywhispercpp") is not None
    ffmpeg = False
    try:
        import imageio_ffmpeg
        ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe()).is_file()
    except (ImportError, OSError, RuntimeError):
        pass
    return {"whisper_installed": whisper, "ffmpeg_available": ffmpeg,
            "speech_model_cached": model_path().is_file(),
            "speech_max_seconds": MAX_SPEECH_SECONDS}


def prepare_model():
    path = model_path()
    if path.is_file():
        with path.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() == MODEL_SHA256:
                return path
        raise RuntimeError("Cached Whisper model checksum is invalid.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as output:
            temp = Path(output.name)
            digest = hashlib.sha256()
            size = 0
            with httpx.stream("GET", MODEL_URL, follow_redirects=True, timeout=45) as response:
                response.raise_for_status()
                for block in response.iter_bytes():
                    size += len(block)
                    if size > MODEL_SIZE_LIMIT:
                        raise RuntimeError("Whisper model exceeds its expected size.")
                    digest.update(block)
                    output.write(block)
            if digest.hexdigest() != MODEL_SHA256:
                raise RuntimeError("Whisper model checksum mismatch.")
        os.replace(temp, path)
        return path
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def extract_audio(video, audio):
    import imageio_ffmpeg

    # No network demuxers, playlists, subprocess shells or user-provided paths.
    # Decode at most 181 seconds; reject rather than silently truncate.
    args = [imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-hide_banner", "-loglevel", "error",
            "-y", "-threads", "1", "-protocol_whitelist", "file,pipe",
            "-format_whitelist", _FORMATS, "-i", str(video), "-map", "0:a:0",
            "-vn", "-sn", "-dn", "-af", "aresample=async=1:first_pts=0",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le",
            "-t", str(MAX_SPEECH_SECONDS + 1), "-f", "wav", str(audio)]
    try:
        result = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=45, check=False)
    except subprocess.TimeoutExpired:
        raise InputError("Audio extraction timed out. Try a shorter video.") from None
    if result.returncode:
        raise InputError("Could not extract an audio track. Use a supported video with speech.")
    try:
        with wave.open(str(audio), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
            if duration <= 0:
                raise InputError("This video contains no readable audio.")
            if duration > MAX_SPEECH_SECONDS + 0.02:
                raise InputError("Speech-only processing supports up to 3 minutes per clip. Split the video or use speech + visuals.")
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
                raise InputError("Unexpected audio format. Try another video.")
    except (wave.Error, EOFError, OSError):
        raise InputError("Could not read the extracted audio. Try another video.") from None


def _worker(audio, output, model):
    # Import native libraries in the subprocess only, so the API stays lean.
    import numpy as np
    from pywhispercpp.model import Model

    with wave.open(str(audio), "rb") as wav:
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768
    if not samples.size or float(np.max(np.abs(samples))) < 0.001:
        Path(output).write_text("[]", encoding="utf-8")
        return
    model = Model(str(model), n_threads=1, language="auto", translate=True,
                  print_progress=False, print_realtime=False, print_timestamps=False,
                  context_params={"use_gpu": False}, redirect_whispercpp_logs_to=None,
                  temperature_inc=0.0, greedy={"best_of": 1})
    segments = model.transcribe(samples)
    duration = len(samples) / 16000
    # Whisper.cpp timestamps are centiseconds. Never emit beyond decoded audio.
    result = [{"start": max(0.0, min(duration, segment.t0 / 100)),
               "end": max(0.0, min(duration, segment.t1 / 100)),
               "text": segment.text.strip()}
              for segment in segments if segment.text.strip() and segment.t1 > segment.t0]
    Path(output).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


def transcribe_speech(data, suffix):
    """One CPU job per API process; temporary files are always cleaned up."""
    if suffix not in SPEECH_SUFFIXES:
        raise InputError("Unsupported video format for speech transcription.")
    if not _speech_lock.acquire(blocking=False):
        raise InputError("Speech transcription is busy. Try again shortly or use speech + visuals.")
    try:
        try:
            model = prepare_model()
            with tempfile.TemporaryDirectory(prefix="tb-speech-") as folder:
                folder = Path(folder)
                video, audio, output = folder / ("input" + suffix), folder / "speech.wav", folder / "segments.json"
                video.write_bytes(data)
                extract_audio(video, audio)
                # Run bounded, single-threaded native inference out of process.
                result = subprocess.run([sys.executable, "-m", "teach_buddy.whisper_video",
                                         "--worker", str(audio), str(output), str(model)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        timeout=WORKER_TIMEOUT, check=False)
                if result.returncode != 0 or not output.is_file():
                    raise InputError("Speech transcription could not finish. Try a shorter clip or speech + visuals.")
                records = json.loads(output.read_text(encoding="utf-8"))
        except subprocess.TimeoutExpired:
            raise InputError("Speech transcription timed out. Try a shorter clip or speech + visuals.") from None
        except InputError:
            raise
        except (ImportError, OSError, RuntimeError, ValueError, httpx.HTTPError):
            logger.warning("Whisper or FFmpeg speech processing unavailable")
            raise InputError("Speech processing is temporarily unavailable. Use speech + visuals or try again.") from None
        if not records:
            raise InputError("No clear speech was detected. Use speech + visuals for silent videos.")
        return records
    finally:
        _speech_lock.release()


if __name__ == "__main__":
    if sys.argv[1:] == ["--prepare"]:
        prepare_model()
        print("Whisper multilingual tiny model checksum verified.")
    elif len(sys.argv) == 5 and sys.argv[1] == "--worker":
        _worker(*sys.argv[2:])
    else:
        sys.exit("Use --prepare to cache the verified model.")
