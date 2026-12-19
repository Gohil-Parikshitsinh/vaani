"""Applies a classified `Command` (from `interpret.py`) to selected text via the local
LLM (Phase 3B).

Unlike dictation's `PostProcessor` (`vaani/dictation/postprocess.py`), there is no
rule-based fallback here: a voice-edit command is an explicit, LLM-only action, so when
the LLM is unavailable or its answer fails a guardrail, `apply()` reports failure and the
caller (3D) leaves the user's selection untouched instead of silently doing nothing useful.

Guardrails reuse `vaani.dictation.postprocess`'s chatter/lost-entity/script-change helpers
and `vaani.dictation.cleaner.detect_script` (read-only imports -- this module adds no
import-time dependency on onnxruntime/faster_whisper/sounddevice, same rule as the
dictation package itself), since they are already correct for exactly the same failure
modes (an LLM that talks back instead of answering, that drops a number/URL/e-mail, or
that silently switches script/language).
"""
from __future__ import annotations

import dataclasses
import json
import time
from typing import Callable

from vaani.commands.interpret import Command, CommandKind
from vaani.dictation.cleaner import detect_script
from vaani.dictation.interfaces import LLM, LLMError, LLMTimeout
from vaani.dictation.postprocess import _looks_like_chatter, _lost_entity, _script_changed

_MAX_SELECTION_CHARS = 4000

_SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}

# Kinds whose whole point is to make the text shorter: the entity-survival and
# script-change guardrails do not apply (dropping a stray number/URL or trimming a
# sentence to one language is expected, not a failure).
_SHRINKING_KINDS = (CommandKind.SHORTEN, CommandKind.SUMMARIZE)

# Expected output script per TRANSLATE target. "hi-roman" (romanized Hindi) is still
# Latin script, so it shares "latin" with "en" -- the script check alone cannot tell
# romanized Hindi from English, which is an accepted limitation (see docs/DECISIONS.md).
_TARGET_SCRIPT = {"en": "latin", "hi": "devanagari", "gu": "gujarati", "hi-roman": "latin"}

_TONE_DESCRIPTIONS = {
    "formal": "a formal tone",
    "casual": "a casual, informal tone",
    "friendly": "a warm, friendly tone",
    "professional": "a professional, business-like tone",
    "simpler": "simpler, easier-to-read language",
}

_TARGET_LANGUAGE_NAMES = {
    "en": "English",
    "hi": "Hindi, written in the Devanagari script",
    "gu": "Gujarati, written in the Gujarati script",
    "hi-roman": "Hindi, but written with the Latin/Roman alphabet (romanized Hindi, \"Hinglish\" style)",
}


@dataclasses.dataclass(frozen=True)
class TransformResult:
    """The result of one `CommandTransformer.apply()` call.

    `text` is the transformed text when `ok` is True, and the original `selected_text`
    unchanged when `ok` is False, so a caller can always safely use `.text` as "what the
    selection should now read" without checking `ok` first for the happy path, while a
    failed call never corrupts the selection.
    """

    text: str
    ok: bool
    reason: str | None
    ms: float


def _instruction_text(command: Command) -> str:
    kind, params = command.kind, command.params
    if kind is CommandKind.REWRITE:
        tone = params.get("tone", "formal")
        return f"Rewrite the text in {_TONE_DESCRIPTIONS.get(tone, 'a formal tone')}."
    if kind is CommandKind.SHORTEN:
        return "Shorten the text, keeping its core meaning."
    if kind is CommandKind.EXPAND:
        return "Expand the text with more supporting detail, without changing its meaning."
    if kind is CommandKind.FIX_GRAMMAR:
        return "Fix grammar and spelling mistakes in the text; do not change its meaning or wording otherwise."
    if kind is CommandKind.TRANSLATE:
        target = params.get("target", "en")
        name = _TARGET_LANGUAGE_NAMES.get(target, "English")
        return f"Translate the text into {name}."
    if kind is CommandKind.SUMMARIZE:
        if "n" in params and "unit" in params:
            return f"Summarize the text in {params['n']} {params['unit']}."
        return "Summarize the text concisely."
    if kind is CommandKind.BULLETS:
        return "Reformat the text as a bulleted list of its key points."
    instruction = params.get("instruction")
    return str(instruction) if instruction else "Rewrite the text as instructed, unchanged in meaning."


def _system_prompt(command: Command) -> str:
    if command.kind is CommandKind.TRANSLATE:
        target = command.params.get("target", "en")
        name = _TARGET_LANGUAGE_NAMES.get(target, "English")
        language_rule = (
            f"Output the result only in {name} -- do not mix in the source language's script, "
            "and do not add a second, translated-again copy."
        )
    else:
        language_rule = (
            "Keep the input's own language and script exactly as given, unless the instruction "
            "explicitly asks you to change it."
        )
    return (
        "You transform the given text exactly as instructed below -- nothing else. Respond "
        'with JSON only, in the exact shape {"text": "<transformed text>"}. Never add '
        "commentary, explanations, greetings, or anything the input did not already say.\n\n"
        "Keep every person's name, number, URL and e-mail address from the input exactly as "
        "given, character for character, unless the instruction is to shorten or summarize "
        "(then only keep what the shorter text needs).\n\n"
        f"{language_rule}\n\n"
        f"Instruction: {_instruction_text(command)}"
    )


def _build_messages(command: Command, selected_text: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _system_prompt(command)},
        {"role": "user", "content": selected_text},
    ]


def _parse_output(raw_output: str) -> str | None:
    """Parse the LLM's JSON reply; None on anything that isn't `{"text": "<str>"}`."""
    try:
        parsed = json.loads(raw_output)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(parsed, dict):
        return None
    text = parsed.get("text")
    return text if isinstance(text, str) else None


class CommandTransformer:
    """Runs one `Command` against `selected_text` through the LLM, with guardrails.

    There is deliberately no rule-based fallback (unlike dictation's PostProcessor):
    a command is an explicit user action that needs the LLM, so unavailability or a
    guardrail failure is reported as `ok=False` and the caller must leave the
    selection untouched.
    """

    def __init__(
        self,
        llm: LLM | None,
        *,
        timeout_s: float = 60.0,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._llm = llm
        self._timeout_s = timeout_s
        self._clock = clock

    def apply(self, command: Command, selected_text: str) -> TransformResult:
        start = self._clock()

        if len(selected_text) > _MAX_SELECTION_CHARS:
            return TransformResult(selected_text, False, "selection too long", 0.0)

        if self._llm is None:
            return TransformResult(selected_text, False, "LLM not running: start Ollama", 0.0)

        messages = _build_messages(command, selected_text)
        try:
            raw_output = self._llm.complete(messages, schema=_SCHEMA, timeout_s=self._timeout_s)
        except LLMTimeout:
            return TransformResult(selected_text, False, "timeout", self._elapsed_ms(start))
        except LLMError:
            return TransformResult(selected_text, False, "llm_error", self._elapsed_ms(start))

        ms = self._elapsed_ms(start)

        output = _parse_output(raw_output)
        if output is None:
            return TransformResult(selected_text, False, "bad_json", ms)
        if not output.strip():
            return TransformResult(selected_text, False, "empty", ms)
        if _looks_like_chatter(output):
            return TransformResult(selected_text, False, "chatter", ms)

        if command.kind in _SHRINKING_KINDS:
            if len(output) >= len(selected_text):
                return TransformResult(selected_text, False, "not shorter", ms)
        else:
            missing = _lost_entity(selected_text, output, [])
            if missing is not None:
                return TransformResult(selected_text, False, f"lost_entity:{missing}", ms)

        if command.kind is CommandKind.TRANSLATE:
            target = command.params.get("target", "en")
            expected = _TARGET_SCRIPT.get(target, "latin")
            actual = detect_script(output)
            if actual not in (expected, "mixed", "none"):
                return TransformResult(selected_text, False, "translation script mismatch", ms)
        elif _script_changed(selected_text, output):
            return TransformResult(selected_text, False, "script_change", ms)

        return TransformResult(output, True, None, ms)

    def _elapsed_ms(self, start: float) -> float:
        return (self._clock() - start) * 1000.0
