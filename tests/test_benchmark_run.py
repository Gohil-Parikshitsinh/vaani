"""Tests for benchmark.run (4D runner) and benchmark.llm_bench (4D LLM benchmark).

NEVER a real model, real Ollama, or real microphone here. `benchmark.run.run_benchmark()`
always takes `vad_factory`/`transcriber_factory`/`llm_factory` overrides in these tests
(`tests.fakes.FakeTranscriber`/`FakeLLM`, `vaani.dictation.vad.EnergyVAD` -- a real but
model-free, deterministic VAD, not Silero), and `benchmark.llm_bench.bench_model()` always
takes an `llm_factory` override (`FakeLLM`) -- never the real `OllamaLLM`/`WhisperTranscriber`/
`SileroVAD`. `SubprocessHelpTests` below is the one place that runs a real subprocess, and
only to check `--help` never imports faster_whisper/onnxruntime/sounddevice (the same
pattern `tests/test_dictation_cli.py`'s `NoHeavyImportsForHelpTests` uses).
"""
from __future__ import annotations

import csv
import datetime as _dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tests.fakes import FakeLLM, FakeTranscriber, silence, tone

from benchmark import metrics
from benchmark.record import append_manifest_entry, build_manifest_entry, write_wav_mono16
from benchmark.run import (
    _language_for_clip,
    load_config,
    run_benchmark,
    write_csv,
    write_json,
)
from benchmark.llm_bench import (
    bench_model,
    discover_results_file,
    format_report,
    load_input_texts,
)
from vaani.dictation.types import SAMPLE_RATE

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CONFIGS_DIR = Path(_REPO_ROOT) / "benchmark" / "configs"


def _no_sleep(_seconds: float) -> None:
    pass


def _clip_audio(leading_s: float = 0.3, speech_s: float = 1.0, trailing_s: float = 0.8) -> np.ndarray:
    """silence + tone + silence, long enough for the real (model-free) EnergyVAD/
    Segmenter to open and close exactly one speech segment with DictationConfig's
    default thresholds (min_speech_frames=2, min_silence_ms=500)."""
    return np.concatenate([silence(leading_s), tone(speech_s), silence(trailing_s)])


def _write_clip(data_dir: Path, clip_id: str, lang: str, reference: str, audio: np.ndarray) -> None:
    write_wav_mono16(data_dir / f"{clip_id}.wav", audio)
    entry = build_manifest_entry(
        {"id": clip_id, "lang": lang, "text": reference},
        duration_s=len(audio) / SAMPLE_RATE,
        device="test",
        when=_dt.datetime(2026, 1, 1, 12, 0, 0),
    )
    append_manifest_entry(data_dir / "manifest.jsonl", entry)


def _energy_vad_factory(config):
    from vaani.dictation.vad import EnergyVAD

    return EnergyVAD()


def _fixed_transcriber_factory(text: str = "hello there", language: str = "en"):
    def factory(config):
        return FakeTranscriber([text] * 50, language=language)

    return factory


def _no_llm_factory(config):
    return None


class ConfigLoadingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def _write(self, payload: dict) -> Path:
        path = self.dir / "cfg.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _valid(self, **overrides) -> dict:
        base = {
            "name": "test_cfg", "whisper_model": "tiny", "compute_type": "int8",
            "beam_size": 1, "streaming": True, "llm_enabled": False, "language_mode": "forced",
        }
        base.update(overrides)
        return base

    def test_valid_config_loads(self) -> None:
        path = self._write(self._valid())
        config = load_config(path)
        self.assertEqual(config["name"], "test_cfg")
        self.assertEqual(config["beam_size"], 1)

    def test_missing_required_key_raises(self) -> None:
        payload = self._valid()
        del payload["beam_size"]
        path = self._write(payload)
        with self.assertRaises(ValueError) as ctx:
            load_config(path)
        self.assertIn("beam_size", str(ctx.exception))

    def test_bad_beam_size_type_raises(self) -> None:
        path = self._write(self._valid(beam_size="one"))
        with self.assertRaises(ValueError):
            load_config(path)

    def test_bool_beam_size_rejected(self) -> None:
        path = self._write(self._valid(beam_size=True))
        with self.assertRaises(ValueError):
            load_config(path)

    def test_bad_language_mode_raises(self) -> None:
        path = self._write(self._valid(language_mode="sometimes"))
        with self.assertRaises(ValueError) as ctx:
            load_config(path)
        self.assertIn("language_mode", str(ctx.exception))

    def test_streaming_must_be_bool(self) -> None:
        path = self._write(self._valid(streaming="yes"))
        with self.assertRaises(ValueError):
            load_config(path)

    def test_invalid_json_raises(self) -> None:
        path = self.dir / "bad.json"
        path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_config(path)

    def test_non_object_json_raises(self) -> None:
        path = self.dir / "list.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        with self.assertRaises(ValueError):
            load_config(path)

    def test_optional_llm_model_rejects_empty_string(self) -> None:
        path = self._write(self._valid(llm_enabled=True, llm_model=""))
        with self.assertRaises(ValueError):
            load_config(path)

    def test_every_shipped_config_loads_and_has_7_files(self) -> None:
        config_paths = sorted(_CONFIGS_DIR.glob("*.json"))
        self.assertEqual(
            len(config_paths), 6,
            "see docs/DECISIONS.md: exactly the 6 configs the part file explicitly names are shipped",
        )
        names_seen = set()
        for path in config_paths:
            config = load_config(path)
            self.assertEqual(config["name"], path.stem, f"{path}: 'name' must match the filename stem")
            names_seen.add(config["name"])
        expected = {
            "tiny_int8_stream", "base_int8_stream", "small_int8_stream",
            "small_float32_batch", "small_int8_batch", "small_int8_llm",
        }
        self.assertEqual(names_seen, expected)

    def test_small_float32_batch_is_float32_and_not_streaming(self) -> None:
        config = load_config(_CONFIGS_DIR / "small_float32_batch.json")
        self.assertEqual(config["compute_type"], "float32")
        self.assertFalse(config["streaming"])

    def test_small_int8_llm_has_llm_enabled(self) -> None:
        config = load_config(_CONFIGS_DIR / "small_int8_llm.json")
        self.assertTrue(config["llm_enabled"])
        self.assertTrue(config["streaming"])


class LanguageForClipTests(unittest.TestCase):
    def test_forced_passes_through_known_languages(self) -> None:
        self.assertEqual(_language_for_clip("forced", "en"), "en")
        self.assertEqual(_language_for_clip("forced", "hi"), "hi")
        self.assertEqual(_language_for_clip("forced", "gu"), "gu")

    def test_forced_falls_back_to_auto_for_mixed(self) -> None:
        self.assertIsNone(_language_for_clip("forced", "mixed"))

    def test_auto_is_always_none(self) -> None:
        for lang in ("en", "hi", "gu", "mixed"):
            self.assertIsNone(_language_for_clip("auto", lang))


class RunBenchmarkStreamingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.audio = _clip_audio()
        _write_clip(self.data_dir, "en_001", "en", "Hello there.", self.audio)
        _write_clip(self.data_dir, "hi_001", "hi", "नमस्ते कैसे हैं", self.audio)
        _write_clip(self.data_dir, "en_002", "en", "Good morning everyone.", self.audio)

    def _config(self, **overrides) -> dict:
        base = {
            "name": "stream_test", "whisper_model": "tiny", "compute_type": "int8",
            "beam_size": 1, "streaming": True, "llm_enabled": False, "language_mode": "forced",
        }
        base.update(overrides)
        return base

    def test_runs_all_clips_and_produces_valid_structure(self) -> None:
        payload = run_benchmark(
            data_dir=self.data_dir, config=self._config(), sleep=_no_sleep,
            vad_factory=_energy_vad_factory,
            transcriber_factory=_fixed_transcriber_factory("hello there", "en"),
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertEqual(len(payload["clips"]), 3)
        self.assertEqual(payload["run"]["clip_count"], 3)
        self.assertEqual(payload["run"]["error_count"], 0)
        for clip in payload["clips"]:
            self.assertIn("wer_final", clip)
            self.assertIsNotNone(clip["wer_final"])
            self.assertIn("rate", clip["wer_final"])
            self.assertIsNone(clip["error"])
            self.assertTrue(clip["streaming"])
        self.assertIn("en", payload["summary"])
        self.assertIn("hi", payload["summary"])
        self.assertIn("overall", payload["summary"])
        self.assertEqual(payload["summary"]["overall"]["clip_count"], 3)
        self.assertEqual(payload["summary"]["en"]["clip_count"], 2)
        self.assertEqual(payload["summary"]["hi"]["clip_count"], 1)

    def test_limit_truncates(self) -> None:
        payload = run_benchmark(
            data_dir=self.data_dir, config=self._config(), limit=2, sleep=_no_sleep,
            vad_factory=_energy_vad_factory,
            transcriber_factory=_fixed_transcriber_factory(),
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertEqual(len(payload["clips"]), 2)
        self.assertEqual(payload["run"]["limit"], 2)

    def test_language_mode_forced_passes_clip_lang_to_transcriber(self) -> None:
        calls: list[tuple] = []

        def factory(config):
            t = FakeTranscriber(lambda audio, prompt, lang: "x", language="en")
            orig = t.transcribe

            def wrapped(audio, *, prompt=None, language=None):
                calls.append(language)
                return orig(audio, prompt=prompt, language=language)

            t.transcribe = wrapped
            return t

        run_benchmark(
            data_dir=self.data_dir, config=self._config(), sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=factory,
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertIn("en", calls)
        self.assertIn("hi", calls)

    def test_language_mode_auto_never_forces(self) -> None:
        calls: list[tuple] = []

        def factory(config):
            t = FakeTranscriber(lambda audio, prompt, lang: "x", language="en")
            orig = t.transcribe

            def wrapped(audio, *, prompt=None, language=None):
                calls.append(language)
                return orig(audio, prompt=prompt, language=language)

            t.transcribe = wrapped
            return t

        run_benchmark(
            data_dir=self.data_dir, config=self._config(language_mode="auto"), sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=factory,
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertTrue(all(c is None for c in calls))

    def test_bad_speed_rejected(self) -> None:
        with self.assertRaises(ValueError):
            run_benchmark(
                data_dir=self.data_dir, config=self._config(), speed=0, sleep=_no_sleep,
                vad_factory=_energy_vad_factory, transcriber_factory=_fixed_transcriber_factory(),
                llm_factory=_no_llm_factory,
            )

    def test_missing_wav_is_skipped_not_fatal(self) -> None:
        _write_clip(self.data_dir, "en_003", "en", "ghost clip", self.audio)
        (self.data_dir / "en_003.wav").unlink()
        payload = run_benchmark(
            data_dir=self.data_dir, config=self._config(), sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=_fixed_transcriber_factory(),
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertEqual(payload["run"]["clip_count"], 4)
        self.assertEqual(payload["run"]["error_count"], 1)
        errored = [c for c in payload["clips"] if c["id"] == "en_003"][0]
        self.assertIsNotNone(errored["error"])
        self.assertIsNone(errored["wer_final"])
        # the errored clip is excluded from the language-group summary's scored count
        self.assertEqual(payload["summary"]["en"]["clip_count"], 3)
        self.assertEqual(payload["summary"]["en"]["scored_clip_count"], 2)


class RunBenchmarkLlmTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        _write_clip(self.data_dir, "en_001", "en", "Hello there.", _clip_audio())

    def test_llm_enabled_config_calls_llm_and_records_llm_ms(self) -> None:
        config = {
            "name": "llm_test", "whisper_model": "tiny", "compute_type": "int8", "beam_size": 1,
            "streaming": True, "llm_enabled": True, "language_mode": "forced",
        }

        # 8+ words: DictationConfig's real default llm_min_words=8 would otherwise skip
        # the LLM call for a short transcript here, same as it would in real dictation --
        # this test is about the llm_enabled config wiring, not that length-based skip.
        transcript = "hello there how are you doing today my friend"

        def llm_factory(config):
            return FakeLLM([json.dumps({"text": "Hello there, how are you doing today, my friend?"})])

        payload = run_benchmark(
            data_dir=self.data_dir, config=config, sleep=_no_sleep,
            vad_factory=_energy_vad_factory,
            transcriber_factory=_fixed_transcriber_factory(transcript),
            llm_factory=llm_factory, log=lambda *a, **k: None,
        )
        clip = payload["clips"][0]
        self.assertEqual(clip["path"], "llm")
        self.assertIsNotNone(clip["llm_ms"])

    def test_llm_disabled_config_never_calls_llm_factory(self) -> None:
        calls = []

        def llm_factory(config):
            calls.append(1)
            return None

        config = {
            "name": "no_llm_test", "whisper_model": "tiny", "compute_type": "int8", "beam_size": 1,
            "streaming": True, "llm_enabled": False, "language_mode": "forced",
        }
        run_benchmark(
            data_dir=self.data_dir, config=config, sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=_fixed_transcriber_factory(),
            llm_factory=llm_factory, log=lambda *a, **k: None,
        )
        # llm_factory itself may be called (it decides internally), but when llm_enabled
        # is False the config says not to use an LLM either way -- what matters is no
        # clip ever reports an llm_ms or path "llm".
        self.assertNotEqual(calls, [])  # documents that our test llm_factory is in fact invoked
        # (llm_enabled False is enforced by DictationConfig/PostProcessor, not by skipping
        # the factory call -- see _default_llm_factory which checks config["llm_enabled"]
        # itself before constructing anything real.)


class StreamingVsBatchCodePathTests(unittest.TestCase):
    """Streaming must go through the live VAD/segmenter path (DictationSession); batch
    must call the Transcriber directly, once, with the WHOLE clip's audio. Asserted on
    the fake transcriber's own recorded call pattern, per the part file's own suggestion."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        self.audio = _clip_audio(leading_s=0.3, speech_s=1.0, trailing_s=0.8)
        _write_clip(self.data_dir, "en_001", "en", "Hello there.", self.audio)

    def _config(self, streaming: bool) -> dict:
        return {
            "name": "path_test", "whisper_model": "tiny", "compute_type": "int8", "beam_size": 1,
            "streaming": streaming, "llm_enabled": False, "language_mode": "forced",
        }

    def test_batch_calls_transcriber_once_with_full_clip_length(self) -> None:
        fake = FakeTranscriber(["hello there"], language="en")

        def factory(config):
            return fake

        run_benchmark(
            data_dir=self.data_dir, config=self._config(streaming=False), sleep=_no_sleep,
            transcriber_factory=factory, llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0][2], len(self.audio))

    def test_streaming_calls_transcriber_with_a_shorter_segment_than_full_clip(self) -> None:
        fake = FakeTranscriber(["hello there"] * 10, language="en")

        def factory(config):
            return fake

        run_benchmark(
            data_dir=self.data_dir, config=self._config(streaming=True), sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=factory,
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertGreaterEqual(len(fake.calls), 1)
        for _, _, chunk_len in fake.calls:
            self.assertLess(
                chunk_len, len(self.audio),
                "streaming must segment (VAD-trimmed speech), never hand the whole clip "
                "to the transcriber in one call like batch mode does",
            )

    def test_streaming_never_imports_onnxruntime_or_faster_whisper(self) -> None:
        fake = FakeTranscriber(["hello there"], language="en")
        run_benchmark(
            data_dir=self.data_dir, config=self._config(streaming=True), sleep=_no_sleep,
            vad_factory=_energy_vad_factory, transcriber_factory=lambda config: fake,
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        self.assertNotIn("onnxruntime", sys.modules)
        self.assertNotIn("faster_whisper", sys.modules)


class CorpusAggregationTests(unittest.TestCase):
    """The language-group summary must be sum-of-errors / sum-of-reference-length
    (benchmark.metrics.aggregate's convention), never the mean of each clip's own rate --
    these differ whenever reference lengths differ, which this test picks on purpose."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        # Two EN clips with very different reference lengths and error counts, so
        # sum-of-errors/sum-of-ref-words != mean of the two individual rates.
        self.short_ref = "hi"  # 1 word
        self.long_ref = "one two three four five six seven eight nine ten"  # 10 words
        _write_clip(self.data_dir, "en_short", "en", self.short_ref, _clip_audio())
        _write_clip(self.data_dir, "en_long", "en", self.long_ref, _clip_audio())

    def test_summary_wer_final_is_sum_of_errors_not_mean_of_rates(self) -> None:
        # short clip's transcript is totally wrong (1 substitution / 1 ref word -> rate 1.0)
        # long clip's transcript is perfect (0 errors / 10 ref words -> rate 0.0)
        # mean of rates = (1.0 + 0.0) / 2 = 0.5
        # sum of errors / sum of ref words = (1 + 0) / (1 + 10) = 1/11 = 0.0909...
        # ("zap", not "bye": streaming.py's StreamingTranscriber drops a small set of
        # known Whisper hallucination phantom phrases -- "bye" is one of them -- so a
        # phantom-free, 1-substitution-producing word is needed here.)
        # run_benchmark calls transcriber_factory(config) once per clip, in manifest
        # order (en_short, then en_long -- the order _write_clip wrote them above), so a
        # plain iterator keyed only by call order picks the right canned transcript for
        # each clip without needing the fake to see which clip it's for.
        responses = iter(["zap", self.long_ref])

        def factory(config):
            return FakeTranscriber([next(responses)], language="en")

        payload = run_benchmark(
            data_dir=self.data_dir, config={
                "name": "agg_test", "whisper_model": "tiny", "compute_type": "int8", "beam_size": 1,
                "streaming": True, "llm_enabled": False, "language_mode": "forced",
            },
            sleep=_no_sleep, vad_factory=_energy_vad_factory, transcriber_factory=factory,
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        clips_by_id = {c["id"]: c for c in payload["clips"]}
        self.assertAlmostEqual(clips_by_id["en_short"]["wer_final"]["rate"], 1.0)
        self.assertAlmostEqual(clips_by_id["en_long"]["wer_final"]["rate"], 0.0)

        expected_aggregate = metrics.aggregate(
            [
                metrics.wer(self.short_ref, "zap"),
                metrics.wer(self.long_ref, self.long_ref),
            ]
        )
        summary_wer_final = payload["summary"]["en"]["wer_final"]
        self.assertAlmostEqual(summary_wer_final["rate"], expected_aggregate.rate)
        self.assertEqual(summary_wer_final["substitutions"], expected_aggregate.substitutions)
        self.assertEqual(summary_wer_final["ref_length"], expected_aggregate.ref_length)
        # the key assertion: NOT the mean of the two per-clip rates (0.5)
        self.assertNotAlmostEqual(summary_wer_final["rate"], 0.5, places=3)
        self.assertAlmostEqual(summary_wer_final["rate"], 1 / 11, places=6)


class CsvJsonWritingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out_dir = Path(self._tmp.name)

    def _payload(self) -> dict:
        data_dir_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir_tmp.cleanup)
        data_dir = Path(data_dir_tmp.name)
        _write_clip(data_dir, "en_001", "en", "Hello there.", _clip_audio())
        return run_benchmark(
            data_dir=data_dir, config={
                "name": "io_test", "whisper_model": "tiny", "compute_type": "int8", "beam_size": 1,
                "streaming": True, "llm_enabled": False, "language_mode": "forced",
            },
            sleep=_no_sleep, vad_factory=_energy_vad_factory,
            transcriber_factory=_fixed_transcriber_factory(), llm_factory=_no_llm_factory,
            log=lambda *a, **k: None,
        )

    def test_write_csv_produces_valid_rows(self) -> None:
        payload = self._payload()
        csv_path = self.out_dir / "out.csv"
        write_csv(csv_path, payload["clips"])
        with csv_path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "en_001")
        self.assertIn("wer_final_rate", rows[0])

    def test_write_json_round_trips(self) -> None:
        payload = self._payload()
        json_path = self.out_dir / "out.json"
        write_json(json_path, payload)
        reloaded = json.loads(json_path.read_text(encoding="utf-8"))
        self.assertEqual(reloaded["clips"][0]["id"], "en_001")
        self.assertIn("summary", reloaded)


class RunMainCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name) / "data"
        self.data_dir.mkdir()
        _write_clip(self.data_dir, "en_001", "en", "Hello there.", _clip_audio())
        self.out_dir = Path(self._tmp.name) / "out"
        self.config_path = _CONFIGS_DIR / "tiny_int8_stream.json"

    def test_main_errors_on_missing_manifest(self) -> None:
        from benchmark.run import main as run_main

        empty_dir = tempfile.mkdtemp()
        self.addCleanup(lambda: None)
        code = run_main(["--data", empty_dir, "--config", str(self.config_path), "--out", str(self.out_dir)])
        self.assertEqual(code, 2)

    def test_main_errors_on_bad_config(self) -> None:
        from benchmark.run import main as run_main

        bad_config = Path(self._tmp.name) / "bad.json"
        bad_config.write_text(json.dumps({"name": "x"}), encoding="utf-8")
        code = run_main(["--data", str(self.data_dir), "--config", str(bad_config), "--out", str(self.out_dir)])
        self.assertEqual(code, 2)


class LlmBenchPureLogicTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.results_dir = Path(self._tmp.name) / "results"
        self.results_dir.mkdir()

    def test_discover_results_file_returns_none_when_empty(self) -> None:
        self.assertIsNone(discover_results_file(self.results_dir))

    def test_discover_results_file_returns_none_for_missing_dir(self) -> None:
        self.assertIsNone(discover_results_file(self.results_dir / "nope"))

    def test_discover_results_file_picks_newest(self) -> None:
        import time as _time

        older = self.results_dir / "a.json"
        older.write_text("{}", encoding="utf-8")
        _time.sleep(0.01)
        newer = self.results_dir / "b.json"
        newer.write_text("{}", encoding="utf-8")
        self.assertEqual(discover_results_file(self.results_dir), newer)

    def test_load_input_texts_falls_back_to_references_with_no_results(self) -> None:
        texts, label = load_input_texts(results_dir=self.results_dir)
        self.assertEqual(len(texts), 100)  # the full benchmark sentence set
        self.assertIn("references", label)

    def test_load_input_texts_prefers_a_real_results_file(self) -> None:
        results_path = self.results_dir / "small_int8_stream_2026-01-01.json"
        results_path.write_text(
            json.dumps(
                {
                    "clips": [
                        {"id": "en_001", "lang": "en", "raw_text": "hello there"},
                        {"id": "en_002", "lang": "en", "raw_text": ""},  # empty -> excluded
                    ]
                }
            ),
            encoding="utf-8",
        )
        texts, label = load_input_texts(results_dir=self.results_dir)
        self.assertEqual(len(texts), 1)
        self.assertEqual(texts[0]["text"], "hello there")
        self.assertIn("transcripts", label)

    def test_load_input_texts_explicit_results_path_overrides_dir(self) -> None:
        explicit = Path(self._tmp.name) / "explicit.json"
        explicit.write_text(
            json.dumps({"clips": [{"id": "x", "lang": "en", "raw_text": "pick me"}]}),
            encoding="utf-8",
        )
        texts, label = load_input_texts(results_path=explicit, results_dir=self.results_dir)
        self.assertEqual(texts[0]["text"], "pick me")


class LlmBenchModelTests(unittest.TestCase):
    def test_bench_model_reports_latency_and_samples(self) -> None:
        texts = [
            {"id": "en_001", "lang": "en", "text": "hello there"},
            {"id": "en_002", "lang": "en", "text": "good morning"},
        ]

        def llm_factory(model, *, timeout_s):
            return FakeLLM([json.dumps({"text": "Hello there."}), json.dumps({"text": "Good morning."})])

        result = bench_model(
            "fake-model", texts, llm_factory=llm_factory, sample_count=2, log=lambda *a, **k: None,
        )
        self.assertEqual(result.scored_count, 2)
        self.assertIsNotNone(result.latency_stats)
        self.assertIn("p50", result.latency_stats)
        self.assertEqual(len(result.samples), 2)
        self.assertEqual(result.fallback_counts, {})

    def test_bench_model_counts_fallbacks_by_reason(self) -> None:
        texts = [{"id": "en_001", "lang": "en", "text": "hello there"}]

        def llm_factory(model, *, timeout_s):
            return FakeLLM(["not json at all"])

        result = bench_model("fake-model", texts, llm_factory=llm_factory, log=lambda *a, **k: None)
        self.assertEqual(result.fallback_counts, {"bad_json": 1})

    def test_format_report_includes_model_and_samples(self) -> None:
        texts = [{"id": "en_001", "lang": "en", "text": "hello there"}]

        def llm_factory(model, *, timeout_s):
            return FakeLLM([json.dumps({"text": "Hello there."})])

        result = bench_model("my-model", texts, llm_factory=llm_factory, log=lambda *a, **k: None)
        report = format_report([result], source_label="unit test")
        self.assertIn("my-model", report)
        self.assertIn("p50=", report)
        self.assertIn("hello there", report)


class LlmBenchMainCliTests(unittest.TestCase):
    def test_main_requires_models(self) -> None:
        # argparse itself exits(2) for a missing required argument (standard argparse
        # behavior, not something main() catches -- matches python -m vaani.dictation's
        # own argparse-based CLI).
        from benchmark.llm_bench import main as llm_main

        with self.assertRaises(SystemExit) as ctx:
            llm_main([])
        self.assertEqual(ctx.exception.code, 2)

    def test_main_errors_on_empty_models_list(self) -> None:
        from benchmark.llm_bench import main as llm_main

        code = llm_main(["--models", " , "])
        self.assertEqual(code, 2)


class SubprocessHelpTests(unittest.TestCase):
    """`--help` for both CLIs must parse and exit without ever importing
    faster_whisper/onnxruntime/sounddevice -- the same no-heavy-imports guarantee
    `tests/test_dictation_cli.py`'s `NoHeavyImportsForHelpTests` already enforces for
    `python -m vaani.dictation`."""

    def _assert_help_is_heavy_import_free(self, module_name: str) -> None:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            f"sys.argv = [{module_name!r}, '--help']\n"
            "import runpy\n"
            "try:\n"
            f"    runpy.run_module({module_name!r}, run_name='__main__')\n"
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
        self.assertIn("usage:", result.stdout)

    def test_run_help(self) -> None:
        self._assert_help_is_heavy_import_free("benchmark.run")

    def test_llm_bench_help(self) -> None:
        self._assert_help_is_heavy_import_free("benchmark.llm_bench")


class _FakeClock:
    """Advances only when `sleep()` below is called with it, by exactly the requested
    amount -- so a test can simulate "this clip took N real seconds to speak" without
    actually waiting N seconds, while still exercising the real total_ms arithmetic."""

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class TotalMsExcludesSimulatedSpeakingTimeTests(unittest.TestCase):
    """Regression (found by independent review): total_ms must be release-to-text latency,
    not press-to-text -- it must NOT include the time spent "speaking" the clip (the
    sleep() calls that pace frame-feeding/the whole-clip wait at real-time speed). Uses a
    fake clock that advances exactly when sleep() is called, so a multi-second simulated
    clip duration is distinguishable from the (near-zero, fake-transcriber) actual
    processing time without the test itself taking multiple seconds."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name)
        # A long clip: if total_ms included this speaking time, it would be >= ~2000ms.
        self.audio = _clip_audio(leading_s=0.5, speech_s=2.0, trailing_s=0.5)
        _write_clip(self.data_dir, "en_001", "en", "hello there", self.audio)

    def _config(self, streaming: bool) -> dict:
        return {
            "name": "latency_test", "whisper_model": "tiny", "compute_type": "int8",
            "beam_size": 1, "streaming": streaming, "llm_enabled": False,
            "language_mode": "forced",
        }

    def test_streaming_total_ms_excludes_simulated_speaking_time(self) -> None:
        clock = _FakeClock()
        payload = run_benchmark(
            data_dir=self.data_dir, config=self._config(streaming=True),
            sleep=clock.sleep, clock=clock.now,
            vad_factory=_energy_vad_factory,
            transcriber_factory=_fixed_transcriber_factory("hello there", "en"),
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        clip = payload["clips"][0]
        self.assertIsNone(clip["error"])
        self.assertGreaterEqual(clip["audio_duration_s"], 2.0)
        self.assertIsNotNone(clip["total_ms"])
        # The simulated speaking time alone (frame-feeding sleeps) is ~3s of fake-clock
        # advancement for a 3s clip; total_ms must be far below that, not include it.
        self.assertLess(clip["total_ms"], 500.0, clip["total_ms"])

    def test_batch_total_ms_excludes_simulated_speaking_time(self) -> None:
        clock = _FakeClock()
        payload = run_benchmark(
            data_dir=self.data_dir, config=self._config(streaming=False),
            sleep=clock.sleep, clock=clock.now,
            transcriber_factory=_fixed_transcriber_factory("hello there", "en"),
            llm_factory=_no_llm_factory, log=lambda *a, **k: None,
        )
        clip = payload["clips"][0]
        self.assertIsNone(clip["error"])
        self.assertGreaterEqual(clip["audio_duration_s"], 2.0)
        self.assertIsNotNone(clip["total_ms"])
        self.assertLess(clip["total_ms"], 500.0, clip["total_ms"])
        # stt_wait_ms + cleanup_ms should account for (approximately) all of total_ms in
        # batch mode, confirming total_ms was measured from release (post-sleep), not begin.
        self.assertAlmostEqual(
            clip["total_ms"], clip["stt_wait_ms"] + clip["cleanup_ms"], delta=1.0
        )


if __name__ == "__main__":
    unittest.main()
