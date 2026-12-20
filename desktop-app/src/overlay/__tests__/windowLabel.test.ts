import { afterEach, describe, expect, it, vi } from "vitest";
import { currentWindowLabel } from "../windowLabel";

describe("currentWindowLabel", () => {
  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
    vi.doUnmock("@tauri-apps/api/window");
  });

  it("is null outside a Tauri runtime (jsdom has no __TAURI_INTERNALS__ marker)", async () => {
    expect(await currentWindowLabel()).toBeNull();
  });

  it("returns the real window's label inside a Tauri runtime", async () => {
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    vi.doMock("@tauri-apps/api/window", () => ({
      getCurrentWindow: () => ({ label: "overlay" }),
    }));

    expect(await currentWindowLabel()).toBe("overlay");
  });

  it("is null (not a throw) if the Tauri window module can't be loaded", async () => {
    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
    vi.doMock("@tauri-apps/api/window", () => {
      throw new Error("module not available");
    });

    expect(await currentWindowLabel()).toBeNull();
  });
});
