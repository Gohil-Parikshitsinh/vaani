"""Tests for vaani.desktop.audio: pure logic only (FrameAssembler, StreamResampler,
PrerollGate, resolve_device). MicrophoneSource itself needs real hardware and is only
exercised by tests/live_audio.py and the VAANI_TEST_MIC=1 real-device test below.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import unittest

import numpy as np

from vaani.desktop.audio import (
    FrameAssembler,
    PrerollGate,
    StreamResampler,
    resolve_device,
)
from vaani.desktop.interfaces import AudioError
from vaani.dictation.types import FRAME_SAMPLES, SAMPLE_RATE


class FrameAssemblerTests(unittest.TestCase):
    def test_exact_multiple_emits_frames_with_no_carry(self) -> None:
        fa = FrameAssembler()
        block = np.arange(FRAME_SAMPLES * 2, dtype=np.int16)
        frames = fa.push(block)
        self.assertEqual(len(frames), 2)
        self.assertTrue(np.array_equal(frames[0], block[:FRAME_SAMPLES]))
        self.assertTrue(np.array_equal(frames[1], block[FRAME_SAMPLES:]))
        # carry is empty: another block starts a fresh frame rather than continuing one
        more = fa.push(np.zeros(FRAME_SAMPLES, dtype=np.int16))
        self.assertEqual(len(more), 1)

    def test_odd_block_sizes_carry_remainder_across_calls(self) -> None:
        fa = FrameAssembler()
        rng = np.random.default_rng(0)
        all_samples = []
        frames: list[np.ndarray] = []
        for n in (100, 500, 412, 512, 1, 37):
            block = rng.integers(-1000, 1000, size=n, dtype=np.int16)
            all_samples.append(block)
            frames.extend(fa.push(block))
        total_in = sum(len(b) for b in all_samples)
        # every emitted frame is exactly FRAME_SAMPLES long
        self.assertTrue(all(len(f) == FRAME_SAMPLES for f in frames))
        # concatenated output is a prefix of the concatenated input (remainder carried, not lost)
        concatenated_in = np.concatenate(all_samples)
        concatenated_out = np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)
        self.assertTrue(np.array_equal(concatenated_out, concatenated_in[: len(concatenated_out)]))
        self.assertEqual(len(concatenated_out), (total_in // FRAME_SAMPLES) * FRAME_SAMPLES)

    def test_stereo_int16_is_downmixed_by_averaging_channels(self) -> None:
        fa = FrameAssembler(frame_samples=4)
        left = np.array([100, -100, 200, -200], dtype=np.int16)
        right = np.array([300, 100, -200, 200], dtype=np.int16)
        stereo = np.stack([left, right], axis=1)
        frames = fa.push(stereo)
        self.assertEqual(len(frames), 1)
        expected = ((left.astype(np.float64) + right.astype(np.float64)) / 2.0).astype(np.int16)
        self.assertTrue(np.array_equal(frames[0], expected))

    def test_float_input_is_scaled_and_converted_to_int16(self) -> None:
        fa = FrameAssembler(frame_samples=4)
        block = np.array([1.0, -1.0, 0.5, -0.5], dtype=np.float32)
        frames = fa.push(block)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].dtype, np.int16)
        self.assertEqual(int(frames[0][0]), 32767)
        self.assertEqual(int(frames[0][1]), -32767)

    def test_float_stereo_downmix_then_scale(self) -> None:
        fa = FrameAssembler(frame_samples=2)
        stereo = np.array([[1.0, -1.0], [0.5, 0.5]], dtype=np.float32)
        frames = fa.push(stereo)
        self.assertEqual(len(frames), 1)
        self.assertEqual(int(frames[0][0]), 0)  # mean(1.0, -1.0) == 0
        self.assertEqual(int(frames[0][1]), 16383)  # mean(0.5, 0.5) == 0.5 -> scaled to int16

    def test_reset_clears_carry(self) -> None:
        fa = FrameAssembler()
        fa.push(np.zeros(100, dtype=np.int16))
        fa.reset()
        frames = fa.push(np.zeros(FRAME_SAMPLES, dtype=np.int16))
        self.assertEqual(len(frames), 1)  # no leftover 100 samples mixed in

    def test_unsupported_dtype_raises(self) -> None:
        fa = FrameAssembler()
        with self.assertRaises(ValueError):
            fa.push(np.zeros(10, dtype=np.int32))

    def test_bad_ndim_raises(self) -> None:
        fa = FrameAssembler()
        with self.assertRaises(ValueError):
            fa.push(np.zeros((2, 2, 2), dtype=np.int16))


class StreamResamplerTests(unittest.TestCase):
    def test_identity_when_rates_match(self) -> None:
        rs = StreamResampler(16000, 16000)
        block = np.array([1, 2, 3, -4], dtype=np.int16)
        out = rs.push(block)
        self.assertTrue(np.array_equal(out, block))

    def _assert_length_accuracy(self, src_rate: int, dst_rate: int, trials: int = 10) -> None:
        rng = np.random.default_rng(42)
        worst_diff = 0.0
        for _ in range(trials):
            rs = StreamResampler(src_rate, dst_rate)
            total_in = 0
            total_out = 0
            for _ in range(100):
                n = int(rng.integers(1, 400))
                block = rng.integers(-32768, 32767, size=n, dtype=np.int16)
                out = rs.push(block)
                total_in += n
                total_out += len(out)
            expected = total_in * dst_rate / src_rate
            worst_diff = max(worst_diff, abs(total_out - expected))
        self.assertLessEqual(worst_diff, 1.0, f"{src_rate}->{dst_rate}: diff {worst_diff} exceeds 1 sample")

    def test_length_accuracy_48000_to_16000(self) -> None:
        self._assert_length_accuracy(48000, 16000)

    def test_length_accuracy_44100_to_16000(self) -> None:
        self._assert_length_accuracy(44100, 16000)

    def _sine(self, rate: int, seconds: float, freq: float = 440.0) -> np.ndarray:
        t = np.arange(int(rate * seconds)) / rate
        return (np.sin(2 * np.pi * freq * t) * 20000).astype(np.int16)

    def test_no_jump_at_block_boundaries(self) -> None:
        """Resampling in arbitrary-sized chunks must give bit-identical output to
        resampling the whole signal in one call: chunking introduces no clicks or drift."""
        for src_rate in (48000, 44100):
            with self.subTest(src_rate=src_rate):
                sine = self._sine(src_rate, seconds=2.0)

                whole = StreamResampler(src_rate, 16000).push(sine)

                rng = np.random.default_rng(7)
                chunked_rs = StreamResampler(src_rate, 16000)
                chunks = []
                i = 0
                while i < len(sine):
                    n = int(rng.integers(32, 600))
                    chunks.append(sine[i : i + n])
                    i += n
                pieces = [chunked_rs.push(c) for c in chunks]
                chunked = np.concatenate(pieces)

                self.assertTrue(np.array_equal(whole, chunked))

    def test_reset_clears_state(self) -> None:
        rs = StreamResampler(48000, 16000)
        rs.push(np.ones(1000, dtype=np.int16) * 100)
        rs.reset()
        out_after_reset = rs.push(np.ones(1000, dtype=np.int16) * 100)
        rs2 = StreamResampler(48000, 16000)
        out_fresh = rs2.push(np.ones(1000, dtype=np.int16) * 100)
        self.assertTrue(np.array_equal(out_after_reset, out_fresh))


class PrerollGateTests(unittest.TestCase):
    def _frame(self, value: int) -> np.ndarray:
        return np.full(FRAME_SAMPLES, value, dtype=np.int16)

    def test_preroll_released_in_order_on_start(self) -> None:
        gate = PrerollGate(preroll_frames=3)
        for i in range(5):
            gate.push(self._frame(i))  # idle: only the last 3 are kept
        gate.start()
        released = [int(gate.read(0.1)[0]) for _ in range(3)]
        self.assertEqual(released, [2, 3, 4])
        self.assertIsNone(gate.read(0.05))

    def test_live_frames_forwarded_after_start(self) -> None:
        gate = PrerollGate(preroll_frames=0)
        gate.start()
        gate.push(self._frame(9))
        frame = gate.read(0.2)
        self.assertIsNotNone(frame)
        self.assertEqual(int(frame[0]), 9)

    def test_push_while_idle_is_buffered_not_dropped_until_overflow(self) -> None:
        gate = PrerollGate(preroll_frames=2)
        gate.push(self._frame(1))
        gate.push(self._frame(2))
        gate.push(self._frame(3))  # evicts 1
        gate.start()
        released = [int(gate.read(0.1)[0]) for _ in range(2)]
        self.assertEqual(released, [2, 3])

    def test_stop_clears_unread_queue_and_returns_to_idle(self) -> None:
        gate = PrerollGate(preroll_frames=2)
        gate.start()
        gate.push(self._frame(1))
        gate.push(self._frame(2))
        gate.stop()
        self.assertIsNone(gate.read(0.05))
        # idle again: pushes go back to the preroll ring, not the live queue
        gate.push(self._frame(5))
        gate.start()
        self.assertEqual(int(gate.read(0.1)[0]), 5)

    def test_read_times_out_when_nothing_available(self) -> None:
        gate = PrerollGate(preroll_frames=0)
        gate.start()
        self.assertIsNone(gate.read(0.05))

    def test_read_without_start_returns_none(self) -> None:
        gate = PrerollGate(preroll_frames=0)
        gate.push(self._frame(1))
        self.assertIsNone(gate.read(0.05))

    def test_concurrent_push_and_read_from_two_threads(self) -> None:
        gate = PrerollGate(preroll_frames=0)
        gate.start()
        n = 500
        received: list[int] = []
        stop_reading = threading.Event()

        def producer() -> None:
            for i in range(n):
                gate.push(self._frame(i))

        def consumer() -> None:
            while len(received) < n and not stop_reading.is_set():
                frame = gate.read(1.0)
                if frame is not None:
                    received.append(int(frame[0]))

        t_producer = threading.Thread(target=producer)
        t_consumer = threading.Thread(target=consumer)
        t_consumer.start()
        t_producer.start()
        t_producer.join(timeout=10)
        t_consumer.join(timeout=10)
        stop_reading.set()

        self.assertEqual(received, list(range(n)))


class ResolveDeviceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.devices = [
            {"name": "Built-in Microphone Array", "max_input_channels": 2},
            {"name": "USB Headset Mic", "max_input_channels": 1},
            {"name": "Speakers", "max_input_channels": 0},
        ]

    def test_none_means_default(self) -> None:
        self.assertIsNone(resolve_device(None, self.devices))

    def test_digit_string_is_used_as_index_unchecked(self) -> None:
        self.assertEqual(resolve_device("1", self.devices), 1)
        self.assertEqual(resolve_device("42", self.devices), 42)

    def test_substring_match_is_case_insensitive(self) -> None:
        self.assertEqual(resolve_device("usb", self.devices), 1)
        self.assertEqual(resolve_device("HEADSET", self.devices), 1)

    def test_no_match_raises_with_device_listing(self) -> None:
        with self.assertRaises(AudioError) as ctx:
            resolve_device("nonexistent", self.devices)
        message = str(ctx.exception)
        self.assertIn("Built-in Microphone Array", message)
        self.assertIn("USB Headset Mic", message)
        self.assertNotIn("Speakers", message)  # not input-capable

    def test_ambiguous_match_raises_with_device_listing(self) -> None:
        with self.assertRaises(AudioError) as ctx:
            resolve_device("mic", self.devices)
        message = str(ctx.exception)
        self.assertIn("Built-in Microphone Array", message)
        self.assertIn("USB Headset Mic", message)

    def test_negative_index_string_is_accepted(self) -> None:
        self.assertEqual(resolve_device("-1", self.devices), -1)


@unittest.skipUnless(os.environ.get("VAANI_TEST_MIC") == "1", "set VAANI_TEST_MIC=1 to test a real microphone")
class RealMicrophoneTests(unittest.TestCase):
    """Opens the real default microphone briefly. Requires sounddevice, a working audio
    backend and an actual input device -- only meaningful on the owner's machine."""

    def test_open_read_close_real_device(self) -> None:
        from vaani.desktop.audio import MicrophoneSource
        from vaani.desktop.settings import DesktopSettings

        source = MicrophoneSource(DesktopSettings())
        source.open()
        try:
            source.start_capture()
            frame = source.read(2.0)
            self.assertIsNotNone(frame, "no audio captured from the real microphone in 2s")
            self.assertEqual(len(frame), FRAME_SAMPLES)
            self.assertEqual(frame.dtype, np.int16)
        finally:
            source.stop_capture()
            source.close()


class NoHeavyImportTests(unittest.TestCase):
    def test_import_audio_module_does_not_import_sounddevice(self) -> None:
        code = (
            "import sys\n"
            "sys.path.insert(0, '.')\n"
            "import vaani.desktop.audio\n"
            "assert 'sounddevice' not in sys.modules, sorted(sys.modules)\n"
            "print('ok')\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", code],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
