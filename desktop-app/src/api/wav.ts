/**
 * Builds a minimal valid 16-bit PCM mono WAV file entirely client-side, so the Settings screen's
 * "test speed" button (docs/API.md section 7, `POST /transcribe-file`) has something to upload
 * without shipping a binary fixture in the repo or needing a microphone.
 *
 * `POST /transcribe-file` only requires a readable 16-bit PCM WAV -- it does not care that the
 * audio is silence, so an all-zero sample buffer is sufficient for a pure latency measurement.
 */

const BITS_PER_SAMPLE = 16;
const NUM_CHANNELS = 1;
const DEFAULT_DURATION_S = 0.5;
const DEFAULT_SAMPLE_RATE = 16_000;

function writeAsciiString(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i += 1) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/**
 * Returns the raw bytes of a canonical 44-byte-header WAV file (RIFF/WAVE, `fmt `, `data`
 * chunks) containing `durationS` seconds of silence at `sampleRate`. Exported separately from
 * `buildSilentWav` so tests can inspect the header bytes without needing a `Blob`.
 */
export function buildSilentWavBuffer(
  durationS: number = DEFAULT_DURATION_S,
  sampleRate: number = DEFAULT_SAMPLE_RATE,
): ArrayBuffer {
  if (durationS <= 0) {
    throw new Error("durationS must be positive");
  }
  if (!Number.isInteger(sampleRate) || sampleRate <= 0) {
    throw new Error("sampleRate must be a positive integer");
  }

  const bytesPerSample = BITS_PER_SAMPLE / 8;
  const blockAlign = NUM_CHANNELS * bytesPerSample;
  const byteRate = sampleRate * blockAlign;
  const numSamples = Math.round(durationS * sampleRate);
  const dataSize = numSamples * blockAlign;
  const headerSize = 44;

  const buffer = new ArrayBuffer(headerSize + dataSize);
  const view = new DataView(buffer);

  // RIFF chunk descriptor.
  writeAsciiString(view, 0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAsciiString(view, 8, "WAVE");

  // "fmt " subchunk.
  writeAsciiString(view, 12, "fmt ");
  view.setUint32(16, 16, true); // Subchunk1Size (16 for PCM)
  view.setUint16(20, 1, true); // AudioFormat (1 = PCM)
  view.setUint16(22, NUM_CHANNELS, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, byteRate, true);
  view.setUint16(32, blockAlign, true);
  view.setUint16(34, BITS_PER_SAMPLE, true);

  // "data" subchunk -- left as zeros (silence), which `new ArrayBuffer` already initializes to.
  writeAsciiString(view, 36, "data");
  view.setUint32(40, dataSize, true);

  return buffer;
}

/** Wraps `buildSilentWavBuffer` as a `Blob` ready to hand to `VaaniApiClient.transcribeFile()`. */
export function buildSilentWav(
  durationS: number = DEFAULT_DURATION_S,
  sampleRate: number = DEFAULT_SAMPLE_RATE,
): Blob {
  return new Blob([buildSilentWavBuffer(durationS, sampleRate)], { type: "audio/wav" });
}
