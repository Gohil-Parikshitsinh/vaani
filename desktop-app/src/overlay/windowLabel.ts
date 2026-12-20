/**
 * Which Tauri window this page is running in -- `main.tsx` uses this to decide whether to
 * render the normal app (`App`) or the "Listening..." overlay (`Overlay`); both are built into
 * the same bundle and loaded via the same `index.html` (see `src-tauri/src/overlay.rs`'s doc
 * comment for why a window *label*, rather than a URL hash/query string, is what tells them
 * apart).
 */
import { isTauriRuntime } from "../api/session";

/** Resolves to the current window's label (e.g. `"main"`, `"overlay"`), or `null` outside a
 * Tauri runtime (browser dev mode never shows the overlay, so `null` always means "render the
 * normal app"). */
export async function currentWindowLabel(): Promise<string | null> {
  if (!isTauriRuntime()) {
    return null;
  }
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    return getCurrentWindow().label;
  } catch {
    return null;
  }
}
