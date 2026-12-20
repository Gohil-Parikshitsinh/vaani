/**
 * The small "Listening..." overlay window (Phase 6C). Loaded into a second Tauri window (see
 * `src-tauri/src/overlay.rs`) that is frameless, transparent, always-on-top and click-through;
 * this component owns the one remaining piece Rust can't: deciding when the window should be
 * visible at all, by watching the same `/events` WebSocket the Home screen already uses
 * (`VaaniEventsClient`, `src/api/events.ts`) -- one source of truth for event parsing, not a
 * second one duplicated in Rust.
 */
import { useEffect, useState } from "react";
import { discoverSession } from "../api/session";
import { VaaniEventsClient } from "../api/events";
import type { SessionInfo, VaaniEvent } from "../api/types";
import "./Overlay.css";

type OverlayPhase = "idle" | "listening" | "processing" | "error";

export interface OverlayWindowControls {
  show: () => Promise<void>;
  hide: () => Promise<void>;
}

async function realWindowControls(): Promise<OverlayWindowControls | null> {
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const win = getCurrentWindow();
    return { show: () => win.show(), hide: () => win.hide() };
  } catch {
    return null;
  }
}

export interface OverlayProps {
  /** Overridable for tests; omit to use the real Tauri window's show/hide. */
  windowControls?: OverlayWindowControls | null;
}

export function Overlay({ windowControls }: OverlayProps = {}) {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [phase, setPhase] = useState<OverlayPhase>("idle");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [controls, setControls] = useState<OverlayWindowControls | null>(windowControls ?? null);

  // Resolve the real window handle once, unless a test already injected a fake one.
  useEffect(() => {
    if (windowControls !== undefined) {
      return;
    }
    let cancelled = false;
    void realWindowControls().then((c) => {
      if (!cancelled) {
        setControls(c);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [windowControls]);

  useEffect(() => {
    void discoverSession().then(setSession);
  }, []);

  useEffect(() => {
    if (!session) {
      return;
    }
    const client = new VaaniEventsClient(session, {
      onEvent: (event: VaaniEvent) => {
        if (event.type === "state") {
          if (event.state === "dictating") {
            setPhase("listening");
            setErrorMessage(null);
          } else if (event.state === "processing") {
            setPhase("processing");
            setErrorMessage(null);
          } else {
            setPhase("idle");
            setErrorMessage(null);
          }
        } else if (event.type === "error") {
          setPhase("error");
          setErrorMessage(event.message);
        }
      },
    });
    client.connect();
    return () => client.close();
  }, [session]);

  // The window itself is hidden entirely while idle -- not just an empty render -- see
  // `src-tauri/src/overlay.rs`'s doc comment on why click-through alone isn't trusted to be
  // enough on every platform.
  useEffect(() => {
    if (!controls) {
      return;
    }
    if (phase === "idle") {
      void controls.hide();
    } else {
      void controls.show();
    }
  }, [phase, controls]);

  if (phase === "idle") {
    return null;
  }

  return (
    <div className={`vaani-overlay vaani-overlay--${phase}`} role="status" aria-live="polite">
      {phase === "listening" && (
        <>
          <span className="vaani-overlay__badge" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2.4" strokeLinecap="round">
              <path d="M9 6a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z" />
              <path d="M5 11a7 7 0 0 0 14 0" />
            </svg>
          </span>
          <span className="vaani-overlay__bars" aria-hidden="true">
            {[10, 16, 20, 14, 18, 12, 8].map((h, i) => (
              <span key={i} style={{ height: h, animationDelay: `${i * 90}ms` }} />
            ))}
          </span>
          <span className="vaani-overlay__label">Listening...</span>
        </>
      )}
      {phase === "processing" && (
        <>
          <span className="vaani-overlay__spinner" aria-hidden="true" />
          <span className="vaani-overlay__label">Writing it down...</span>
        </>
      )}
      {phase === "error" && (
        <>
          <span className="vaani-overlay__badge vaani-overlay__badge--error" aria-hidden="true">
            !
          </span>
          <span className="vaani-overlay__label vaani-overlay__label--error">
            {errorMessage ?? "Something went wrong"}
          </span>
        </>
      )}
    </div>
  );
}
