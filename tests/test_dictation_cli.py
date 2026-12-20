"""Tests for vaani.dictation.audio_io.read_wav and vaani.dictation.__main__ (the file
CLI). No real Whisper/Ollama/onnxruntime: main()'s end-to-end tests patch build_session
to return a session backed by tests/fakes.py."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import subprocess
import sys
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from tests.fakes import FakeLLM, FakeTranscriber, FakeVAD, silence, tone

from vaani.dictation import __main__ as cli
from vaani.dictation.audio_io import read_wav
from vaani.dictation.config import DictationConfig
from vaani.dictation.dictionary import Dictionary
from vaani.dictation.pipeline import DictationSession
from vaani.dictation.postprocess import PostProcessor
from vaani.dictation.types import SAMPLE_RATE, frames_from_audio

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _write_pcm_wav(path, samples: np.ndarray, *, sampwidth: int, channels: int, rate: int) -> None:
    """Write `samples` (int16) as `sampwidth`-byte PCM WAV, duplicated across channels."""
    if channels > 1:
        interleaved = np.repeat(samples, channels)
    else:
        interleaved = samples
    if sampwidth == 1:
        raw = ((interleaved.astype(np.int32) // 256) + 128).astype(np.uint8).tobytes()
    elif sampwidth == 2:
        raw = interleaved.astype(np.int16).tobytes()
    elif sampwidth == 3:
        vals32 = interleaved.astype(np.int32) << 8
        as_bytes = vals32.astype("<i4").view(np.uint8).reshape(-1, 4)
        raw = as_bytes[:, 0:3].tobytes()
    elif sampwidth == 4:
        vals32 = interleaved.astype(np.int32) << 16
        raw = vals32.astype("<i4").tobytes()
    else:
        raise ValueError(sampwidth)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(rate)
        wf.writeframes(raw)


class ReadWavTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.dir = Path(self._tmpdir.name)

        n = 2000
        t = np.arange(n)
        self.data16 = (np.sin(2 * np.pi * 7 * t / n) * 20000).astype(np.int16)

    def test_16khz_mono_passthrough(self) -> None:
        path = self.dir / "mono16.wav"
        _write_pcm_wav(path, self.data16, sampwidth=2, channels=1, rate=SAMPLE_RATE)
        out = read_wav(path)
        self.assertEqual(out.dtype, np.int16)
        np.testing.assert_array_equal(out, self.data16)

    def test_44_1khz_stereo_resampled_and_downmixed(self) -> None:
        path = self.dir / "stereo44k.wav"
        left = self.data16
        right = (self.data16.astype(np.int32) // 2).astype(np.int16)
        stereo = np.empty(len(left) * 2, dtype=np.int16)
        stereo[0::2] = left
        stereo[1::2] = right
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(44100)
            wf.writeframes(stereo.tobytes())

        out = read_wav(path)
        expected_len = round(len(left) / 44100 * SAMPLE_RATE)
        self.assertEqual(out.dtype, np.int16)
        self.assertAlmostEqual(len(out), expected_len, delta=2)
        # downmixed (left+right)/2 is well within int16's range, nothing should clip.
        self.assertTrue(np.all(np.abs(out.astype(np.int32)) <= 32768))

    def test_8bit_pcm(self) -> None:
        path = self.dir / "eightbit.wav"
        _write_pcm_wav(path, self.data16, sampwidth=1, channels=1, rate=SAMPLE_RATE)
        out = read_wav(path)
        self.assertEqual(out.dtype, np.int16)
        self.assertEqual(len(out), len(self.data16))
        # 8-bit quantization: within one 256-wide bucket of the original value.
        diff = np.abs(out.astype(np.int32) - self.data16.astype(np.int32))
        self.assertTrue(np.all(diff <= 256))

    def test_24bit_pcm(self) -> None:
        path = self.dir / "twentyfourbit.wav"
        _write_pcm_wav(path, self.data16, sampwidth=3, channels=1, rate=SAMPLE_RATE)
        out = read_wav(path)
        self.assertEqual(out.dtype, np.int16)
        np.testing.assert_array_equal(out, self.data16)

    def test_invalid_file_gives_clear_value_error(self) -> None:
        path = self.dir / "not_a_wav.mp3"
        path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00not really an mp3 either")
        with self.assertRaises(ValueError) as ctx:
            read_wav(path)
        self.assertIn("16-bit PCM WAV", str(ctx.exception))

    def test_float_wav_gives_clear_value_error(self) -> None:
        import struct

        path = self.dir / "float.wav"
        data = self.data16.astype(np.float32) / 32768.0
        fmt_chunk = struct.pack("<HHIIHH", 3, 1, SAMPLE_RATE, SAMPLE_RATE * 4, 4, 32)
        data_chunk = data.tobytes()
        with open(path, "wb") as f:
            riff_size = 4 + (8 + len(fmt_chunk)) + (8 + len(data_chunk))
            f.write(b"RIFF")
            f.write(riff_size.to_bytes(4, "little"))
            f.write(b"WAVEfmt ")
            f.write(len(fmt_chunk).to_bytes(4, "little"))
            f.write(fmt_chunk)
            f.write(b"data")
            f.write(len(data_chunk).to_bytes(4, "little"))
            f.write(data_chunk)
        with self.assertRaises(ValueError) as ctx:
            read_wav(path)
        self.assertIn("16-bit PCM WAV", str(ctx.exception))


class NoHeavyImportsForHelpTests(unittest.TestCase):
    def test_help_does_not_import_heavy_deps(self) -> None:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            "sys.argv = ['vaani.dictation', '--help']\n"
            "import runpy\n"
            "try:\n"
            "    runpy.run_module('vaani.dictation', run_name='__main__')\n"
            "except SystemExit:\n"
            "    pass\n"
            "heavy = ('faster_whisper', 'onnxruntime', 'sounddevice')\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print('HEAVY:' + ','.join(loaded))\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        marker_lines = [line for line in result.stdout.splitlines() if line.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)


def _good(text: str) -> str:
    return json.dumps({"text": text})


def _make_fake_build_session(transcriber_script, llm_responses):
    def _fake_build_session(config=None, *, whisper_model="small", use_llm=True,
                             llm_model=None, warmup=False, on_event=None, log=print):
        # llm_min_words=0: this fake build_session feeds short scripted transcripts
        # ("hi", "hello from the test", ...) through tests that expect the LLM path; the
        # real default (8) would reroute them to the rules path instead. Applied via
        # dataclasses.replace() (not just a fallback default) because cli.main() always
        # passes a concrete config (from DictationConfig.from_env()), never None.
        config = config if config is not None else DictationConfig()
        config = dataclasses.replace(config, llm_min_words=0)
        vad = FakeVAD([0.1, 0.1, 0.1] + [0.9] * 10 + [0.05] * 60)
        transcriber = FakeTranscriber(list(transcriber_script))
        llm = FakeLLM(list(llm_responses)) if use_llm else None
        dictionary = Dictionary(":memory:")
        postprocessor = PostProcessor(llm, config=config, dictionary=dictionary)
        return DictationSession(
            vad=vad, transcriber=transcriber, postprocessor=postprocessor,
            config=config, dictionary=dictionary, on_event=on_event,
        )

    return _fake_build_session


class MainEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.wav_path = str(Path(self._tmpdir.name) / "clip.wav")
        audio = np.concatenate([tone(1.0), silence(1.0)])
        with wave.open(self.wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(audio.tobytes())
        self.n_frames = len(list(frames_from_audio(audio)))

    def _run_main(self, argv):
        fake_build = _make_fake_build_session(["hello from the test"], [_good("Hello from the test.")])
        out = io.StringIO()
        with mock.patch.object(cli, "build_session", fake_build):
            with contextlib.redirect_stdout(out):
                code = cli.main(argv)
        return code, out.getvalue()

    def test_text_output(self) -> None:
        code, out = self._run_main([self.wav_path])
        self.assertEqual(code, 0)
        self.assertIn("raw text: hello from the test", out)
        self.assertIn("final text: Hello from the test.", out)
        self.assertIn("path: llm", out)
        self.assertIn("timings (ms):", out)

    def test_json_output(self) -> None:
        code, out = self._run_main([self.wav_path, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["raw_text"], "hello from the test")
        self.assertEqual(payload["final_text"], "Hello from the test.")
        self.assertEqual(payload["path"], "llm")
        self.assertIn("timings_ms", payload)

    def test_realtime_pacing_calls_injected_sleep_once_per_frame(self) -> None:
        fake_build = _make_fake_build_session(["hi"], [_good("Hi.")])
        sleeps: list[float] = []
        out = io.StringIO()
        with mock.patch.object(cli, "build_session", fake_build):
            with contextlib.redirect_stdout(out):
                code = cli.main([self.wav_path, "--realtime"], sleep=sleeps.append)
        self.assertEqual(code, 0)
        self.assertEqual(len(sleeps), self.n_frames)
        self.assertTrue(all(s == 32 / 1000.0 for s in sleeps))

    def test_no_realtime_does_not_sleep(self) -> None:
        fake_build = _make_fake_build_session(["hi"], [_good("Hi.")])
        sleeps: list[float] = []
        out = io.StringIO()
        with mock.patch.object(cli, "build_session", fake_build):
            with contextlib.redirect_stdout(out):
                cli.main([self.wav_path], sleep=sleeps.append)
        self.assertEqual(sleeps, [])

    def test_bad_input_exit_code(self) -> None:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["/no/such/file.wav"])
        self.assertEqual(code, 2)
        self.assertIn("error", err.getvalue())

    def test_unexpected_error_exit_code(self) -> None:
        def _raising_build_session(*args, **kwargs):
            raise RuntimeError("boom")

        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(cli, "build_session", _raising_build_session):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main([self.wav_path])
        self.assertEqual(code, 1)
        self.assertIn("boom", err.getvalue())


if __name__ == "__main__":
    unittest.main()
