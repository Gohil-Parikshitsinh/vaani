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
