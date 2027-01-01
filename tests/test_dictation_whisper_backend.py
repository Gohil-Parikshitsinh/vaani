"""Tests for vaani.dictation.whisper_backend.WhisperTranscriber (Phase 1E).

No real model is loaded unless VAANI_TEST_WHISPER=1 is set and faster_whisper is
installed; otherwise that one test is skipped and everything else runs against a fake
`faster_whisper` module injected into sys.modules, so these tests need neither the
real package nor a downloaded model.
"""
from __future__ import annotations

import os
import subprocess
import sys
import types
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

REPO_ROOT = Path(__file__).resolve().parent.parent


class _FakeSegment:
    def __init__(self, text, start, end, avg_logprob, no_speech_prob):
        self.text = text
        self.start = start
        self.end = end
        self.avg_logprob = avg_logprob
        self.no_speech_prob = no_speech_prob


class _FakeInfo:
    def __init__(self, language):
        self.language = language


class _FakeWhisperModel:
    """Records every call so tests can assert on the arguments WhisperTranscriber
    passes through, and returns a scripted (segments, info) pair."""

    instances: list["_FakeWhisperModel"] = []

    def __init__(self, model_size_or_path, **kwargs):
        self.model_size_or_path = model_size_or_path
        self.init_kwargs = kwargs
        self.transcribe_calls: list[dict] = []
        self.next_segments: list[_FakeSegment] = [
            _FakeSegment("hello world", 0.0, 1.0, -0.2, 0.05),
        ]
        self.next_language = "en"
        _FakeWhisperModel.instances.append(self)

    def transcribe(self, audio, **kwargs):
        self.transcribe_calls.append({"audio": audio, **kwargs})
        return iter(self.next_segments), _FakeInfo(self.next_language)


def _install_fake_faster_whisper() -> _FakeWhisperModel:
    module = types.ModuleType("faster_whisper")
    module.WhisperModel = _FakeWhisperModel
    sys.modules["faster_whisper"] = module
    _FakeWhisperModel.instances.clear()
    return module


def _uninstall_fake_faster_whisper() -> None:
    sys.modules.pop("faster_whisper", None)


class WhisperBackendImportTest(unittest.TestCase):
    def test_import_does_not_pull_in_faster_whisper(self) -> None:
        # Run in a clean subprocess so a faster_whisper already imported by some other
        # test in this process can't hide a real violation.
        code = (
            "import sys; sys.path.insert(0, %r); "
            "from vaani.dictation import whisper_backend; "
            "assert 'faster_whisper' not in sys.modules, "
            "'faster_whisper imported at module import time'; "
            "print('ok')" % str(REPO_ROOT)
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", code],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ok", result.stdout)

    def test_models_available_false_without_faster_whisper(self) -> None:
        _uninstall_fake_faster_whisper()
        from vaani.dictation import whisper_backend

        # faster_whisper is a real dependency in requirements.txt, so it IS actually
        # installed in CI (unlike some local sandboxes) -- find_spec() would genuinely
        # find it there. Patch it to simulate the package being absent, so this test
        # checks models_available()'s behavior rather than the ambient environment.
        with unittest.mock.patch.object(whisper_backend.importlib.util, "find_spec", return_value=None):
            self.assertFalse(whisper_backend.models_available())


class WhisperBackendFakeModelTest(unittest.TestCase):
    def setUp(self) -> None:
        self._fake_module = _install_fake_faster_whisper()
        # Force a fresh import so WhisperTranscriber.__init__ picks up the fake module
        # even if a prior test already imported (or failed to import) the real one.
        sys.modules.pop("vaani.dictation.whisper_backend", None)
        from vaani.dictation import whisper_backend

        self.whisper_backend = whisper_backend

    def tearDown(self) -> None:
        _uninstall_fake_faster_whisper()
        sys.modules.pop("vaani.dictation.whisper_backend", None)

    def test_constructor_arguments_passed_to_whisper_model(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber(
            "small", compute_type="int8", device="cpu", beam_size=5, cpu_threads=4
        )
        instance = _FakeWhisperModel.instances[-1]
        self.assertEqual(instance.model_size_or_path, "small")
        self.assertEqual(instance.init_kwargs["device"], "cpu")
        self.assertEqual(instance.init_kwargs["compute_type"], "int8")
        self.assertEqual(instance.init_kwargs["cpu_threads"], 4)
        self.assertIsNotNone(transcriber)

    def test_cached_model_is_loaded_without_contacting_the_hub(self) -> None:
        self.whisper_backend.WhisperTranscriber("small")
        self.assertEqual(len(_FakeWhisperModel.instances), 1)
        self.assertIs(_FakeWhisperModel.instances[0].init_kwargs.get("local_files_only"), True)

    def test_model_not_cached_yet_falls_back_to_downloading(self) -> None:
        real_init = _FakeWhisperModel.__init__

        def init(fake, model_size_or_path, **kwargs):
            if kwargs.get("local_files_only"):
                raise FileNotFoundError("not cached")
            real_init(fake, model_size_or_path, **kwargs)

        with unittest.mock.patch.object(_FakeWhisperModel, "__init__", init):
            transcriber = self.whisper_backend.WhisperTranscriber("medium")
        self.assertIsNotNone(transcriber)
        instance = _FakeWhisperModel.instances[-1]
        self.assertEqual(instance.model_size_or_path, "medium")
        self.assertNotIn("local_files_only", instance.init_kwargs)

    def test_transcribe_call_arguments_and_int16_scaling(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber(beam_size=3)
        instance = _FakeWhisperModel.instances[-1]
        audio = np.array([0, 16384, -32768, 32767], dtype=np.int16)
        transcriber.transcribe(audio, prompt="Glossary: Vaani.", language="en")

        call = instance.transcribe_calls[-1]
        np.testing.assert_allclose(
            call["audio"], audio.astype(np.float32) / 32768.0, rtol=1e-6
        )
        self.assertEqual(call["language"], "en")
        self.assertEqual(call["initial_prompt"], "Glossary: Vaani.")
        self.assertEqual(call["beam_size"], 3)
        self.assertEqual(call["temperature"], 0.0)
        self.assertEqual(call["condition_on_previous_text"], False)
        self.assertEqual(call["vad_filter"], False)
        self.assertEqual(call["without_timestamps"], True)

    def test_segment_joining_and_language(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber()
        instance = _FakeWhisperModel.instances[-1]
        instance.next_segments = [
            _FakeSegment(" Hello", 0.0, 1.0, -0.1, 0.01),
            _FakeSegment(" world.", 1.0, 2.0, -0.3, 0.02),
        ]
        instance.next_language = "hi"

        result = transcriber.transcribe(np.zeros(100, dtype=np.int16))
        self.assertEqual(result.text, "Hello world.")
        self.assertEqual(result.language, "hi")
        self.assertEqual(result.segment_id, -1)

    def test_avg_logprob_is_duration_weighted_and_no_speech_is_max(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber()
        instance = _FakeWhisperModel.instances[-1]
        # 1s segment at logprob -1.0, 3s segment at logprob 0.0 -> weighted mean -0.25
        instance.next_segments = [
            _FakeSegment("a", 0.0, 1.0, -1.0, 0.1),
            _FakeSegment("b", 1.0, 4.0, 0.0, 0.9),
        ]

        result = transcriber.transcribe(np.zeros(100, dtype=np.int16))
        self.assertAlmostEqual(result.avg_logprob, -0.25, places=6)
        self.assertAlmostEqual(result.no_speech_prob, 0.9, places=6)

    def test_empty_segments_gives_none_probabilities_and_empty_text(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber()
        instance = _FakeWhisperModel.instances[-1]
        instance.next_segments = []

        result = transcriber.transcribe(np.zeros(100, dtype=np.int16))
        self.assertEqual(result.text, "")
        self.assertIsNone(result.avg_logprob)
        self.assertIsNone(result.no_speech_prob)

    def test_warmup_runs_one_silent_transcription(self) -> None:
        transcriber = self.whisper_backend.WhisperTranscriber()
        instance = _FakeWhisperModel.instances[-1]
        before = len(instance.transcribe_calls)
        transcriber.warmup()
        self.assertEqual(len(instance.transcribe_calls), before + 1)
        call = instance.transcribe_calls[-1]
        self.assertTrue(np.all(call["audio"] == 0.0))

    def test_models_available_true_with_fake_module_present(self) -> None:
        self.assertTrue(self.whisper_backend.models_available())
        self.assertTrue(self.whisper_backend.WhisperTranscriber.models_available())


@unittest.skipUnless(
    os.environ.get("VAANI_TEST_WHISPER") == "1",
    "set VAANI_TEST_WHISPER=1 to run against a real, already-downloaded faster-whisper model",
)
class WhisperBackendRealModelTest(unittest.TestCase):
    def test_real_tiny_model_transcribes_silence_without_crashing(self) -> None:
        from vaani.dictation.whisper_backend import WhisperTranscriber
        from vaani.dictation.types import SAMPLE_RATE

        transcriber = WhisperTranscriber("tiny", compute_type="int8", device="cpu")
        transcriber.warmup()
        silence = np.zeros(SAMPLE_RATE, dtype=np.int16)
        result = transcriber.transcribe(silence)
        self.assertIsInstance(result.text, str)


if __name__ == "__main__":
    unittest.main()
