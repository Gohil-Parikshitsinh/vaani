import { useEffect, useRef, useState } from "react";
import { Card } from "../components/Card";
import { Button } from "../components/Button";
import { Toggle } from "../components/Toggle";
import { Field } from "../components/Field";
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

const WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3"];
const LANGUAGE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "Auto-detect" },
  { value: "en", label: "English" },
  { value: "hi", label: "Hindi" },
  { value: "gu", label: "Gujarati" },
];
const TONE_PROFILES: ToneProfile[] = ["neutral", "formal", "casual", "verbatim"];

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

  useEffect(() => {
    apiClient.getSettings().then((s) => {
      setSettings(s);
      setDraftHotkey(s.hotkey);
      setDraftCommandHotkey(s.command_hotkey);
      setDraftLlmModel(s.llm_model);
      setDraftLlmTimeout(String(s.llm_timeout_s));
      setDraftLlmFewshot(String(s.llm_fewshot));
      setDraftLlmMinWords(String(s.llm_min_words));
      loaded.current = true;
    }, () => {});
    apiClient.devices().then((res) => setDevices(res.devices), () => {});
  }, [apiClient]);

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
        `Elapsed: ${elapsed}ms` + (sttMs !== undefined ? ` (Whisper: ${Math.round(sttMs)}ms)` : ""),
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
      <div className="vaani-settings">
        <Card title="Settings">
          <p>Loading settings...</p>
        </Card>
      </div>
    );
  }

  return (
    <div className="vaani-settings">
      {needsRestart && (
        <Card title="Restart needed" className="vaani-settings__restart-banner">
          <p>A setting you changed only takes effect after the engine restarts.</p>
          <Button variant="primary" onClick={() => void handleRestart()}>
            Restart engine
          </Button>
        </Card>
      )}

      <Card title="Hotkeys">
        <Field label="Dictate hotkey" htmlFor="settings-hotkey" error={fieldErrors.hotkey}>
          <input
            id="settings-hotkey"
            type="text"
            value={draftHotkey}
            onChange={(e) => setDraftHotkey(e.target.value)}
            onBlur={() => void applyPatch({ hotkey: draftHotkey }, "hotkey")}
          />
        </Field>
        <Field label="Command hotkey" htmlFor="settings-command-hotkey" error={fieldErrors.command_hotkey}>
          <input
            id="settings-command-hotkey"
            type="text"
            value={draftCommandHotkey}
            onChange={(e) => setDraftCommandHotkey(e.target.value)}
            onBlur={() => void applyPatch({ command_hotkey: draftCommandHotkey }, "command_hotkey")}
          />
        </Field>
        <Field label="Hotkey mode" htmlFor="settings-hotkey-mode">
          <select
            id="settings-hotkey-mode"
            value={settings.hotkey_mode}
            onChange={(e) => void applyPatch({ hotkey_mode: e.target.value as "hold" | "toggle" })}
          >
            <option value="hold">Hold</option>
            <option value="toggle">Toggle</option>
          </select>
        </Field>
        <Toggle label="Beeps" checked={settings.beeps} onChange={(v) => void applyPatch({ beeps: v })} />
      </Card>

      <Card title="Microphone">
        <Field label="Input device" htmlFor="settings-mic">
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
        {fieldErrors.mic_device && (
          <p className="vaani-settings__error" role="alert">
            {fieldErrors.mic_device}
          </p>
        )}
        <p className="vaani-settings__hint">
          A live level meter would go here, but testing a specific device's input needs a live mic
          stream this REST+WS API does not expose for device selection -- speak using the dictate
          hotkey to check the chosen device actually works.
        </p>
      </Card>

      <Card title="Language &amp; model">
        <Field label="Language" htmlFor="settings-language">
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
        <Field label="Whisper model" htmlFor="settings-whisper-model">
          <select
            id="settings-whisper-model"
            value={settings.whisper_model}
            onChange={(e) => void applyPatch({ whisper_model: e.target.value }, "whisper_model")}
          >
            {WHISPER_MODELS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </Field>
      </Card>

      <Card title="LLM clean-up">
        <Toggle
          label="Enabled"
          checked={settings.llm_enabled}
          onChange={(v) => void applyPatch({ llm_enabled: v })}
        />
        <Field label="Model" htmlFor="settings-llm-model">
          <input
            id="settings-llm-model"
            type="text"
            value={draftLlmModel}
            onChange={(e) => setDraftLlmModel(e.target.value)}
            onBlur={() => void applyPatch({ llm_model: draftLlmModel }, "llm_model")}
          />
        </Field>
        <Field label="Timeout (seconds)" htmlFor="settings-llm-timeout" error={fieldErrors.llm_timeout_s}>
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
        <Field
          label="Examples in the prompt (0-5, fewer is faster)"
          htmlFor="settings-llm-fewshot"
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
          label="Skip the LLM for utterances shorter than (words)"
          htmlFor="settings-llm-min-words"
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
        <Toggle
          label="Voice-edit commands"
          checked={settings.commands_enabled}
          onChange={(v) => void applyPatch({ commands_enabled: v })}
        />
        <div className="vaani-settings__test-speed">
          <Button variant="secondary" onClick={() => void handleTestSpeed()} disabled={testSpeedRunning}>
            {testSpeedRunning ? "Testing..." : "Test speed"}
          </Button>
          {testSpeedResult && <span className="vaani-settings__test-speed-result">{testSpeedResult}</span>}
        </div>
      </Card>

      <Card title="Per-app tone overrides">
        {Object.keys(settings.tone_profile_overrides).length === 0 ? (
          <p className="vaani-settings__hint">No overrides yet.</p>
        ) : (
          <ul className="vaani-settings__tone-list">
            {Object.entries(settings.tone_profile_overrides).map(([exe, profile]) => (
              <li key={exe} className="vaani-settings__tone-row">
                <span>
                  {exe} &rarr; {profile}
                </span>
                <Button variant="danger" onClick={() => handleRemoveToneOverride(exe)}>
                  Remove
                </Button>
              </li>
            ))}
          </ul>
        )}
        <div className="vaani-settings__tone-add">
          <Field label="Executable name" htmlFor="settings-tone-exe">
            <input
              id="settings-tone-exe"
              type="text"
              placeholder="Code.exe"
              value={newToneExe}
              onChange={(e) => setNewToneExe(e.target.value)}
            />
          </Field>
          <Field label="Profile" htmlFor="settings-tone-profile">
            <select
              id="settings-tone-profile"
              value={newToneProfile}
              onChange={(e) => setNewToneProfile(e.target.value as ToneProfile)}
            >
              {TONE_PROFILES.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
          </Field>
          <Button variant="primary" onClick={handleAddToneOverride}>
            Add
          </Button>
        </div>
        {fieldErrors.tone_profile_overrides && (
          <p className="vaani-settings__error" role="alert">
            {fieldErrors.tone_profile_overrides}
          </p>
        )}
      </Card>

      <Card title="History">
        <Toggle
          label="Keep dictation history"
          checked={settings.history_enabled}
          onChange={(v) => void applyPatch({ history_enabled: v })}
        />
      </Card>

      <Card title="Startup">
        <Toggle
          label="Start with Windows"
          checked={autostartEnabled}
          onChange={(v) => void handleAutostartToggle(v)}
          disabled={!autostartSupported}
          hint={autostartSupported ? undefined : "Only available in the desktop app"}
        />
      </Card>
    </div>
  );
}
