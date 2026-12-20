import { useEffect, useRef, useState } from "react";
import { Card } from "../components/Card";
import { Button } from "../components/Button";
import { Toggle } from "../components/Toggle";
import { Field } from "../components/Field";
import { Keycaps } from "../components/Keycaps";
import { Segmented } from "../components/Segmented";
import { Icon } from "../components/Icon";
import { ApiError } from "../api/errors";
import { buildSilentWav } from "../api/wav";
import { isTauriRuntime } from "../api/session";
import type { VaaniApiClient } from "../api/client";
import type { Device, Settings as SettingsType, ToneProfile } from "../api/types";
import "./Settings.css";

/**
 * "Start with Windows" (TODO(6C) seam): thin wrappers around the two custom Tauri commands
 * `src-tauri/src/autostart.rs` registers, which themselves wrap `tauri-plugin-autostart`'s Rust
 * API -- no `@tauri-apps/plugin-autostart` npm package needed (see this part's final report for
 * why). Outside a Tauri runtime (browser dev mode) these are never called.
 */
async function readAutostartEnabled(): Promise<boolean> {
  const { invoke } = await import("@tauri-apps/api/core");
  return invoke<boolean>("get_autostart_enabled");
}

async function writeAutostartEnabled(enabled: boolean): Promise<void> {
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("set_autostart_enabled", { enabled });
}

// "Speed or accuracy" cards: friendlier names for the Whisper model sizes.
const SPEECH_MODELS: Array<{ value: string; label: string; note: string }> = [
  { value: "base", label: "Fast", note: "Quickest. Weaker for Hindi and Gujarati." },
  { value: "small", label: "Balanced", note: "Recommended for most laptops." },
  { value: "medium", label: "Accurate", note: "Best results, noticeably slower." },
];
const LANGUAGE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "Auto-detect" },
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi" },
  { value: "gu", label: "Gujarati" },
  { value: "roman", label: "Hinglish / Gujlish (in English letters)" },
];
const TONE_LABELS: Record<ToneProfile, string> = {
  neutral: "Neutral",
  formal: "Formal",
  casual: "Casual",
  verbatim: "Exactly as said",
};
const TONE_PROFILES = Object.keys(TONE_LABELS) as ToneProfile[];
type ShortcutField = "hotkey" | "command_hotkey";

type FieldErrors = Partial<Record<keyof SettingsType, string>>;

export interface SettingsProps {
  apiClient: VaaniApiClient;
}

export function Settings({ apiClient }: SettingsProps) {
  const [settings, setSettings] = useState<SettingsType | null>(null);
  const [devices, setDevices] = useState<Device[]>([]);
  const [draftHotkey, setDraftHotkey] = useState("");
  const [draftCommandHotkey, setDraftCommandHotkey] = useState("");
  const [draftLlmModel, setDraftLlmModel] = useState("");
  const [draftLlmTimeout, setDraftLlmTimeout] = useState("");
  const [draftLlmFewshot, setDraftLlmFewshot] = useState("");
  const [draftLlmMinWords, setDraftLlmMinWords] = useState("");
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [needsRestart, setNeedsRestart] = useState(false);
  const [newToneExe, setNewToneExe] = useState("");
  const [newToneProfile, setNewToneProfile] = useState<ToneProfile>("neutral");
  const [testSpeedResult, setTestSpeedResult] = useState<string | null>(null);
  const [testSpeedRunning, setTestSpeedRunning] = useState(false);
  const [autostartSupported, setAutostartSupported] = useState(false);
  const [autostartEnabled, setAutostartEnabled] = useState(false);
  const [editingShortcut, setEditingShortcut] = useState<ShortcutField | null>(null);
  const loaded = useRef(false);

  useEffect(() => {
    if (!isTauriRuntime()) {
      // Browser dev mode (`npm run dev` with no Tauri runtime): there is no OS-level autostart
      // to control, so the toggle stays disabled rather than silently doing nothing.
      return;
    }
    readAutostartEnabled().then(
      (enabled) => {
        setAutostartSupported(true);
        setAutostartEnabled(enabled);
      },
      () => {},
    );
  }, []);

  async function handleAutostartToggle(enabled: boolean) {
    setAutostartEnabled(enabled);
    try {
      await writeAutostartEnabled(enabled);
    } catch {
      setAutostartEnabled(!enabled); // revert on failure
    }
  }

  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    setLoadError(null);
    apiClient.getSettings().then((s) => {
      setSettings(s);
      setDraftHotkey(s.hotkey);
      setDraftCommandHotkey(s.command_hotkey);
      setDraftLlmModel(s.llm_model);
      setDraftLlmTimeout(String(s.llm_timeout_s));
      setDraftLlmFewshot(String(s.llm_fewshot));
      setDraftLlmMinWords(String(s.llm_min_words));
      loaded.current = true;
    }, (err: unknown) => {
      setLoadError(err instanceof Error ? err.message : String(err));
    });
    apiClient.devices().then((res) => setDevices(res.devices), () => {});
  }, [apiClient, loadAttempt]);

  async function applyPatch(patch: Partial<SettingsType>, errorField?: keyof SettingsType) {
    try {
      const res = await apiClient.patchSettings(patch);
      setSettings(res.settings);
      if (errorField) {
        setFieldErrors((prev) => ({ ...prev, [errorField]: undefined }));
      }
      if (res.needs_restart) {
        setNeedsRestart(true);
      }
    } catch (err) {
      const message = err instanceof ApiError ? err.message : "failed to save setting";
      if (errorField) {
        setFieldErrors((prev) => ({ ...prev, [errorField]: message }));
      }
    }
  }

  async function handleRestart() {
    await apiClient.restartEngine();
    setNeedsRestart(false);
  }

  async function handleTestSpeed() {
    setTestSpeedRunning(true);
    setTestSpeedResult(null);
    const started = performance.now();
    try {
      const result = await apiClient.transcribeFile(buildSilentWav());
      const elapsed = Math.round(performance.now() - started);
      const sttMs = result.timings_ms.stt_ms;
      setTestSpeedResult(
        `Transcribed a test clip in ${elapsed} ms` +
          (sttMs !== undefined ? ` (speech model: ${Math.round(sttMs)} ms)` : ""),
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "test failed";
      setTestSpeedResult(`Failed: ${message}`);
    } finally {
      setTestSpeedRunning(false);
    }
  }

  function handleAddToneOverride() {
    const exe = newToneExe.trim();
    if (!exe || !settings) {
      return;
    }
    const overrides = { ...settings.tone_profile_overrides, [exe]: newToneProfile };
    void applyPatch({ tone_profile_overrides: overrides }, "tone_profile_overrides");
    setNewToneExe("");
  }

  function handleRemoveToneOverride(exe: string) {
    if (!settings) {
      return;
    }
    const overrides = { ...settings.tone_profile_overrides };
    delete overrides[exe];
    void applyPatch({ tone_profile_overrides: overrides }, "tone_profile_overrides");
  }

  if (!settings) {
    return (
      <div className="vaani-page vaani-settings">
        <h1 className="vaani-page__title">Settings</h1>
        {loadError ? (
          <>
            <p className="vaani-settings__error" role="alert">
              Could not load settings: {loadError}
            </p>
            <Button onClick={() => setLoadAttempt((n) => n + 1)}>Try again</Button>
          </>
        ) : (
          <p className="vaani-page__lede">Loading settings...</p>
        )}
      </div>
    );
  }

  function shortcutRow(field: ShortcutField, title: string, description: string) {
    const inputId = field === "hotkey" ? "settings-hotkey" : "settings-command-hotkey";
    const draft = field === "hotkey" ? draftHotkey : draftCommandHotkey;
    const setDraft = field === "hotkey" ? setDraftHotkey : setDraftCommandHotkey;
    const current = settings ? settings[field] : "";
    const editing = editingShortcut === field;
    return (
      <div className="vaani-settings__row">
        <div className="vaani-settings__row-text">
          <span className="vaani-settings__row-title">{title}</span>
          <span className="vaani-settings__row-hint">{description}</span>
        </div>
        {editing ? (
          <Field
            label={`${title} shortcut`}
            htmlFor={inputId}
            error={fieldErrors[field]}
            hint="Keys joined by +, e.g. ctrl+win, right_alt, f9"
          >
            <input
              id={inputId}
              type="text"
              autoFocus
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => {
                void applyPatch({ [field]: draft }, field);
                setEditingShortcut(null);
              }}
            />
          </Field>
        ) : (
          <div className="vaani-settings__row-control">
            <Keycaps chord={current} />
            <Button variant="secondary" aria-label={`Change ${title.toLowerCase()} shortcut`} onClick={() => setEditingShortcut(field)}>
              Change
            </Button>
          </div>
        )}
        {!editing && fieldErrors[field] && (
          <p className="vaani-settings__error" role="alert">
            {fieldErrors[field]}
          </p>
        )}
      </div>
    );
  }

  const toneEntries = Object.entries(settings.tone_profile_overrides);

  return (
    <div className="vaani-page vaani-settings">
      <h1 className="vaani-page__title">Settings</h1>

      {needsRestart && (
        <section className="vaani-settings__restart" role="status">
          <p>
            <strong>Restart needed.</strong> A setting you changed takes effect after Vaani restarts its
            engine.
          </p>
          <Button variant="primary" onClick={() => void handleRestart()}>
            Restart engine
          </Button>
        </section>
      )}

      <Card title="Shortcuts">
        {shortcutRow("hotkey", "Dictate", "Hold, speak, release. Text appears where your cursor is.")}
        {shortcutRow(
          "command_hotkey",
          "Edit selected text",
          "Select text, hold, say \u201cmake this formal\u201d or \u201ctranslate to Hindi\u201d.",
        )}
        <div className="vaani-settings__row">
          <span className="vaani-settings__row-title">How the shortcut works</span>
          <Segmented
            label="Shortcut mode"
            value={settings.hotkey_mode}
            options={[
              { value: "hold", label: "Hold to talk" },
              { value: "toggle", label: "Press to start and stop" },
            ]}
            onChange={(v) => void applyPatch({ hotkey_mode: v })}
          />
        </div>
        <Toggle
          label="Voice editing of selected text"
          hint="Needs Ollama running."
          checked={settings.commands_enabled}
          onChange={(v) => void applyPatch({ commands_enabled: v })}
        />
      </Card>

      <Card title="Microphone">
        <Field
          label="Input device"
          htmlFor="settings-mic"
          error={fieldErrors.mic_device}
          hint="To check it, hold your dictation keys and speak: the level shows on Home."
        >
          <select
            id="settings-mic"
            value={settings.mic_device ?? ""}
            onChange={(e) => void applyPatch({ mic_device: e.target.value || null }, "mic_device")}
          >
            <option value="">Default</option>
            {devices.map((d) => (
              <option key={d.index} value={d.name}>
                {d.name}
                {d.default ? " (default)" : ""}
              </option>
            ))}
          </select>
        </Field>
      </Card>

      <Card title="Language and accuracy">
        <Field label="Language" htmlFor="settings-language" hint="Hinglish types Hindi and Gujarati in English letters, e.g. kem cho, kaisa chal raha hai.">
          <select
            id="settings-language"
            value={settings.language ?? ""}
            onChange={(e) => void applyPatch({ language: e.target.value || null })}
          >
            {LANGUAGE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </Field>
        <div className="vaani-settings__group">
          <span className="vaani-settings__row-title" id="settings-model-label">
            Speed or accuracy
          </span>
          <div className="vaani-settings__model-cards" role="radiogroup" aria-labelledby="settings-model-label">
            {SPEECH_MODELS.map((m) => (
              <button
                key={m.value}
                type="button"
                role="radio"
                aria-checked={settings.whisper_model === m.value}
                className="vaani-settings__model-card"
                onClick={() => void applyPatch({ whisper_model: m.value }, "whisper_model")}
              >
                <span className="vaani-settings__model-name">{m.label}</span>
                <span className="vaani-settings__model-note">{m.note}</span>
              </button>
            ))}
          </div>
          {!SPEECH_MODELS.some((m) => m.value === settings.whisper_model) && (
            <span className="vaani-settings__row-hint">Current speech model: {settings.whisper_model}</span>
          )}
          {fieldErrors.whisper_model && (
            <p className="vaani-settings__error" role="alert">
              {fieldErrors.whisper_model}
            </p>
          )}
        </div>
      </Card>

      <Card title="AI clean-up">
        <Toggle
          label="Clean up dictation with a local AI model"
          hint="Fixes grammar and tone. Needs Ollama running. If it is too slow, Vaani falls back to quick rules."
          checked={settings.llm_enabled}
          onChange={(v) => void applyPatch({ llm_enabled: v })}
        />
        <div className="vaani-settings__grid">
          <Field label="Model" htmlFor="settings-llm-model" error={fieldErrors.llm_model}>
            <input
              id="settings-llm-model"
              type="text"
              value={draftLlmModel}
              onChange={(e) => setDraftLlmModel(e.target.value)}
              onBlur={() => void applyPatch({ llm_model: draftLlmModel }, "llm_model")}
            />
          </Field>
          <Field label="Wait at most (seconds)" htmlFor="settings-llm-timeout" error={fieldErrors.llm_timeout_s}>
            <input
              id="settings-llm-timeout"
              type="number"
              step="0.1"
              min="0"
              value={draftLlmTimeout}
              onChange={(e) => setDraftLlmTimeout(e.target.value)}
              onBlur={() => {
                const parsed = Number(draftLlmTimeout);
                if (Number.isNaN(parsed)) {
                  setFieldErrors((prev) => ({ ...prev, llm_timeout_s: "must be a number" }));
                  return;
                }
                void applyPatch({ llm_timeout_s: parsed }, "llm_timeout_s");
              }}
            />
          </Field>
        </div>
        <div className="vaani-settings__test-speed">
          <Button variant="secondary" onClick={() => void handleTestSpeed()} disabled={testSpeedRunning}>
            {testSpeedRunning ? "Testing..." : "Test speed"}
          </Button>
          {testSpeedResult && <span className="vaani-settings__test-speed-result">{testSpeedResult}</span>}
        </div>
        <details className="vaani-settings__advanced">
          <summary>Advanced</summary>
          <div className="vaani-settings__grid">
            <Field
              label="Examples in the prompt (0-5)"
              htmlFor="settings-llm-fewshot"
              hint="Fewer is faster on a laptop CPU."
              error={fieldErrors.llm_fewshot}
            >
              <input
                id="settings-llm-fewshot"
                type="number"
                step="1"
                min="0"
                max="5"
                value={draftLlmFewshot}
                onChange={(e) => setDraftLlmFewshot(e.target.value)}
                onBlur={() => {
                  const parsed = Number(draftLlmFewshot);
                  if (!Number.isInteger(parsed) || parsed < 0 || parsed > 5) {
                    setFieldErrors((prev) => ({ ...prev, llm_fewshot: "must be a whole number from 0 to 5" }));
                    return;
                  }
                  void applyPatch({ llm_fewshot: parsed }, "llm_fewshot");
                }}
              />
            </Field>
            <Field
              label="Skip AI for phrases shorter than (words)"
              htmlFor="settings-llm-min-words"
              hint="Short phrases use the quick rules only."
              error={fieldErrors.llm_min_words}
            >
              <input
                id="settings-llm-min-words"
                type="number"
                step="1"
                min="0"
                value={draftLlmMinWords}
                onChange={(e) => setDraftLlmMinWords(e.target.value)}
                onBlur={() => {
                  const parsed = Number(draftLlmMinWords);
                  if (!Number.isInteger(parsed) || parsed < 0) {
                    setFieldErrors((prev) => ({ ...prev, llm_min_words: "must be a whole number, 0 or more" }));
                    return;
                  }
                  void applyPatch({ llm_min_words: parsed }, "llm_min_words");
                }}
              />
            </Field>
          </div>
        </details>
      </Card>

      <Card title="Tone per app">
        <p className="vaani-settings__row-hint">
          Vaani picks a tone from the app you dictate into. Set your own here.
        </p>
        {toneEntries.length === 0 ? (
          <p className="vaani-settings__row-hint">No custom tones yet.</p>
        ) : (
          <ul className="vaani-settings__tone-list">
            {toneEntries.map(([exe, profile]) => (
              <li key={exe} className="vaani-settings__tone-row">
                <span className="vaani-settings__tone-app">{exe}</span>
                <span className="vaani-settings__tone-chip" data-tone={profile}>
                  {TONE_LABELS[profile]}
                </span>
                <button
                  type="button"
                  className="vaani-icon-button vaani-icon-button--plain"
                  aria-label={`Remove ${exe}`}
                  onClick={() => handleRemoveToneOverride(exe)}
                >
                  <Icon name="close" size={16} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <div className="vaani-settings__tone-add">
          <Field label="App (executable name)" htmlFor="settings-tone-exe">
            <input
              id="settings-tone-exe"
              type="text"
              placeholder="WhatsApp.exe"
              value={newToneExe}
              onChange={(e) => setNewToneExe(e.target.value)}
            />
          </Field>
          <Field label="Tone" htmlFor="settings-tone-profile">
            <select
              id="settings-tone-profile"
              value={newToneProfile}
              onChange={(e) => setNewToneProfile(e.target.value as ToneProfile)}
            >
              {TONE_PROFILES.map((p) => (
                <option key={p} value={p}>
                  {TONE_LABELS[p]}
                </option>
              ))}
            </select>
          </Field>
          <Button variant="secondary" onClick={handleAddToneOverride}>
            Add
          </Button>
        </div>
        {fieldErrors.tone_profile_overrides && (
          <p className="vaani-settings__error" role="alert">
            {fieldErrors.tone_profile_overrides}
          </p>
        )}
      </Card>

      <Card title="General and privacy">
        <Toggle
          label="Start with Windows"
          hint={autostartSupported ? "Vaani waits in the tray." : "Only available in the desktop app"}
          checked={autostartEnabled}
          onChange={(v) => void handleAutostartToggle(v)}
          disabled={!autostartSupported}
        />
        <Toggle
          label="Sounds"
          hint="A soft tone when listening starts and stops."
          checked={settings.beeps}
          onChange={(v) => void applyPatch({ beeps: v })}
        />
        <Toggle
          label="Keep dictation history"
          hint="Stored only on this PC. Last 1,000 dictations."
          checked={settings.history_enabled}
          onChange={(v) => void applyPatch({ history_enabled: v })}
        />
      </Card>
    </div>
  );
}
