"""Phase 4D: benchmark runner.

    python -m benchmark.run --data benchmark/data --config benchmark/configs/small_int8_stream.json \\
        [--limit N] [--speed FACTOR] [--out benchmark/results]

For every clip listed in `<data>/manifest.jsonl` (written by `benchmark.record`, 4B), this
feeds the clip's real audio through the REAL dictation pipeline (faster-whisper via
`vaani.dictation.whisper_backend.WhisperTranscriber`, the rule cleaner and
`vaani.dictation.postprocess.PostProcessor`'s LLM stage, `vaani.dictation.pipeline
.DictationSession` for the live VAD/segmenter path) exactly as the config says, scores the
raw and final (cleaned) transcript against the clip's reference with `benchmark.metrics`,
and writes a per-clip CSV and a per-clip + per-language-group-summary JSON file under
`benchmark/results/`. No WER/latency number here is ever invented -- everything comes
from actually running a clip through the pipeline named in the config.

Only argparse/json/csv/dataclasses/time/pathlib (and `benchmark`/`vaani.dictation.config`
/`vaani.dictation.types`, themselves free of heavy imports) are imported at module level,
so `--help` and config/argument validation never load faster_whisper/onnxruntime/Ollama --
those come from the lazy `_default_transcriber_factory`/`_default_llm_factory`/
`_default_vad_factory` below, called only once a real run actually starts (after a config
has parsed).

CONFIG JSON SCHEMA (see benchmark/configs/*.json; `small_int8_llm.json`'s own header
comment mirrors this), one JSON object per file:
    {
      "name": "small_int8_stream",     # should match the file's stem; used in output filenames
      "whisper_model": "small",        # faster-whisper model size: tiny|base|small|medium|...
      "compute_type": "int8",          # faster-whisper compute_type: int8|int8_float32|float32|...
      "beam_size": 1,                  # DictationConfig.beam_size / WhisperTranscriber beam_size
      "streaming": true,               # true: live VAD + segmenter + StreamingTranscriber, via
                                        #   DictationSession -- the same path python -m vaani
                                        #   dictate uses. false ("batch"): one whole-clip
                                        #   WhisperTranscriber.transcribe() call, bypassing
                                        #   DictationSession's live segmenting entirely -- see
                                        #   docs/DECISIONS.md ("P4D: batch mode implementation")
                                        #   for why and how this is the cleanest reading of
                                        #   "batch" given DictationSession's actual API.
      "llm_enabled": false,            # run vaani.dictation.postprocess.PostProcessor's LLM
                                        #   stage (OllamaLLM) after the rule cleaner; false runs
                                        #   the rule cleaner only (PostProcessor(None, ...))
      "llm_model": "llama3.2:3b",      # optional, only read when llm_enabled is true
      "language_mode": "forced"        # "forced": pass the clip's own manifest `lang` to
                                        #   Whisper (en/hi/gu); a "mixed" clip has no single
                                        #   language to force, so it falls back to auto-detect
                                        #   (language=None) -- see docs/DECISIONS.md ("P4D:
                                        #   forced language mode for mixed clips").
                                        # "auto": always language=None (Whisper auto-detects).
    }
Required keys: name, whisper_model, compute_type, beam_size, streaming, llm_enabled,
language_mode. `llm_model` is optional (falls back to DictationConfig's own default,
"llama3.2:3b", when llm_enabled is true and llm_model is omitted).

Why `DictationSession` is built directly here, not via `vaani.dictation.pipeline
.build_session()`: `build_session()` hardcodes `compute_type="int8"` on the
`WhisperTranscriber` it constructs -- its own `whisper_model` parameter only controls the
model *size* (e.g. "small" vs "tiny"); `DictationConfig` itself has no whisper
model/compute-type field at all, only `beam_size`. So there is no way to ask
`build_session()` for a float32 transcriber for the quantization-comparison config. This
module reproduces `build_session()`'s own VAD-selection/LLM-availability logic (see
`_default_vad_factory`/`_default_llm_factory` below) but builds the `WhisperTranscriber`
itself with the config's own `compute_type`, and never touches the owner's on-disk
dictionary (`dictionary=None` throughout -- a benchmark run must not teach/pollute the
real dictionary with benchmark sentences).
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime as _dt
import json
import sys
import time
from pathlib import Path
from typing import Any, Callable

from benchmark import metrics
from benchmark.record import read_manifest_entries
from vaani.dictation.config import DictationConfig
from vaani.dictation.types import FRAME_MS, SAMPLE_RATE, frames_from_audio

_REQUIRED_CONFIG_KEYS = (
    "name",
    "whisper_model",
    "compute_type",
    "beam_size",
    "streaming",
    "llm_enabled",
    "language_mode",
)
_VALID_LANGUAGE_MODES = ("forced", "auto")
_DEFAULT_LLM_MODEL = "llama3.2:3b"

Factory = Callable[[dict], Any]


# ---------------------------------------------------------------------------
# Config loading/validation (pure).
# ---------------------------------------------------------------------------


def load_config(path: str | Path) -> dict[str, Any]:
    """Parse and validate one `benchmark/configs/*.json` file. Raises ValueError with a
    clear message on a missing/malformed required field -- this is the one place that
    checks the schema documented in this module's docstring."""
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"{file_path}: cannot read config ({exc})") from exc
    try:
        config = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{file_path}: invalid JSON ({exc})") from exc
    if not isinstance(config, dict):
        raise ValueError(f"{file_path}: config must be a JSON object, got {type(config).__name__}")

    missing = [key for key in _REQUIRED_CONFIG_KEYS if key not in config]
    if missing:
        raise ValueError(f"{file_path}: missing required key(s): {missing}")

    if not isinstance(config["name"], str) or not config["name"]:
        raise ValueError(f"{file_path}: 'name' must be a non-empty string")
    if not isinstance(config["whisper_model"], str) or not config["whisper_model"]:
        raise ValueError(f"{file_path}: 'whisper_model' must be a non-empty string")
    if not isinstance(config["compute_type"], str) or not config["compute_type"]:
        raise ValueError(f"{file_path}: 'compute_type' must be a non-empty string")
    beam_size = config["beam_size"]
    if not isinstance(beam_size, int) or isinstance(beam_size, bool) or beam_size <= 0:
        raise ValueError(f"{file_path}: 'beam_size' must be a positive int")
    if not isinstance(config["streaming"], bool):
        raise ValueError(f"{file_path}: 'streaming' must be a bool")
    if not isinstance(config["llm_enabled"], bool):
        raise ValueError(f"{file_path}: 'llm_enabled' must be a bool")
    if config["language_mode"] not in _VALID_LANGUAGE_MODES:
        raise ValueError(
            f"{file_path}: 'language_mode' must be one of {_VALID_LANGUAGE_MODES}, "
            f"got {config['language_mode']!r}"
        )
    llm_model = config.get("llm_model")
    if llm_model is not None and (not isinstance(llm_model, str) or not llm_model):
        raise ValueError(f"{file_path}: 'llm_model', if given, must be a non-empty string")

    return config


def _language_for_clip(language_mode: str, clip_lang: str) -> str | None:
    """Map a config's `language_mode` + a clip's manifest `lang` to the language passed
    to `begin()`/`transcribe()`. "mixed" clips have no single language to force (see the
    module docstring), so "forced" also falls back to auto-detect for them."""
    if language_mode == "auto":
        return None
    if clip_lang in ("en", "hi", "gu"):
        return clip_lang
    return None


# ---------------------------------------------------------------------------
# Default (real) component factories -- only imported/constructed once a run starts.
# ---------------------------------------------------------------------------


def _default_vad_factory(config: dict[str, Any]):
    from vaani.dictation.vad import EnergyVAD, SileroVAD

    try:
        return SileroVAD()
    except Exception:
        return EnergyVAD()


def _default_transcriber_factory(config: dict[str, Any]):
    from vaani.dictation.whisper_backend import WhisperTranscriber

    return WhisperTranscriber(
        config["whisper_model"],
        compute_type=config["compute_type"],
        device="cpu",
        beam_size=config["beam_size"],
    )


def _default_llm_factory(config: dict[str, Any]):
    if not config["llm_enabled"]:
        return None
    from vaani.dictation.ollama_client import OllamaLLM

    llm = OllamaLLM(config.get("llm_model") or _DEFAULT_LLM_MODEL)
    return llm if llm.available() else None


def _build_dictation_config(config: dict[str, Any]) -> DictationConfig:
    kwargs: dict[str, Any] = {"beam_size": config["beam_size"], "llm_enabled": config["llm_enabled"]}
    if config.get("llm_model"):
        kwargs["llm_model"] = config["llm_model"]
    return DictationConfig(**kwargs)


# ---------------------------------------------------------------------------
# Scoring helpers: keep full EditResult components (not just the rate), so the
# per-language-group summary can aggregate sum-of-errors/sum-of-ref-length, never a
# mean of per-clip rates (see docs/DECISIONS.md's P4C entries and this module's own
# `_summarize_group`).
# ---------------------------------------------------------------------------


def _edit_result_dict(result: metrics.EditResult) -> dict[str, float]:
    return {
        "substitutions": result.substitutions,
        "deletions": result.deletions,
        "insertions": result.insertions,
        "ref_length": result.ref_length,
        "rate": result.rate,
    }


def _edit_result_from_dict(data: dict[str, float]) -> metrics.EditResult:
    return metrics.EditResult(
        substitutions=int(data["substitutions"]),
        deletions=int(data["deletions"]),
        insertions=int(data["insertions"]),
        ref_length=int(data["ref_length"]),
    )


def _score(reference: str, raw_text: str, final_text: str) -> dict[str, dict[str, float]]:
    """WER/CER for both raw and final text, against `reference`. `benchmark.metrics.wer`/
    `cer` take raw (un-normalized) text and normalize internally -- never pre-normalize
    here (see docs/OVERNIGHT_LOG.md's P4C risk note)."""
    return {
        "wer_raw": _edit_result_dict(metrics.wer(reference, raw_text)),
        "cer_raw": _edit_result_dict(metrics.cer(reference, raw_text)),
        "wer_final": _edit_result_dict(metrics.wer(reference, final_text)),
        "cer_final": _edit_result_dict(metrics.cer(reference, final_text)),
    }


_EMPTY_SCORE = {
    "wer_raw": None, "cer_raw": None, "wer_final": None, "cer_final": None,
}


# ---------------------------------------------------------------------------
# Per-clip run (streaming and batch).
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ClipResult:
    id: str
    lang: str
    reference: str
    language_mode: str
    language_used: str | None
    streaming: bool
    audio_duration_s: float
    speed: float
    raw_text: str
    final_text: str
    path: str
    fallback_reason: str | None
    stt_wait_ms: float | None
    total_stt_ms: float | None
    cleanup_ms: float | None
    llm_ms: float | None
    total_ms: float | None
    rtf: float | None
    wer_raw: dict[str, float] | None
    cer_raw: dict[str, float] | None
    wer_final: dict[str, float] | None
    cer_final: dict[str, float] | None
    error: str | None

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    def to_csv_row(self) -> dict[str, Any]:
        row = {
            k: v for k, v in self.to_dict().items()
            if k not in ("wer_raw", "cer_raw", "wer_final", "cer_final")
        }
        for metric_name in ("wer_raw", "cer_raw", "wer_final", "cer_final"):
            value = getattr(self, metric_name)
            row[f"{metric_name}_rate"] = None if value is None else value["rate"]
        return row


def _run_streaming_clip(
    clip: dict[str, Any],
    audio,
    config: dict[str, Any],
    *,
    vad_factory: Factory,
    transcriber_factory: Factory,
    llm_factory: Factory,
    speed: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> ClipResult:
    from vaani.dictation.pipeline import DictationSession
    from vaani.dictation.postprocess import PostProcessor

    language = _language_for_clip(config["language_mode"], clip["lang"])
    audio_duration_s = len(audio) / SAMPLE_RATE

    vad = vad_factory(config)
    transcriber = transcriber_factory(config)
    llm = llm_factory(config)
    dict_config = _build_dictation_config(config)
    postprocessor = PostProcessor(llm, config=dict_config)
    session = DictationSession(
        vad=vad, transcriber=transcriber, postprocessor=postprocessor, config=dict_config,
        dictionary=None,
    )
    try:
        session.begin(language=language, profile="neutral")
        for frame in frames_from_audio(audio):
            session.feed(frame)
            sleep((FRAME_MS / 1000.0) / speed)
        # Mark the hotkey-release-equivalent instant *after* the simulated speaking time
        # (the sleep loop above), not at session.begin() -- mirroring
        # vaani/desktop/app.py's own release_t0, which is what "total_ms"/"latency" means
        # everywhere else in this codebase (release-to-text, not press-to-text). The
        # DictationSession's own internal Tracer spans begin()..end() instead, which is the
        # right thing for it to report but the wrong thing for this benchmark to reuse
        # verbatim: see docs/DECISIONS.md, "P4 review: benchmark total_ms was press-to-text".
        release_t0 = clock()
        result = session.end()
        total_ms = round((clock() - release_t0) * 1000.0, 1)
    finally:
        session.close()

    timings = result.timings_ms
    total_stt_ms = timings.get("total_stt_ms")
    rtf = None
    if total_stt_ms is not None and audio_duration_s > 0:
        rtf = metrics.real_time_factor(total_stt_ms / 1000.0, audio_duration_s)

    return ClipResult(
        id=clip["id"],
        lang=clip["lang"],
        reference=clip["reference"],
        language_mode=config["language_mode"],
        language_used=language,
        streaming=True,
        audio_duration_s=audio_duration_s,
        speed=speed,
        raw_text=result.raw_text,
        final_text=result.final_text,
        path=result.path.value,
        fallback_reason=result.fallback_reason,
        stt_wait_ms=timings.get("stt_wait_ms"),
        total_stt_ms=total_stt_ms,
        cleanup_ms=timings.get("cleanup_done"),
        llm_ms=timings.get("llm_ms"),
        total_ms=total_ms,
        rtf=rtf,
        error=None,
        **_score(clip["reference"], result.raw_text, result.final_text),
    )


def _run_batch_clip(
    clip: dict[str, Any],
    audio,
    config: dict[str, Any],
    *,
    transcriber_factory: Factory,
    llm_factory: Factory,
    speed: float,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> ClipResult:
    """"Batch" (non-streaming): transcribe the whole clip in one `Transcriber.transcribe()`
    call, bypassing DictationSession's live VAD/segmenter path entirely -- see the module
    docstring and docs/DECISIONS.md ("P4D: batch mode implementation") for why. A
    `sleep(audio_duration_s / speed)` still models the time the clip takes to be spoken,
    so "total latency" stays comparable to the streaming path (which paces real audio
    frames the same way), before the single whole-clip transcription + cleanup.
    """
    from vaani.dictation.postprocess import PostProcessor

    language = _language_for_clip(config["language_mode"], clip["lang"])
    audio_duration_s = len(audio) / SAMPLE_RATE

    transcriber = transcriber_factory(config)
    llm = llm_factory(config)
    dict_config = _build_dictation_config(config)
    postprocessor = PostProcessor(llm, config=dict_config)

    sleep(audio_duration_s / speed)
    # t_release is the hotkey-release-equivalent instant, *after* the simulated speaking
    # time above -- "total_ms" below must be measured from here, not from before the sleep,
    # or it silently includes the clip's own spoken duration (several seconds, typically)
    # instead of being release-to-text latency. See docs/DECISIONS.md, "P4 review:
    # benchmark total_ms was press-to-text", and the matching fix in _run_streaming_clip.
    t_release = clock()
    transcript = transcriber.transcribe(audio, language=language)
    t_stt_done = clock()
    outcome = postprocessor.process(transcript.text, language=language, profile="neutral")
    t_done = clock()

    stt_wait_ms = round((t_stt_done - t_release) * 1000.0, 1)
    cleanup_ms = round((t_done - t_stt_done) * 1000.0, 1)
    total_ms = round((t_done - t_release) * 1000.0, 1)
    rtf = metrics.real_time_factor(stt_wait_ms / 1000.0, audio_duration_s) if audio_duration_s > 0 else None

    return ClipResult(
        id=clip["id"],
        lang=clip["lang"],
        reference=clip["reference"],
        language_mode=config["language_mode"],
        language_used=language,
        streaming=False,
        audio_duration_s=audio_duration_s,
        speed=speed,
        raw_text=transcript.text,
        final_text=outcome.text,
        path=outcome.path.value,
        fallback_reason=outcome.fallback_reason,
        stt_wait_ms=stt_wait_ms,
        total_stt_ms=stt_wait_ms,  # batch mode: a single STT call, so these coincide
        cleanup_ms=cleanup_ms,
        llm_ms=round(outcome.llm_ms, 1) if outcome.llm_ms is not None else None,
        total_ms=total_ms,
        rtf=rtf,
        error=None,
        **_score(clip["reference"], transcript.text, outcome.text),
    )


def _error_clip_result(clip: dict[str, Any], config: dict[str, Any], speed: float, exc: Exception) -> ClipResult:
    return ClipResult(
        id=clip.get("id", "?"), lang=clip.get("lang", "?"), reference=clip.get("reference", ""),
        language_mode=config["language_mode"], language_used=None, streaming=config["streaming"],
        audio_duration_s=0.0, speed=speed, raw_text="", final_text="", path="none",
        fallback_reason=None, stt_wait_ms=None, total_stt_ms=None, cleanup_ms=None,
        llm_ms=None, total_ms=None, rtf=None, **_EMPTY_SCORE,
        error=f"{type(exc).__name__}: {exc}",
    )


# ---------------------------------------------------------------------------
# Whole-run driver.
# ---------------------------------------------------------------------------


def run_benchmark(
    *,
    data_dir: str | Path,
    config: dict[str, Any],
    limit: int | None = None,
    speed: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.perf_counter,
    vad_factory: Factory = _default_vad_factory,
    transcriber_factory: Factory = _default_transcriber_factory,
    llm_factory: Factory = _default_llm_factory,
    today: Callable[[], str] = lambda: _dt.date.today().isoformat(),
    log: Callable[..., None] = print,
) -> dict[str, Any]:
    """Run every clip in `<data_dir>/manifest.jsonl` (resp. `--limit N` of them) through
    `config`, and return the full `{"config": ..., "run": ..., "clips": [...],
    "summary": {...}}` structure (the same one written to JSON by `main()`). Never raises
    for one bad/unreadable clip -- that clip's `ClipResult.error` is set instead and it is
    excluded from scoring/summary aggregation (see docs/DECISIONS.md, "P4D: per-clip
    failures are skipped, not fatal")."""
    from vaani.dictation.audio_io import read_wav

    if speed <= 0:
        raise ValueError(f"--speed must be > 0, got {speed}")

    data_path = Path(data_dir)
    manifest_path = data_path / "manifest.jsonl"
    clips = read_manifest_entries(manifest_path)
    if limit is not None:
        clips = clips[:limit]

    results: list[ClipResult] = []
    for clip in clips:
        clip_id = clip.get("id", "?")
        try:
            audio = read_wav(data_path / f"{clip_id}.wav")
            if config["streaming"]:
                result = _run_streaming_clip(
                    clip, audio, config,
                    vad_factory=vad_factory, transcriber_factory=transcriber_factory,
                    llm_factory=llm_factory, speed=speed, sleep=sleep, clock=clock,
                )
            else:
                result = _run_batch_clip(
                    clip, audio, config,
                    transcriber_factory=transcriber_factory, llm_factory=llm_factory,
                    speed=speed, sleep=sleep, clock=clock,
                )
        except Exception as exc:  # one bad clip never aborts the whole run
            log(f"  {clip_id}: ERROR ({type(exc).__name__}: {exc})")
            result = _error_clip_result(clip, config, speed, exc)
        else:
            log(f"  {clip_id}: wer_final={result.wer_final['rate']:.3f} total_ms={result.total_ms}")
        results.append(result)

    summary = _summarize(results)
    run_info = {
        "date": today(),
        "data_dir": str(data_path),
        "speed": speed,
        "limit": limit,
        "clip_count": len(results),
        "error_count": sum(1 for r in results if r.error is not None),
    }
    return {
        "config": config,
        "run": run_info,
        "clips": [r.to_dict() for r in results],
        "summary": summary,
    }


def _summarize(results: list[ClipResult]) -> dict[str, Any]:
    """Per-language-group (plus "overall") summary. WER/CER use `benchmark.metrics
    .aggregate()` over each clip's own `EditResult` (reconstructed from the components
    stored on `ClipResult`) -- i.e. sum of errors / sum of reference length across the
    whole group, never the mean of each clip's own rate (see docs/DECISIONS.md's P4C
    entries). Latency uses `benchmark.metrics.latency_stats` (percentiles over the
    group's raw per-clip values) and RTF is a corpus-style ratio (sum of STT processing
    time / sum of audio duration), not a mean of per-clip RTFs, for the same reason.
    Clips with `error is not None` are excluded entirely.
    """
    groups: dict[str, list[ClipResult]] = {}
    for r in results:
        groups.setdefault(r.lang, []).append(r)
        groups.setdefault("overall", []).append(r)

    return {group: _summarize_group(group_results) for group, group_results in groups.items()}


def _summarize_group(group_results: list[ClipResult]) -> dict[str, Any]:
    clip_count = len(group_results)
    scorable = [r for r in group_results if r.error is None]
    entry: dict[str, Any] = {"clip_count": clip_count, "scored_clip_count": len(scorable)}
    if not scorable:
        return entry

    for metric_name in ("wer_raw", "cer_raw", "wer_final", "cer_final"):
        edits = [_edit_result_from_dict(getattr(r, metric_name)) for r in scorable]
        entry[metric_name] = _edit_result_dict(metrics.aggregate(edits))

    for latency_key in ("stt_wait_ms", "total_ms"):
        values = [getattr(r, latency_key) for r in scorable if getattr(r, latency_key) is not None]
        if values:
            entry[latency_key] = dataclasses.asdict(metrics.latency_stats(values))

    total_stt_ms = sum(r.total_stt_ms for r in scorable if r.total_stt_ms is not None)
    total_audio_s = sum(r.audio_duration_s for r in scorable if r.audio_duration_s is not None)
    if total_audio_s > 0:
        entry["rtf"] = metrics.real_time_factor(total_stt_ms / 1000.0, total_audio_s)

    return entry


# ---------------------------------------------------------------------------
# Output writing.
# ---------------------------------------------------------------------------

_CSV_FIELD_ORDER = [
    "id", "lang", "reference", "language_mode", "language_used", "streaming",
    "audio_duration_s", "speed", "raw_text", "final_text", "path", "fallback_reason",
    "stt_wait_ms", "total_stt_ms", "cleanup_ms", "llm_ms", "total_ms", "rtf",
    "wer_raw_rate", "cer_raw_rate", "wer_final_rate", "cer_final_rate", "error",
]


def write_csv(path: Path, clips: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for clip in clips:
        row = {k: v for k, v in clip.items() if k not in ("wer_raw", "cer_raw", "wer_final", "cer_final")}
        for metric_name in ("wer_raw", "cer_raw", "wer_final", "cer_final"):
            value = clip.get(metric_name)
            row[f"{metric_name}_rate"] = None if value is None else value["rate"]
        rows.append(row)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_FIELD_ORDER)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k) for k in _CSV_FIELD_ORDER})


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m benchmark.run",
        description=(
            "Feed benchmark/data's recorded clips through the real dictation pipeline "
            "under one config, score raw/final transcripts with benchmark.metrics, and "
            "write per-clip + per-language-group-summary CSV/JSON results."
        ),
    )
    parser.add_argument("--data", required=True, help="Directory with manifest.jsonl + <id>.wav clips (4B's output).")
    parser.add_argument("--config", required=True, help="Path to a benchmark/configs/*.json file.")
    parser.add_argument("--limit", type=int, default=None, help="Only run the first N clips (manifest order).")
    parser.add_argument(
        "--speed", type=float, default=1.0,
        help="Playback-pace multiplier (default 1.0 = real time). Higher is faster but less "
        "realistic; the value actually used is always recorded in the results.",
    )
    parser.add_argument("--out", default="benchmark/results", help="Output directory (default: benchmark/results).")
    return parser


def main(argv: list[str] | None = None, *, sleep: Callable[[float], None] = time.sleep) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    data_path = Path(args.data)
    if not (data_path / "manifest.jsonl").exists():
        print(f"error: {data_path / 'manifest.jsonl'}: no such file", file=sys.stderr)
        return 2

    print(f"running {config['name']} ({'streaming' if config['streaming'] else 'batch'}) against {data_path} ...")
    try:
        payload = run_benchmark(
            data_dir=data_path, config=config, limit=args.limit, speed=args.speed, sleep=sleep,
        )
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    date = payload["run"]["date"]
    csv_path = out_dir / f"{config['name']}_{date}.csv"
    json_path = out_dir / f"{config['name']}_{date}.json"
    write_csv(csv_path, payload["clips"])
    write_json(json_path, payload)

    print(f"wrote {csv_path}")
    print(f"wrote {json_path}")
    overall = payload["summary"].get("overall", {})
    if overall.get("scored_clip_count"):
        print(
            f"overall: {overall['scored_clip_count']}/{overall['clip_count']} clips scored, "
            f"wer_final={overall['wer_final']['rate']:.3f}, cer_final={overall['cer_final']['rate']:.3f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
