import { describe, expect, it } from "vitest";
import { buildSilentWav, buildSilentWavBuffer } from "../wav";

describe("buildSilentWavBuffer", () => {
  it("writes the RIFF/WAVE/fmt/data header fields a 16-bit PCM mono WAV needs", () => {
    const buffer = buildSilentWavBuffer(0.5, 16_000);
    const view = new DataView(buffer);
    const bytes = new Uint8Array(buffer);
    const ascii = (offset: number, len: number) =>
      String.fromCharCode(...bytes.slice(offset, offset + len));

    expect(ascii(0, 4)).toBe("RIFF");
    expect(ascii(8, 4)).toBe("WAVE");
    expect(ascii(12, 4)).toBe("fmt ");
    expect(ascii(36, 4)).toBe("data");

    expect(view.getUint32(16, true)).toBe(16); // fmt chunk size (PCM)
    expect(view.getUint16(20, true)).toBe(1); // PCM format code
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(16_000); // sample rate
    expect(view.getUint16(34, true)).toBe(16); // bits per sample
  });

  it("sizes the data chunk for the requested duration and sample rate", () => {
    const sampleRate = 8_000;
    const durationS = 1;
    const buffer = buildSilentWavBuffer(durationS, sampleRate);
    const view = new DataView(buffer);

    const expectedDataSize = sampleRate * durationS * 2; // 16-bit mono -> 2 bytes/sample
    expect(view.getUint32(40, true)).toBe(expectedDataSize);
    expect(buffer.byteLength).toBe(44 + expectedDataSize);
    expect(view.getUint32(4, true)).toBe(36 + expectedDataSize);
  });

  it("fills the sample data with silence (all zero bytes)", () => {
    const buffer = buildSilentWavBuffer(0.1, 16_000);
    const bytes = new Uint8Array(buffer, 44);
    expect(bytes.every((b) => b === 0)).toBe(true);
  });

  it("defaults to half a second at 16kHz", () => {
    const buffer = buildSilentWavBuffer();
    const view = new DataView(buffer);
    expect(view.getUint32(24, true)).toBe(16_000);
    expect(view.getUint32(40, true)).toBe(16_000 * 0.5 * 2);
  });

  it("rejects a non-positive duration or sample rate", () => {
    expect(() => buildSilentWavBuffer(0, 16_000)).toThrow();
    expect(() => buildSilentWavBuffer(0.5, 0)).toThrow();
    expect(() => buildSilentWavBuffer(0.5, 1.5)).toThrow();
  });
});

describe("buildSilentWav", () => {
  it("returns a Blob with the audio/wav MIME type and matching byte length", () => {
    const blob = buildSilentWav(0.2, 16_000);
    expect(blob.type).toBe("audio/wav");
    expect(blob.size).toBe(44 + 16_000 * 0.2 * 2);
  });
});
