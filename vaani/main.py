"""Main loop: wait for the wake word -> capture the command -> transcribe -> parse -> act."""
import queue
import time

import numpy as np

from . import actions, config, intent

FRAME_S = config.FRAME / config.SAMPLE_RATE


def capture(q):
    """Collect audio until the speaker stops. Returns int16 samples, or None if nobody spoke."""
    for _ in range(int(0.4 / FRAME_S)):  # skip the tail of the wake word itself
        q.get()
    frames, started, silent, t0 = [], False, 0.0, time.time()
    while True:
        f = q.get()
        frames.append(f)
        rms = float(np.sqrt(np.mean(f.astype(np.float32) ** 2)))
        if rms > config.MIN_RMS:
            started, silent = True, 0.0
        elif started:
            silent += FRAME_S
        elapsed = time.time() - t0
        if started and silent >= config.SILENCE_S:
            break
        if not started and elapsed > config.START_TIMEOUT_S:
            return None
        if elapsed > config.MAX_COMMAND_S:
            break
    return np.concatenate(frames)


def run():
    import sounddevice as sd

    from .stt import Transcriber
    from .wake import WakeWord

    print("Loading models...")
    wake, stt = WakeWord(), Transcriber()
    q = queue.Queue()

    def on_audio(indata, frames, t, status):
        q.put(indata[:, 0].copy())

    print(f"Vaani is listening. Say the wake word ({config.WAKE_MODEL}), then a command. Ctrl+C to quit.")
    with sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16",
                        blocksize=config.FRAME, callback=on_audio):
        while True:
            if not wake.process(q.get()):
                continue
            print("\n* listening...")
            audio = capture(q)
            if audio is None:
                print("  (heard nothing)")
                continue
            text = stt(audio)
            print(f"  heard: {text!r}")
            todo = intent.parse_all(text)
            if not todo:
                fallback = intent.llm_parse(text)
                todo = [fallback] if fallback else []
            if not todo:
                print("  -> Sorry, I didn't understand that.")
            for i, action in enumerate(todo):
                result = actions.execute(action)
                if result:
                    print("  ->", result)
                if i < len(todo) - 1:
                    time.sleep(1.2)  # let the first app start before the next step
            while not q.empty():  # drop audio that piled up while we were busy
                q.get_nowait()
