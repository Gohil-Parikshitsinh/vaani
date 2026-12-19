# Running the benchmark

This is an instruction manual for the owner: how to record clips, run the harness, and read the
results. Nothing here is a measured number -- every WER/CER/latency figure only exists once you have
actually run these commands on your own machine. See `docs/prompts/P4-benchmark.md` for the original
design spec and `docs/DECISIONS.md` for the judgment calls made while building this.

## 1. Record clips (`benchmark/record.py`, about 40 minutes -- an estimate, not measured)

```powershell
python -m benchmark.record
```

Reads each of the 100 sentences in `benchmark/sentences.jsonl` (25 English, 25 Hindi, 25 Gujarati, 25
code-mixed) aloud to you, one at a time: press Enter to start recording, speak the sentence shown,
press Enter to stop. A live level meter shows while you record, and the tool warns (never crashes) if
a clip looks silent or clipped -- if you see that warning on a clip you know was fine, it is probably
just an unmeasured threshold (see `docs/DECISIONS.md`'s "P4B" entries), not a real problem.

Clips and a `manifest.jsonl` (id, language, reference text, duration, device, date) are written to
`benchmark/data/` (gitignored -- these are personal recordings, never committed).

Useful options:
- `--out <dir>`: write somewhere other than `benchmark/data`.
- `--only hi` (or `en`/`gu`/`mixed`): record just one language group.
- `--redo en_004`: re-record a single clip by id (works even if `--only` is also given -- it looks the
  id up across the full set regardless).
- `--mic NAME`: pick a specific microphone (by name or index) instead of the default.

Recording is resumable: run the command again and it only records sentences not already in the
manifest, printing "Nothing to record" once everything is done. Budget about 40 minutes for all 100
sentences (an estimate from sentence length, not a timed measurement); doing it in a few `--only`
sessions is fine.

## 2. Run the benchmark (`benchmark/run.py`, once per config)

```powershell
python -m benchmark.run --data benchmark/data --config benchmark/configs/small_int8_stream.json
```

Feeds every recorded clip through the real dictation pipeline (the real faster-whisper model, VAD,
rule cleaner, and -- if the config turns it on -- the real Ollama LLM clean-up stage) exactly as the
named config describes, scores the raw and cleaned transcript against the clip's reference text with
`benchmark/metrics.py`, and writes:

- `benchmark/results/<config-name>_<date>.csv` -- one row per clip (flattened: every field, including
  each WER/CER rate, on its own column).
- `benchmark/results/<config-name>_<date>.json` -- the same per-clip data (with full substitution/
  deletion/insertion counts, not just the rate) plus a per-language-group + "overall" summary.

`benchmark/results/` is gitignored (like `benchmark/data/`): these are per-run artifacts tied to your
own machine and recordings, not meant to pile up in git history on every run. Once you have numbers you
want to keep, run `benchmark/report.py --update-readme` (step 3) to put the summary table into
`README.md` and commit that -- the README update, not the raw CSV/JSON, is what should go in git.

Useful options:
- `--limit N`: only run the first N clips (quick smoke test).
- `--speed FACTOR`: play clips back faster than real time for a quicker (less realistic) run; the
  factor actually used is always recorded in the output, so a sped-up run is never mistaken for a
  real-time one.
- `--out <dir>`: write results somewhere other than `benchmark/results`.

Configs shipped in `benchmark/configs/` (each compares one thing against `small_int8_stream`, the
baseline):

| Config | Compares |
|---|---|
| `tiny_int8_stream.json` | Whisper model size (tiny) |
| `base_int8_stream.json` | Whisper model size (base) |
| `small_int8_stream.json` | Baseline: small model, int8, streaming, LLM off |
| `small_float32_batch.json` | Quantization: float32 vs. int8 |
| `small_int8_batch.json` | Streaming vs. batch (one-shot whole-clip transcription) |
| `small_int8_llm.json` | LLM clean-up on vs. off |

Run each config you want numbers for, one at a time; `benchmark.report` (step 3) can then show them
side by side.

If you also want to compare LLM models for the clean-up stage (needs a real local Ollama server):

```powershell
python -m benchmark.llm_bench --models llama3.2:1b,llama3.2:3b,qwen2.5:1.5b
```

This prints median/p90/p95/max latency, a count of fallback reasons, and a few sample outputs per
model -- it is what should decide the LLM default in `vaani/dictation/config.py`, not a guess.

## 3. Read the results (`benchmark/report.py`)

```powershell
python -m benchmark.report benchmark/results/*.json
```

Prints a markdown table per config, with one row per language group (English, Hindi, Gujarati, Mixed,
Overall), straight from the numbers `benchmark/metrics.py` and `benchmark/run.py` already computed --
`report.py` never recomputes anything, it only formats. Pass as many results JSON files as you want
compared side by side (PowerShell expands `benchmark/results/*.json` itself; if your shell does not
expand it, `report.py` expands the literal glob string itself too).

Columns:
- **Clips scored** -- how many of the clips in that group produced a usable score, out of how many
  clips exist in the group (a clip that errored during the run, e.g. a corrupt WAV, is excluded from
  every other column but still counted in the total).
- **WER** / **CER** -- word/character error rate of the *final* (cleaned) transcript against the
  reference, aggregated across the whole group as (sum of errors) / (sum of reference length) -- never
  the average of each clip's own rate (see `docs/DECISIONS.md`'s "P4C" entries for why that distinction
  matters). Lower is better; `0.000` is a perfect transcript, `1.000` means as many errors as there are
  reference words/characters.
- **Latency p50 / p95 (ms)** -- the 50th/95th percentile of `total_ms`, the full time from releasing
  the hotkey to final text being ready, across the group's clips.
- **RTF** -- real-time factor: total speech-to-text processing time divided by total audio duration for
  the group. Below 1.0 means the pipeline processes faster than real time.

Run `python -m benchmark.report benchmark/results/*.json --update-readme` to additionally write that
same table into `README.md`, replacing only the text between the `<!-- BENCHMARK:START -->` and
`<!-- BENCHMARK:END -->` markers (every other line of `README.md` is left untouched, byte for byte).
With no results files available yet, `--update-readme` is a no-op: it leaves README's placeholder text
("Not measured yet. See docs/BENCHMARK.md to run the benchmark.") exactly as it is, rather than writing
an empty table.
