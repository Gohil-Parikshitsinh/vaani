"""Mic + wake word check. Run from the project folder:  python diagnose.py [device_index]
Shows your microphones, a live volume bar and the live wake word score."""
import sys

import numpy as np
import sounddevice as sd

from vaani import config
from vaani.wake import WakeWord

print(sd.query_devices())
device = int(sys.argv[1]) if len(sys.argv) > 1 else None
info = sd.query_devices(device, "input")
print(f"\nUsing input device: {info['name']}  (pass a different index to change it)")
print(f"Say '{config.WAKE_MODEL}' (e.g. 'hey jarvis') clearly. Ctrl+C to stop.\n")

wake = WakeWord()
best = 0.0
with sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1, dtype="int16",
                    blocksize=config.FRAME, device=device) as stream:
    try:
        while True:
            frame = stream.read(config.FRAME)[0][:, 0]
            rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
            scores = wake.model.predict(frame)
            score = max((v for k, v in scores.items() if wake.key in k), default=0.0)
            best = max(best, score)
            bar = "#" * min(40, int(rms / 100))
            flag = "  <-- WAKE WORD!" if score >= config.WAKE_THRESHOLD else ""
            print(f"\rvolume {rms:6.0f} {bar:<40} score {score:.2f} (best {best:.2f}){flag}   ", end="")
    except KeyboardInterrupt:
        print("\nbest score:", round(best, 2))
