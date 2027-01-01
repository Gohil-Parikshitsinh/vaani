import { useCallback, useEffect, useRef, useState } from "react";
import { StatusPill } from "../components/StatusPill";
import { Button } from "../components/Button";
import { Toggle } from "../components/Toggle";
import { Keycaps } from "../components/Keycaps";
import { Segmented } from "../components/Segmented";
import { Icon } from "../components/Icon";
import { VaaniEventsClient } from "../api/events";
import type { VaaniApiClient } from "../api/client";
import type { EngineState, EngineStatus, HistoryEntry, SessionInfo, Settings } from "../api/types";
import { LANGUAGE_NAMES, PATH_LABELS, appName, formatWhen } from "./format";
import "./Home.css";

const STATUS_POLL_MS = 3_000;
const DEFAULT_HOTKEY = "ctrl+win";
const DEFAULT_COMMAND_HOTKEY = "right_alt";
// Rough normalization for the mic-level meter: `mic_level` is a peak int16 frame RMS (docs/API.md
// section 8), unbounded in practice but rarely above a few thousand for normal speaking volume.
const MIC_LEVEL_SCALE = 4_000;

type LanguageValue = "auto" | "en" | "hi" | "gu" | "roman";

const LANGUAGE_OPTIONS: Array<{ value: LanguageValue; label: string }> = [
  { value: "auto", label: "Auto" },
  { value: "en", label: "English" },
  { value: "hi", label: "हिन्दी" },
  { value: "gu", label: "ગુજરાતી" },
  // Hindi/Gujarati typed in English letters, e.g. "kem cho, kaisa chal raha hai?"
  { value: "roman", label: "Hinglish" },
];

const HEADLINES: Record<EngineState, string> = {
  stopped: "Not running",
  starting: "Starting up",
  idle: "Ready when you are",
  dictating: "Listening",
  processing: "Writing it down",
  paused: "Paused",
  error: "Needs attention",
};

const STATUS_LINES: Record<EngineState, string> = {
  stopped: "The dictation engine is not running.",
  starting: "Loading the speech model. This takes a few seconds.",
  idle: "Listening for your hotkey",
  dictating: "Speak now, then release the keys.",
  processing: "Turning your speech into text.",
  paused: "The hotkey does nothing until you resume.",
  error: "The dictation engine stopped with an error.",
};

export interface HomeProps {
  apiClient: VaaniApiClient;
  session: SessionInfo;
  onOpenHistory?: () => void;
  onOpenSettings?: () => void;
}

export function Home({ apiClient, session, onOpenHistory, onOpenSettings }: HomeProps) {
  const [status, setStatus] = useState<EngineStatus | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [micLevel, setMicLevel] = useState(0);
  const [actionError, setActionError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const refresh = useCallback(() => {
    apiClient.status().then(setStatus).catch(() => {});
    apiClient
      .getHistory({ limit: 5 })
      .then((res) => setHistory(res.entries))
      .catch(() => {});
  }, [apiClient]);

  useEffect(() => {
    refresh();
    apiClient.getSettings().then(setSettings).catch(() => {});
    const interval = setInterval(refresh, STATUS_POLL_MS);
    return () => clearInterval(interval);
  }, [apiClient, refresh]);

  // Live mic level while listening comes only from the WS -- /status has no such field.
  useEffect(() => {
    const client = new VaaniEventsClient(session, {
      onEvent: (event) => {
        if (event.type === "mic_level") {
          setMicLevel(event.level);
        } else if (event.type === "state" || event.type === "final") {
          // The WS "state" vocabulary is smaller than /status's (no paused/error/starting), so
          // re-poll the richer REST endpoint instead of trying to reconstruct it from the event.
          refresh();
        }
      },
    });
    client.connect();
    return () => client.close();
  }, [session, refresh]);

  useEffect(
    () => () => {
      if (copiedTimer.current) {
        clearTimeout(copiedTimer.current);
      }
    },
    [],
  );

  async function handleLanguageChange(value: LanguageValue) {
    setActionError(null);
    try {
      const res = await apiClient.patchSettings({ language: value === "auto" ? null : value });
      setSettings(res.settings);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "failed to change language");
    }
  }

  async function handleLlmToggle(enabled: boolean) {
    setActionError(null);
    try {
      const res = await apiClient.patchSettings({ llm_enabled: enabled });
      setSettings(res.settings);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "failed to change AI clean-up");
    }
  }

  async function handlePauseResume() {
    setActionError(null);
    try {
      const next =
        status?.state === "paused" ? await apiClient.resumeEngine() : await apiClient.pauseEngine();
      setStatus(next);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "failed to change engine state");
    }
  }

  async function handleCopy(entry: HistoryEntry) {
    await navigator.clipboard.writeText(entry.final_text);
    setCopiedId(entry.id);
    if (copiedTimer.current) {
      clearTimeout(copiedTimer.current);
    }
    copiedTimer.current = setTimeout(() => setCopiedId(null), 1_500);
  }

  const engineState: EngineState = status?.state ?? "stopped";
  const micLevelPercent = Math.max(0, Math.min(100, (micLevel / MIC_LEVEL_SCALE) * 100));
  const language: LanguageValue = (settings?.language as LanguageValue | null) ?? "auto";
  // Only judge AI clean-up once the engine is actually up: while it is still "starting"
  // (or stopped/errored) llm_available is false simply because nothing has been checked yet.
  const engineUp = Boolean(status && ["idle", "dictating", "processing", "paused"].includes(status.state));
  const llmLoading = Boolean(settings?.llm_enabled && engineUp && status?.llm_loading);
  const llmUnavailable = Boolean(
    settings?.llm_enabled && engineUp && status && !status.llm_available && !status.llm_loading,
  );
  const live = engineState === "idle" || engineState === "dictating" || engineState === "processing";

  return (
    <div className="vaani-page vaani-home">
      <header className="vaani-page__header">
        <div>
          <StatusPill state={engineState} />
          <h1 className="vaani-page__title vaani-home__headline">{HEADLINES[engineState]}</h1>
        </div>
        {(live || engineState === "paused") && (
          <Button variant="secondary" className="vaani-home__pause" onClick={() => void handlePauseResume()}>
            {engineState === "paused" ? "Resume" : "Pause"}
          </Button>
        )}
      </header>

      <section className="vaani-home__hero" aria-label="Dictation">
        <div className="vaani-home__mic" data-state={engineState} data-live={live || undefined}>
          {engineState === "dictating" && <span className="vaani-home__mic-ring" aria-hidden="true" />}
          <span className="vaani-home__mic-core">
            <Icon name="mic" size={36} />
          </span>
        </div>
        <div className="vaani-home__hero-body">
          <p className="vaani-home__status-line">{STATUS_LINES[engineState]}</p>
          {engineState === "dictating" && (
            <div
              className="vaani-home__mic-meter"
              role="meter"
              aria-label="Microphone level"
              aria-valuenow={Math.round(micLevelPercent)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div className="vaani-home__mic-meter-fill" style={{ width: `${micLevelPercent}%` }} />
            </div>
          )}
          <div className="vaani-home__shortcuts">
            <span className="vaani-home__shortcut">
              <Keycaps chord={settings?.hotkey ?? DEFAULT_HOTKEY} />
              <span>hold to dictate</span>
            </span>
            {settings?.commands_enabled !== false && (
              <span className="vaani-home__shortcut">
                <Keycaps chord={settings?.command_hotkey ?? DEFAULT_COMMAND_HOTKEY} />
                <span>edit selected text</span>
              </span>
            )}
          </div>
          <div className="vaani-home__controls">
            <Segmented
              label="Language"
              value={language}
              options={LANGUAGE_OPTIONS}
              onChange={(value) => void handleLanguageChange(value)}
            />
            <div className="vaani-home__ai-toggle">
              <Toggle
                label="AI clean-up"
                checked={settings?.llm_enabled ?? false}
                onChange={(v) => void handleLlmToggle(v)}
              />
            </div>
          </div>
        </div>
      </section>

      {actionError && (
        <p className="vaani-page__error" role="alert">
          {actionError}
        </p>
      )}

      {engineState === "error" && status?.last_error && (
        <section className="vaani-home__notice vaani-home__notice--error" role="alert">
          <Icon name="info" size={20} />
          <p>
            <strong>Vaani stopped.</strong> {status.last_error}
          </p>
        </section>
      )}

      {llmLoading && (
        <section className="vaani-home__notice" aria-label="AI clean-up status">
          <Icon name="sparkle" size={20} />
          <p>
            <strong>AI clean-up is getting ready.</strong> You can dictate now with quick rule-based
            clean-up; AI clean-up switches on by itself once Ollama has loaded its model.
          </p>
        </section>
      )}

      {llmUnavailable && (
        <section className="vaani-home__notice" aria-label="AI clean-up status">
          <Icon name="sparkle" size={20} />
          <p>
            <strong>AI clean-up is not running on this PC.</strong> Ollama is not reachable, or its test
            reply was too slow, so Vaani uses quick rule-based clean-up instead.
          </p>
          {onOpenSettings && (
            <button type="button" className="vaani-home__notice-link" onClick={onOpenSettings}>
              Adjust in Settings
            </button>
          )}
        </section>
      )}

      <section className="vaani-home__recent" aria-labelledby="home-recent-title">
        <div className="vaani-home__recent-header">
          <h2 id="home-recent-title" className="vaani-home__recent-title">
            Recent
          </h2>
          {onOpenHistory && (
            <button type="button" className="vaani-home__see-all" onClick={onOpenHistory}>
              See all history
            </button>
          )}
        </div>
        {history.length === 0 ? (
          <p className="vaani-home__empty">
            Nothing yet. Hold <Keycaps chord={settings?.hotkey ?? DEFAULT_HOTKEY} /> in any app and say a
            sentence.
          </p>
        ) : (
          <ul className="vaani-home__history-list">
            {history.map((entry) => (
              <li key={entry.id} className="vaani-home__history-item">
                <div className="vaani-home__history-body">
                  <p className="vaani-home__history-text">{entry.final_text}</p>
                  <div className="vaani-home__history-meta">
                    {entry.app && <span>{appName(entry.app)}</span>}
                    <span>{LANGUAGE_NAMES[entry.language] ?? entry.language}</span>
                    <span>{formatWhen(entry.created_at)}</span>
                    <span className={entry.path === "llm" ? "vaani-chip vaani-chip--accent" : "vaani-chip"}>
                      {PATH_LABELS[entry.path]}
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className="vaani-icon-button"
                  aria-label={copiedId === entry.id ? "Copied" : "Copy"}
                  title={copiedId === entry.id ? "Copied" : "Copy text"}
                  onClick={() => void handleCopy(entry)}
                >
                  <Icon name={copiedId === entry.id ? "sparkle" : "copy"} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
