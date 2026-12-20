import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Settings } from "../Settings";
import { ApiError } from "../../api/errors";
import type { VaaniApiClient } from "../../api/client";
import type { Settings as SettingsType } from "../../api/types";

const SETTINGS: SettingsType = {
  hotkey: "ctrl+win",
  hotkey_mode: "hold",
  command_hotkey: "right_alt",
  mic_device: null,
  beeps: true,
  language: null,
  llm_enabled: true,
  llm_model: "llama3.2:3b",
  llm_timeout_s: 1.5,
  llm_fewshot: 2,
  llm_min_words: 8,
  whisper_model: "small",
  commands_enabled: true,
  tone_profile_overrides: { "slack.exe": "casual" },
  history_enabled: true,
};

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    getSettings: vi.fn().mockResolvedValue(SETTINGS),
    devices: vi.fn().mockResolvedValue({
      devices: [{ index: 0, name: "Microphone Array", default: true }],
    }),
    patchSettings: vi.fn().mockResolvedValue({ settings: SETTINGS, needs_restart: false }),
    restartEngine: vi.fn().mockResolvedValue({}),
    transcribeFile: vi.fn().mockResolvedValue({
      raw_text: "",
      final_text: "",
      language: "en",
      path: "none",
      timings_ms: { stt_ms: 42 },
      segments: 0,
      fallback_reason: null,
    }),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("Settings", () => {
  beforeEach(() => {
    vi.stubGlobal("performance", { now: vi.fn().mockReturnValueOnce(0).mockReturnValueOnce(120) });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows the load error and retries instead of loading forever", async () => {
    const getSettings = vi
      .fn()
      .mockRejectedValueOnce(new ApiError("unauthorized", "missing or invalid bearer token", 401))
      .mockResolvedValueOnce(SETTINGS);
    render(<Settings apiClient={makeClient({ getSettings })} />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not load settings: missing or invalid bearer token",
    );
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Right Alt")).toBeInTheDocument();
    expect(getSettings).toHaveBeenCalledTimes(2);
  });

  it("loads and displays current settings", async () => {
    render(<Settings apiClient={makeClient()} />);
    expect(await screen.findByText("Right Alt")).toBeInTheDocument();
    expect(screen.getByText("Ctrl")).toBeInTheDocument();
    expect(screen.getByText("Win")).toBeInTheDocument();
    expect(screen.getByText("Microphone Array (default)")).toBeInTheDocument();
  });

  it("patches the hotkey on blur and shows a validation error from the backend", async () => {
    const client = makeClient({
      patchSettings: vi.fn().mockRejectedValue(new ApiError("bad_request", "hotkey must not be empty")),
    });
    render(<Settings apiClient={client} />);

    await userEvent.click(await screen.findByRole("button", { name: "Change dictate shortcut" }));
    const input = screen.getByLabelText("Dictate shortcut");
    expect(input).toHaveValue("ctrl+win");
    await userEvent.clear(input);
    await userEvent.tab();

    expect(await screen.findByRole("alert")).toHaveTextContent("hotkey must not be empty");
  });

  it("patches the LLM tuning fields on blur and rejects out-of-range values locally", async () => {
    const client = makeClient();
    const user = userEvent.setup();
    render(<Settings apiClient={client} />);
    const fewshot = await screen.findByLabelText<HTMLInputElement>(/Examples in the prompt/);
    expect(fewshot.value).toBe("2");
    await user.clear(fewshot);
    await user.type(fewshot, "0");
    await user.tab();
    await waitFor(() => expect(client.patchSettings).toHaveBeenCalledWith({ llm_fewshot: 0 }));

    const minWords = screen.getByLabelText<HTMLInputElement>(/Skip AI for phrases/);
    expect(minWords.value).toBe("8");
    await user.clear(minWords);
    await user.type(minWords, "12");
    await user.tab();
    await waitFor(() => expect(client.patchSettings).toHaveBeenCalledWith({ llm_min_words: 12 }));

    (client.patchSettings as ReturnType<typeof vi.fn>).mockClear();
    await user.clear(fewshot);
    await user.type(fewshot, "9");
    await user.tab();
    expect(await screen.findByText("must be a whole number from 0 to 5")).toBeInTheDocument();
    expect(client.patchSettings).not.toHaveBeenCalled();
  });

  it("shows a restart banner when a patch response says needs_restart", async () => {
    const client = makeClient({
      patchSettings: vi.fn().mockResolvedValue({ settings: SETTINGS, needs_restart: true }),
    });
    render(<Settings apiClient={client} />);

    await userEvent.click(await screen.findByRole("radio", { name: /^Fast/ }));
    expect(client.patchSettings).toHaveBeenCalledWith({ whisper_model: "base" });

    expect(await screen.findByText("Restart needed.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(client.restartEngine).toHaveBeenCalled();
  });

  it("adds and removes a per-app tone override", async () => {
    const client = makeClient();
    render(<Settings apiClient={client} />);

    expect(await screen.findByText(/slack.exe/)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("App (executable name)"), "Code.exe");
    await userEvent.selectOptions(screen.getByLabelText("Tone"), "formal");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(client.patchSettings).toHaveBeenCalledWith({
      tone_profile_overrides: { "slack.exe": "casual", "Code.exe": "formal" },
    });

    await userEvent.click(screen.getByRole("button", { name: "Remove slack.exe" }));
    expect(client.patchSettings).toHaveBeenCalledWith({ tone_profile_overrides: {} });
  });

  it("runs the test-speed button against transcribeFile with a generated WAV blob", async () => {
    const client = makeClient();
    render(<Settings apiClient={client} />);

    await userEvent.click(await screen.findByRole("button", { name: "Test speed" }));

    await waitFor(() => expect(client.transcribeFile).toHaveBeenCalledOnce());
    const [blob] = (client.transcribeFile as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(blob).toBeInstanceOf(Blob);
    expect(await screen.findByText(/Transcribed a test clip in 120 ms/)).toBeInTheDocument();
  });

  it("renders the 'start with Windows' toggle as disabled outside a Tauri runtime", async () => {
    render(<Settings apiClient={makeClient()} />);
    await screen.findByText("Right Alt");
    // jsdom (this test environment) has no `__TAURI_INTERNALS__` marker, so `isTauriRuntime()`
    // is false and the toggle stays disabled -- the real desktop app enables it once
    // `get_autostart_enabled` resolves (src-tauri/src/autostart.rs).
    const toggle = screen.getByRole("checkbox", { name: /Start with Windows/ });
    expect(toggle).toBeDisabled();
    expect(screen.getByText("Only available in the desktop app")).toBeInTheDocument();
  });
});
