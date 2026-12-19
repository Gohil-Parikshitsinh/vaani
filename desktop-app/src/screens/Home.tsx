import { useCallback, useEffect, useRef, useState } from "react";
import { Card } from "../components/Card";
import { StatusPill } from "../components/StatusPill";
import { Button } from "../components/Button";
import { Toggle } from "../components/Toggle";
import { Field } from "../components/Field";
import { VaaniEventsClient } from "../api/events";
import type { VaaniApiClient } from "../api/client";
import type { EngineStatus, HistoryEntry, SessionInfo, Settings } from "../api/types";
import "./Home.css";

const STATUS_POLL_MS = 3_000;
const DEFAULT_HOTKEY_REMINDER = "Hold Ctrl+Win to dictate, Right Alt for commands";
// Rough normalization for the mic-level meter: `mic_level` is a peak int16 frame RMS (docs/API.md
// section 8), unbounded in practice but rarely above a few thousand for normal speaking volume.
const MIC_LEVEL_SCALE = 4_000;

const LANGUAGE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "Auto-detect" },
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi" },
  { value: "gu", label: "Gujarati" },
];

const PATH_LABELS: Record<HistoryEntry["path"], string> = {
  llm: "LLM",
  rules: "Rules",
  verbatim: "Verbatim",
  none: "None",
};

function hotkeyReminder(settings: Settings | null): string {
  if (!settings) {
    return DEFAULT_HOTKEY_REMINDER;
  }
  return `Hold ${settings.hotkey} to dictate, ${settings.command_hotkey} for commands`;
}

function formatTimestamp(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return new Intl.DateTimeFormat(undefined, { dateStyle: "short", timeStyle: "short" }).format(date);
}

export interface HomeProps {
  apiClient: VaaniApiClient;
  session: SessionInfo;
}

export function Home({ apiClient, session }: HomeProps) {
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

  async function handleLanguageChange(value: string) {
    setActionError(null);
    try {
      const res = await apiClient.patchSettings({ language: value || null });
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
      setActionError(err instanceof Error ? err.message : "failed to change LLM setting");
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

  const engineState = status?.state ?? "stopped";
  const micLevelPercent = Math.max(0, Math.min(100, (micLevel / MIC_LEVEL_SCALE) * 100));

  return (
    <div className="vaani-home">
      <Card title="Dictation">
        <div className="vaani-home__status-row">
          <StatusPill state={engineState} />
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
        </div>
        <p className="vaani-home__hotkey-reminder">{hotkeyReminder(settings)}</p>
        <div className="vaani-home__controls">
          <Field label="Language" htmlFor="home-language">
            <select
              id="home-language"
              value={settings?.language ?? ""}
              onChange={(event) => void handleLanguageChange(event.target.value)}
            >
              {LANGUAGE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </Field>
          <Toggle
            label="LLM clean-up"
            checked={settings?.llm_enabled ?? false}
            onChange={(v) => void handleLlmToggle(v)}
          />
          <Button variant="secondary" onClick={() => void handlePauseResume()}>
            {engineState === "paused" ? "Resume" : "Pause"}
          </Button>
        </div>
        {actionError && (
          <p className="vaani-home__error" role="alert">
            {actionError}
          </p>
        )}
      </Card>

      <Card title="Recent dictations">
        {history.length === 0 ? (
          <p className="vaani-home__empty">No dictations yet.</p>
        ) : (
          <ul className="vaani-home__history-list">
            {history.map((entry) => (
              <li key={entry.id} className="vaani-home__history-item">
                <div className="vaani-home__history-meta">
                  <span className="vaani-home__history-time">{formatTimestamp(entry.created_at)}</span>
                  <span className="vaani-home__history-path">{PATH_LABELS[entry.path]}</span>
                </div>
                <p className="vaani-home__history-text">{entry.final_text}</p>
                <Button variant="secondary" onClick={() => void handleCopy(entry)}>
                  {copiedId === entry.id ? "Copied" : "Copy"}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
