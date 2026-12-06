"""Wake word detection with openWakeWord. Feed it 1280-sample int16 frames at 16 kHz."""
import os
import time

from . import config


class WakeWord:
    def __init__(self):
        import openwakeword
        from openwakeword.model import Model

        name = config.WAKE_MODEL
        self.key = os.path.splitext(os.path.basename(name))[0]  # custom .onnx path -> its file stem
        try:
            self.model = Model(wakeword_models=[name], inference_framework="onnx")
        except Exception:
            openwakeword.utils.download_models()  # first run: fetch the pretrained models
            self.model = Model(wakeword_models=[name], inference_framework="onnx")
        self._last = 0.0

    def process(self, frame):
        scores = self.model.predict(frame)
        hit = any(self.key in k and v >= config.WAKE_THRESHOLD for k, v in scores.items())
        if hit and time.time() - self._last > 2.0:  # 2 s cooldown against double triggers
            self._last = time.time()
            if hasattr(self.model, "reset"):
                self.model.reset()
            return True
        return False
