#!/usr/bin/env python3
"""Owner-run live check for Phase 3D's voice edit commands (not discovered by unittest;
needs Windows, a real text editor, and Ollama running).

This exercises the "copy selection -> interpret an instruction -> transform via the LLM"
half of the command pipeline end to end, using five fixed instructions instead of the
microphone/hotkey -- that half (hold the command hotkey and *speak* the instruction) is
exactly what `python -m vaani dictate` already does; this script's job is to let the owner
see each command's actual output, side by side, before trusting the hotkey-driven version.

Usage:
    python tests/live_commands.py
    python tests/live_commands.py --delay 8 --timeout 1.0 --llm-model llama3.2:3b

Flow:
    1. Prints a sample paragraph -- paste it into Notepad (or any text editor) yourself.
    2. Checks that Ollama is reachable (same check `python -m vaani dictate` does at
       startup for commands); exits with a clear message if it is not.
    3. Counts down so you can select some or all of the paragraph and switch focus back to
       the window.
    4. Captures that selection once (the same `WindowsSelection.copy_selection()` Phase 3D
       uses), then runs five fixed instructions against it -- one call each to
       `interpret()` and `CommandTransformer.apply()`, no selection recapture in between --
       printing the instruction, the kind it was classified as, success/failure, the
       resulting text (or failure reason), and how long the LLM call took.

Nothing is pasted back automatically: this script only prints results, so trying all five
against the exact same original selection is easy to compare. To see the paste step itself,
use `python -m vaani dictate` directly (hold the command hotkey, speak one of these
instructions, release).

`--help` must work without touching Win32/ctypes.windll or the network, so every import
beyond argparse/os/sys/time happens inside `main()`, after arguments are already parsed.

Checks for the owner:
    - Ollama reachable: each of the five commands prints `[PASS]` with a result that reads
      like real text in the right language/tone/length for its instruction (e.g. the
      "translate to Hindi" row is in Devanagari, the "summarize" row is shorter than the
      original). A `[FAIL]` row prints the reason (e.g. "bad_json", "timeout",
      "translation script mismatch") -- that is the same guardrail that stops a bad voice
      command from corrupting your selection, so a FAIL here does not mean this script is
      broken, but it is worth noticing which commands fail and why.
    - Nothing is selected: prints "no selection captured" and stops (same "select text
      first" behavior as the real app).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

# So `python tests/live_commands.py ...` finds the `vaani` package when run directly from
# the repo (matching the existing tests/live_selection.py convention).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SAMPLE_PARAGRAPH = (
    "hey so i think we shud meet tmrw at like 3pm or maybe 4, not sure yet. "
    "anyway lemme know asap if that works for u, thanks!"
)

# (label, instruction) -- deliberately one per CommandKind that needs the LLM (CUSTOM is
# exercised implicitly if interpret() ever misclassifies one of these as CUSTOM).
INSTRUCTIONS: list[tuple[str, str]] = [
    ("rewrite (formal)", "make this more formal"),
    ("translate (hindi)", "translate this to Hindi"),
    ("summarize", "summarize this in one sentence"),
    ("fix_grammar", "fix the grammar and spelling"),
    ("bullets", "turn this into bullet points"),
]


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--delay", type=float, default=8.0, help="Countdown seconds before capturing (default 8).")
    parser.add_argument(
        "--timeout", type=float, default=0.6, help="Seconds to wait for the clipboard to change (default 0.6)."
    )
    parser.add_argument("--llm-model", default=None, help="Ollama model name (default: config's llm_model).")
    parser.add_argument("--llm-timeout", type=float, default=60.0, help="Per-command LLM timeout in seconds (default 60).")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = _parse_args(argv)

    if sys.platform != "win32":
        print("live_commands: this script only captures selections on Windows (sys.platform == 'win32').")
        print("Nothing to do here; re-run on the owner's Windows PC.")
        return 1

    # Imported here, not at module scope: --help must work without touching ctypes.windll
    # or the network.
    from vaani.commands import CommandTransformer, interpret
    from vaani.desktop.selection import WindowsSelection
    from vaani.desktop.settings import DesktopSettings
    from vaani.dictation.config import DictationConfig
    from vaani.dictation.ollama_client import OllamaLLM

    settings = DesktopSettings()
    config = DictationConfig()
    model = args.llm_model or config.llm_model

    llm = OllamaLLM(model)
    print(f"Checking Ollama ({model})...")
    if not llm.available():
        print(f"[FAIL] Ollama is not reachable with model {model!r}. Start it (`ollama serve`,")
        print(f"       `ollama pull {model}`) and try again -- commands need it (dictation does not).")
        return 1
    print("[PASS] Ollama is reachable.\n")

    print("Paste this paragraph into Notepad (or any text editor):\n")
    print(f"    {SAMPLE_PARAGRAPH}\n")
    print("Select some or all of it, then switch focus back to that window.")
    print(f"Capturing the selection in {args.delay:.0f}s...")
    for remaining in range(int(args.delay), 0, -1):
        print(f"  {remaining}...", flush=True)
        time.sleep(1)

    selection = WindowsSelection(settings)
    selected_text = selection.copy_selection(timeout_s=args.timeout)
    if selected_text is None:
        print("\n[CHECK] no selection captured (nothing was selected, or Ctrl+C did nothing).")
        print("Select some text and re-run.")
        return 1

    print(f"\nCaptured {len(selected_text)} char(s):")
    print(f"    {selected_text!r}\n")

    transformer = CommandTransformer(llm, timeout_s=args.llm_timeout)
    failures = 0
    for label, instruction in INSTRUCTIONS:
        command = interpret(instruction)
        result = transformer.apply(command, selected_text)
        status = "PASS" if result.ok else "FAIL"
        print(f"[{status}] {label}: \"{instruction}\" -> kind={command.kind.value} ({result.ms:.0f}ms)")
        if result.ok:
            print(f"    {result.text!r}")
        else:
            failures += 1
            print(f"    FAILED: {result.reason}")
        print()

    print(f"Done: {len(INSTRUCTIONS) - failures}/{len(INSTRUCTIONS)} commands succeeded.")
    print("Review each result above for language, tone and length; nothing was pasted back --")
    print("to see the paste step, run `python -m vaani dictate`, hold the command hotkey,")
    print("and speak one of the instructions above over the same selection.")
    return 1 if failures == len(INSTRUCTIONS) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
