import { describe, expect, it } from "vitest";
import { LANGUAGE_NAMES, appName, formatTime } from "../format";

describe("appName", () => {
  it("shows friendly names for known apps and tidies unknown ones", () => {
    expect(appName("whatsapp.exe")).toBe("WhatsApp");
    expect(appName("Code.exe")).toBe("VS Code");
    expect(appName("OUTLOOK.EXE")).toBe("Outlook");
    expect(appName("myapp.exe")).toBe("Myapp");
    expect(appName("tool")).toBe("Tool");
  });
});

describe("formatTime", () => {
  it("returns a time without the date, and passes through bad input", () => {
    const text = formatTime(new Date(2026, 11, 19, 10, 20).toISOString());
    expect(text).not.toMatch(/2026/);
    expect(formatTime("nope")).toBe("nope");
  });
});

describe("LANGUAGE_NAMES", () => {
  it("names the English-letters mode", () => {
    expect(LANGUAGE_NAMES.roman).toBe("Hinglish");
  });
});
