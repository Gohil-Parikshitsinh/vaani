"""Phase 4D: LLM post-processor benchmark (owner-run, needs a real local Ollama server).

    python -m benchmark.llm_bench --models llama3.2:1b,llama3.2:3b,qwen2.5:1.5b [--timeout 30]

For each `--models` entry, runs `vaani.dictation.postprocess.PostProcessor` (the real
rule cleaner, then the real LLM call against a local Ollama server) over a batch of input
texts, and reports median/p90 latency (`benchmark.metrics.latency_stats`), a fallback
count by reason, and a few sample outputs -- so the owner can pick the LLM default from
real numbers, never a guess.

Input texts: real transcripts from the most recently written `benchmark.run` results JSON
under `--results-dir` (default `benchmark/results`), if one exists (its clips' `raw_text`
fields, paired with each clip's `lang`) -- or, if none is found (or `--results` is given
and doesn't exist, or every clip in it has an empty `raw_text`), the benchmark sentence
set's own reference texts (`benchmark.load_sentences()`), as a documented fallback. Either
way the text is run through the SAME `PostProcessor.process()` call `benchmark.run` itself
uses (which always rule-cleans first, via `vaani.dictation.cleaner.clean`, before any LLM
call) -- "the rule-cleaned references" in the part file's own words.

This script, like `tests/live_postprocess.py`, is REAL-OLLAMA-dependent: it is never run by
CI or by this project's own automated test suite. `tests/test_benchmark_run.py` only
exercises its pure argument-parsing/text-selection/aggregation/reporting logic, with
`tests.fakes.FakeLLM` standing in for a real model -- exactly the pattern
`tests/test_dictation_postprocess.py` already uses for `PostProcessor` itself.

Only argparse/json/dataclasses/time/pathlib/glob (and `benchmark`/`vaani.dictation.config`,
themselves free of heavy imports) load at module import time, so `--help` never touches
the network -- `_default_llm_factory` (real `OllamaLLM`) is only constructed once a real
run starts, after arguments parse.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

from benchmark import load_sentences, metrics
from vaani.dictation.config import DictationConfig

_DEFAULT_RESULTS_DIR = "benchmark/results"
_DEFAULT_TIMEOUT_S = 30.0
_DEFAULT_SAMPLE_COUNT = 3

LLMFactory = Callable[[str], Any]


# ---------------------------------------------------------------------------
# Input text selection (pure, given a filesystem path).
# ---------------------------------------------------------------------------


def discover_results_file(results_dir: str | Path) -> Path | None:
    """The most recently modified `benchmark/results/*.json` file, or None if the
    directory doesn't exist or has none."""
    path = Path(results_dir)
    if not path.is_dir():
        return None
    candidates = sorted(path.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def _texts_from_results_file(path: Path) -> list[dict[str, str]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    clips = payload.get("clips", [])
    texts = []
    for clip in clips:
        raw_text = clip.get("raw_text")
        if isinstance(raw_text, str) and raw_text.strip():
            texts.append({"id": clip["id"], "lang": clip.get("lang"), "text": raw_text})
    return texts


def load_input_texts(
    *,
    results_path: str | Path | None = None,
    results_dir: str | Path = _DEFAULT_RESULTS_DIR,
    sentences_path: str | Path | None = None,
) -> tuple[list[dict[str, str]], str]:
    """Return `(texts, source_label)`. `texts` is a list of `{"id", "lang", "text"}`.
    Prefers real transcripts from a `benchmark.run` results JSON (an explicit
    `results_path`, else the newest file in `results_dir`); falls back to the benchmark
    sentence set's own reference texts if no results file is found/usable."""
    candidate = Path(results_path) if results_path is not None else discover_results_file(results_dir)
    if candidate is not None and candidate.exists():
        texts = _texts_from_results_file(candidate)
        if texts:
            return texts, f"transcripts from {candidate}"
    sentences = load_sentences(sentences_path)
    return (
        [{"id": s["id"], "lang": s["lang"], "text": s["text"]} for s in sentences],
        "benchmark sentence references (no usable results file found)",
    )


# ---------------------------------------------------------------------------
# Per-model benchmark.
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ModelBenchResult:
    model: str
    text_count: int
    scored_count: int
    latency_stats: dict[str, float] | None
    fallback_counts: dict[str, int]
    samples: list[dict[str, Any]]
    errors: list[str]

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _default_llm_factory(model: str, *, timeout_s: float):
    from vaani.dictation.ollama_client import OllamaLLM

    return OllamaLLM(model)


def bench_model(
    model: str,
    texts: list[dict[str, str]],
    *,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
    sample_count: int = _DEFAULT_SAMPLE_COUNT,
    llm_factory: LLMFactory = _default_llm_factory,
    clock: Callable[[], float] = time.perf_counter,
    log: Callable[..., None] = print,
) -> ModelBenchResult:
    """Run `PostProcessor.process()` (real rule cleaner + the given model's LLM call)
    over every entry of `texts`, in order, and summarize latency/fallbacks/samples."""
    from vaani.dictation.postprocess import PostProcessor

    # llm_min_words=0: this benchmark's whole point is measuring `model`'s real LLM-call
    # latency/fallback rate over every entry of `texts` (see the module docstring), so a
    # short entry must never be silently skipped by 7A's length-based LLM skip the way a
    # real dictation session would skip it -- that would under-report `samples`/
    # `fallback_counts` relative to `len(texts)` and bias the latency stats toward longer
    # entries only.
    config = DictationConfig(llm_enabled=True, llm_model=model, llm_timeout_s=timeout_s, llm_min_words=0)
    llm = llm_factory(model, timeout_s=timeout_s)
    postprocessor = PostProcessor(llm, config=config)

    latencies: list[float] = []
    fallback_counts: dict[str, int] = {}
    samples: list[dict[str, Any]] = []
    errors: list[str] = []
    for entry in texts:
        language = entry.get("lang") if entry.get("lang") in ("en", "hi", "gu") else None
        try:
            t0 = clock()
            outcome = postprocessor.process(entry["text"], language=language, profile="neutral")
            elapsed_ms = (clock() - t0) * 1000.0
        except Exception as exc:  # a real network client can still raise unexpectedly
            errors.append(f"{entry['id']}: {type(exc).__name__}: {exc}")
            log(f"  {model} / {entry['id']}: ERROR ({type(exc).__name__}: {exc})")
            continue

        latency_ms = outcome.llm_ms if outcome.llm_ms is not None else elapsed_ms
        latencies.append(latency_ms)
        if outcome.fallback_reason:
            fallback_counts[outcome.fallback_reason] = fallback_counts.get(outcome.fallback_reason, 0) + 1
        if len(samples) < sample_count:
            samples.append(
                {
                    "id": entry["id"],
                    "input": entry["text"],
                    "output": outcome.text,
                    "path": outcome.path.value,
                    "fallback_reason": outcome.fallback_reason,
                }
            )
        log(f"  {model} / {entry['id']}: {latency_ms:.0f}ms path={outcome.path.value}")

    stats = dataclasses.asdict(metrics.latency_stats(latencies)) if latencies else None
    return ModelBenchResult(
        model=model, text_count=len(texts), scored_count=len(latencies),
        latency_stats=stats, fallback_counts=fallback_counts, samples=samples, errors=errors,
    )


# ---------------------------------------------------------------------------
# Reporting.
# ---------------------------------------------------------------------------


def format_report(results: list[ModelBenchResult], *, source_label: str) -> str:
    lines = [f"Input texts: {source_label}"]
    for result in results:
        lines.append("")
        lines.append(f"== {result.model} ==")
        lines.append(f"  scored {result.scored_count}/{result.text_count} text(s)")
        if result.latency_stats is not None:
            s = result.latency_stats
            lines.append(
                f"  llm latency (ms): p50={s['p50']:.0f} p90={s['p90']:.0f} "
                f"p95={s['p95']:.0f} max={s['max']:.0f}"
            )
        else:
            lines.append("  llm latency (ms): no scored calls")
        if result.fallback_counts:
            parts = ", ".join(f"{reason}={count}" for reason, count in sorted(result.fallback_counts.items()))
            lines.append(f"  fallbacks: {parts}")
        else:
            lines.append("  fallbacks: none")
        if result.errors:
            lines.append(f"  errors: {len(result.errors)} (see JSON output for detail)")
        for sample in result.samples:
            lines.append(f"  sample [{sample['id']}] ({sample['path']}):")
            lines.append(f"    in:  {sample['input']}")
            lines.append(f"    out: {sample['output']}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m benchmark.llm_bench",
        description=(
            "Benchmark vaani.dictation.postprocess.PostProcessor's LLM stage against one "
            "or more local Ollama models: median/p90 latency, fallback counts, samples. "
            "Needs a real Ollama server; never run by CI."
        ),
    )
    parser.add_argument(
        "--models", required=True,
        help="Comma-separated Ollama model names, e.g. llama3.2:1b,llama3.2:3b,qwen2.5:1.5b",
    )
    parser.add_argument("--timeout", type=float, default=_DEFAULT_TIMEOUT_S, help="LLM call budget in seconds (default 30).")
    parser.add_argument("--samples", type=int, default=_DEFAULT_SAMPLE_COUNT, help="Sample outputs to print per model.")
    parser.add_argument("--limit", type=int, default=None, help="Only run the first N input texts per model.")
    parser.add_argument("--results", default=None, help="Explicit benchmark.run results JSON to pull transcripts from.")
    parser.add_argument(
        "--results-dir", default=_DEFAULT_RESULTS_DIR,
        help="Directory to auto-discover the newest benchmark.run results JSON in (default: benchmark/results).",
    )
    parser.add_argument("--sentences", default=None, help="Override path to sentences.jsonl (default: benchmark's own).")
    parser.add_argument("--json-out", default=None, help="Optional path to also write the full report as JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if not models:
        print("error: --models must name at least one model", file=sys.stderr)
        return 2

    try:
        texts, source_label = load_input_texts(
            results_path=args.results, results_dir=args.results_dir, sentences_path=args.sentences,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.limit is not None:
        texts = texts[: args.limit]
    if not texts:
        print("error: no input texts available to benchmark", file=sys.stderr)
        return 2

    print(f"benchmarking {len(models)} model(s) over {len(texts)} text(s) ({source_label})")
    results = [
        bench_model(model, texts, timeout_s=args.timeout, sample_count=args.samples)
        for model in models
    ]

    print()
    print(format_report(results, source_label=source_label))

    if args.json_out:
        payload = {
            "source_label": source_label,
            "text_count": len(texts),
            "timeout_s": args.timeout,
            "models": [r.to_dict() for r in results],
        }
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nwrote {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
