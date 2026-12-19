import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";

// Vitest's config here deliberately leaves `globals` off (explicit imports everywhere), so
// Testing Library's own auto-cleanup -- which detects a global `afterEach` -- never fires on its
// own; register it by hand instead.
afterEach(() => {
  cleanup();
});
