# Decisions taken autonomously (overnight run)

Format: date, decision, alternatives considered, why. Only entries for genuinely ambiguous points where the
spec allowed more than one reasonable reading; routine implementation choices are documented inline in code
or in docs/OVERNIGHT_LOG.md instead.

## 2026-12-19 -- P3A: HotkeyListener.start() callback backward compatibility
Decision: detect, once per callback, whether it accepts two positional arguments via
`inspect.signature` (`vaani.desktop.interfaces.accepts_hotkey_chord_arg`/`dispatch_hotkey_callback`), and
call it as `callback(event, chord)` if so, else as `callback(event)`. Falls back to the new 2-arg form only
if the signature cannot be inspected at all (rare for real callables; `list.append` and similar
Argument-Clinic-backed builtins introspect fine on Python 3.12).
Alternatives considered: (a) always call with 2 args and catch `TypeError`, retrying with 1 -- rejected
because a `TypeError` raised from *inside* a legacy callback's body (for an unrelated reason) would be
silently swallowed and misread as an arity mismatch; (b) bump every call site in the codebase to the new
signature and drop backward compatibility entirely -- rejected because the spec explicitly asks for
compatibility and `FakeHotkey`/`WindowsHotkeyListener` are both reusable outside this repo's own call
sites (owner scripts, future code) that may still use the old form.
Why safest/simplest to change later: purely additive at the call site; no behavior change for any
callback already written against the 2-arg style, and the detection helper is a small, independently
tested pure function.

## 2026-12-19 -- P3A: chord overlap-validation algorithm
Decision: two chords "overlap" (and must be rejected at startup) if, for either ordering, holding every
group of the "wider" chord necessarily also satisfies every group of the "narrower" one -- formally,
`chord_subsumes(a, b)` is true when every group `g_a` of chord `a` has some group `g_b` of chord `b` with
`g_b <= g_a` (subset). `chords_overlap(a, b) = chord_subsumes(a, b) or chord_subsumes(b, a)`.
This generalizes the spec's own example (ctrl+win vs ctrl+shift+win) to also catch cases the spec didn't
spell out, e.g. generic "alt" vs "right_alt" (holding just right Alt also satisfies a plain "alt" chord) --
which matters here because the default command chord *is* "right_alt".
Alternative considered: literal string/spec comparison (e.g. "is one spec's token list a sub-list of the
other's") -- rejected because it would miss the alt/right_alt case (different group representations,
same practical overlap) and because `Chord.groups` is already the right pure data structure to reason
about this precisely, with no extra parsing needed.
Why safest/simplest to change later: pure functions (`chord_subsumes`, `chords_overlap` in
`vaani/desktop/hotkey.py`), fully unit-tested in isolation; a future stricter or looser rule only needs to
change these two functions.

## 2026-12-19 -- P3A: command chord's mode is fixed to "hold", not settings-driven
The part file states the command chord is "hold mode" explicitly (not governed by the existing
`hotkey_mode` setting, which only applies to the dictate chord). No new `command_hotkey_mode` setting was
added since the spec names only `command_hotkey`/`VAANI_COMMAND_HOTKEY`. Documented here for visibility,
not because it was ambiguous -- `COMMAND_CHORD_MODE = "hold"` is a module constant in
`vaani/desktop/hotkey.py`, trivial to promote to a setting later if a toggle-mode command chord is ever
wanted.

## 2026-12-19 -- P3A: suppressed chords still see every key event
Decision: `MultiChordHotkeyRouter` feeds every physical key event to *every* chord's
`ChordStateMachine` unconditionally, and only filters which resulting PRESS/RELEASE/CANCEL events are
forwarded to the caller (based on which chord, if any, is currently "active"). The alternative -- skipping
`on_key` entirely for chords other than the active one -- was rejected because it would let a suppressed
chord's internal `_held` key set and `needs_menu_mask` flag go stale (keys released during the suppression
window would never be noted), causing incorrect behavior once that chord's turn comes again, and would
also stop the Start-menu/menu-bar mask from firing for a suppressed chord's own Win/Alt key releases (a
real correctness requirement per the spec, not just a nicety). Feeding every machine every event keeps
each chord's own state, including menu masking, correct regardless of what else the user is doing, at the
cost of a per-chord machine occasionally believing itself "active" even though the router is not currently
reporting events for it -- harmless, since its own eventual RELEASE/CANCEL is dropped the same way its
PRESS was.

## 2026-12-19 -- P3B: default TRANSLATE target when no language is named
`interpret()` classifies an instruction as TRANSLATE on any translate-ish keyword ("translate",
"अनुवाद", "ભાષાંતર", ...), but the instruction does not always name a target language (e.g. "translate
this"). Decision: default `target` to `"en"` in that case, since English is this app's most common
document/app language and because a wrong default here fails safe -- `CommandTransformer` still runs a
script-mismatch guardrail against whatever target is chosen, so a bad default produces `ok=False`
(nothing is pasted over the selection) rather than a silently wrong translation.
Alternatives considered: raising/refusing to classify (rejected -- `interpret()` must never raise per
spec, and refusing to classify would just become CUSTOM anyway, with no real benefit); guessing the
target from the input text's own script (rejected -- more surprising, and the instruction "translate
this" with no language named is itself ambiguous input, not a case worth extra guessing logic).
Why safest/simplest to change later: a single module-level default swapped for a different heuristic
(e.g. "use app's current UI language") in one place, `_extract_translate_target()`.

## 2026-12-19 -- P3B: TRANSLATE's "hi-roman" target shares a script with "en"
Romanized Hindi ("Hinglish") is still written in the Latin alphabet, so `CommandTransformer`'s
script-match guardrail cannot distinguish "target=hi-roman" output from "target=en" output by script
alone -- both pass the same `detect_script(output) == "latin"` check. Decision: accept this as a known
limitation rather than add content-based language detection (e.g. checking for romanized Hindi
vocabulary), which would be its own small NLP problem and is out of scope for 3B's guardrails (the LLM
is instructed via the system prompt to actually produce romanized Hindi; the guardrail only catches the
*wrong script*, e.g. the model answering in Devanagari or Gujarati instead).
Why safest/simplest to change later: the mapping lives in one dict, `_TARGET_SCRIPT` in
`vaani/commands/transform.py`; a future heuristic (or a second LLM-judged check) only needs to change
how that one entry is validated.

## 2026-12-19 -- P3C: reusing inject.py's helpers via instance access, not a new public API
The part file says to reuse `inject.py`'s modifier-release wait and clipboard/exclude-from-history
plumbing "via import, not copy-paste", but forbids editing `inject.py` itself, and none of that logic
was already factored into standalone module-level functions -- `_wait_for_modifiers_released`,
`_open_clipboard`, `_read_clipboard_unicode_locked`, `_set_clipboard_unicode_locked` and
`_mark_exclude_from_history_locked` are private instance methods of `WindowsInjector`. Decision:
construct a private `WindowsInjector` inside `WindowsSelection` and call those methods on it directly
(`self._injector._open_clipboard()` etc.), the same pattern `tests/test_desktop_inject.py`'s own
`WindowsClipboardTests` already uses (`injector._open_clipboard()`,
`from vaani.desktop.inject import _user32`). This avoids duplicating any GetAsyncKeyState/clipboard
ctypes logic at the cost of reaching across a module's "private" naming convention.
Alternatives considered: copy-pasting the polling/clipboard logic into `selection.py` -- rejected,
directly contrary to the part file's explicit instruction; editing `inject.py` to promote these to a
public helper class/functions -- rejected because the task's own file list forbids touching
`inject.py` and the existing test file already treats the private-method pattern as acceptable, so
the smaller, zero-shared-file-risk option was chosen.
Why safest/simplest to change later: if `inject.py` is ever refactored to expose a public
`ModifierGuard`/clipboard-helper class, `selection.py` only needs to swap what
`WindowsSelection.__init__` constructs; the call sites (`self._injector.<method>()`) stay the same
shape.

## 2026-12-19 -- P3C: "exclude from history" applies to our own re-write of the copied text
`SetClipboardData`'s exclude-from-clipboard-history marker can only be attached by whoever currently
owns the clipboard (i.e. is between `OpenClipboard`+`EmptyClipboard` and `CloseClipboard`); the text
a Ctrl+C copy puts there is written by the target app's own clipboard-owning transaction, which has
already closed by the time `copy_selection()` notices the sequence number changed, so there is no
way to retroactively tag *that* transaction as excluded. Decision: read the copied text, then
immediately re-write that same text ourselves (our own `_set_clipboard_unicode_locked` +
`_mark_exclude_from_history_locked` call, our own clipboard-owning transaction) before overwriting it
a moment later with the restored original -- this is "the exclude-from-history format on our
temporary Ctrl+C content" the part file asks for, applied the only way Win32 permits.
Alternative considered: skip the exclude marker for the copied text entirely (only use it, as
inject.py already does, for paste's temporary content) -- rejected as a smaller reading of the spec
than intended; the part file names this step explicitly for selection capture.
Why safest/simplest to change later: isolated in one private method,
`WindowsSelection._read_and_mark_excluded`; removing the extra write-back (reverting to "just read,
don't re-mark") is a one-method change if an owner test shows it causes a visible clipboard flicker.

## 2026-12-19 -- P3C: modifiers still held after the wait -> treated as "nothing captured"
`copy_selection()` returns `None` (its documented "nothing selected" result) rather than raising
when `WindowsInjector._wait_for_modifiers_released()` times out, instead of adding a new exception
type. The spec's return type is `str | None` with no error path named, and 3D (app integration)
already treats `None` as "selection too long/empty -> error beep, log 'select text first', do not
record" -- the same safe handling applies whether the cause is truly no selection or an unreleased
modifier key, and failing to send Ctrl+C at all is strictly safer than sending it while a modifier is
still down (which could fire an unrelated shortcut in the foreground app).
Why safest/simplest to change later: a single early `return None` in `copy_selection`; a future
caller that needs to distinguish the two cases can have `copy_selection` grow an optional
out-parameter or a richer result type without changing today's call sites, which only check
`is None`.

## 2026-12-19 -- P3D: a new "working" beeper tone for the command flow
The part file's RELEASE sequence is "...instruction text -> interpret() -> working beep ->
CommandTransformer.apply(...)", but `DictationApp`'s existing beeper (`_NullBeeper`/
`_WinsoundBeeper`, both private to `vaani/desktop/app.py`, so safe to extend) only has
`start`/`stop`/`cancel`/`error` -- there was no "working" tone to call. Decision: add a fifth
method, `working()`, played as a single 550 Hz/100 ms tone (distinct from the four existing
880/660/440/220 Hz tones) right after a command instruction is captured and interpreted, just
before the (possibly multi-second) LLM call -- so the owner has an audible cue that the
release registered and something is happening, separate from "recording stopped" (`stop()`,
played right when capture ends) and "something went wrong" (`error()`).
Alternatives considered: reusing `start()` or `stop()` for this cue -- rejected because it
would be indistinguishable from "recording started/stopped" by ear, defeating the point of a
separate cue; adding no audible cue at all -- rejected as a smaller reading of the part file's
explicit "working beep" step than intended.
Why safest/simplest to change later: one new method on two small, already-private classes in
`vaani/desktop/app.py` (not a shared interface); the exact frequency/duration is trivial to
retune once the owner has actually heard it.

## 2026-12-19 -- P3D: empty command instruction short-circuits before interpret()/apply()
`result.final_text`/`raw_text` can come back empty after a command-chord RELEASE (the owner
held the hotkey but said nothing, or the mic captured only silence) -- a case the part file
does not mention. Decision: treat it the same as "nothing to do" -- log "command: no
instruction heard; selection left untouched", play the error tone, and skip `interpret()`/
`CommandTransformer.apply()` entirely, rather than let an empty instruction flow through as
`CommandKind.CUSTOM` with an empty `params["instruction"]` (which `transform.py`'s
`_instruction_text()` would silently turn into a generic "rewrite as instructed" instruction,
making a real, confusing LLM call -- and spend several seconds of Ollama time -- for
something the user never actually asked for).
Why safest/simplest to change later: one early-return guard in
`DictationApp._on_command_release()`; removing it (to let empty instructions reach the LLM
after all) is a one-line revert if that turns out to be preferred.

## 2026-12-19 -- P3D: `--no-commands` disables the command chord at the app layer, not the listener
`WindowsHotkeyListener` (3A) always validates and registers exactly two chords, "dictate" and
"command", from `DesktopSettings` -- there is no constructor option to register only one (and
`vaani/desktop/hotkey.py` is out of this part's file list). Decision: `--no-commands` (and
"Ollama not running" at startup) disables the command flow at the `DictationApp` layer
instead: a command-chord PRESS/RELEASE is logged and otherwise a no-op, exactly like 3A's own
placeholder behavior, while the real Win32 listener keeps physically watching Right Alt (or
whatever `command_hotkey` is set to) -- harmless, since nothing observable happens when it is
pressed.
Why safest/simplest to change later: `DictationApp(..., commands_enabled=False, ...)` is a
plain constructor flag; wiring a real "don't even register this chord" option into
`WindowsHotkeyListener` later (if ever wanted, e.g. to free up the key for some other
shortcut) is additive and does not change this part's files.

## 2026-12-19 -- P3 independent review: chord overlap rule broadened to "shares a key", not just subsumption
The reviewer found `ctrl+win`/`ctrl+alt` pass `validate_hotkey_chords` with no error despite
sharing Ctrl, because the original rule only checked subsumption (one chord's keys always
entailing the other's). Decision: `chords_overlap` now also rejects any pair whose `all_vks`
intersect at all, on top of the existing subsumption check.
Alternative considered: leave subsumption-only and instead make `MultiChordHotkeyRouter`'s
tie-break (today: whichever chord's `ChordStateMachine` is checked first in dict order)
explicit and documented, so a shared-key config is allowed but deterministic -- rejected
because the practical use case for Phase 3 has exactly two named chords with no reason to
ever share a key, and a startup-time rejection is strictly safer than a documented-but-still-
surprising runtime race the user would have to understand.
Why safest/simplest to change later: the broadened check is a single boolean OR added to one
pure function (`chords_overlap`), fully covered by the existing test suite's pattern; narrowing
it back (if a future design genuinely needs two chords to share a key, with an explicit
priority rule) only touches that one function and its tests.

## 2026-12-19 -- P3 independent review: gate WindowsSelectionLiveClipboardTests behind VAANI_TEST_SELECTION
While checking this phase's CI run, two consecutive Windows jobs hung indefinitely. Diagnosis:
`WindowsSelectionLiveClipboardTests` (3C) sends a real `SendInput` Ctrl+C; on an unattended
Windows runner, the console hosting the test process can itself have keyboard focus, and
Windows' console host can interpret that Ctrl+C as a break/interrupt, leaving the job waiting
on an interactive "Terminate batch job (Y/N)?" prompt that never gets answered.
Decision: gate the whole class behind `VAANI_TEST_SELECTION=1` (never set by CI), on top of
its existing Windows-only `skipUnless`, matching the established pattern for
`VAANI_TEST_MIC`/`VAANI_TEST_WHISPER` real-hardware tests -- plus `timeout-minutes` on both CI
jobs as an independent safety net against any future hang of this general shape.
Alternative considered: try to make the synthetic Ctrl+C "CI-safe" (e.g. temporarily disabling
console Ctrl+C handling via `SetConsoleCtrlHandler`) -- rejected as more code, more risk, and
still only a guess at the exact mechanism without a real Windows machine to verify it against;
gating the test is simple, certain to stop the hang, and the test still exists for the owner
to run by hand on a real machine.
Why safest/simplest to change later: one `skipUnless` line plus an explanatory docstring;
un-gating it (e.g. once someone verifies a console-safe way to run it) is a one-line revert.

## 2026-12-19 -- P4A: "mixed" sentences must literally mix scripts, not just vocabulary
The part file allows "mixed" to be "Hinglish in Devanagari or romanized, and Gujarati with
English words", and its test description for "mixed" says it "must not be empty and must
actually look mixed e.g. contain at least some Latin AND some Devanagari/Gujarati, or be
clearly romanized -- use your judgment, document it if you make a simplifying rule."
Decision: every one of the 25 `mixed` sentences literally contains both Latin letters and
Devanagari-or-Gujarati letters in the same sentence (e.g. "Kal subah meeting 10 बजे है,
please time पर आना।", "Priya એ કહ્યું કે તે નવ વાગ્યે office પહોંચશે..."), instead of also
writing some sentences that are *purely* romanized Hindi/Gujarati (all-Latin-script
Hinglish/Gujlish with no Devanagari/Gujarati characters at all, e.g. "Kal milte hain,
phone zaroor karna"). `benchmark/__init__.py`'s `_script_matches_lang("mixed", text)`
enforces exactly this: `has_latin and (has_deva or has_guj)`.
Alternatives considered: (a) also accept purely-romanized sentences as "mixed", detected
via a hardcoded whitelist of common Hindi/Gujarati romanized words ("hai", "nahi", "kal",
"chalo", "majama", ...) -- rejected because it needs an open-ended, inherently incomplete
word list (a small NLP problem of its own) just to tell "mixed" apart from plain "en", and
a wrong classification there is a false invariant no test can really catch; (b) use
`vaani.dictation.cleaner.detect_script`'s existing ">20% of letters" "mixed" heuristic --
rejected because that threshold is tuned for the post-processor's guardrails (rejecting a
clearly-wrong-script LLM answer), not for validating a hand-written sentence set, and would
also require `benchmark/` to import from `vaani.dictation` for a one-line script check,
adding a cross-package coupling this part's files do not otherwise need.
Why safest/simplest to change later: the rule is one small pure function,
`_script_matches_lang` in `benchmark/__init__.py` (mirrored, for independent checking, in
`tests/test_benchmark_sentences.py`'s own `_script_flags` helper); a future addition of
purely-romanized "mixed" sentences only needs to loosen this one function (and add a
vocabulary check) without touching the rest of the sentence set or `load_sentences()`'s
other invariants.

## 2026-12-19 -- P4B: reuse `MicrophoneSource` instead of driving `sounddevice` directly
The part file offers a choice ("uses vaani.desktop.audio.MicrophoneSource or sounddevice
directly -- your choice, document it"). Decision: `benchmark/record.py` uses
`vaani.desktop.audio.MicrophoneSource` (Phase 2E's always-open input stream, already
unit-tested, with its pre-roll/resampler/frame-assembly behavior already correct) rather than
opening a second, independent `sounddevice.InputStream`. The one place this module still
imports `sounddevice` directly is `_resolve_device_label()`, to look up a human-readable
device name for the manifest's `device` field (reusing `vaani.desktop.audio.resolve_device`,
the same lookup `MicrophoneSource.open()` already does internally, rather than re-deriving
that match logic) -- `MicrophoneSource` does not expose which index it resolved.
Alternative considered: a second, independent `sounddevice.InputStream` opened directly in
`record.py` -- rejected as needless duplication of logic (frame assembly, pre-roll handling)
that Phase 2E already wrote and tested, for no behavioral benefit to the recorder.
Why safest/simplest to change later: `record.py` only touches `MicrophoneSource` through its
public `open/start_capture/stop_capture/read/close` interface (the same `AudioSource`
protocol `tests.desktop_fakes.FakeAudioSource` implements for tests); swapping in a
recorder-specific capture implementation later would only mean changing what `run()`
constructs, not `capture_until_stop()`'s logic.

## 2026-12-19 -- P4B: `--redo <id>` ignores `--only`
`select_todo()` looks a `--redo` id up across the *full* sentence set, regardless of any
`--only <lang>` filter also passed on the command line, rather than requiring `--only` (if
given) to match the id's own language group or silently scoping the lookup to it.
Alternatives considered: (a) require `--redo`'s id to belong to `--only`'s group, erroring
otherwise -- rejected as an extra, unrequested validation rule that only makes the common
"I just want to redo this one clip" case more fragile (the id already encodes its own
language via its prefix); (b) silently ignore `--only` with no documentation -- rejected,
documented explicitly instead (part file didn't mention the interaction one way or the
other) so the owner isn't surprised by it.
Why safest/simplest to change later: the whole rule lives in one `if redo is not None:`
branch at the top of `select_todo()`; requiring the two flags to agree later is a one-line
addition there.

## 2026-12-19 -- P4B: silence/clipping thresholds are a judgment call, not measured
`is_silent()` (RMS < 50 on the int16 scale, whole clip) and `is_clipped()` (>=1% of samples,
with an absolute floor of 50 samples, at the exact int16 extreme) are reasonable-looking
constants picked without a real recorded clip to calibrate against (the part file only says
"warn ... when a just-recorded clip looks silent ... or clipped", not exact numbers).
Why safest/simplest to change later: both live as named module-level constants
(`_SILENCE_RMS_THRESHOLD`, `_CLIP_EXTREME_FRACTION_THRESHOLD`, `_CLIP_MIN_EXTREME_SAMPLES`)
at the top of `benchmark/record.py`, each also exposed as a keyword default on its function,
so the owner can retune or override them per-call after recording a few real clips, without
touching call sites.

## 2026-12-19 -- P4C: punctuation stripped by Unicode category, not a `\w`/`\W` regex
`benchmark/metrics.py`'s `normalize_for_scoring()` removes characters whose
`unicodedata.category(ch)` starts with `"P"` (Po/Pd/Ps/Pe/Pc/Pi/Pf), one code point at
a time, instead of a regex like `re.sub(r"[^\w\s]", "", text)`.
Alternative considered, rejected: a `\w`-whitelist regex -- rejected because Python's
`\w` follows Unicode alphanumeric status and excludes category Mn/Mc (combining
marks); Devanagari/Gujarati vowel signs (matras) and the anusvara/candrabindu/virama
are exactly that category and are the last part of extremely common words (बजे, है,
એટલે, ...) -- the same `\b`-on-Devanagari/Gujarati failure mode already documented for
`vaani/dictation/cleaner.py`'s `_b()` helper (see docs/OVERNIGHT_LOG.md's P3B entry) and
for `vaani/commands/interpret.py`. A `\w`-based stripper would silently delete those
marks from both reference and hypothesis before scoring, corrupting the comparison.
Category-based stripping keeps every letter and mark and only removes real
punctuation, which includes the Devanagari danda `।` (U+0964) and double danda `॥`
(U+0965) with no special-casing needed -- both are already Unicode category Po,
confirmed directly against `unicodedata` before writing the code.
Why safest/simplest to change later: the whole rule is one list-comprehension helper,
`_strip_punctuation()`, that only reads `unicodedata.category()`; extending or
narrowing what counts as "punctuation" for scoring later is a one-line category-set
change there, not a regex rewrite.

## 2026-12-19 -- P4C: corpus-level WER/CER breakdown ties are implementation-defined
`_edit_counts()`'s backtrace prefers a diagonal move (match, or substitution when the
words/characters differ) over a deletion, and a deletion over an insertion, whenever
two or more moves reach the same minimal DP cost. For reference/hypothesis sequences
of EQUAL length there is always an equal-cost all-substitution reading available (any
deletion+insertion pair can be replaced by two substitutions at the same total cost),
so for equal-length inputs the substitutions/deletions/insertions split this module
reports is one of possibly several equally-valid optimal alignments, not a uniquely
forced answer -- only the total error count (and therefore the rate) is guaranteed
unique, which is also all that WER/CER as a *number* ever claims to be.
Alternative considered, rejected: trying to special-case the backtrace to "prefer"
some other tie-breaking order (e.g. deletions before substitutions) -- rejected
because no tie-breaking convention makes the per-category split meaningful when
multiple optimal alignments exist; sclite/Kaldi-style WER tools have the exact same
property for the same mathematical reason, and the module docstring and
`tests/test_benchmark_metrics.py`'s `test_mixed_errors_total_cost_hand_verified` say
so explicitly instead of asserting a specific split as if it were uniquely correct.
Why safest/simplest to change later: `_edit_counts()` is one pure function; a future
need for a specific different tie-breaking convention (e.g. to match a particular
external tool's reported breakdown on ambiguous cases) only means reordering its
`elif` chain, with no change to `wer()`/`cer()`/`aggregate()`'s public contract (total
errors and rate are unaffected by backtrace tie-breaking either way).

## 2026-12-19 -- P4C: `EditResult.rate` on an empty (zero-length) reference
`EditResult.rate` returns `0.0` when `ref_length == 0` and there are also no errors
(both reference and hypothesis normalize to nothing), else `float("inf")` (a
hypothesis exists against a reference with nothing to compare it to -- errors divided
by zero reference units is mathematically undefined, and `inf` surfaces that instead
of silently returning `0.0`, which would hide a real problem with a benchmark clip
whose reference text normalized away to nothing).
Alternative considered, rejected: raising `ValueError` for any zero-length reference --
rejected as too strict for 4D's runner, which should be able to score a whole corpus
(via `aggregate()`/`corpus_wer()`/`corpus_cer()`) even if one clip's reference happens
to normalize to an empty string, without a single bad clip crashing the whole run;
`float("inf")` still makes a per-clip problem visible in a report rather than hiding it.
Why safest/simplest to change later: the rule lives entirely in `EditResult.rate`'s
property getter; a stricter or different convention later does not change
`substitutions`/`deletions`/`insertions`/`ref_length`, which are already always correct.

## 2026-12-19 -- P4C: spelling-variant list kept to 8 documented entries
`SPELLING_VARIANTS` (British/American English spelling pairs, plus "ok"->"okay") is a
small, fixed, hand-picked dict applied only inside `normalize_for_scoring()` for
scoring, never to real dictation output. The part file asked for "a small set of
common spelling variants you document explicitly", without naming which ones.
Alternative considered, rejected: a larger/open-ended British-vs-American spelling
list (there are hundreds of such pairs) or deriving variants automatically from some
external wordlist -- rejected as exactly the "kitchen sink" the spec warned against,
and as a new-dependency risk (no such wordlist is in requirements.txt); 8 entries
covering the most common cases a benchmark sentence or Whisper transcript is likely to
actually produce is enough to be useful without inviting silent false "correctness".
Why safest/simplest to change later: `SPELLING_VARIANTS` is one small, exported,
module-level dict; 4D/4E or the owner can add entries (or pass
`apply_variants=False` to disable the whole mapping) without touching `wer()`/`cer()`.

## 2026-12-19 -- P4D: "batch" (non-streaming) bypasses DictationSession entirely
The part file's "streaming true/false" schema field needs a concrete, DictationSession-
API-compatible meaning for "batch". `DictationSession` (1A-1G/2's public API) has no
non-streaming mode at all -- `begin()`/`feed()`/`end()` always go through the live VAD +
`Segmenter` + `StreamingTranscriber` path; there is no constructor flag or method that
skips segmenting and transcribes a whole buffer in one call. Decision: `benchmark.run`'s
"batch" configs (`small_float32_batch`, `small_int8_batch`) never construct a
`DictationSession` at all -- they call `WhisperTranscriber.transcribe()` directly, once,
on the clip's whole audio array, then run the real `vaani.dictation.postprocess
.PostProcessor` (rule cleaner, optional LLM) on that one transcript -- exactly the
"you may call the Transcriber/WhisperTranscriber directly for the batch configs
instead" option the part file itself names. A `sleep(audio_duration_s / speed)` still
elapses before the single transcribe call, so "total latency" stays comparable across
streaming and batch configs (both pay for the time the clip takes to be spoken before
any STT result exists).
Alternatives considered: (a) add a new non-streaming mode to `DictationSession` itself
-- rejected, `DictationSession`/`StreamingTranscriber`/`Segmenter` are out of this
part's file list (2A-2G, not 4D) and a real product mode nobody asked for; (b) still go
through `DictationSession.begin()/feed()/end()` for "batch" but feed the VAD a forced
"always speech" signal so the whole clip becomes one segment -- rejected as a more
convoluted way to reach the same whole-clip-one-shot behavior, and it would still pay
every bit of `StreamingTranscriber`'s queue/worker-thread overhead the part file's own
comparison (streaming vs. batch latency) wants to isolate away.
Why safest/simplest to change later: the whole decision is two small functions,
`_run_streaming_clip`/`_run_batch_clip` in `benchmark/run.py`, selected by one
`if config["streaming"]:` branch in `run_benchmark()`; a future real non-streaming
`DictationSession` mode only needs `_run_batch_clip` rewritten to use it, with no
change to `ClipResult`, the config schema, or any other part of this module.

## 2026-12-19 -- P4D: `build_session()` bypassed for a config-controlled `compute_type`
`vaani.dictation.pipeline.build_session()` hardcodes
`WhisperTranscriber(whisper_model, device="cpu", compute_type="int8", ...)` -- its own
`whisper_model` keyword only controls model *size*; `DictationConfig` has no whisper
model/compute-type field at all (only `beam_size`). The part file's config schema
("whisper model, compute type, beam size") needs float32 for the quantization-
comparison config (`small_float32_batch`), which `build_session()` cannot produce.
Decision: `benchmark.run` never calls `build_session()`; it reproduces its
VAD-selection (`SileroVAD`, falling back to `EnergyVAD`) and LLM-availability
(`OllamaLLM(...).available()`) logic itself in `_default_vad_factory`/
`_default_llm_factory`, but constructs `WhisperTranscriber` with the config's own
`compute_type`, and builds `DictationSession` directly (never through `build_session`).
`dictionary=None` throughout, always -- a benchmark run must never teach the owner's
real on-disk dictionary from benchmark sentences.
Alternatives considered: adding a `compute_type` parameter to `build_session()` itself
-- rejected because `vaani/dictation/pipeline.py` is out of this part's file list, and
`build_session()` is also Phase 2's real app factory (`python -m vaani dictate`), whose
existing contract (always int8) this part has no reason to change.
Why safest/simplest to change later: if `build_session()` ever grows a `compute_type`
parameter, `benchmark/run.py`'s `_default_transcriber_factory`/`_default_vad_factory`/
`_default_llm_factory` can be deleted in favor of calling it directly, with no change
to `run_benchmark()`'s own signature (they are already injected as `Factory` callables
for exactly this kind of future swap, and for tests' `FakeTranscriber`/`FakeLLM`).

## 2026-12-19 -- P4D: "forced" language mode maps a "mixed" clip to auto-detect
The config schema's `language_mode: "forced"` passes a clip's own manifest `lang` to
Whisper as a per-clip language override -- straightforward for `en`/`hi`/`gu`, but a
`mixed` clip (Hinglish/Gujlish, see docs/DECISIONS.md's P4A entry) has no single
language to force; `DictationConfig.language`/`WhisperTranscriber.transcribe(language=)`
both expect one BCP-47-ish code or `None` (auto-detect), never a "mixed" value (and
`DictationConfig`'s own validation rejects any value outside `{None, "en", "hi", "gu"}`
for its `language` field). Decision: `_language_for_clip("forced", "mixed")` returns
`None` (auto-detect), exactly like `language_mode: "auto"` would for that one clip.
Alternatives considered: (a) raise/skip "mixed" clips entirely under "forced" mode --
rejected, it would silently shrink the benchmark corpus for every "forced" run with no
real benefit; (b) force a single guessed language (e.g. always "hi") for "mixed" clips
-- rejected, actively wrong for a Gujarati-English mixed sentence and would bias
Whisper's decoding away from the actual spoken content.
Why safest/simplest to change later: the whole rule is the one-line `if clip_lang in
("en", "hi", "gu"): return clip_lang` / `return None` fallback in `_language_for_clip()`
(`benchmark/run.py`); a future per-script language guess for "mixed" clips only needs to
change that one function.

## 2026-12-19 -- P4D: a bad/unreadable clip is skipped, not fatal, for the whole run
`benchmark.metrics.latency_stats()`/`real_time_factor()` raise `ValueError` on empty
input / non-positive audio duration (per docs/OVERNIGHT_LOG.md's P4C risk note, left as
"4D's choice"); separately, a single clip's WAV can be missing/corrupt, or the real
pipeline can raise for a clip-specific reason. Decision: `run_benchmark()` catches any
exception from running or scoring one clip, records it as that `ClipResult`'s `error`
field (with `wer_raw`/`cer_raw`/`wer_final`/`cer_final`/latency fields all `None`), logs
it, and continues with the rest of the manifest -- the per-language-group summary
(`_summarize_group`) excludes any clip with `error is not None` from both its
`scored_clip_count` and every aggregate, so one bad clip never corrupts the corpus-level
WER/CER or crashes an otherwise-successful run of 99 other clips.
Alternatives considered: aborting the whole run on the first clip-level exception --
rejected as needlessly fragile for a harness whose whole point is running unattended
over up to 100 real recorded clips, any one of which (a corrupt WAV, a clip the owner
somehow didn't finish recording) is a realistic, recoverable failure mode, not a reason
to lose every other clip's real numbers.
Why safest/simplest to change later: one `try/except Exception` around the per-clip
dispatch in `run_benchmark()`, and the `error is not None` filter in two call sites in
`_summarize`/`_summarize_group`; promoting specific exception types back to fatal later
is a narrower `except` clause in one place.

## 2026-12-19 -- P4D: exactly 6 config files shipped, not 7
The part file's own parts list says "benchmark/configs/*.json" and separately its
files-only list says "benchmark/configs/ (all 7 JSON files)", but the bullet actually
enumerating which configs to ship names exactly 6: `tiny_int8_stream`,
`base_int8_stream`, `small_int8_stream` (3 model sizes), `small_float32_batch`
(quantization comparison), `small_int8_batch` (streaming-vs-batch comparison),
`small_int8_llm` (LLM on/off comparison) -- each one named for a specific, stated
comparison. Decision: ship exactly these 6; the "7" in the files-only list is treated
as a miscount in the prompt, not an instruction to invent a 7th comparison nobody
asked for and that wouldn't correspond to anything in the part's own acceptance
criteria. `tests/test_benchmark_run.py`'s `test_every_shipped_config_loads_and_has_7_files`
(name kept for traceability to this decision) asserts the directory holds exactly
these 6, by name, so a future addition is a deliberate, visible test change, not a
silent drift.
Alternatives considered: inventing a plausible 7th config (e.g. a `medium` model size,
or a `small_int8_stream` + different beam size) -- rejected as guessing a requirement
nobody actually stated, when the enumerated list is unambiguous and already covers
every comparison the part's acceptance criteria name (size, quantization, streaming-
vs-batch, LLM on/off).
Why safest/simplest to change later: `benchmark/configs/*.json` is a plain directory of
independent JSON files; adding a 7th (or an 8th) config later is purely additive and
needs no code change in `benchmark/run.py` itself, only an update to the one test's
expected name set above.

## 2026-12-19 -- P4E: report.py's "Latency" column is `total_ms`, not `stt_wait_ms`
`benchmark.run`'s results JSON carries both `stt_wait_ms` (speech-to-text only) and
`total_ms` (full release-to-final-text latency, including cleanup/LLM) per clip and per
language-group summary; the part file just says "latency p50/p95" without naming which.
Decision: `benchmark/report.py`'s table shows `total_ms`'s p50/p95 -- the number that
actually matches what the owner experiences (time from releasing the hotkey to text
appearing), which is also the more decision-relevant one for choosing a default config
(e.g. whether LLM clean-up is worth its added latency, a question `stt_wait_ms` alone
cannot answer since it excludes the LLM entirely).
Alternatives considered: `stt_wait_ms` alone (rejected -- hides the LLM's contribution to
real end-to-end latency, the exact number `small_int8_llm` vs `small_int8_stream` is
compared for); both columns at once (rejected -- the table already has 7 columns per the
part file's own enumeration "WER, CER, latency p50/p95, RTF", and a `report.py` reader
can always open the full JSON for `stt_wait_ms` if they want the STT-only breakdown).
Why safest/simplest to change later: one field-name string (`"total_ms"`) in
`format_config_table()`; swapping to `stt_wait_ms`, or adding it as two more columns, is a
small, local change with no effect on `benchmark.run`/`benchmark.metrics` or any other
test.

## 2026-12-19 -- P4E: a literal missing file is an error; an unmatched glob is not
`report.py`'s `expand_paths()` must "support both" shell-expanded file lists and a literal
glob string passed through unexpanded (the part file's own wording), but these need
different handling for the "this file isn't there" case: a glob pattern that currently
matches nothing is the normal, expected "no results recorded yet" state (the whole point
of `--update-readme`'s placeholder-preserving behavior), while a plain, non-glob filename
that does not exist is almost certainly a typo the owner should be told about immediately,
not silently ignored into an empty report. Decision: `expand_paths()` treats an argument
containing `*`/`?`/`[` with zero `glob.glob()` matches as "nothing to report" (no error),
but a non-glob argument that does not exist as a real `ValueError` naming the missing
path.
Why safest/simplest to change later: the distinction is one `any(ch in arg for ch in
_GLOB_CHARS)` check in a single function; a future stricter or looser rule (e.g. always
erroring on zero matches) only touches `expand_paths()`.

## 2026-12-19 -- P4 review: benchmark total_ms was press-to-text, not release-to-text
An independent reviewer found and empirically reproduced that `benchmark/run.py`'s
`total_ms` (in both `_run_streaming_clip` and `_run_batch_clip`) measured from before the
`sleep()` call that simulates the clip's own spoken duration, so it silently included that
duration instead of being release-to-text latency -- despite `report.py` and
`docs/BENCHMARK.md` already documenting it as release-to-text, matching
`vaani/desktop/app.py`'s real `release_t0` pattern.
Decision: both runners now take their "release" timestamp after the speaking-time sleep
(streaming: a new `release_t0 = clock()` right before `session.end()`; batch: reuse the
already-existing `t_release`, dropping the now-unused `t_begin`), and compute `total_ms`
from there. `DictationSession`'s own internal `Tracer.report()["total_ms"]` (begin-to-done)
is deliberately NOT reused for this -- that is a different, also-correct number (what the
Tracer itself is for), just not what this benchmark's "total_ms" column means.
Alternative considered: rename the benchmark's field instead of fixing it (e.g.
`press_to_text_ms`) and add a separate correctly-measured field -- rejected because every
consumer (report.py, docs/BENCHMARK.md, the README table) already assumes and documents
release-to-text semantics for `total_ms`; changing the meaning of a field nobody has
written real data to yet is simpler and more honest than carrying two similarly-named
numbers forward.
Why safest/simplest to change later: a two-line timestamp-placement change per runner,
covered by a new regression test (`TotalMsExcludesSimulatedSpeakingTimeTests`) that uses a
fake clock advancing exactly on `sleep()` calls, so the distinction is cheap to re-verify
if the runners are restructured again.

## 2026-12-19 -- P5A: four settings fields have no home in DesktopSettings/DictationConfig
The 5A bullet lists "whisper model, ..., tone-profile overrides per app exe, commands
on/off" among settings.json's user-editable fields, but none of the three are an actual
field of `DesktopSettings`/`DictationConfig`: Whisper model *size* is `build_session()`'s
own `whisper_model` keyword (`vaani/dictation/pipeline.py`), the voice-command on/off
switch is `DictationApp`'s own `commands_enabled` constructor flag (Phase 3D,
`vaani/desktop/app.py`), and the per-app-exe tone override table is the `overrides`
mapping `vaani.dictation.profiles.profile_for_app` already accepts but nothing persists.
A fourth, `history_enabled`, is 5A's own new on/off switch for `HistoryStore` (the bullet
explicitly says to reuse `SettingsStore` for it, not invent a second mechanism).
Decision: `vaani/server/store.py` keeps these four in one small, explicit
`_EXTRA_DEFAULTS` dict alongside the two dataclasses' field names, and validates them
directly in `_validate()` (non-empty string; bool; dict of exe -> a name present in
`vaani.dictation.profiles.PROFILES`) instead of trying to force them into
`DesktopSettings`/`DictationConfig` (which are out of this part's file list and whose own
validation would have to change to accept a field it has no other use for).
Alternatives considered: (a) add real `whisper_model`/`commands_enabled` fields to
`DesktopSettings`/`DictationConfig` themselves -- rejected, both modules are outside 5A's
file list and are also Phase 2/3's real engine-construction dataclasses, which must not
gain a field only the not-yet-built 5B/5C care about; (b) drop the three ambiguous fields
from settings.json entirely until 5B defines where they belong -- rejected, the 5A bullet
names them explicitly and 5B (engine wrapper) needs a persisted value for all three to
build the engine from settings.json alone, not just from CLI flags every launch.
Why safest/simplest to change later: `_EXTRA_DEFAULTS` is one module-level dict and three
`isinstance`/membership checks in `_validate()`; if any of the three concepts is ever
promoted to a real dataclass field, deleting its entry here and adding it to
`_DESKTOP_FIELDS`/`_DICTATION_FIELDS` is the only change needed in this module.

## 2026-12-19 -- P5A: needs_restart fields are exactly hotkey/hotkey_mode/command_hotkey/mic_device/whisper_model
The 5A bullet says "model/mic/hotkey changes need an engine restart" without naming every
settings.json field precisely. Decision: `RESTART_FIELDS = {"hotkey", "hotkey_mode",
"command_hotkey", "mic_device", "whisper_model"}` -- the three literal "hotkey" fields
(main chord, its hold/toggle mode, and the separate command chord, since all three can
only take effect through `WindowsHotkeyListener.__init__`'s one-time chord-overlap
validation and Win32 registration), the microphone device (`MicrophoneSource.open()` is
only called once per engine run), and the Whisper model size ("model" in the bullet --
`WhisperTranscriber` loads the model once at construction and is expensive to swap).
`llm_model`/`llm_enabled`/`llm_timeout_s` are deliberately NOT in this set: `OllamaLLM` is
a cheap HTTP client wrapper the postprocessor can plausibly swap live, with no loaded
model or OS handle to tear down -- 5B's choice to make if it turns out there's a reason
to restart for those too. `commands_enabled` and `tone_profile_overrides` are also not in
this set: both are read per-utterance / per-release (a plain flag check and a dict
lookup), not resources opened once at startup.
Alternative considered: including every settings.json field whose name contains "model"
or that is plausibly expensive, as a blanket conservative default -- rejected as needless
restart churn for `llm_model`/`llm_timeout_s`, which 5B can change without tearing down
the hotkey listener or microphone stream at all.
Why safest/simplest to change later: `RESTART_FIELDS` is one frozenset constant in
`vaani/server/store.py`; 5B/5C can tighten or loosen it without touching `patch()`'s logic,
which only ever does `key in RESTART_FIELDS`.

## 2026-12-19 -- P5B: pause/resume is a wrapping layer around the hotkey listener, not a new DictationApp state
The part file leaves it open whether "hotkey ignored while paused" means adding a pause
concept to `DictationApp` itself or wrapping it from outside. Decision: `_PausableHotkey`
(`vaani/server/engine.py`) wraps any real `HotkeyListener` (Win32 or `FakeHotkey` alike --
`DictationApp` already depends only on the `HotkeyListener` Protocol, never a concrete
class) and drops PRESS events before they ever reach `DictationApp`'s callback while
`Engine.pause()` has set a shared flag; RELEASE/CANCEL are always forwarded, so pausing
mid-dictation cannot strand `DictationApp` in `DICTATING`/`COMMAND_CAPTURING` with no way to
end the utterance that was already running. `DictationApp`'s own `_State` enum (already
used for the dictate/command chords) is untouched.
Alternatives considered: (a) add a `paused` flag to `DictationApp` itself, checked in
`_on_press`/`_on_command_press` -- rejected: `DictationApp` is explicitly out of 5B's file
list except for the one `on_event` addition the part file calls out by name, and a second,
unrelated state flag would be a much bigger change to a class three other phases (2F, 3D)
already depend on working exactly as before; (b) drop ALL events (including RELEASE/CANCEL)
while paused -- rejected, see the stranding risk above; (c) have `Engine.pause()` call
`DictationApp.stop()`/rebuild on `resume()` -- rejected as far heavier (tears down and
re-opens the microphone/hotkey hook) for a feature whose whole point is being lighter than
`stop()`/`start()`.
Why safest/simplest to change later: `_PausableHotkey` is one small, independently unit
-tested class (`PausableHotkeyUnitTests` in `tests/test_server_engine.py`) with no
dependency on `DictationApp`'s internals; if a future phase wants `DictationApp` to know
about pausing directly instead, this wrapper can be deleted without touching `DictationApp`
at all.

## 2026-12-19 -- P5B: DictationApp's on_event hook is a new, app-level event vocabulary, not a re-wrap of DictationSession's
`DictationSession` (1A-1G) already has its own `on_event` hook, emitting
`SpeakingEvent`/`PartialEvent`/`FinalEvent`/`ErrorEvent` (`vaani/dictation/types.py`). 5B's
part file says "DictationApp gets an optional on_event hook ... emitting: state changes,
mic level ..., partial text, final result ..., command results, errors" -- partial text and
final result are already covered by `DictationSession`'s own hook (which `DictationApp`
never previously had a way to receive, since it is handed an already-built `session` whose
`on_event` was never wired to anything -- see below). Decision: `DictationApp` gets exactly
three NEW frozen dataclasses of its own (`StateEvent`, `MicLevelEvent`,
`CommandResultEvent`, defined in `vaani/desktop/app.py`, same `type`-field-plus-`to_dict()`
shape as `vaani.dictation.types`' events) for the three things only `DictationApp` itself
knows about (which high-level state the controller is in; the live mic level; a voice-edit
command's transform outcome) -- NOT a re-emission of `SpeakingEvent`/`PartialEvent`/
`FinalEvent`. `Engine` (`vaani/server/engine.py`) gets the full picture the part file asks
for by passing the *same* callback to both `DictationApp(on_event=...)` and
`build_session(on_event=...)` when `real_factory` builds the session itself, so partial/
final/speaking events flow through the pre-existing, already-tested `DictationSession`
channel, and state/mic-level/command-result flow through the one new `DictationApp` channel
-- two channels, one subscriber-facing fan-out (`Engine._on_app_event` tells them apart with
`isinstance`).
`StateEvent.state` is one of "idle"/"dictating"/"processing"/"stopped" -- a smaller
vocabulary than `Engine.status()`'s own state enum (which adds "starting"/"paused"/
"error", all Engine-level concepts `DictationApp` has no business knowing about).
`COMMAND_CAPTURING` is deliberately mapped to the same "dictating" value as the dictate
chord's own recording state (`Engine.status()` has no separate "command_capturing" value
either) -- the part file's acceptance criteria never asked for the two chords to be
distinguishable in `status()`, only in event payloads (`CommandResultEvent.kind` already
identifies a command specifically).
Alternatives considered: (a) have `DictationApp` forward `DictationSession`'s events itself
(give `DictationApp` a `session.on_event`-like subscription internally) -- rejected as an
unnecessary indirection: `Engine` already controls both construction calls in
`real_factory`, so handing both the same callback is simpler and does not require
`DictationApp` to know `DictationSession`'s event types at all; (b) name the new mic-level/
state events the same as the session's (e.g. reuse `SpeakingEvent`) -- rejected, they mean
different things (VAD speech/silence vs. controller state) and conflating them would make
`isinstance` dispatch ambiguous.
Why safest/simplest to change later: three small frozen dataclasses plus `_safe_emit`/
`_emit_error` helper methods, all additive; every call site that already existed is
unchanged when `on_event=None` (the default), confirmed by `tests/test_desktop_app.py`'s
full 28-test suite passing unmodified.

## 2026-12-19 -- P5B: FinalEvent's app-level history scope, and the missing foreground-app field
`Engine._record_history()` calls `HistoryStore.add()` for every `FinalEvent` it sees,
including a voice-edit command's own "verbatim" instruction-capture transcript (3D), not
only ordinary dictation. `FinalEvent` (`vaani/dictation/types.py`, out of 5B's file list)
carries no foreground-app field, so `app=None` is passed on every call.
Decision: store every `FinalEvent` as-is rather than trying to filter command-instruction
captures out, and accept the `app=None` gap rather than inventing a side-channel to thread
the foreground app through to `Engine` for this part.
Alternatives considered: (a) have `DictationApp` tag `FinalEvent`s somehow so `Engine` can
tell a command instruction apart from a real dictation -- rejected, `FinalEvent` is defined
in `vaani/dictation/types.py` (import-only for 5B) and `DictationSession` has no notion of
"this utterance was a command instruction" to tag it with in the first place (profile=
"verbatim" is the closest signal, and `Result`/`FinalEvent` do carry `path=CleanupPath.
VERBATIM`, which 5C could filter on later if this turns out to matter); (b) have `Engine`
track "the app that was current when the last StateEvent('dictating') fired" and attach it
itself -- rejected as fragile (a race between the state event and the final event, on two
different event-emitting code paths, for a field the spec did not explicitly ask this part
to populate correctly).
Why safest/simplest to change later: `_record_history()` is five lines; filtering by
`result.path` or threading the foreground app through `StateEvent`/a new field later is a
small, local change once 5C's actual needs are clearer.

## 2026-12-19 -- P5B: Engine's error vs. stopped distinction
The part file's `status()` shape names both "stopped" and "error" as possible states
without saying how to tell apart a deliberate `stop()`/`restart()` from `DictationApp`
giving up on its own (e.g. three consecutive microphone errors -- an existing Phase 2F
behavior, `vaani/desktop/app.py`'s `_MAX_AUDIO_ERROR_STREAK`). Decision: `Engine` tracks its
own `_stopping` flag, set only inside `Engine.stop()` before it joins the background
thread; when `DictationApp.run()` returns on its own with `_stopping` still `False`, `Engine`
reports `state="error"` (with `last_error` defaulted to a generic message if no more
specific `ErrorEvent` already set one) instead of `"stopped"`.
Alternatives considered: treating every `run()` return the same way ("stopped") --
rejected, since 5C's UI/API consumers need to be able to tell "the user turned it off" apart
from "the microphone died and the engine gave up", which is exactly the distinction P2's own
`_MAX_AUDIO_ERROR_STREAK` design already cared about at the `DictationApp` layer.
Why safest/simplest to change later: one boolean flag and one `if` in
`Engine._start_and_run()`'s `else` branch; covered directly by
`ErrorPathTests.test_three_consecutive_audio_errors_are_reported_as_an_engine_error` in
`tests/test_server_engine.py`.

## 2026-12-19 -- P5C: `create_app`'s signature adds `settings_store`/`history_store`
The part file's own sketch was `create_app(engine, token, *, allowed_origins)`. `Engine`
(5B, not to be edited by this part) exposes no public getter for the `SettingsStore`/
`HistoryStore` it was built with (`self._settings_store`/`self._history_store` are private),
yet `GET/PATCH /settings`, `GET /history`, `DELETE /history/{id}`, `DELETE /history` all
need exactly those two objects.
Decision: `create_app(engine, token, *, settings_store, history_store, allowed_origins=...,
dictionary_factory=None)` -- both stores passed in explicitly, as required keyword
arguments.
Alternatives considered: (a) reach into `engine._settings_store`/`engine._history_store`
directly -- rejected, relies on another part's private attributes staying named exactly
that, and the P5B log already flags `Engine`'s own provisional surface as something 5C
should treat carefully rather than lean on harder than documented; (b) add public
`settings_store`/`history_store` properties to `Engine` -- rejected, this part's own
instructions say not to edit `vaani/server/engine.py` even for a change like this (flagged
in the FINAL REPORT instead, for 5B/later to consider).
Why safest/simplest to change later: 5D already has to construct both stores to build
`Engine` in the first place (`Engine(settings_store, history_store, ...)`), so passing them
again to `create_app` costs it nothing; if a later part gives `Engine` public accessors,
`create_app`'s two extra parameters can just default to reading them off `engine` instead,
with no test needing to change (the fake `Engine` test double already stands in for
whatever shape is chosen).

## 2026-12-19 -- P5C: dictionary/`/transcribe-file` bypass the live Engine by design
Both `GET/POST/DELETE /dictionary` and `POST /transcribe-file` must work even while the
engine is stopped/paused (an explicit requirement for `/transcribe-file`, and simply more
useful for `/dictionary` -- editing the user's dictionary should not require dictation to be
running). Decision: `create_app` opens its own `vaani.dictation.dictionary.Dictionary`
instance (via `dictionary_factory`, default `Dictionary(dictionary_path())`, closed on app
shutdown) for the dictionary endpoints, and `/transcribe-file` builds a brand new, one-shot
`DictationSession` per request via `build_session()` (the same real factory the file CLI,
`python -m vaani.dictation FILE.wav`, already uses) rather than touching `engine` at all.
Consequence accepted: while the engine is running, two separate SQLite connections to the
same `dictionary.db` file exist at once (this module's own `Dictionary` and the one
`real_factory` built inside the running `DictationApp`'s session) -- SQLite's own file
locking makes concurrent reads safe and makes a same-millisecond write collision merely a
transient "database is locked" retry case, not a correctness bug, but this is a real,
previously-nonexistent seam between 5C and 5B/the live engine. `/transcribe-file` reloads
Whisper (and re-checks Ollama availability) on every single call -- no caching -- which is
slow but keeps this endpoint's state entirely request-scoped.
Alternatives considered: (a) route dictionary/transcribe-file operations through `engine`
somehow -- rejected, `Engine`'s public surface has no dictionary accessor and no "run this
one WAV through the pipeline" method, and the explicit requirement is that this works when
the engine is NOT running; (b) cache a warmed-up `DictationSession` across
`/transcribe-file` calls -- rejected for this part: the settings (`whisper_model`,
`llm_enabled`, ...) a later call should use can change between calls (via `PATCH
/settings`), and a cached session built from stale settings would silently ignore that.
Why safest/simplest to change later: a 5D/future part can add a cache keyed on the
effective-settings tuple without changing this endpoint's request/response shape at all.

## 2026-12-19 -- P5C: `GET /settings` returns `SettingsStore.load()`, not `effective()`
Decision: `GET /settings` returns the file+defaults layer (`SettingsStore.load()`); `PATCH
/settings` only ever writes that same layer. `/transcribe-file` uses `effective()` instead
(language/llm/model), since it must reflect what a real session would actually run with,
env vars and all.
Alternatives considered: `GET /settings` returning `effective()` -- rejected, since an
environment variable override would then show the user a value that `PATCH /settings`
cannot actually change (the PATCH always writes the file layer and would appear to silently
fail to take effect, confusing any future desktop-app settings screen).
Why safest/simplest to change later: a one-line swap (`load()` -> `effective()`) if 5D/the
desktop app turns out to want the merged view instead; no other code depends on which one
`GET /settings` returns.

## 2026-12-19 -- P5C: WebSocket auth and first-message shape
The part file says the WebSocket token may come via `?token=` query param "or first
message" without specifying the first message's shape, or what close code/status an
auth failure should use (a WebSocket handshake has no HTTP-style 401 once a query-string
rejection isn't being used).
Decision: a query `?token=` that does not match is rejected by closing the connection
*before* accepting it (`websocket.close(code=1008)`, the standard "policy violation" close
code -- the closest WS equivalent to HTTP 401). With no query token, the connection is
accepted and the server waits (bounded, 5s) for the client's first text frame: if it parses
as JSON with a string `"token"` field, that value is checked; otherwise the raw text itself
is treated as the token. Either way, a mismatch (or a timeout) closes the connection with
the same 1008 code.
Alternatives considered: requiring strictly `{"token": "..."}` JSON for the first message
-- rejected, a plain-text token is a strictly simpler client-side contract and this module
can accept both for roughly the same code; rejecting a missing query token immediately
(before accepting) -- rejected, "first message" in the part file implies the connection
must be allowed to reach that stage first.
Why safest/simplest to change later: `_extract_token_from_first_message()` is one small,
pure function entirely isolated from the accept/close control flow; changing the accepted
shape later touches nothing else.

## 2026-12-19 -- P5C: WebSocket test approach -- `TestClient.websocket_connect`, not a real `uvicorn` thread
The part file's default ask was "one test starts a real `uvicorn` server on a random port
in a background thread", but prefers `TestClient.websocket_connect` whenever a real
WebSocket client would need a new dependency. The environment's installed `httpx` (0.29.0)
has no WebSocket support at all (`hasattr(httpx, "WebSocket")` is `False`), and the
`websockets` package is deliberately not installed (and not on the allowed-dependency
list). Decision: use FastAPI's `TestClient.websocket_connect` (an in-process ASGI
transport, needing no real socket, thread or extra dependency) for every WebSocket test in
`tests/test_server_api.py`.
Alternatives considered: a minimal hand-rolled WebSocket client over a raw `socket` (the
RFC 6455 handshake plus frame (un)masking) against a real `uvicorn.Server` thread --
rejected as meaningfully more code and risk (a hand-rolled frame parser is exactly the kind
of thing that can be subtly wrong) for no behavioral difference `TestClient` does not
already cover: the ASGI `receive`/`send` contract `events_ws` is written against is
identical either way, so a real socket would mostly be testing `uvicorn`/the OS network
stack, not this module's own code.
Why safest/simplest to change later: if a real end-to-end WS test is wanted later (e.g. to
also exercise 5D's actual `uvicorn.run()` call), it is a new, additional test file, not a
rewrite of this one.

## 2026-12-19 -- P5C: `python-multipart` added to requirements.txt (third new dependency)
The master prompt's SAFETY section pre-authorizes exactly `fastapi`, `uvicorn`, `httpx` as
new dependencies for Phase 5, but this part's own acceptance criteria explicitly require a
"multipart WAV upload" endpoint (`POST /transcribe-file`). FastAPI/Starlette's multipart
and form-data parsing (`UploadFile`/`File(...)`, and `Request.form()` under the hood) has a
hard runtime dependency on the `python-multipart` package in every version of Starlette
used here -- without it, the endpoint compiles and imports fine but raises at the first
actual request (`AssertionError: The python-multipart library must be installed...`).
Decision: add `python-multipart` to `requirements.txt` as a third new dependency, beyond
the three the master's SAFETY section names, and flag this explicitly rather than silently
expanding the allowed-dependency list.
Alternatives considered: hand-rolling a minimal multipart/form-data parser to avoid the new
dependency -- rejected as a meaningfully riskier amount of new, security-sensitive parsing
code (untrusted file upload bodies) for a well-known, small, pure-Python, already-vetted
library that is a direct, structural requirement of the literal feature this part was asked
to build; accepting raw (non-multipart) bytes instead -- rejected, the part file explicitly
asks for "multipart WAV upload".
Why safest/simplest to change later: one line in `requirements.txt`; if the owner prefers
the raw-bytes-body alternative instead, `/transcribe-file`'s body-parsing is three lines
and does not touch any other endpoint.

## 2026-12-19 -- P5D: CLI overrides are applied as process environment variables
`docs/prompts/P5-backend.md`'s 5D bullet says `python -m vaani serve --lang .. --no-llm`
should override settings.json, and `vaani/server/store.py`'s own documented precedence
(defaults -> settings.json -> environment variables -> CLI flags, via
`SettingsStore.effective(*, environ=None, cli_overrides=None)`) already has a slot for
exactly this. But `Engine._start_and_run()` (5B, `vaani/server/engine.py`, out of this
part's file list -- "Do not touch ... engine.py ... import only") calls
`self._settings_store.effective()` with no arguments at all, so there is no way for 5D to
hand it a `cli_overrides` mapping without editing that module.
Decision: `vaani/server/__main__.py`'s `main()` sets the matching `VAANI_DICT_*`
environment variable for this process (`VAANI_DICT_LANGUAGE`, `VAANI_DICT_LLM_ENABLED`)
right after parsing `--lang`/`--no-llm`, before `Engine`/`create_app` are constructed.
Since both `Engine.start()` and `/transcribe-file` (5C, `vaani/server/api.py`) call
`effective()` with the process's real `os.environ` (no explicit `environ=` override
either), this one process-wide side effect reaches both consistently, with no code change
to either module.
Alternatives considered: (a) edit `vaani/server/engine.py` to accept and thread through a
`cli_overrides` mapping -- rejected, explicitly out of this part's file list, and would
also need a matching change to `vaani/server/api.py`'s `/transcribe-file` to stay
consistent, equally out of scope; (b) write `--lang`/`--no-llm` into `settings.json` itself
before starting the engine -- rejected, that would persist a one-launch CLI override into
the user's saved settings, silently changing it for every future launch too, which is not
what "for this launch only" means; (c) subclass/wrap `SettingsStore` for this one process
with an overriding `effective()` -- rejected as more code and indirection for the same
practical effect as (a) while still not being a real fix for the underlying gap (`Engine`
not accepting `cli_overrides`), which setting environment variables is in the one place
(`SettingsStore.effective()` already reads `os.environ`) that does not require touching
any file outside this part's own list.
Why safest/simplest to change later: two `os.environ[...] = ...` lines in `main()`; if
`Engine` ever grows a `cli_overrides` parameter, those two lines become a `cli_overrides`
dict passed through instead, with no change needed to `SettingsStore` itself.

## 2026-12-19 -- P5D: engine/store/session-file cleanup runs from the ASGI app's own shutdown-handler list, not after `uvicorn.run()` returns
Observed by hand while testing this part's own Ctrl+C/SIGTERM handling (not a hypothetical
-- see docs/OVERNIGHT_LOG.md's P5D entry for the exact repro): `uvicorn.run()`'s signal
handling (`Server.capture_signals()`) runs the ASGI app's lifespan "shutdown" phase
gracefully, but once that finishes it restores the original (default, terminating) signal
disposition and re-raises the very signal that triggered the shutdown, which kills the
process immediately, from inside `uvicorn.run()` itself -- so a plain `try/finally` wrapped
around `uvicorn.run()` in `vaani/server/__main__.py` never actually ran on a real SIGTERM;
confirmed with a live test (process exited 143, "Shutting down..." never printed).
Decision: append the cleanup function (stop the engine, close `HistoryStore`, delete
`session.json`) to the already-built `app`'s own `router.on_shutdown` list -- the same
list `vaani/server/api.py`'s `create_app(..., on_shutdown=[_close_dictionary])` populates
at construction, which FastAPI keeps as a documented backward-compatibility mechanism
(`on_startup`/`on_shutdown`) now that Starlette itself dropped direct support for them in
favor of `lifespan=`. This runs at precisely the point in `uvicorn`'s own shutdown sequence
that is guaranteed to execute before the signal is re-raised. The `try/finally` around
`uvicorn.run()` is kept too, as a cheap, idempotent fallback (guarded by one `_cleaned_up`
flag so it never double-runs) for any other way `uvicorn.run()` might return.
Alternatives considered: (a) call `uvicorn.Server(...).run()` directly with
`install_signal_handlers=False`-equivalent custom handling -- rejected as meaningfully more
code (reimplementing uvicorn's own graceful-shutdown sequencing) for a one-line fix that
reuses a mechanism (`on_shutdown`) this module already relies on for `create_app`'s own
`Dictionary` cleanup; (b) accept the 143 exit code and no cleanup, documenting it as a known
gap -- rejected, `session.json` would then be left behind after every real shutdown
(misleading a client into thinking the service is still reachable at a stale port/token)
and `HistoryStore`'s sqlite connection would never be closed cleanly.
Why safest/simplest to change later: one list append
(`app.router.on_shutdown.append(_cleanup)`); if a future FastAPI/Starlette version removes
`on_shutdown` entirely, the fix is a `lifespan=` context manager wrapping the same
`_cleanup` call, with no change to what `_cleanup` itself does.

## 2026-12-19 -- P5D: session.json/the "ready" print-out move to an on_startup hook
Found by running this part's own real end-to-end test repeatedly (intermittent, not every
run): `main()` originally wrote `session.json` (and printed the listening URL) right after
computing `token`/`port`, several lines of `SettingsStore`/`HistoryStore`/`Engine`/
`create_app` construction before `uvicorn.run()` was even called -- so a client could read a
valid `session.json` and get `ConnectionRefusedError` on its first request, since nothing
was listening on that port yet. `Server.startup()` (the installed `uvicorn` 0.54.0's own
source, read directly to confirm this rather than guessed) runs the ASGI app's lifespan
"startup" phase (`await self.lifespan.startup()`) *before* it creates the actual listening
socket (`loop.create_server(...)`) -- so there is no portable hook available to app code
(short of replacing `uvicorn.run()` with a hand-rolled `uvicorn.Server`/socket-handoff
setup) that fires only once the socket is truly ready to accept connections.
Decision: move the `session.json` write and the "listening"/health-URL/session-path print
lines into a function appended to the already-built `app`'s own `router.on_startup` list
(the same mechanism, and the same list-append pattern, as the `on_shutdown` cleanup fix
above) -- this delays them from "before any of `create_app`'s own work" to "the ASGI
lifespan startup phase is genuinely under way", which in 15 repeated real end-to-end runs
after the fix (versus roughly 1 failure in every 4-5 runs before it) eliminated every
observed failure, even though it does not close the gap in principle (on_startup still
runs an instant before the real `loop.create_server()` call inside `uvicorn`). The
remaining, much narrower race is documented for any real client in docs/API.md's
"Connecting" section (retry once on connection-refused) and exercised by this part's own
`tests/test_server_cli.py::SubprocessCliTests::
test_real_server_end_to_end_port_autopick_session_file_and_shutdown`, whose first request
retries with a short backoff for exactly this reason.
Alternatives considered: (a) bind the listening socket in `main()` itself (via
`uvicorn.Config(...).bind_socket()`, which `uvicorn.run()`'s own multi-worker/reload code
paths already use internally) and hand it to `uvicorn.Server.run(sockets=[...])` -- this
only moves the problem, since `Server.startup()` still runs the lifespan "startup" phase
*before* turning that bound socket into a real listener via `loop.create_server()`, so it
would not actually close the gap either, for meaningfully more code (constructing
`uvicorn.Config`/`uvicorn.Server` directly instead of the simple `uvicorn.run()` helper);
(b) leave the original ordering and only document the race -- rejected once a reliable,
small, one-hook fix was available that measurably reduced real-world failure frequency,
even if not to zero; (c) make the test retry from the very first `session.json` read
instead of fixing `main()` -- done as well (see above), but treated as a client-side
courtesy on top of the real fix, not a replacement for it: `session.json` should mean "the
service has begun coming up", not "the service might or might not exist yet".
Why safest/simplest to change later: one more list append
(`app.router.on_startup.append(_on_startup)`), symmetric with the shutdown-hook fix; if a
future `uvicorn`/Starlette version exposes a genuine "about to accept connections" hook,
swapping to it is a one-function change with no effect on `session.json`'s own shape or
`docs/API.md`'s contract.

## 2026-12-19 -- P5D CI failure: SO_REUSEADDR and SIGTERM both behave differently on Windows
Windows CI (the real-Windows run this port-picking/shutdown code was never exercised
against before pushing) failed two tests: `_find_available_port`'s probe socket had
`SO_REUSEADDR` set, which on Windows can let `bind()` succeed against an actively-listening
port (unlike POSIX, where it only affects `TIME_WAIT` reuse) -- so a "busy" port was
reported as free. Separately, the end-to-end shutdown test's `proc.terminate()` calls
`TerminateProcess()` on Windows (an abrupt kill bypassing Python's `signal` module
entirely) rather than delivering a real, catchable `SIGTERM` the way it does on POSIX, so
the graceful-shutdown hook (and its `session.json` cleanup) never ran.
Decision: remove `SO_REUSEADDR` from the probe socket (it never listens, so there was
never a reason to set it, on any platform); fix the test, not the production code, for the
signal issue -- send `signal.CTRL_BREAK_EVENT` (with the child launched under
`CREATE_NEW_PROCESS_GROUP`) on Windows instead of `.terminate()`, since `uvicorn`'s own
`HANDLED_SIGNALS` already explicitly adds `signal.SIGBREAK` on Windows for exactly this
purpose -- the production shutdown-hook design was already correct, it was only ever
exercised with a signal Windows cannot deliver to a handler.
Alternative considered for the signal issue: teach `vaani/server/__main__.py` itself to
also treat `os.kill(pid, SIGTERM)` or process termination specially on Windows -- rejected,
since there is no portable way for a Python process to intercept `TerminateProcess()`
being called against it (that is the entire point of `TerminateProcess` as an API), so
nothing in the production code could fix this; the real, correct "please shut down
gracefully" signal on Windows is `CTRL_BREAK_EVENT`, which is exactly what the test now
sends, and what a real process manager / the future Tauri sidecar (Phase 6) should send
too -- noting this for 6C's sidecar-management design.
Why safest/simplest to change later: both are narrow, well-understood platform-difference
fixes (one line removed, one platform branch in a test's cleanup) with a clear mechanism
(verified against `uvicorn`'s own source, not guessed) rather than a workaround; a future
uvicorn version's own signal handling is the only thing that could change this further.

## 2026-12-19 -- P5 independent review: Engine start/stop race fixes, session.json atomic write, token-compare timing
An independent reviewer found three real concurrency/correctness bugs (`Engine.start()`'s
check-then-create-then-start TOCTOU race; `Engine.stop()` resetting bookkeeping to
"stopped" without checking the background thread had actually died within its bounded
join; `_write_session_file()`'s plain `write_text()` exposing a torn/empty file to a
concurrent reader on restart) and one minor nit (`!=` instead of
`secrets.compare_digest` for the bearer/WS token checks in `vaani/server/api.py`). All
four are fixed in `vaani/server/engine.py`, `vaani/server/__main__.py`, and
`vaani/server/api.py`; see docs/OVERNIGHT_LOG.md's "P5 independent review and fixes"
entry for the full mechanism of each and how each was empirically reproduced/verified.
Decision: fix all four directly rather than dispatching a subagent, given their small,
surgical size, and verify every new regression test against the pre-fix code by hand
(temporarily reverting the fix, confirming the new test fails, then restoring the fix and
confirming it passes) rather than trusting that a test which merely *exercises* the code
path actually catches the regression.
Alternative considered for the `Engine.stop()` fix: instead of leaving `state: "error"`
with the old thread/app still referenced, forcibly kill the stuck thread -- rejected,
since Python has no safe, portable way to force-terminate another thread (that is the
whole reason the bug existed: `join()` can only wait), and silently pretending the stop
succeeded would be strictly worse than surfacing a clear error state the caller (and, in
Phase 6, the desktop UI) can act on, e.g. by telling the owner to restart the whole
process.
Why safest/simplest to change later: all four fixes are narrow and additive (a lock
acquisition widened in `start()`, one new conditional branch in `stop()`, an existing
atomic-write helper's pattern reused verbatim rather than invented anew, and a drop-in
constant-time comparison function from the standard library) with no change to any public
behavior or API shape already documented in `docs/API.md`.

## 2026-12-19 -- session.json os.replace() retries on Windows; a pre-existing WS test hang hardened
Two more real issues surfaced while getting the above fixes' CI run clean, both detailed in
docs/OVERNIGHT_LOG.md's "P5 review-fix push #2" entry:
1. Windows CI found a real, previously-unknown platform difference: `os.replace()` (used
   by the new atomic `_write_session_file`) can fail with `PermissionError`/
   `ERROR_ACCESS_DENIED` on Windows if another handle has the destination file open at that
   exact instant, unlike POSIX. Decision: add a short, bounded retry (`_replace_with_retry`,
   1s budget, 20ms between attempts) around the `os.replace()` call in production code, not
   just in the test -- a real client (the desktop app) polling `session.json` during a
   restart could hit this too. Alternative considered: catch and ignore the error, treating
   it as "someone else will retry" -- rejected, since the whole point of this atomic-write
   fix was reliability, and silently failing to write a fresh `session.json` would be worse
   than the original bug.
2. A pre-existing (Phase 5C), unrelated WebSocket test (`EventsWebSocketTests`) was found,
   via deliberate reproduction under `taskset -c 0` (pinning the whole suite to one CPU
   core), to hang indefinitely under severe CPU contention, because Starlette's
   `WebSocketTestSession.receive()` has no timeout of its own. Decision: hardened it with a
   `_recv_json()` helper (bounded `queue.Queue.get(timeout=...)` around a `daemon=True`
   thread) rather than leaving it as a known-but-undocumented risk, since it had just cost
   two CI runs' full timeout budget on this very branch. Alternative considered and
   rejected after it reproduced the *same* hang: wrapping the call in a
   `concurrent.futures.ThreadPoolExecutor` -- its `shutdown(wait=True)` (run by its context
   manager's `__exit__`, and again by the global `atexit` hook) rejoins the exact stuck
   worker thread the timeout was meant to let the test walk away from.
Why safest/simplest to change later: both are narrow, additive, well-understood-mechanism
fixes (one retry loop around one call; one test helper swapped in for a direct method
call) that change no behavior under normal, uncontended conditions -- confirmed by
re-running the full suite normally several times with no change in pass count or timing.

## 2026-12-19 -- P6A: dependency versions, token-discovery fallback order, Rust crate layout
Several judgment calls while scaffolding `desktop-app/`:
- **Picked the newest *stable* major of each frontend tool, not literally the newest
  registry version**: TypeScript ^5.9.3 (not the 7.x line), Vite ^6.4.6 (not 8.x), ESLint
  ^9.39.5 (not 10.x), Vitest ^4.1.12 (not 5.x -- though bumped up to 4.x from an initial
  3.x pick once `npm audit` showed 4.x fixes a critical `tinypool` prototype-pollution RCE
  and a moderate `@vitest/mocker` path-traversal issue). Alternative: always take
  `npm view <pkg> version`'s literal latest -- rejected as needlessly risky for
  cross-dependency interop (typescript-eslint, @vitejs/plugin-react, Testing Library) this
  early, when the newest majors have had little real-world mileage yet.
- **`@testing-library/jest-dom` pinned to exactly `6.9.1`** (not `^6.10.0`) because npm's
  own install-time deprecation notice named `6.10.0` an incorrect minor release with
  breaking changes and told installers to use `6.9.1` for the 6.x line -- followed the
  maintainer's own published guidance rather than taking the newest 6.x tag blindly.
- **Token/port discovery order (`src/api/session.ts`)**: Tauri's real `invoke("read_
  session_file")` command first (not implemented until 6C, currently always falls
  through), then a `?token=&host=&port=` URL query param, then a pasted-and-
  localStorage-persisted session from a future "paste your token" UI (6B's job to build
  the input). Alternative considered: make the query-param path the *only* browser-mode
  fallback -- rejected, since the P6 spec explicitly asks for "a paste box" as a fallback
  for browser-mode development, and persisting it across reloads via localStorage avoids
  re-pasting on every dev-server restart.
- **Rust crate split (`main.rs` thin entry point calling `lib.rs::run()`)** rather than one
  file, even though 6A's own Rust-side work is just the default scaffold with no real
  commands yet: this is the layout 6C needs anyway to register `read_session_file` and any
  tray/sidecar/overlay commands via `tauri::generate_handler![]` without restructuring
  files 6A already wrote -- cheaper to set up now than to have 6C refactor around it.
Why safest/simplest to change later: all are either reversible dependency-version pins
(bump later, same `package.json` shape) or a file layout/fallback order that only adds
seams for 6B/6C, changing nothing either part is required to keep.

## 2026-12-19 -- P6B: dictionary data gaps, immediate-patch settings, Whisper-model select
- **Dictionary learned/manual split and language-scoped removal**: `GET /dictionary` only
  returns `{"terms": [string]}` (no `source`/`language` per term), and `Dictionary.
  remove(term, language=None)` only matches rows with `language IS NULL` (not "any
  language"). Decision: show one flat, unsplit list rather than fabricate a learned/manual
  distinction the data doesn't support, and pass the active language filter through to
  removal, telling the user to filter-and-retry if an unfiltered removal 404s. Alternative
  considered: silently try removal with no language and swallow a 404 -- rejected, since
  that would look like "nothing happened" rather than explaining why.
- **Settings patches immediately per field**, not behind a single "Save" button: matches
  `PATCH /settings`'s own unit of change (one call, one `needs_restart` answer, one set of
  field-level validation errors) more directly than batching edits client-side first.
  Alternative: a Save button queuing one combined PATCH -- rejected as extra state to keep
  in sync with the backend's own authoritative `needs_restart` response for not much UX
  benefit at this app's size.
- **`whisper_model` offered as a `<select>` of the conventional Whisper sizes** (tiny/
  base/small/medium/large-v3) even though the backend validates it only as a non-empty
  string (no fixed enum) -- a better default UX than a free-text field, while still
  sending a plain string patch so any value the backend would accept continues to work.
- **Mic-level meter normalized against a fixed constant (peak int16 RMS / 4000)**: `/events`'s
  `mic_level` is intentionally undocumented/uncalibrated (docs/API.md just says "peak
  int16 frame RMS"), so this is a rough visual bar, clearly not a calibrated meter --
  revisit the constant if real mic levels in practice clip it or never move it. This is
  cosmetic only; the dictation pipeline itself never reads what this bar shows.
- **Built the "test speed" button's WAV fixture client-side** (`src/api/wav.ts`, a 44-byte
  RIFF/WAVE header writer) rather than shipping a binary fixture file, per the part spec's
  own instruction -- keeps the repo free of a committed binary for a trivial, fully
  reproducible silent clip.
Why safest/simplest to change later: none of these choices touch the backend contract --
the dictionary gaps are backend facts documented rather than papered over (fixable later
by extending `GET /dictionary`'s response shape, a backend change, not a frontend one),
and the settings/UI choices are presentational, changeable without touching `vaani/server/`.

## 2026-12-19 -- P6C: ureq over reqwest, overlay as a second web window, externalBin deferred
- **HTTP client: `ureq` instead of `reqwest`** for the tray's own backend calls
  (pause/resume, language patch, status poll). These are occasional, blocking,
  fire-and-forget calls made from a background thread, never the UI/event-loop thread, so
  there is no reason to pull in an async runtime (`tokio`, which `reqwest` needs) just for
  that. Alternative: `reqwest` for consistency if a future part needs async HTTP --
  rejected as speculative; add it then if it's actually needed.
- **Overlay window built as a second window loading the same React/Vite bundle**, not a
  parallel Rust-side WebSocket client and not native Rust UI. One source of truth for
  `/events` parsing (the existing `VaaniEventsClient`) rather than two independent
  implementations of the same event schema that could drift apart. The two windows (main
  app vs. overlay) are told apart by Tauri's window label (`getCurrentWindow().label`),
  not a URL hash/query string on `WebviewUrl::App` -- a label is a stable, documented
  Tauri v2 concept across both `tauri dev` and a bundled build, where hash/query handling
  on an `App`-sourced webview URL was unverified territory not worth risking.
- **`tauri.conf.json`'s `bundle.externalBin` deliberately left unset for the packaged
  sidecar** -- empirically confirmed in this sandbox that `tauri-build` hard-fails
  `cargo check`/`build` if the referenced sidecar binary file doesn't exist on disk for
  the current target triple. Setting it now would break `cargo check` (including 6D's own
  Windows CI) for every build until Phase 7 actually produces
  `binaries/vaani-backend-<target-triple>(.exe)`. The Rust-side packaged-path resolution
  already matches the exact filename convention Phase 7 needs; Phase 7 only needs to add
  the one `externalBin` line once the binary exists.
- **`tauri-plugin-shell` added then removed**: its `Command::sidecar()` spawn abstraction
  doesn't expose `CREATE_NEW_PROCESS_GROUP` on Windows (confirmed by reading the installed
  crate's source: its own "process group" support is `CREATE_SUSPENDED` + a Win32 job
  object, a different mechanism, not what graceful `CTRL_BREAK_EVENT` shutdown needs).
  Using `std::process::Command` directly for both dev and packaged-mode spawns keeps one
  consistent, fully-controlled path instead of mixing the plugin's abstraction for one
  mode and raw `std::process` for the other.
- **Autostart/log-folder exposed via custom Tauri commands**, not `tauri-plugin-
  autostart`'s own JS bindings -- avoids a new npm dependency (the task's "no new npm
  dependencies" instruction for this part) while still using the plugin's Rust-side API.
Why safest/simplest to change later: `ureq`/overlay-as-web-window/custom-commands are all
narrow, inspectable choices with no lock-in (swappable for `reqwest`/a native overlay/the
plugin's JS bindings later without touching the backend or the event schema); the
`externalBin` deferral is the one genuinely load-bearing judgment call, documented at the
exact line Phase 7 needs to change, specifically so the deferral is easy to find and undo.

## 2026-12-19 -- P6-review: overlay focusable(false), console-attach workaround, single shutdown mutex
Independent review of 6A/6B/6C found two real bugs no test in this sandbox could have
caught, plus a concurrency bug it reproduced directly. Full mechanism of each in
docs/OVERNIGHT_LOG.md's "Independent review of 6A/6B/6C, and fixes" entry; decisions below.
- **Overlay focus-stealing**: fixed with `.focusable(false)` rather than, say, intercepting
  and re-hiding a focus event after the fact from the frontend side -- the Win32-level flag
  is the documented, correct mechanism (confirmed by reading the actual pinned `tao`
  dependency's source) and avoids a window of time where focus was briefly stolen before
  JS could react.
- **Console-less `GenerateConsoleCtrlEvent`**: fixed with the standard `AttachConsole`/
  `SetConsoleCtrlHandler(None, TRUE)`/`GenerateConsoleCtrlEvent`/`FreeConsole` sequence
  rather than, say, giving the release build a visible console window (rejected -- defeats
  the whole point of a GUI app) or always falling back to a hard `TerminateProcess` kill
  (rejected -- that was the exact problem 6C was fixing in the first place, losing
  `session.json` cleanup and the engine's own graceful stop on every real quit). This fix
  is explicitly UNVERIFIED IN THIS SANDBOX (windows-sys is a Windows-only target dependency,
  never compiled here) -- 6D's Windows CI job is where this first actually gets
  compile-checked; treat it as provisional until that run is seen, not as already proven.
- **`SidecarManager::stop()`'s concurrency bug**: fixed by merging the two separately-locked
  fields into one `ShutdownHandle` behind a single mutex held for the whole operation,
  rather than adding a guard/debounce to the tray's "Quit" menu item instead (rejected as
  treating the symptom, not the root cause -- `stop()`'s own doc comment already claimed
  "safe to call more than once," and a caller besides the tray, e.g. a future `RunEvent::
  Exit` safety net racing a manual Quit, would have hit the identical bug; fixing the
  primitive itself protects every caller, not just the one the reviewer happened to name).
- **Overlay's over-broad `core:default` capability (minor) and the `sidecar_status` UI gap
  (minor, doc-accuracy)**: deliberately left unfixed in this pass. The capability narrowing
  risks an unverifiable runtime-only regression (Tauri enforces permissions at IPC-call
  time, not compile time) for a low-real-world-impact issue (trusted first-party content
  only); the UI gap is a feature-completeness item for 6D/Phase 7, not a defect in the code
  reviewed. Both documented rather than silently dropped.
Why safest/simplest to change later: the two real fixes are narrow, mechanism-correct
changes at the exact point of failure (one window-creation flag, one FFI call sequence, one
mutex merge) with regression coverage added where testable in this sandbox; the two
deferred items are called out explicitly, with the reasoning for deferring each, rather
than left for someone else to rediscover.

## 2026-12-19 -- P6D: hand-rolled CI steps over tauri-action, no explicit WiX/NSIS step
- **`desktop-app-windows` CI job hand-rolls its steps** (checkout, Node, Rust, `npm ci`/
  typecheck/lint/test/build, `npm run tauri build`, upload-artifact) rather than using
  `tauri-apps/tauri-action`. That action's primary design centers on building and
  attaching to a GitHub Release (tagName/releaseId-driven); nothing is being published or
  signed yet, so using it as a plain CI-verify job would mean working against its own
  grain for no real benefit, and its no-release behavior couldn't be verified from this
  sandbox anyway. Hand-rolling keeps every step's pass/fail visible and matches this
  file's two existing Python jobs' own style.
- **No explicit WiX/NSIS install step** before `npm run tauri build` -- Tauri's bundler
  downloads these itself on Windows when missing (documented behavior), and
  `windows-latest` runners have outbound internet access. Alternative: a dedicated
  `choco install wixtoolset nsis` step -- not added, to avoid an extra third-party
  package-manager dependency that may not be needed; flagged as the main real unknown
  this job's first actual run needs to confirm (if it turns out to be needed, it is a
  one-line addition, not a redesign).
- **`Swatinem/rust-cache@v2` added** (not explicitly asked for) to avoid a full
  dependency-tree recompile on every CI run, given a cold Rust+Tauri build is by far the
  slowest thing in this workflow. Low risk, well-known maintained action.
- **Root `README.md`'s `## Status` table**: three rows corrected by the orchestrator
  (not 6D's own agent, which correctly flagged them as out of its assigned scope rather
  than silently changing something it wasn't asked to touch) since they were plainly
  stale by this point in the night (claiming Phase 3's voice-edit commands and Phase 5/6's
  backend+desktop app were still "Planned" when all three had since shipped).
Why safest/simplest to change later: the CI design choices are both reversible (switching
to `tauri-action` later, or adding a Chocolatey step, are small diffs) and transparent
(every step's intent is readable directly from the YAML); the README fix just makes an
existing table match reality already documented elsewhere in this same file.

## 2026-12-19 -- P7A: probe uses its own timeout, llm_available reused, llm_min_words counts rule-cleaned text
- **The speed probe's own network timeout is a separate, generous 20s ceiling, not
  `config.llm_timeout_s`** -- if the probe used the dictation budget as its own timeout,
  a merely-slow (not hung) model would just raise `LLMTimeout` right at that budget, and
  the log message could never report real numbers ("a {probe_ms}ms test took longer than
  the {timeout_ms}ms budget" needs an actual `probe_ms`). A genuinely hung/unreachable
  Ollama is still caught via the `LLMTimeout`/`LLMError` except-branch either way.
- **A probe-triggered disable is reflected through the existing `llm_available` status
  field** (`real_factory()` in `vaani/server/engine.py`), not a new field -- matches how
  "Ollama unreachable" already surfaces, and avoids a riskier `build_session()` signature
  change (returning `(session, info)` like `real_factory` does) that would touch all four
  of its call sites (CLI, `/transcribe-file`, `vaani/desktop/app.py`, `engine.py`) for one
  read-back value a plain `session.llm_active` property already gives cheaply.
- **`llm_min_words` counts the rule-cleaned text's words, not the raw transcriber
  output** -- consistent with what is actually being decided (whether to bother running
  the LLM to improve this already-cleaned text further), and avoids filler words
  inflating the count artificially.
- **`llm_min_words=8`'s real behavior change on existing tests and `benchmark/llm_bench.
  py`**: many short synthetic utterances throughout the existing suite would otherwise be
  silently rerouted from the LLM path to the rules path by this new default. Fixed with
  explicit, commented config overrides in the affected tests/benchmark tool rather than
  weakening the mandated default -- `benchmark/run.py` (the real end-to-end pipeline
  runner) was deliberately left alone, since mirroring real dictation's skip-logic is
  exactly what it should do; only `benchmark/llm_bench.py` (whose whole job is measuring
  LLM latency over *every* given text) needed the override.
Why safest/simplest to change later: all four choices are narrow and reversible (a
separate probe timeout constant, one existing status field reused instead of a new one,
a word-count source that matches the actual decision being made, and test-only config
overrides) with no change to any documented API shape or to voice-edit commands, which
remain fully independent (confirmed by an empty diff under `vaani/commands/`).

## 2026-12-19 -- P7B: logging lives in its own module, CLI-only debug flags, two privacy gates
- **`vaani/logging_setup.py` is a new top-level module**, not a sibling function in
  `vaani/server/store.py` (where `app_data_dir()`/`VAANI_HOME` conventions already live).
  Logging needs to be set up by `vaani/desktop/app.py` too, which doesn't otherwise
  depend on `vaani/server/`; and `threading.excepthook`/`transcripts_enabled()` don't fit
  that module's existing settings/history-persistence scope.
- **`--debug`/`--log-text` are CLI-only flags, not a persisted `settings.json` field.**
  Considered adding them to `SettingsStore`, rejected: a per-launch diagnostic toggle
  isn't a durable preference, and persisting it would have meant touching
  `_validate()`/the env-var surface/`RESTART_FIELDS`/`docs/API.md` for little benefit --
  easy to add later if the owner actually wants it to persist across launches.
- **Two independent privacy gates (`--debug` level AND a separate `--log-text` flag)**,
  not one: `--debug` alone must never newly expose transcript text (it is for
  timings/internals) -- enforced structurally, not just by convention: the one place
  transcript text can reach `logging` (`real_factory()`'s `_log_text` closure) checks
  `transcripts_enabled()` itself and calls `.debug()` directly, never routed through the
  generic `log()`/`.info()` channel other code paths use.
- **"Ollama not running" (one of the six named friendly-error cases) judged already
  adequate**, left unchanged -- `build_session()`'s existing `"LLM disabled: Ollama not
  running"` line already is the friendly message, and several existing tests assert on
  that exact string.
- **Thread-exception coverage via one global `threading.excepthook`**, not wrapping every
  individual `threading.Thread(target=...)` call site -- covers every thread anywhere in
  the process, present and future, with one mechanism; `vaani/desktop/hotkey.py`'s three
  threads (already self-wrapped with a deliberate `except Exception: pass` for a
  low-level per-keystroke hook callback) were left as-is rather than risking performance/
  reentrancy issues there for no real benefit.
Why safest/simplest to change later: a new small module, a CLI-only (not persisted)
surface, and a global exception hook are all additive and don't change any existing
public behavior; a genuine privacy bug was found during this work (`_safe_emit`'s `%r`
event repr leaking transcript text into an ungated log path) and fixed at its exact
source rather than papered over.

## 2026-12-19 -- P7C: one-folder PyInstaller build, externalBin + resources, Linux-only placeholder
- **One-folder (`--onedir`), not one-file, PyInstaller build** -- a one-file build
  re-extracts its entire payload into a temp directory on every single launch, both slow
  to start (dictation's whole point is a fast, responsive hotkey flow) and hard to debug;
  the task spec itself explicitly allows one-folder.
- **`--collect-all` used for `ctranslate2`/`openwakeword` rather than a narrower
  `--collect-data`/`--collect-binaries`** -- these are exactly the well-known PyInstaller
  pain-point packages (native, dlopen'd libraries and/or `importlib.util.find_spec()`-only
  discovery that static analysis misses); correctness over a minimal flag set, especially
  since a narrower flag was tried first for `openwakeword` and demonstrably failed.
- **`tauri.conf.json`'s `externalBin` (the exe) combined with a separate `bundle.
  resources` entry (the one-folder build's `_internal/` companion directory)**, since
  `externalBin` only supports a single file, not a directory. This exact combination's
  on-disk placement (whether `_internal/` really lands next to the installed exe) is
  explicitly flagged as NOT independently verified -- Tauri's own docs site wasn't
  reachable from this sandbox to confirm it beyond reading `tauri-build`'s installed
  source and its own doc comments. The next real Windows CI run is what actually confirms
  this, not an assumption carried forward as fact.
- **A Linux-only placeholder binary committed** (this sandbox's own Rust host triple,
  a tiny stub, plus an empty `_internal/.gitkeep`) so `cargo check`/`test` work in this
  Linux sandbox without requiring a PyInstaller run first -- found by reading
  `tauri-build`'s actual source that both `externalBin` and `resources` hard-fail if
  their target is missing on disk for the current triple, but an *existing, empty*
  directory does not error. No Windows placeholder was committed, since the
  `desktop-app-windows` CI job now always runs the real PyInstaller build before any
  `cargo`/`tauri build` step on that runner, making a Windows placeholder dead weight.
Why safest/simplest to change later: every choice here is either a well-documented
PyInstaller convention (onedir, `--collect-all` for known-hard packages) or an explicitly
flagged, easy-to-revisit unknown (the resources-directory placement) rather than a
silent assumption; the Linux placeholder is scoped to exactly the one platform that
needs it to keep local `cargo check` working, with no effect on what the real Windows
build actually ships.

## 2026-12-19 -- P7-review: gitignore gap fixed; privacy/probe/settings scope named, not changed
Independent review of 7A/7B/7C found one cheap, worth-fixing gap and four scope/
robustness notes worth recording honestly rather than silently leaving undocumented or
over-engineering a fix for a theoretical risk. Full detail in `docs/OVERNIGHT_LOG.md`'s
"Independent review of 7A/7B/7C" entry.
- **Fixed**: `desktop-app/.gitignore` only protected the Windows sidecar filename
  pattern, leaving the committed Linux placeholder's own path unprotected against a real
  local build silently landing there and then being committed. Added matching ignore
  patterns plus a loud warning in `binaries/README.md`. Alternative considered: delete
  the Linux placeholder entirely and find another way to satisfy `cargo check` in this
  sandbox -- rejected, since the placeholder is the whole reason local `cargo check`
  works without a prior PyInstaller run; the real risk was the missing ignore rule, not
  the placeholder's existence.
- **Not fixed, deliberately**: 7B's privacy gates are call-site-discipline, not
  framework-enforced (any unaudited `logger.exception()` elsewhere in the codebase
  bypasses both gates, since the handler is attached to the root logger). No
  currently-exploitable leak was found. Decision: name this honestly in the log rather
  than add a speculative `logging.Filter`/redaction layer for a gap that is currently
  theoretical -- a redaction filter is itself new code that could have its own bugs
  (e.g. redacting something it shouldn't, or missing a format it should catch), and
  "add defensive code for a risk with no concrete trigger yet" cuts against this
  project's own anti-speculative-abstraction discipline. Revisit if a real path is ever
  found.
- **Not fixed, deliberately**: the LLM speed probe's representativeness limits and the
  settings-API gap for `llm_fewshot`/`llm_min_words` are both intentional scope (7A never
  claimed otherwise) -- the fix here is honest wording in 7E's docs, not new code.
- **Not fixed**: `tests/test_logging_setup.py`'s module-global reset gap -- no live bug,
  left for whoever next writes a test that reads the real `transcripts_enabled()` directly.
Why safest/simplest to change later: the one real fix (gitignore) is narrow and additive;
every "not fixed" item is a named, written-down risk rather than a silent one, which is
cheaper and safer than guessing at speculative code to close a gap nothing has actually
hit yet.
