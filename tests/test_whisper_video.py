import unittest
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import wave

from teach_buddy.ingest import InputError
from teach_buddy import whisper_video as speech


class WhisperVideoTests(unittest.TestCase):
    def test_invalid_format(self):
        with self.assertRaisesRegex(InputError, "Unsupported video format"):
            speech.transcribe_speech(b"data", ".pdf")

    def test_specific_error_is_preserved_and_lock_released(self):
        with patch.object(speech, "prepare_model", return_value=Path("model")), \
             patch.object(speech, "extract_audio", side_effect=InputError("No readable audio")):
            for _ in range(2):
                with self.assertRaisesRegex(InputError, "No readable audio"):
                    speech.transcribe_speech(b"data", ".mp4")

    def test_busy_speech_job_rejected(self):
        with speech._speech_lock:
            with self.assertRaisesRegex(InputError, "busy"):
                speech.transcribe_speech(b"data", ".mp4")

    def test_audio_duration_bound(self):
        import sys
        with TemporaryDirectory() as folder:
            audio = Path(folder) / "audio.wav"
            with wave.open(str(audio), "wb") as out:
                out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                out.writeframes(b"\x00\x00" * (16000 * 181))
            fake = SimpleNamespace(get_ffmpeg_exe=lambda: "ffmpeg")
            with patch.dict(sys.modules, {"imageio_ffmpeg": fake}), \
                 patch.object(speech.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
                with self.assertRaisesRegex(InputError, "up to 3 minutes"):
                    speech.extract_audio(Path(folder) / "video.mp4", audio)
                command = run.call_args.args[0]
                self.assertIn("file,pipe", command)
                self.assertIn("181", command)
