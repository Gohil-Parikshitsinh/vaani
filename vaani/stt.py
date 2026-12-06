"""Offline speech-to-text with faster-whisper."""
import time

import numpy as np

from . import config

# Biases Whisper towards the vocabulary we actually expect.
_PROMPT = "open chrome, open YouTube, open VS Code, open calculator, search for, wake up the screen"


class Transcriber:
    def __init__(self):
        from faster_whisper import WhisperModel
        self.model = WhisperModel(config.WHISPER_MODEL, device="cpu", compute_type="int8")
        # warm-up so the first real command isn't slow
        segs, _ = self.model.transcribe(np.zeros(16000, dtype=np.float32),
                                        language="en", vad_filter=False)
        list(segs)

    def __call__(self, audio_int16):
        t0 = time.time()
        audio = audio_int16.astype(np.float32) / 32768.0
        segments, _ = self.model.transcribe(
            audio,
            language=config.LANGUAGE,
            beam_size=1,
            temperature=0.0,                  # no slow retry loop
            condition_on_previous_text=False,
            vad_filter=True,
            initial_prompt=_PROMPT,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        print(f"  (transcribed in {time.time() - t0:.1f}s)")
        return text
