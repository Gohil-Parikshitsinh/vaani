/**
 * Types mirroring docs/API.md exactly -- every shape here has a corresponding example in that file.
 * Keep this file in sync with the backend contract; it is the single source of truth for the rest of
 * the frontend.
 */

/** `GET /status`'s richer vocabulary (includes states that `/events`'s `state` event does not). */
export type EngineState =
  | "stopped"
  | "starting"
  | "idle"
  | "dictating"
  | "processing"
  | "paused"
  | "error";

/** The smaller vocabulary carried by the `/events` WebSocket's own `state` event. */
export type EventEngineState = "idle" | "dictating" | "processing" | "stopped";

/** The contents of `session.json` (docs/API.md section 1): token, host and the auto-picked port. */
export interface SessionInfo {
  token: string;
  host: string;
  port: number;
}

export interface EngineStatus {
  state: EngineState;
  model: string;
  llm_available: boolean;
  /** True while Ollama is warming up and speed-tested in the background after start-up. */
  llm_loading?: boolean;
  commands_available: boolean;
  last_error: string | null;
  mic: string | null;
}

export interface HealthResponse {
  ok: boolean;
  version: string;
}

export interface Device {
  index: number;
  name: string;
  default: boolean;
}

export interface DevicesResponse {
  devices: Device[];
}

export type ToneProfile = "neutral" | "formal" | "casual" | "verbatim";

export interface Settings {
  hotkey: string;
  hotkey_mode: "hold" | "toggle";
  command_hotkey: string;
  mic_device: string | null;
  beeps: boolean;
  language: string | null;
  llm_enabled: boolean;
  llm_model: string;
  llm_timeout_s: number;
  /** Few-shot examples in the clean-up prompt (0-5); fewer is faster on small CPUs. */
  llm_fewshot: number;
  /** Utterances shorter than this many words skip the LLM (rules only). */
  llm_min_words: number;
  whisper_model: string;
  commands_enabled: boolean;
  tone_profile_overrides: Record<string, ToneProfile>;
  history_enabled: boolean;
}

/** `PATCH /settings` accepts any subset of `Settings`'s fields. */
export type SettingsPatch = Partial<Settings>;

export interface SettingsPatchResponse {
  settings: Settings;
  needs_restart: boolean;
}

export interface DictionaryResponse {
  terms: string[];
}

export interface AddDictionaryTermRequest {
  term: string;
  language?: string;
  source?: string;
}

export interface AddDictionaryTermResponse {
  added: string;
}

export interface RemoveDictionaryTermResponse {
  removed: string;
}

export type CleanupPath = "llm" | "rules" | "verbatim" | "none";

export interface TranscriptTimings {
  vad_ms?: number;
  stt_ms?: number;
  llm_ms?: number;
}

export interface TranscriptResult {
  raw_text: string;
  final_text: string;
  language: string;
  path: CleanupPath;
  timings_ms: TranscriptTimings;
  segments: number;
  fallback_reason: string | null;
}

export interface HistoryEntry {
  id: number;
  created_at: string;
  app: string | null;
  language: string;
  raw_text: string;
  final_text: string;
  path: CleanupPath;
  timings: TranscriptTimings;
}

export interface HistoryResponse {
  entries: HistoryEntry[];
}

export interface DeleteHistoryEntryResponse {
  deleted: number;
}

export interface ClearHistoryResponse {
  cleared: true;
}

export interface TranscribeFileOptions {
  lang?: string;
  profile?: ToneProfile;
}

/** The fixed error-shape every non-2xx response uses (docs/API.md section 1, "Error shape"). */
export type ApiErrorCode =
  | "bad_request"
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "method_not_allowed"
  | "conflict"
  | "payload_too_large"
  | "validation_error"
  | "internal_error";

export interface ApiErrorBody {
  error: ApiErrorCode;
  detail: string;
}

/** One parsed frame from `WS /events`, tagged by `type` (docs/API.md section 8). */
export type VaaniEvent =
  | { type: "state"; state: EventEngineState }
  | { type: "mic_level"; level: number }
  | { type: "vad"; speaking: boolean }
  | { type: "partial"; segment_id: number; text: string }
  | { type: "final"; result: TranscriptResult }
  | { type: "error"; code: string; message: string }
  | { type: "command_result"; kind: string; ok: boolean; reason: string | null };

/** Connection lifecycle the UI can render a badge/banner from. */
export type EventsConnectionState =
  | "connecting"
  | "open"
  | "reconnecting"
  | "closed";
