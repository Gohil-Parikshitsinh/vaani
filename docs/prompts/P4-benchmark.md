# P4: Benchmark harness

Goal: a repeatable way for the owner to measure word error rate (WER/CER) and latency on his own laptop, plus LLM
clean-up speed per model, so README/resume numbers are real and the LLM default can be chosen from data.
Tonight builds and tests the tools; the owner records the clips and runs them later. NO numbers are invented.

## Parts and order (all parallel, then 4E)
```
4A sentence set          ─┐
4B recorder              ─┤ parallel
4C metrics (pure)        ─┤
4D runner + LLM bench    ─┘ (4D can use 4C's interface from the spec; integrate after)
4E report + docs (serial, last)
```

## 4A Sentence set
Files: benchmark/sentences.jsonl, benchmark/__init__.py, tests/test_benchmark_sentences.py.
100 short sentences (3-15 s when read): 25 English, 25 Hindi (Devanagari), 25 Gujarati, 25 code-mixed
(Hinglish in Devanagari or romanized, and Gujarati with English words), written for this project (not copied from
any copyrighted source). Cover everyday dictation: messages, e-mails, dates, times, numbers, names (Indian names),
a few questions, a few self-corrections ("at five, no, six"). Fields: id (en_001...), lang, text (the exact
reference to read aloud), tags. Tests: 100 unique ids, 25 per group, scripts match lang, no empty text.

## 4B Recorder (owner runs)
Files: benchmark/record.py, tests/test_benchmark_record.py.
`python -m benchmark.record [--out benchmark/data] [--only hi] [--redo en_004] [--mic NAME]`: shows each sentence,
Enter to start, Enter to stop (uses vaani.desktop.audio.MicrophoneSource or sounddevice directly), saves
`<id>.wav` (16 kHz mono 16-bit) and appends to `manifest.jsonl` (id, lang, reference, duration, device, date);
skips already-recorded ids (resume), `--redo` re-records one, plays nothing, shows a level meter and warns when the
clip is silent or clipped. Pure parts (manifest handling, resume logic) tested; recording itself is Windows/live.
benchmark/data/ is gitignored (recordings are personal).

## 4C Metrics (pure)
Files: benchmark/metrics.py, tests/test_benchmark_metrics.py.
- Normalization for scoring: Unicode NFC; lowercase Latin; remove punctuation including । and ॥; map Devanagari and
  Gujarati digits to ASCII; collapse whitespace; optional mapping of a small set of spelling variants (documented).
- `wer(ref, hyp)` and `cer(ref, hyp)` via edit distance (own implementation, no jiwer), returning substitutions,
  deletions, insertions and the rate; corpus-level aggregation (sum of errors / sum of reference words, not the
  mean of rates); latency stats p50/p90/p95/max; real-time factor. Thorough tests with hand-computed cases,
  including Hindi/Gujarati combining marks.

## 4D Runner and LLM benchmark
Files: benchmark/run.py, benchmark/configs/*.json, benchmark/llm_bench.py, tests/test_benchmark_run.py.
- `python -m benchmark.run --data benchmark/data --config benchmark/configs/small_int8_stream.json [--limit N]`:
  for each clip, simulates a live dictation with the real pipeline (build_session with the config's whisper model,
  compute type, beam size, language mode forced/auto, LLM on/off) feeding frames at real-time pace (configurable
  `--speed` for faster but less realistic runs, recorded in the results), and measures stt_wait (release -> text),
  total, RTF; scores raw transcript and final text against the reference with 4C. Writes
  `benchmark/results/<config>_<date>.csv` and `.json` (per clip + summary per language group).
- Configs to ship: tiny/base/small x int8 (streaming), small float32 (batch, for the quantization comparison),
  small int8 batch (no streaming, for the streaming comparison), small int8 + LLM.
- `python -m benchmark.llm_bench --models llama3.2:1b,llama3.2:3b,qwen2.5:1.5b [--timeout 30]`: runs the
  PostProcessor on the rule-cleaned references (or transcripts if available) and reports per model: median/p90
  latency, fallback count by reason, and output samples. This decides the LLM default.
- Tests use fakes (FakeTranscriber/FakeLLM) and generated WAVs; no real models in CI.

## 4E Report and docs
Files: benchmark/report.py, docs/BENCHMARK.md, README.md (Benchmark section placeholder), tests.
`python -m benchmark.report benchmark/results/*.json [--update-readme]` builds a markdown table per config and
language group (WER, CER, latency p50/p95, RTF) and, only with --update-readme, writes it into README.md between
`<!-- BENCHMARK:START -->` / `<!-- BENCHMARK:END -->` markers with the machine description and date. README ships
with the markers and the text "Not measured yet. See docs/BENCHMARK.md to run the benchmark." docs/BENCHMARK.md:
exactly how to record (time needed: about 40 minutes), run, and read results.

## Acceptance
All tests green; every command has --help working without loading models; a dry run on 3 generated WAVs with fakes
produces CSV/JSON/report. Owner checks (when he has time, not required in the morning): record 5 clips, run one config.
