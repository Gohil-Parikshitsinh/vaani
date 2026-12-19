"""Phase 4E: benchmark report.

    python -m benchmark.report benchmark/results/*.json [--update-readme]

Reads one or more `benchmark.run` (4D) results JSON files, builds a markdown table per
config and per language group (WER, CER, latency p50/p95, RTF), and prints it to stdout.
Every number comes straight from the JSON file -- this module recomputes NOTHING that
`benchmark.metrics`/`benchmark.run` already computed, it only formats. With
`--update-readme`, the same markdown additionally replaces the text between
`<!-- BENCHMARK:START -->` and `<!-- BENCHMARK:END -->` in README.md, leaving everything
else in the file byte-for-byte unchanged. With no results available (no files given, or a
glob that matched nothing), `--update-readme` leaves README.md's placeholder text alone --
it never writes an empty table.

Only argparse/glob/json/sys/pathlib load at module import time, so `--help` and argument
validation never touch anything heavy (no faster_whisper/onnxruntime/sounddevice/network).
"""
from __future__ import annotations

import argparse
import glob
import json
import sys
from pathlib import Path
from typing import Any

START_MARKER = "<!-- BENCHMARK:START -->"
END_MARKER = "<!-- BENCHMARK:END -->"
PLACEHOLDER_TEXT = "Not measured yet. See docs/BENCHMARK.md to run the benchmark."

# Order to print language groups in (the groups `benchmark.run._summarize()` actually
# writes are a clip's own `lang` value -- "en"/"hi"/"gu"/"mixed" -- plus "overall"; any
# other group name a future config produces is still shown, appended after these).
_GROUP_ORDER = ["en", "hi", "gu", "mixed", "overall"]
_GROUP_LABELS = {
    "en": "English", "hi": "Hindi", "gu": "Gujarati", "mixed": "Mixed", "overall": "Overall",
}
_GLOB_CHARS = ("*", "?", "[")


# ---------------------------------------------------------------------------
# Input: expand glob strings, load+validate results JSON files.
# ---------------------------------------------------------------------------


def expand_paths(args: list[str]) -> list[str]:
    """Accept both an already shell-expanded list of files and a literal glob string
    (e.g. `benchmark/results/*.json` quoted, or passed through unexpanded because it
    matched nothing). Each argument that names an existing path is kept as-is; anything
    else is run through `glob.glob()`. A glob pattern that matches nothing yields no
    files (not an error -- this is the normal "no results yet" case); a plain, non-glob
    argument that does not exist is a real error (surfaced by `load_results`' caller via
    the `missing` return above being folded into a `ValueError` -- see `main()`)."""
    expanded: list[str] = []
    missing: list[str] = []
    for arg in args:
        if Path(arg).exists():
            expanded.append(arg)
            continue
        matches = sorted(glob.glob(arg))
        if matches:
            expanded.extend(matches)
        elif any(ch in arg for ch in _GLOB_CHARS):
            continue  # a glob with no matches: nothing to report, not an error
        else:
            missing.append(arg)
    if missing:
        raise ValueError(f"no such file(s): {', '.join(missing)}")
    return expanded


def load_results(paths: list[str]) -> list[dict[str, Any]]:
    """Parse each `benchmark.run`-produced results JSON file in `paths` (already
    glob-expanded by `expand_paths`). Raises `ValueError`, naming the path, on a
    missing/unparsable/wrong-shaped file."""
    results = []
    for raw_path in paths:
        path = Path(raw_path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ValueError(f"{path}: cannot read ({exc})") from exc
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: invalid JSON ({exc})") from exc
        if not isinstance(payload, dict) or "config" not in payload or "summary" not in payload:
            raise ValueError(f"{path}: not a benchmark.run results file (missing 'config'/'summary')")
        results.append(payload)
    return results


# ---------------------------------------------------------------------------
# Formatting (pure: dict in, markdown string out).
# ---------------------------------------------------------------------------


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "-"
    if value == float("inf"):
        return "inf"
    return f"{value:.{digits}f}"


def format_config_header(payload: dict[str, Any]) -> str:
    config = payload.get("config", {})
    run = payload.get("run", {})
    bits = [
        f"model=`{config.get('whisper_model', '?')}`",
        f"compute_type=`{config.get('compute_type', '?')}`",
        f"beam_size={config.get('beam_size', '?')}",
        "streaming" if config.get("streaming") else "batch",
        "llm on" if config.get("llm_enabled") else "llm off",
        f"language_mode={config.get('language_mode', '?')}",
    ]
    title = f"### {config.get('name', '?')}"
    date = run.get("date")
    if date:
        title += f" ({date})"
    return title + "\n\n" + ", ".join(bits)


def format_config_table(payload: dict[str, Any]) -> str:
    """One markdown table row per language group present in the results' `summary`,
    pulling WER/CER (final/cleaned text), latency p50/p95 (`total_ms`, the full
    release-to-text latency `benchmark.run` records) and RTF straight out of the JSON."""
    summary = payload.get("summary", {})
    ordered_groups = [g for g in _GROUP_ORDER if g in summary]
    ordered_groups += [g for g in summary if g not in _GROUP_ORDER]

    rows = [
        "| Language | Clips scored | WER | CER | Latency p50 (ms) | Latency p95 (ms) | RTF |",
        "|---|---|---|---|---|---|---|",
    ]
    for group in ordered_groups:
        entry = summary[group]
        clip_count = entry.get("clip_count", 0)
        scored = entry.get("scored_clip_count", 0)
        wer = entry.get("wer_final", {}).get("rate")
        cer = entry.get("cer_final", {}).get("rate")
        total_ms = entry.get("total_ms")
        p50 = total_ms.get("p50") if total_ms else None
        p95 = total_ms.get("p95") if total_ms else None
        rtf = entry.get("rtf")
        label = _GROUP_LABELS.get(group, group)
        rows.append(
            f"| {label} | {scored}/{clip_count} | {_fmt(wer)} | {_fmt(cer)} | "
            f"{_fmt(p50, 1)} | {_fmt(p95, 1)} | {_fmt(rtf)} |"
        )
    return "\n".join(rows)


def format_report(results: list[dict[str, Any]]) -> str:
    """The full report: one header + table per results file, in the order given. Empty
    `results` returns the exact placeholder text (never an empty table)."""
    if not results:
        return PLACEHOLDER_TEXT
    sections = []
    for payload in results:
        sections.append(format_config_header(payload))
        sections.append("")
        sections.append(format_config_table(payload))
        sections.append("")
    return "\n".join(sections).rstrip("\n") + "\n"


# ---------------------------------------------------------------------------
# README.md in-place update.
# ---------------------------------------------------------------------------


def update_readme(readme_path: Path, markdown: str) -> None:
    """Replace only the text between `START_MARKER` and `END_MARKER` in `readme_path`
    with `markdown`, preserving every other byte of the file. Raises `ValueError` if the
    markers are missing or out of order."""
    text = readme_path.read_text(encoding="utf-8")
    start = text.find(START_MARKER)
    end = text.find(END_MARKER)
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"{readme_path}: BENCHMARK markers not found (or out of order)")
    start_of_content = start + len(START_MARKER)
    new_text = text[:start_of_content] + "\n" + markdown.rstrip("\n") + "\n" + text[end:]
    readme_path.write_text(new_text, encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m benchmark.report",
        description=(
            "Build a markdown WER/CER/latency/RTF table per config and language group "
            "from benchmark.run results JSON files -- every number is read straight from "
            "the file, never recomputed. Prints to stdout; --update-readme also writes "
            "it into README.md's Benchmark section."
        ),
    )
    parser.add_argument(
        "results", nargs="*",
        help="benchmark/results/*.json file(s) from benchmark.run (shell-expanded, or a literal glob string).",
    )
    parser.add_argument(
        "--update-readme", action="store_true",
        help="Also write the report into README.md between the BENCHMARK markers (no-op if there are no results).",
    )
    parser.add_argument("--readme", default="README.md", help="Path to README.md (default: README.md).")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        paths = expand_paths(args.results)
        results = load_results(paths)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    markdown = format_report(results)
    print(markdown)

    if args.update_readme:
        if not results:
            print("no results yet; README.md's placeholder text was left untouched", file=sys.stderr)
            return 0
        try:
            update_readme(Path(args.readme), markdown)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"updated {args.readme}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
