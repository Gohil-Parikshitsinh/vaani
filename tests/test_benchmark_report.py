"""Tests for benchmark.report (4E report + docs).

Fixtures are hand-constructed results dicts matching `benchmark.run`'s real JSON shape
(see benchmark/run.py's `run_benchmark()`/`_summarize_group()`), written to a tests-local
temporary directory -- never under `benchmark/results/`, and never produced by a real
run. No model/network/microphone is touched anywhere in this file.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from benchmark.report import (
    END_MARKER,
    PLACEHOLDER_TEXT,
    START_MARKER,
    expand_paths,
    format_config_header,
    format_config_table,
    format_report,
    load_results,
    main,
    update_readme,
)

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)


def _edit_result(*, substitutions=0, deletions=0, insertions=0, ref_length=10):
    errors = substitutions + deletions + insertions
    rate = 0.0 if ref_length == 0 else errors / ref_length
    return {
        "substitutions": substitutions, "deletions": deletions, "insertions": insertions,
        "ref_length": ref_length, "rate": rate,
    }


def _group_entry(*, clip_count, scored, wer_rate_args, cer_rate_args, p50, p95, max_, rtf):
    return {
        "clip_count": clip_count,
        "scored_clip_count": scored,
        "wer_raw": _edit_result(**wer_rate_args),
        "cer_raw": _edit_result(**cer_rate_args),
        "wer_final": _edit_result(**wer_rate_args),
        "cer_final": _edit_result(**cer_rate_args),
        "stt_wait_ms": {"p50": p50 * 0.8, "p90": p50 * 0.85, "p95": p95 * 0.9, "max": max_ * 0.9},
        "total_ms": {"p50": p50, "p90": (p50 + p95) / 2, "p95": p95, "max": max_},
        "rtf": rtf,
    }


def _small_payload() -> dict:
    return {
        "config": {
            "name": "small_int8_stream", "whisper_model": "small", "compute_type": "int8",
            "beam_size": 1, "streaming": True, "llm_enabled": False, "language_mode": "forced",
        },
        "run": {
            "date": "2026-01-02", "data_dir": "benchmark/data", "speed": 1.0, "limit": None,
            "clip_count": 4, "error_count": 0,
        },
        "clips": [],
        "summary": {
            "en": _group_entry(
                clip_count=2, scored=2, wer_rate_args={"substitutions": 1, "ref_length": 10},
                cer_rate_args={"substitutions": 2, "ref_length": 50}, p50=120.0, p95=160.0, max_=200.0, rtf=0.35,
            ),
            "hi": _group_entry(
                clip_count=2, scored=1, wer_rate_args={"substitutions": 2, "ref_length": 8},
                cer_rate_args={"substitutions": 3, "ref_length": 40}, p50=300.0, p95=340.0, max_=400.0, rtf=0.55,
            ),
            "overall": _group_entry(
                clip_count=4, scored=3, wer_rate_args={"substitutions": 3, "ref_length": 18},
                cer_rate_args={"substitutions": 5, "ref_length": 90}, p50=200.0, p95=300.0, max_=400.0, rtf=0.42,
            ),
        },
    }


def _batch_payload() -> dict:
    payload = _small_payload()
    payload["config"] = {
        "name": "small_int8_batch", "whisper_model": "small", "compute_type": "int8",
        "beam_size": 1, "streaming": False, "llm_enabled": False, "language_mode": "forced",
    }
    payload["run"]["date"] = "2026-01-03"
    return payload


class FormatConfigHeaderTests(unittest.TestCase):
    def test_header_has_name_date_and_config_bits(self) -> None:
        header = format_config_header(_small_payload())
        self.assertIn("### small_int8_stream (2026-01-02)", header)
        self.assertIn("model=`small`", header)
        self.assertIn("compute_type=`int8`", header)
        self.assertIn("beam_size=1", header)
        self.assertIn("streaming", header)
        self.assertIn("llm off", header)
        self.assertIn("language_mode=forced", header)

    def test_batch_and_llm_on_are_labeled(self) -> None:
        payload = _batch_payload()
        payload["config"]["llm_enabled"] = True
        header = format_config_header(payload)
        self.assertIn("batch", header)
        self.assertIn("llm on", header)
        self.assertNotIn("streaming", header)


class FormatConfigTableTests(unittest.TestCase):
    def test_table_rows_pull_straight_from_json_no_recompute(self) -> None:
        table = format_config_table(_small_payload())
        lines = table.splitlines()
        self.assertEqual(lines[0], "| Language | Clips scored | WER | CER | Latency p50 (ms) | Latency p95 (ms) | RTF |")
        # en: wer rate = 1/10 = 0.100, cer rate = 2/50 = 0.040, scored 2/2
        en_row = next(line for line in lines if line.startswith("| English"))
        self.assertIn("| English | 2/2 | 0.100 | 0.040 | 120.0 | 160.0 | 0.350 |", en_row)
        # hi: wer rate = 2/8 = 0.250, cer rate = 3/40 = 0.075, scored 1/2
        hi_row = next(line for line in lines if line.startswith("| Hindi"))
        self.assertIn("| Hindi | 1/2 | 0.250 | 0.075 | 300.0 | 340.0 | 0.550 |", hi_row)
        overall_row = next(line for line in lines if line.startswith("| Overall"))
        self.assertIn("3/4", overall_row)

    def test_group_order_is_en_hi_gu_mixed_overall(self) -> None:
        table = format_config_table(_small_payload())
        labels = [line.split("|")[1].strip() for line in table.splitlines()[2:]]
        self.assertEqual(labels, ["English", "Hindi", "Overall"])

    def test_unscored_group_prints_dashes_not_a_crash(self) -> None:
        payload = _small_payload()
        payload["summary"]["gu"] = {"clip_count": 2, "scored_clip_count": 0}
        table = format_config_table(payload)
        gu_row = next(line for line in table.splitlines() if line.startswith("| Gujarati"))
        self.assertEqual(gu_row, "| Gujarati | 0/2 | - | - | - | - | - |")


class FormatReportTests(unittest.TestCase):
    def test_empty_results_is_exact_placeholder(self) -> None:
        self.assertEqual(format_report([]), PLACEHOLDER_TEXT)

    def test_multiple_configs_each_get_a_section(self) -> None:
        report = format_report([_small_payload(), _batch_payload()])
        self.assertIn("### small_int8_stream (2026-01-02)", report)
        self.assertIn("### small_int8_batch (2026-01-03)", report)
        # two full tables, each with its own header row
        self.assertEqual(report.count("| Language | Clips scored"), 2)


class LoadResultsAndExpandPathsTests(unittest.TestCase):
    def test_load_results_round_trips_a_written_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "small_int8_stream_2026-01-02.json"
            path.write_text(json.dumps(_small_payload()), encoding="utf-8")
            [loaded] = load_results([str(path)])
            self.assertEqual(loaded["config"]["name"], "small_int8_stream")

    def test_load_results_rejects_malformed_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_results([str(path)])

    def test_load_results_rejects_wrong_shape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wrong.json"
            path.write_text(json.dumps({"foo": "bar"}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_results([str(path)])

    def test_expand_paths_keeps_already_existing_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.json"
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(expand_paths([str(path)]), [str(path)])

    def test_expand_paths_expands_a_literal_glob_string(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a_2026-01-01.json").write_text("{}", encoding="utf-8")
            (Path(tmp) / "b_2026-01-02.json").write_text("{}", encoding="utf-8")
            (Path(tmp) / "c.csv").write_text("", encoding="utf-8")
            pattern = str(Path(tmp) / "*.json")
            self.assertEqual(expand_paths([pattern]), sorted(glob_result(tmp)))

    def test_expand_paths_glob_with_no_matches_is_empty_not_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pattern = str(Path(tmp) / "*.json")
            self.assertEqual(expand_paths([pattern]), [])

    def test_expand_paths_missing_literal_file_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            expand_paths(["/no/such/file/at/all.json"])


def glob_result(tmp: str) -> list[str]:
    return [str(Path(tmp) / "a_2026-01-01.json"), str(Path(tmp) / "b_2026-01-02.json")]


class UpdateReadmeTests(unittest.TestCase):
    _SAMPLE_README = (
        "# Vaani\n\nSome intro text.\n\n## Benchmark\n\nSome lead-in.\n\n"
        f"{START_MARKER}\n{PLACEHOLDER_TEXT}\n{END_MARKER}\n\n"
        "## Configuration\n\nMore stuff after, untouched.\n"
    )

    def test_update_readme_replaces_only_the_marked_span(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme_path = Path(tmp) / "README.md"
            readme_path.write_text(self._SAMPLE_README, encoding="utf-8")

            markdown = format_report([_small_payload()])
            update_readme(readme_path, markdown)
            new_text = readme_path.read_text(encoding="utf-8")

            before, _, rest = self._SAMPLE_README.partition(START_MARKER)
            _, _, after = self._SAMPLE_README.partition(END_MARKER)
            self.assertTrue(new_text.startswith(before + START_MARKER))
            self.assertTrue(new_text.endswith(END_MARKER + after))
            self.assertIn("small_int8_stream", new_text)
            self.assertNotIn(PLACEHOLDER_TEXT, new_text)
            # everything outside the span is byte-for-byte identical
            self.assertEqual(new_text[: len(before)], before)
            self.assertEqual(new_text[-len(after) :] if after else "", after)

    def test_update_readme_raises_if_markers_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme_path = Path(tmp) / "README.md"
            readme_path.write_text("# No markers here\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                update_readme(readme_path, "some table")


class MainCliTests(unittest.TestCase):
    def _write(self, tmp: str, name: str, payload: dict) -> str:
        path = Path(tmp) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return str(path)

    def test_main_prints_report_for_given_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(tmp, "r.json", _small_payload())
            import io
            import contextlib

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = main([path])
            self.assertEqual(rc, 0)
            self.assertIn("small_int8_stream", buf.getvalue())

    def test_main_no_results_prints_placeholder_and_returns_zero(self) -> None:
        import io
        import contextlib

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([])
        self.assertEqual(rc, 0)
        self.assertEqual(buf.getvalue().strip(), PLACEHOLDER_TEXT)

    def test_main_update_readme_with_no_results_leaves_placeholder_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme_path = Path(tmp) / "README.md"
            readme_path.write_text(UpdateReadmeTests._SAMPLE_README, encoding="utf-8")
            rc = main(["--update-readme", "--readme", str(readme_path)])
            self.assertEqual(rc, 0)
            self.assertEqual(readme_path.read_text(encoding="utf-8"), UpdateReadmeTests._SAMPLE_README)

    def test_main_update_readme_with_results_writes_table(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            readme_path = Path(tmp) / "README.md"
            readme_path.write_text(UpdateReadmeTests._SAMPLE_README, encoding="utf-8")
            result_path = self._write(tmp, "r.json", _small_payload())
            rc = main(["--update-readme", "--readme", str(readme_path), result_path])
            self.assertEqual(rc, 0)
            new_text = readme_path.read_text(encoding="utf-8")
            self.assertIn("small_int8_stream", new_text)
            self.assertIn("## Configuration", new_text)  # content after the span survives

    def test_main_reports_error_for_bad_path(self) -> None:
        import io
        import contextlib

        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = main(["/no/such/file.json"])
        self.assertEqual(rc, 2)
        self.assertIn("no such file", buf.getvalue())


class SubprocessHelpTests(unittest.TestCase):
    """`--help` must parse and exit without importing faster_whisper/onnxruntime/
    sounddevice -- same guarantee as benchmark.run's/benchmark.llm_bench's own
    `SubprocessHelpTests` (tests/test_benchmark_run.py)."""

    def test_help_is_heavy_import_free(self) -> None:
        script = (
            "import sys\n"
            f"sys.path.insert(0, {_REPO_ROOT!r})\n"
            "sys.argv = ['benchmark.report', '--help']\n"
            "import runpy\n"
            "try:\n"
            "    runpy.run_module('benchmark.report', run_name='__main__')\n"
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


if __name__ == "__main__":
    unittest.main()
