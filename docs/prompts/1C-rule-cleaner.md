# PART 1C: Rule-based cleaner

Read docs/prompts/00-MASTER.md first. Its shared rules, git protocol, stop rules and definition of done apply.

## GOAL
A deterministic, instant text cleaner for English, Hindi (Devanagari and romanized) and Gujarati. It turns raw
Whisper output into readable text, and it is the safety net used whenever the LLM clean-up (1F) fails. It must be
conservative: when unsure, leave the text alone. It must never drop numbers, URLs, e-mail addresses or names.

## YOUR FILES (only these)
- vaani/dictation/cleaner.py
- tests/test_dictation_cleaner.py

## PUBLIC API
- `detect_script(text) -> Literal["latin", "devanagari", "gujarati", "mixed", "none"]` by Unicode block counts
  (Devanagari U+0900-097F, Gujarati U+0A80-0AFF; "mixed" when two scripts each exceed 20% of letters).
- `clean(text, language: str | None = None, *, profile: str = "neutral", hindi_danda: bool = False,
  spoken_punctuation: bool = True) -> str`
  - `language` None means infer from detect_script (latin -> "en", devanagari -> "hi", gujarati -> "gu").
  - `profile == "verbatim"` (code editors, terminals): only collapse whitespace and trim. Nothing else.
- Keep each step as its own small function so tests and 1F can call them individually.

## PIPELINE (in this order)
1. Normalize: Unicode NFC, collapse whitespace, trim, normalize curly quotes to straight quotes.
2. Protect: replace URLs, e-mail addresses, numbers with units/decimals/commas and anything in backticks with
   placeholders before any other step, and restore them at the end. No later step may touch them.
3. Self-corrections (conservative):
   a. Explicit retraction: "scratch that" / "delete that" / "ignore that" / "ये हटाओ" removes the clause before it
      (back to the previous sentence end or comma) together with the marker.
   b. Value correction: `<A> [,] <marker> [,] <B>` where A and B are BOTH numbers, number words, times ("5 pm",
      "पांच बजे") or dates, and marker is one of: "no", "no no", "sorry", "I mean", "actually", "नहीं", "नहीं नहीं",
      "ना", "मतलब", "ના", "ના ના", "એટલે". Keep B, drop A and the marker. Example: "meet at 5, no, 6 pm" ->
      "meet at 6 pm"; "कल पांच बजे, नहीं नहीं, छह बजे मिलते हैं" -> "कल छह बजे मिलते हैं".
   c. Anything else that only looks like a correction ("I said no, I mean it") stays untouched; 1F handles it.
4. Fillers:
   - Always removed when standalone: en "um", "umm", "uh", "uhh", "er", "erm", "hmm"; hi "उम्म", "अं", "हम्म";
     gu "હમ્મ", "અં".
   - Removed only at the start of a sentence or when set off by commas: en "like", "you know", "I mean", "so"
     (sentence start only), "basically"; hi "मतलब", "अच्छा तो", "तो" (sentence start only), romanized "matlab",
     "acha to"; gu "એટલે", "તો" (sentence start only).
   - Never remove a filler word that is part of a correction handled in step 3.
5. Spoken punctuation (when spoken_punctuation=True), case-insensitive, whole phrases only:
   en "comma", "full stop", "question mark", "exclamation mark", "new line", "new paragraph";
   hi "कॉमा", "पूर्ण विराम", "पूर्णविराम", "प्रश्नवाचक चिह्न", "नई लाइन"; gu "અલ્પવિરામ", "પૂર્ણવિરામ", "નવી લાઇન".
   Do NOT convert "period", "colon" or "dot" (too often real words). Attach marks to the previous word, fix spacing.
6. Repeated words: collapse an immediately repeated word ("the the" -> "the") ONLY in Latin script, and never for
   legitimate doubles. Keep a small documented allowlist that is never collapsed: "had had", "that that",
   "is is" (rare but valid), "very very", "bye bye", "so so", "no no" (unless consumed by step 3).
   NEVER collapse in Devanagari or Gujarati: reduplication is meaningful ("धीरे धीरे", "જલ્દી જલ્દી").
7. Casing (Latin only): capitalize sentence starts and standalone "i" -> "I"; do not lowercase anything.
8. Final punctuation: if the text does not end with punctuation, add "." ("।" instead for Hindi Devanagari when
   hindi_danda=True). Gujarati uses ".". Never add punctuation after a trailing URL/placeholder that would break it.
9. Restore placeholders, final whitespace/punctuation spacing fix (no space before , . ? ! ।).

## REQUIRED PROPERTIES
- Idempotent: clean(clean(x)) == clean(x) for every test input.
- Every digit sequence, URL and e-mail in the input appears unchanged in the output.
- Empty or whitespace-only input returns "".
- Runs in under 5 ms for a 500-character input (assert with a generous bound, e.g. 50 ms, to avoid flaky CI).

## TESTS (tests/test_dictation_cleaner.py)
- A golden table of at least 40 cases: ~15 English, ~10 Hindi (Devanagari), ~5 romanized Hindi, ~10 Gujarati,
  covering every step above, including "must stay unchanged" cases (meaningful "like", "so", "तो", real "no",
  reduplication, "period" as a word, code in backticks, URLs, e-mails, decimals like "3.5", "1,000").
- detect_script cases for each result value.
- verbatim profile only trims/collapses whitespace.
- The properties above, looped over the whole golden table.

## NOT IN SCOPE
LLM calls, dictionary corrections, translation, transliteration, number-word to digit conversion.

## OWNER LIVE TEST
None. If you had to make a judgment call on any rule (e.g. which doubles are allowed), list it in the summary so
the owner can review the behavior.
