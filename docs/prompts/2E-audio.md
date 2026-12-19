# PART 2E: Microphone capture

Read docs/prompts/20-MASTER-PHASE2.md first. Parallel with 2B, 2C, 2D. Needs 2A.

## GOAL
Deliver 16 kHz mono int16 frames of 512 samples to the dictation pipeline the instant the hotkey is pressed,
including the ~300 ms spoken just before or while pressing (so the first word is not cut), with no dropped audio.

## YOUR FILES
- vaani/desktop/audio.py
- tests/test_desktop_audio.py
- tests/live_audio.py

## Pure logic (tested online)
- `FrameAssembler`: accepts blocks of any length (int16 or float32, mono or multi-channel), downmixes to mono,
  converts to int16, and emits exact 512-sample frames, carrying the remainder to the next block.
- `StreamResampler(src_rate, dst_rate=16000)`: streaming linear resampler that keeps its fractional position and the
  last sample between blocks, so block boundaries produce no clicks or drift (output length over many blocks must
  match src_len * 16000 / src_rate within 1 sample). Identity when rates match.
- `PrerollGate(preroll_frames)`: while idle, keeps the most recent N frames in a ring buffer; `start()` releases the
  buffered frames first, then forwards live frames; `stop()` returns to idle and clears the queue of frames not yet
  read. Thread-safe (frames are pushed from the audio thread, read from the app thread) using queue.Queue.
- `resolve_device(spec: str | None, devices: list[dict]) -> int | None`: None -> default input; digits -> index;
  otherwise case-insensitive substring of an input-capable device name; ambiguous or missing -> AudioError listing
  the input devices.

## Windows/hardware layer (owner tests)
`MicrophoneSource(settings)` implementing AudioSource:
- `open()`: import sounddevice lazily; resolve the device; try a 16 kHz mono int16 InputStream; if the device
  rejects 16 kHz, open at its default rate and resample with StreamResampler. The PortAudio callback only converts
  and pushes into the gate (no blocking work). Count `status.input_overflow` into `overflows`.
- Always-open stream (opened once at app start) so pressing the hotkey has no device start-up delay.
- `read(timeout_s)`: next frame or None. `close()` stops and closes the stream; idempotent.
- Device errors or disconnects during capture raise AudioError on the next read with a clear message.
- Note in the docstring: the wake-word assistant (`python -m vaani`) also opens the microphone; dictation and the
  assistant are separate commands for now.

## TESTS
tests/test_desktop_audio.py (pure): assembler with odd block sizes, stereo, float input, remainder carry;
resampler 48000->16000 and 44100->16000 length accuracy over 100 random blocks and continuity of a sine wave
(no jump at block boundaries); gate pre-roll order, live frames after start, stop clears, concurrent push/read from
two threads; resolve_device cases. Real-device test only with env VAANI_TEST_MIC=1.

## tests/live_audio.py
`python tests/live_audio.py [--device NAME_OR_INDEX] [--seconds 4] [--out capture.wav]`: lists input devices, opens
the microphone, shows a live level meter, records while the user presses Enter (start) and Enter again (stop),
then saves a 16 kHz WAV, prints duration, overflow count and whether pre-roll was included. The owner listens to
the file: the first word must be complete. Then `python -m vaani.dictation capture.wav --realtime` checks it
end to end.
