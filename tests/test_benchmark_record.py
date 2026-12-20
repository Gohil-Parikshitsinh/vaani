"""Tests for benchmark.record: manifest handling, resume/--redo selection, silence/clipping
checks, WAV writing, and the pure capture loop -- all with in-memory data or
`tests.desktop_fakes.FakeAudioSource`.

Per docs/OVERNIGHT_LOG.md's P4B entry / the part's safety note: this file NEVER opens a real
microphone, NEVER sends real synthetic keyboard input, and NEVER blocks on real `input()`.
`benchmark.record.run()` and `_record_one()` (which call the real `MicrophoneSource` and real
`input()`) are exercised by the owner only, never by this test module -- see
`NoRealIOInTestsTests` below, which asserts that directly by inspecting this module's own
source for any call to those two names, and `SubprocessCliTests`, which runs
`--help` in a real subprocess and asserts `sounddevice` is never imported.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path

import numpy as np

from tests.desktop_fakes import FakeAudioSource

from benchmark.record import (
    append_manifest_entry,
    build_manifest_entry,
    capture_until_stop,
    clip_warnings,
    is_clipped,
    is_silent,
    level_bar,
    manifest_ids,
    read_manifest_entries,
    select_todo,
    upsert_manifest_entry,
    write_manifest_entries,
    write_wav_mono16,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sentence(entry_id: str, lang: str = "en", text: str = "hello") -> dict:
    return {"id": entry_id, "lang": lang, "text": text, "tags": []}


class ManifestIoTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "manifest.jsonl"

    def test_missing_file_reads_as_empty(self) -> None:
        self.assertEqual(read_manifest_entries(self.path), [])

    def test_append_then_read_round_trips(self) -> None:
        append_manifest_entry(self.path, {"id": "en_001", "lang": "en"})
        append_manifest_entry(self.path, {"id": "en_002", "lang": "en"})
        entries = read_manifest_entries(self.path)
        self.assertEqual([e["id"] for e in entries], ["en_001", "en_002"])

    def test_append_creates_parent_directory(self) -> None:
        nested = Path(self._tmp.name) / "nested" / "manifest.jsonl"
        append_manifest_entry(nested, {"id": "en_001"})
        self.assertTrue(nested.exists())

    def test_blank_lines_are_skipped(self) -> None:
        self.path.write_text('{"id": "en_001"}\n\n   \n{"id": "en_002"}\n', encoding="utf-8")
        entries = read_manifest_entries(self.path)
        self.assertEqual([e["id"] for e in entries], ["en_001", "en_002"])

    def test_invalid_json_line_raises_with_line_number(self) -> None:
        self.path.write_text('{"id": "en_001"}\nnot json\n', encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            read_manifest_entries(self.path)
        self.assertIn(":2:", str(ctx.exception))

    def test_write_manifest_entries_overwrites_file(self) -> None:
        append_manifest_entry(self.path, {"id": "en_001"})
        append_manifest_entry(self.path, {"id": "en_002"})
        write_manifest_entries(self.path, [{"id": "en_003"}])
        self.assertEqual([e["id"] for e in read_manifest_entries(self.path)], ["en_003"])

    def test_non_ascii_text_is_preserved(self) -> None:
        append_manifest_entry(self.path, {"id": "hi_001", "reference": "नमस्ते"})
        entries = read_manifest_entries(self.path)
        self.assertEqual(entries[0]["reference"], "नमस्ते")
        # ensure_ascii=False: the file itself should contain the real characters, not \u escapes
        raw = self.path.read_text(encoding="utf-8")
        self.assertIn("नमस्ते", raw)


class UpsertManifestEntryTests(unittest.TestCase):
    def test_new_id_is_appended(self) -> None:
        entries = [{"id": "en_001", "v": 1}]
        result = upsert_manifest_entry(entries, {"id": "en_002", "v": 2})
        self.assertEqual([e["id"] for e in result], ["en_001", "en_002"])

    def test_existing_id_is_replaced_in_place_not_duplicated(self) -> None:
        entries = [{"id": "en_001", "v": 1}, {"id": "en_002", "v": 2}, {"id": "en_003", "v": 3}]
        result = upsert_manifest_entry(entries, {"id": "en_002", "v": 99})
        self.assertEqual([e["id"] for e in result], ["en_001", "en_002", "en_003"])
        self.assertEqual(result[1]["v"], 99)

    def test_does_not_mutate_input_list(self) -> None:
        entries = [{"id": "en_001", "v": 1}]
        upsert_manifest_entry(entries, {"id": "en_001", "v": 2})
        self.assertEqual(entries[0]["v"], 1)


class ManifestIdsTests(unittest.TestCase):
    def test_collects_ids_ignoring_entries_without_one(self) -> None:
        entries = [{"id": "a"}, {"no_id": True}, {"id": "b"}]
        self.assertEqual(manifest_ids(entries), {"a", "b"})

    def test_empty_list(self) -> None:
        self.assertEqual(manifest_ids([]), set())


class SelectTodoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sentences = [
            _sentence("en_001", "en"),
            _sentence("en_002", "en"),
            _sentence("hi_001", "hi"),
            _sentence("gu_001", "gu"),
        ]

    def test_no_filter_no_existing_returns_everything_in_order(self) -> None:
        result = select_todo(self.sentences, set())
        self.assertEqual([s["id"] for s in result], ["en_001", "en_002", "hi_001", "gu_001"])

    def test_skips_already_recorded_ids(self) -> None:
        result = select_todo(self.sentences, {"en_001", "gu_001"})
        self.assertEqual([s["id"] for s in result], ["en_002", "hi_001"])

    def test_only_filters_by_lang(self) -> None:
        result = select_todo(self.sentences, set(), only="en")
        self.assertEqual([s["id"] for s in result], ["en_001", "en_002"])

    def test_only_combined_with_existing_ids(self) -> None:
        result = select_todo(self.sentences, {"en_001"}, only="en")
        self.assertEqual([s["id"] for s in result], ["en_002"])

    def test_nothing_left_returns_empty_list(self) -> None:
        all_ids = {s["id"] for s in self.sentences}
        self.assertEqual(select_todo(self.sentences, all_ids), [])

    def test_redo_returns_only_that_one_id_even_if_already_recorded(self) -> None:
        result = select_todo(self.sentences, {"en_001"}, redo="en_001")
        self.assertEqual([s["id"] for s in result], ["en_001"])

    def test_redo_ignores_only_filter(self) -> None:
        # Documented decision (docs/DECISIONS.md, P4B): --redo looks the id up across the
        # full set regardless of --only, since the id already names its own language group.
        result = select_todo(self.sentences, set(), only="en", redo="hi_001")
        self.assertEqual([s["id"] for s in result], ["hi_001"])

    def test_redo_unknown_id_raises(self) -> None:
        with self.assertRaises(ValueError):
            select_todo(self.sentences, set(), redo="xx_999")


class SilenceClippingTests(unittest.TestCase):
    def test_empty_array_is_silent_not_clipped(self) -> None:
        empty = np.zeros(0, dtype=np.int16)
        self.assertTrue(is_silent(empty))
        self.assertFalse(is_clipped(empty))

    def test_all_zero_is_silent(self) -> None:
        audio = np.zeros(16000, dtype=np.int16)
        self.assertTrue(is_silent(audio))
        self.assertFalse(is_clipped(audio))

    def test_quiet_noise_is_silent(self) -> None:
        rng = np.random.default_rng(0)
        audio = (rng.standard_normal(16000) * 10).astype(np.int16)  # RMS ~10, well under threshold
        self.assertTrue(is_silent(audio))

    def test_loud_tone_is_not_silent(self) -> None:
        t = np.linspace(0, 1, 16000, endpoint=False)
        audio = (np.sin(2 * np.pi * 440 * t) * 10000).astype(np.int16)
        self.assertFalse(is_silent(audio))

    def test_many_extreme_samples_is_clipped(self) -> None:
        audio = np.full(2000, 32767, dtype=np.int16)
        self.assertTrue(is_clipped(audio))

    def test_few_extreme_samples_is_not_clipped(self) -> None:
        audio = np.zeros(16000, dtype=np.int16)
        audio[:5] = 32767  # well under both the absolute floor and the fraction threshold
        self.assertFalse(is_clipped(audio))

    def test_negative_extreme_counts_too(self) -> None:
        audio = np.full(2000, -32768, dtype=np.int16)
        self.assertTrue(is_clipped(audio))

    def test_clip_warnings_empty_for_healthy_clip(self) -> None:
        t = np.linspace(0, 1, 16000, endpoint=False)
        audio = (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16)
        self.assertEqual(clip_warnings(audio), [])

    def test_clip_warnings_reports_silence(self) -> None:
        audio = np.zeros(16000, dtype=np.int16)
        warnings = clip_warnings(audio)
        self.assertEqual(len(warnings), 1)
        self.assertIn("silent", warnings[0])

    def test_clip_warnings_reports_clipping(self) -> None:
        audio = np.full(2000, 32767, dtype=np.int16)
        warnings = clip_warnings(audio)
        self.assertEqual(len(warnings), 1)
        self.assertIn("clipped", warnings[0])


class BuildManifestEntryTests(unittest.TestCase):
    def test_fields_and_rounding(self) -> None:
        sentence = _sentence("hi_003", "hi", "नमस्ते कैसे हैं आप")
        when = _dt.datetime(2026, 12, 19, 10, 30, 0)
        entry = build_manifest_entry(sentence, duration_s=3.14159, device="Default Mic", when=when)
        self.assertEqual(
            entry,
            {
                "id": "hi_003",
                "lang": "hi",
                "reference": "नमस्ते कैसे हैं आप",
                "duration": 3.142,
                "device": "Default Mic",
                "date": "2026-12-19T10:30:00",
            },
        )


class WriteWavTests(unittest.TestCase):
    def test_round_trips_samples_and_params(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "clip.wav"
            audio = np.array([0, 100, -100, 32767, -32768], dtype=np.int16)
            write_wav_mono16(path, audio, sample_rate=16000)

            with wave.open(str(path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 16000)
                frames = wf.readframes(wf.getnframes())
            round_tripped = np.frombuffer(frames, dtype=np.int16)
            np.testing.assert_array_equal(round_tripped, audio)

    def test_creates_parent_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "clip.wav"
            write_wav_mono16(path, np.zeros(10, dtype=np.int16))
            self.assertTrue(path.exists())


class CaptureUntilStopTests(unittest.TestCase):
    """Exercises the capture loop against `FakeAudioSource` only -- no real microphone, no
    real blocking call. `stop_event` is set deterministically from inside the fake's frame
    delivery (via `on_frame`), never from a timer or real input()."""

    def test_collects_frames_until_stop_event_then_brackets_start_stop(self) -> None:
        frame1 = np.array([1, 2, 3], dtype=np.int16)
        frame2 = np.array([4, 5, 6], dtype=np.int16)
        frame3 = np.array([7, 8, 9], dtype=np.int16)
        source = FakeAudioSource(frames=[frame1, frame2, frame3])
        stop_event = threading.Event()
        collected: list[np.ndarray] = []

        def on_frame(frame: np.ndarray) -> None:
            collected.append(frame)
            if len(collected) >= 2:
                stop_event.set()

        audio = capture_until_stop(source, stop_event, on_frame=on_frame)

        np.testing.assert_array_equal(audio, np.concatenate([frame1, frame2]))
        self.assertEqual(source.start_calls, 1)
        self.assertEqual(source.stop_calls, 1)
        self.assertFalse(source.capturing)

    def test_stop_event_already_set_returns_empty_array(self) -> None:
        source = FakeAudioSource(frames=[np.array([1, 2, 3], dtype=np.int16)])
        stop_event = threading.Event()
        stop_event.set()

        audio = capture_until_stop(source, stop_event)

        self.assertEqual(len(audio), 0)
        self.assertEqual(audio.dtype, np.int16)
        self.assertEqual(source.start_calls, 1)
        self.assertEqual(source.stop_calls, 1)

    def test_none_reads_are_skipped_not_collected(self) -> None:
        # FakeAudioSource.read() returns None once its queue is exhausted; the loop must keep
        # polling (not append None) until the caller sets stop_event.
        frame1 = np.array([1], dtype=np.int16)
        source = FakeAudioSource(frames=[frame1])
        stop_event = threading.Event()
        reads = {"count": 0}

        def on_frame(frame: np.ndarray) -> None:
            reads["count"] += 1
            stop_event.set()

        audio = capture_until_stop(source, stop_event, on_frame=on_frame)
        self.assertEqual(reads["count"], 1)
        np.testing.assert_array_equal(audio, frame1)


class LevelBarTests(unittest.TestCase):
    def test_silent_frame_is_all_dashes(self) -> None:
        bar = level_bar(np.zeros(100, dtype=np.int16), width=10)
        self.assertEqual(bar, "[" + "-" * 10 + "]")

    def test_loud_frame_has_some_filled(self) -> None:
        bar = level_bar(np.full(100, 20000, dtype=np.int16), width=10)
        self.assertIn("#", bar)

    def test_empty_frame_does_not_raise(self) -> None:
        bar = level_bar(np.zeros(0, dtype=np.int16), width=10)
        self.assertEqual(bar, "[" + "-" * 10 + "]")


class NoRealIOInTestsTests(unittest.TestCase):
    """Guards the safety rule itself: this test file must never actually CALL the functions
    that touch real hardware/stdin (`run`, `_record_one`, `main`) -- parsed with `ast` rather
    than a text search, so a mention of the name in a comment/docstring can't make this check
    pass or fail by accident."""

    _FORBIDDEN_CALL_NAMES = {"run", "_record_one", "main"}

    def test_this_test_file_never_calls_the_real_io_entry_points(self) -> None:
        import ast

        # This file never imports `run`/`main`/`_record_one` from benchmark.record at all
        # (verified separately below), so it is enough to check for a *bare-name* call
        # (`run(...)`, not `something.run(...)`) -- that rules out unrelated same-named calls
        # like `subprocess.run(...)` or `unittest.main()`, which are not this module's
        # real-I/O entry points.
        source = Path(__file__).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(Path(__file__)))
        bare_called_names = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        forbidden_hits = bare_called_names & self._FORBIDDEN_CALL_NAMES
        self.assertEqual(forbidden_hits, set(), f"forbidden real-I/O call(s) found: {forbidden_hits}")

    def test_run_main_record_one_are_never_imported_by_name(self) -> None:
        # Belt-and-suspenders: this file's only import from benchmark.record is the explicit
        # list at the top, which must not include run/main/_record_one.
        import benchmark.record as record_module
        from tests import test_benchmark_record as this_module

        for forbidden in self._FORBIDDEN_CALL_NAMES:
            self.assertTrue(hasattr(record_module, forbidden))  # sanity: the name does exist
            self.assertFalse(
                hasattr(this_module, forbidden),
                f"{forbidden} must not be imported into this test module's namespace",
            )

    def test_sounddevice_is_not_a_module_level_dependency_of_record(self) -> None:
        # benchmark.record itself only imports sounddevice lazily inside _resolve_device_label
        # and run() (never at module scope), so importing the module must not pull it in.
        for name in list(sys.modules):
            if name == "sounddevice":
                del sys.modules[name]
        import benchmark.record  # noqa: F401 -- import side effect is what's under test

        self.assertNotIn("sounddevice", sys.modules)


class SubprocessCliTests(unittest.TestCase):
    """`python -m benchmark.record --help` in a clean interpreter: must exit 0, print usage,
    and never import sounddevice (i.e. never open or even touch the microphone) before -- or
    instead of -- parsing arguments."""

    def _run(self, argv: list[str]) -> subprocess.CompletedProcess:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            f"sys.argv = ['record'] + {argv!r}\n"
            "import runpy\n"
            "code = 0\n"
            "try:\n"
            "    runpy.run_module('benchmark.record', run_name='__main__')\n"
            "except SystemExit as exc:\n"
            "    code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)\n"
            "heavy = ('sounddevice', 'faster_whisper', 'onnxruntime')\n"
            "loaded = [m for m in heavy if m in sys.modules]\n"
            "print('HEAVY:' + ','.join(loaded))\n"
            "sys.exit(code)\n"
        )
        return subprocess.run(
            [sys.executable, "-I", "-c", script], capture_output=True, text=True, timeout=30
        )

    def test_help_exits_cleanly_without_opening_microphone(self) -> None:
        result = self._run(["--help"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("record", result.stdout.lower())
        marker_lines = [l for l in result.stdout.splitlines() if l.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)

    def test_bad_only_value_is_a_defined_usage_error(self) -> None:
        result = self._run(["--only", "klingon"])
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("usage", (result.stdout + result.stderr).lower())
        marker_lines = [l for l in result.stdout.splitlines() if l.startswith("HEAVY:")]
        self.assertEqual(marker_lines, ["HEAVY:"], result.stdout)


if __name__ == "__main__":
    unittest.main()
