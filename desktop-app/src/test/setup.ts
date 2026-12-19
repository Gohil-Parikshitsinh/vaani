import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";

// Vitest's config here deliberately leaves `globals` off (explicit imports everywhere), so
// Testing Library's own auto-cleanup -- which detects a global `afterEach` -- never fires on its
// own; register it by hand instead.
afterEach(() => {
  cleanup();
});

// Defensive polyfill: a real Windows CI run hit `window.localStorage` being `undefined` in
// this jsdom environment (`src/api/__tests__/session.test.ts`'s `discoverSession` tests,
// the only place that touches the real global instead of an injected fake `Storage`),
// while the identical suite passed fine on Linux in this same sandbox -- a jsdom/platform
// quirk this project doesn't need to fully chase down, since the fix is the same either
// way: guarantee a real, working `Storage` ourselves rather than depend on jsdom's own
// instantiation of it in every environment/worker this suite might run under.
if (typeof window !== "undefined" && !window.localStorage) {
  const store = new Map<string, string>();
  const storage: Storage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => void store.set(key, String(value)),
    removeItem: (key) => void store.delete(key),
    clear: () => store.clear(),
    key: (index) => Array.from(store.keys())[index] ?? null,
    get length() {
      return store.size;
    },
  };
  Object.defineProperty(window, "localStorage", { value: storage, configurable: true });
}
