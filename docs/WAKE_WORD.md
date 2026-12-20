# Training a custom "Hey Vaani" wake word

This is an instruction manual for the owner, to follow later on his own machine or a Colab account.
**Nothing in this file was run tonight.** This autonomous run has no GPU, no interactive Colab session,
and no way to validate a trained `.onnx` file against real audio -- training a wake word model and
leaving it uncommitted/unverified would violate the same "never guess" rule this project applies to
WER/latency numbers (see `CLAUDE.md`). So this is research and a plan, not a result.

Today Vaani uses openWakeWord's built-in "hey jarvis" model (see `vaani/wake.py` and the Configuration
table in the root `README.md`). This file is about replacing it with a custom "Hey Vaani" model, which
openWakeWord supports without any code changes on Vaani's side -- see "Using a custom model" below.

## What openWakeWord actually is, and what it ships

The project is [dscripka/openWakeWord](https://github.com/dscripka/openWakeWord) (the same package
`vaani/wake.py` imports and `vaani/dictation/vad.py` depends on for its bundled Silero VAD asset). Its
README documents an "automated utility that greatly simplifies the process of training custom models,"
available as:

- A **Google Colab notebook** -- linked directly from the openWakeWord README as
  [this Colab link](https://colab.research.google.com/drive/1q1oe2zOyZp7UsB3jJiQ1IFn8z5YfjwEb?usp=sharing).
  The README describes it as producing "a custom model very quickly (<1 hour)" with "no... development
  experience" required, but warns performance "may be low in some deployment scenarios."
- [`notebooks/automatic_model_training.ipynb`](https://github.com/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb)
  in the repo itself -- the same pipeline as the Colab notebook, "in more detail," with more
  customization (dataset size, training steps, augmentation).
- [`notebooks/training_models.ipynb`](https://github.com/dscripka/openWakeWord/blob/main/notebooks/training_models.ipynb)
  -- an educational walkthrough of the concepts. The README explicitly says this one "is not intended
  for training production models."
- [`docs/synthetic_data_generation.md`](https://github.com/dscripka/openWakeWord/blob/main/docs/synthetic_data_generation.md)
  and the separate [synthetic_speech_dataset_generation](https://github.com/dscripka/synthetic_speech_dataset_generation)
  repo, which generate the training clips (see below).
- [`docs/custom_verifier_models.md`](https://github.com/dscripka/openWakeWord/blob/main/docs/custom_verifier_models.md)
  -- an optional second-stage filter trained on a specific voice, separate from the wake word model
  itself. Not needed for a first attempt.

A community-curated collection of already-trained models (not "Hey Vaani", but useful as a reference)
lives at [fwartner/home-assistant-wakewords-collection](https://github.com/fwartner/home-assistant-wakewords-collection).
If a custom model turns out to be more trouble than it's worth, the project's maintainer has also
offered in the repo's discussions to train specific wake words on request by opening a GitHub issue.

## How the training data is actually generated (no real recordings needed)

openWakeWord's shipped models were trained on **100% synthetic speech** -- the README states this
explicitly. There is no need to record hundreds of "Hey Vaani" clips by hand. The approach, per
`docs/synthetic_data_generation.md`:

- Positive clips (the target phrase) are generated with text-to-speech models -- specifically
  **NVIDIA WaveGlow** and **VITS** -- run with raised sampling variability (temperature-like
  hyperparameters) so the same phrase comes out sounding like many different speakers, and with
  **spherical interpolation of speaker embeddings** to blend between voices and go beyond the
  speakers the TTS models were originally trained on (the doc notes this occasionally produces a
  "gravelly" artifact in the audio -- an expected trade-off, not a bug to chase).
- A minimum of "several thousand" synthetic positive clips is recommended; the README says
  performance "seems to increase smoothly with increasing dataset size."
- Negative data (everything that is *not* the wake word -- the shipped models used roughly 30,000
  hours of speech, noise, and music) is what makes the model reject ordinary speech; the training
  notebooks pull this from existing public datasets rather than requiring the owner to collect it.
- Because the TTS models are English-only, this pipeline is **English-only** today -- the README
  says so directly. Training "Hey Vaani" with a Hindi or Gujarati accent target is not something the
  stock pipeline supports; "Hey Vaani" said in a neutral/English pronunciation is the realistic first
  target.
- The models are additionally trained with background noise mixed in to improve robustness in noisy
  rooms (relevant for dictation use, which already runs in real rooms, not a quiet lab).

One real, first-hand account of using this pipeline (GitHub
[discussion #45](https://github.com/dscripka/openWakeWord/discussions/45), training a "hey floyd" wake
word) is worth reading before starting: the author needed about 3,000 synthetic clips (not the "few
hundred" they tried first, which failed with tensor-size errors) combined with roughly 100 of their own
recordings, hit TTS setup problems on Windows (missing `espeak` dependency, silent WaveGlow output) and
ended up running the pipeline on Ubuntu instead, and needed Python 3.10 specifically for the Windows
side of their setup. Vaani's owner's live-check machine is Windows -- expect similar setup friction if
training locally rather than in Colab, and budget time for notebook debugging in general; the author's
own note was "expect the notebook to need debugging if you are new to notebooks."

## Time and GPU needed (what's actually documented, not guessed)

- The Colab notebook workflow is designed to run on **Google Colab's free tier**. The
  `automatic_model_training.ipynb` notebook's own comment for the synthetic-clip-generation step says
  it "should take ~10 minutes on a free Google Colab instance with a T4 GPU."
  - **Not verified**: no end-to-end time for the full pipeline (clip generation + augmentation +
    training combined) is given anywhere in the official docs found during this research. The README's
    "<1 hour" figure is for the simplified, no-coding Colab notebook specifically, not the detailed
    one, and is the project's own estimate, not an independent measurement.
  - **Not verified**: the exact number of training steps used by the quick Colab notebook isn't shown
    in the README; the detailed notebook (`automatic_model_training.ipynb`) sets `config["steps"] =
    10000` as its own example, with the notebook's text noting "the model will only be trained for
    10,000 steps" (described as modest, intended for a first attempt, not a maximally-tuned model).
  - **Not verified, but worth flagging**: a Home Assistant community post found during this research
    claims the official Colab notebook has "bit-rotted" since its 2023 release and fails out of the
    box for several reasons, and links alternative, community-patched Colab notebooks instead (not
    checked here, and only one third-party community project was skimmed -- it had a single GitHub
    star at the time of writing, so treat any such fork as unverified and secondary to the official
    one). This is exactly the kind of claim that needs re-checking by hand before relying on it --
    if the official notebook linked above errors out, search `dscripka/openWakeWord`'s GitHub
    Discussions for current workarounds before assuming the pipeline itself doesn't work.
- No GPU is required to *use* a trained model (Vaani already runs openWakeWord inference on CPU,
  same as Whisper) -- GPU is only useful to speed up *training*, and only matters for the Colab
  session, not for anything on the owner's own Windows PC.

## How to use a custom model once trained (already supported today)

No code changes are needed. `vaani/config.py` reads:

```python
WAKE_MODEL = os.getenv("VAANI_WAKE", "hey_jarvis")
WAKE_THRESHOLD = float(os.getenv("VAANI_WAKE_THRESHOLD", "0.5"))
```

and `vaani/wake.py`'s `WakeWord.__init__` passes `WAKE_MODEL` straight to openWakeWord's
`Model(wakeword_models=[name], inference_framework="onnx")` -- `name` can be either a built-in model
name (`hey_jarvis`, `alexa`, `hey_mycroft`) or a path to any `.onnx` file, including a custom-trained
one. `WakeWord.process()` then matches on `self.key`, the file's basename stem (e.g. a model saved as
`hey_vaani.onnx` is matched by the key `hey_vaani` in openWakeWord's output scores), so the trained
model's file name does not need to match anything in Vaani's code.

Once training produces `hey_vaani.onnx` (training notebooks export both `.onnx` and `.tflite`; Vaani's
`wake.py` always loads with `inference_framework="onnx"`, so keep the `.onnx` export):

```powershell
$env:VAANI_WAKE="C:\path\to\hey_vaani.onnx"
python -m vaani
```

If it's missing the wake word, or triggering on unrelated speech, tune sensitivity with the existing
threshold variable (already documented in the root `README.md`'s Configuration table):

```powershell
$env:VAANI_WAKE_THRESHOLD="0.3"   # lower = more sensitive (more false accepts)
```

`config.WAKE_THRESHOLD` defaults to `0.5`; lower it if "Hey Vaani" is being missed, raise it if it
fires on unrelated speech or background noise.

## Suggested order of operations (for the owner, later)

1. Open the official Colab notebook linked above. If it errors immediately, check
   `dscripka/openWakeWord`'s GitHub Discussions/Issues for current fixes before switching to a
   third-party fork.
2. Generate the "Hey Vaani" clip set and train a first model using the notebook's defaults -- don't
   tune hyperparameters on a first attempt.
3. Download the resulting `.onnx` file to the Windows PC.
4. Point `VAANI_WAKE` at it and run `python -m vaani` (or `python -m vaani dictate`) for a live check:
   say "Hey Vaani" several times in a normal room, and separately talk normally without it, to get a
   feel for both the miss rate and the false-accept rate -- there is no automated test for this in the
   repo (wake-word accuracy depends on live mic/room acoustics, which this autonomous run cannot
   reproduce; see `tests/live_hotkey.py`-style "owner-run live checks" elsewhere in the repo for the
   pattern this follows).
5. Adjust `VAANI_WAKE_THRESHOLD` based on what's observed, rather than guessing a number up front.
6. If results are poor, the README's `docs/custom_verifier_models.md` second-stage verifier is the
   documented next step, not a from-scratch retrain.

## Sources

- [dscripka/openWakeWord](https://github.com/dscripka/openWakeWord) -- the project Vaani depends on
  (README, training section).
- [notebooks/automatic_model_training.ipynb](https://github.com/dscripka/openWakeWord/blob/main/notebooks/automatic_model_training.ipynb)
  -- the detailed/customizable training notebook (10-minute clip-generation estimate, 10,000-step
  example config).
- [notebooks/training_models.ipynb](https://github.com/dscripka/openWakeWord/blob/main/notebooks/training_models.ipynb)
  -- educational notebook, explicitly not for production models.
- [docs/synthetic_data_generation.md](https://github.com/dscripka/openWakeWord/blob/main/docs/synthetic_data_generation.md)
  -- the TTS/synthetic-data approach (WaveGlow, VITS, speaker-embedding interpolation).
- [docs/custom_verifier_models.md](https://github.com/dscripka/openWakeWord/blob/main/docs/custom_verifier_models.md)
  -- optional second-stage per-voice verifier.
- [Google Colab notebook, linked from the openWakeWord README](https://colab.research.google.com/drive/1q1oe2zOyZp7UsB3jJiQ1IFn8z5YfjwEb?usp=sharing)
  -- the quick, no-coding training workflow ("<1 hour", per the README).
- [GitHub discussion #45, "Experience with Training Custom Wakeword"](https://github.com/dscripka/openWakeWord/discussions/45)
  -- a first-hand account of dataset size, OS/Python setup problems, and tips.
- [fwartner/home-assistant-wakewords-collection](https://github.com/fwartner/home-assistant-wakewords-collection)
  -- community-trained models, useful as a reference, not a source of "Hey Vaani" itself.
