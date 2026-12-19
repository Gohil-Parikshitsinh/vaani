#!/usr/bin/env python3
"""Live check for the LLM post-processor (1F). NOT discovered by unittest -- it needs a
real Ollama server with a real model, so the owner runs this by hand on Windows:

    python tests/live_postprocess.py
    python tests/live_postprocess.py --model llama3.2:3b --timeout 1.5 --profile neutral
    python tests/live_postprocess.py --text "um I think, no wait, I know this is right"

Warms the model up, then runs ~12 built-in sample sentences (English, Hindi, Gujarati,
Hinglish, a dictated question, a self-correction, numbers/URL/e-mail) through
PostProcessor and prints, for each: the raw text, the rule-cleaned text, the final text,
which path was used, the fallback reason (if any), and llm_ms. At the end it prints the
median llm_ms and how many utterances fell back to the rule-based cleaner.

This is how we learn whether the default 1.5s timeout is realistic on the owner's CPU --
running this script is the single owner-live-test item for Phase 1F; the default timeout
itself is not changed by this script, only reported on.

Success looks like: a warmup time printed, each sample printing a `final` line that reads
like clean writing, `path: llm` for most samples (some rule-only fallbacks are normal),
and a median llm_ms number at the end -- not a traceback.
"""
from __future__ import annotations

import argparse
import os
import statistics
import sys

# So `python tests/live_postprocess.py ...` finds the `vaani` package when run directly
# from the repo (matching the existing tests/test_intent.py convention).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Built-in samples: (label, raw text). Deliberately covers every behaviour the system
# prompt asks the LLM for, so a run of this script doubles as a quick regression check.
SAMPLES: list[tuple[str, str]] = [
    ("en_plain", "um so I think we should leave now, like, right away"),
    ("en_self_correction", "call him at five, no, six o'clock tomorrow"),
    ("en_question_not_answered", "what time is the meeting tomorrow"),
    ("en_numbers_and_url", "it costs 3.5 lakh, no, 4 lakh, check www.example.com for details"),
    ("en_dictated_instruction", "write an email to Raj saying I will be late"),
    ("en_email_preserved", "email me at jane.doe@example.com when you are done"),
    ("hi_fillers", "उम्म मुझे लगता है कि हमें अभी निकलना चाहिए"),
    ("hi_self_correction", "कल पांच बजे, नहीं नहीं, छह बजे मिलते हैं"),
    ("gu_fillers", "તો હું આવતીકાલે મળીશ, બરાબર છે"),
    ("gu_question_not_answered", "તમે કાલે ક્યારે આવશો"),
    ("hinglish_meeting", "mujhe kal ek meeting attend karni hai office mein"),
    ("hinglish_file", "yaar wo file bhej do, actually project update wali"),
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--model", default="llama3.2:3b", help="Ollama model tag (default: llama3.2:3b)")
    parser.add_argument(
        "--timeout", type=float, default=1.5, help="LLM timeout budget in seconds (default: 1.5)"
    )
    parser.add_argument(
        "--profile", default="neutral", choices=["neutral", "formal", "casual", "verbatim"]
    )
    parser.add_argument("--url", default="http://localhost:11434", help="Ollama base URL")
    parser.add_argument("--text", default=None, help="Run one custom sentence instead of the built-in samples")
    args = parser.parse_args(argv)

    # Everything that touches Ollama or the dictation package is imported only after
    # argparse has accepted the arguments, so `--help` never imports heavy modules or
    # reaches the network -- argparse exits (via SystemExit) before this line runs.
    from vaani.dictation.config import DictationConfig
    from vaani.dictation.interfaces import LLMError
    from vaani.dictation.ollama_client import OllamaLLM
    from vaani.dictation.postprocess import PostProcessor

    llm = OllamaLLM(args.model, url=args.url)
    print(f"Warming up {args.model!r} at {args.url} ...")
    try:
        warmup_s = llm.warmup(timeout_s=60)
    except LLMError as e:
        print(f"FAILED to warm up Ollama: {e}", file=sys.stderr)
        return 1
    print(f"  warmup took {warmup_s:.2f}s\n")

    config = DictationConfig(llm_timeout_s=args.timeout)
    pp = PostProcessor(llm, config=config)

    samples = [("custom", args.text)] if args.text else SAMPLES

    llm_times: list[float] = []
    fallbacks = 0
    for label, raw in samples:
        outcome = pp.process(raw, profile=args.profile)
        print(f"[{label}]")
        print(f"  raw:        {raw!r}")
        print(f"  rules_text: {outcome.rules_text!r}")
        print(f"  final:      {outcome.text!r}")
        print(
            f"  path: {outcome.path.value}  fallback: {outcome.fallback_reason}  "
            f"llm_ms: {outcome.llm_ms}"
        )
        print()
        if outcome.llm_ms is not None:
            llm_times.append(outcome.llm_ms)
        if outcome.path.value != "llm":
            fallbacks += 1

    print("-" * 60)
    if llm_times:
        print(f"median llm_ms: {statistics.median(llm_times):.1f}")
    else:
        print("median llm_ms: n/a (no LLM call completed)")
    print(f"fallbacks: {fallbacks} / {len(samples)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
