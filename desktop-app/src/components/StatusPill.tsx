import type { EngineState } from "../api/types";
import "./StatusPill.css";

const LABELS: Record<EngineState, string> = {
  stopped: "Stopped",
  starting: "Starting\u2026",
  idle: "Idle",
  dictating: "Listening\u2026",
  processing: "Processing\u2026",
  paused: "Paused",
  error: "Error",
};

// Maps each /status state to one of the design system's status colors (theme.css); grouped here
// rather than duplicated per-component so every status indicator in the app stays visually consistent.
const TONES: Record<EngineState, string> = {
  stopped: "idle",
  starting: "processing",
  idle: "idle",
  dictating: "active",
  processing: "processing",
  paused: "paused",
  error: "error",
};

export interface StatusPillProps {
  state: EngineState;
}

export function StatusPill({ state }: StatusPillProps) {
  return (
    <span className="vaani-status-pill" data-tone={TONES[state]} role="status">
      <span className="vaani-status-pill__dot" aria-hidden="true" />
      {LABELS[state]}
    </span>
  );
}
