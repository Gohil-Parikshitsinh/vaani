import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Home } from "../Home";
import type { VaaniApiClient } from "../../api/client";
import type { EngineStatus, HistoryEntry, Settings, VaaniEvent } from "../../api/types";

const SESSION = { token: "tok", host: "127.0.0.1", port: 8765 };

const STATUS: EngineStatus = {
  state: "idle",
  model: "small",
  llm_available: true,
  commands_available: true,
  last_error: null,
  mic: "default",
};

const SETTINGS: Settings = {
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
  tone_profile_overrides: {},
  history_enabled: true,
};

const HISTORY: HistoryEntry[] = [
  {
    id: 1,
    created_at: "2026-12-19T09:30:01.123456+00:00",
    app: null,
    language: "en",
    raw_text: "um meeting at three",
    final_text: "Meeting at three.",
    path: "llm",
    timings: {},
  },
];

let onEventCallback: ((event: VaaniEvent) => void) | undefined;

vi.mock("../../api/events", () => {
  class FakeEventsClient {
    constructor(_session: unknown, options: { onEvent?: (e: VaaniEvent) => void }) {
      onEventCallback = options.onEvent;
    }
    connect = vi.fn();
    close = vi.fn();
  }
  return { VaaniEventsClient: FakeEventsClient };
});

function makeClient(overrides: Partial<VaaniApiClient> = {}): VaaniApiClient {
  return {
    status: vi.fn().mockResolvedValue(STATUS),
    getSettings: vi.fn().mockResolvedValue(SETTINGS),
    getHistory: vi.fn().mockResolvedValue({ entries: HISTORY }),
    patchSettings: vi.fn().mockResolvedValue({ settings: SETTINGS, needs_restart: false }),
    pauseEngine: vi.fn().mockResolvedValue({ ...STATUS, state: "paused" }),
    resumeEngine: vi.fn().mockResolvedValue(STATUS),
    ...overrides,
  } as unknown as VaaniApiClient;
}

describe("Home", () => {
  beforeEach(() => {
    onEventCallback = undefined;
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("shows the engine status and the shortcuts from settings as keycaps", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    expect(await screen.findByRole("status")).toHaveTextContent("Idle");
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Ready when you are");
    await waitFor(() => expect(screen.getByText("Right Alt")).toBeInTheDocument());
    expect(screen.getByText("Ctrl")).toBeInTheDocument();
    expect(screen.getByText("Win")).toBeInTheDocument();
    expect(screen.getByText("hold to dictate")).toBeInTheDocument();
  });

  it("falls back to the default shortcuts until settings load", () => {
    const client = makeClient({ getSettings: vi.fn().mockReturnValue(new Promise(() => {})) });
    render(<Home apiClient={client} session={SESSION} />);
    expect(screen.getAllByText("Ctrl").length).toBeGreaterThan(0);
    expect(screen.getByText("Right Alt")).toBeInTheDocument();
  });

  it("lists the last 5 dictations with a copy button", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    expect(await screen.findByText("Meeting at three.")).toBeInTheDocument();
    expect(screen.getByText("AI cleaned")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("Meeting at three.");
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("toggles pause/resume via the engine endpoints", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    const pauseButton = await screen.findByRole("button", { name: "Pause" });
    await userEvent.click(pauseButton);
    expect(client.pauseEngine).toHaveBeenCalled();
    expect(await screen.findByRole("button", { name: "Resume" })).toBeInTheDocument();
  });

  it("patches llm_enabled when the AI clean-up toggle is flipped", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    const toggle = await screen.findByRole("checkbox", { name: /AI clean-up/ });
    await userEvent.click(toggle);
    expect(client.patchSettings).toHaveBeenCalledWith({ llm_enabled: false });
  });

  it("updates the mic level meter from WS mic_level events while dictating", async () => {
    const client = makeClient({ status: vi.fn().mockResolvedValue({ ...STATUS, state: "dictating" }) });
    render(<Home apiClient={client} session={SESSION} />);

    await screen.findByRole("status");
    expect(onEventCallback).toBeDefined();
    onEventCallback?.({ type: "mic_level", level: 2000 });

    await waitFor(() => expect(screen.getByRole("meter")).toHaveAttribute("aria-valuenow", "50"));
  });
  it("explains when AI clean-up is enabled but not running", async () => {
    const onOpenSettings = vi.fn();
    const client = makeClient({ status: vi.fn().mockResolvedValue({ ...STATUS, llm_available: false }) });
    render(<Home apiClient={client} session={SESSION} onOpenSettings={onOpenSettings} />);
    expect(await screen.findByText("AI clean-up is not running on this PC.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Adjust in Settings" }));
    expect(onOpenSettings).toHaveBeenCalled();
  });

  it("does not show the AI notice when AI clean-up is available", async () => {
    render(<Home apiClient={makeClient()} session={SESSION} />);
    await screen.findByText("Meeting at three.");
    expect(screen.queryByText("AI clean-up is not running on this PC.")).not.toBeInTheDocument();
  });

  it("says AI clean-up is getting ready while Ollama warms up in the background", async () => {
    const client = makeClient({
      status: vi.fn().mockResolvedValue({ ...STATUS, llm_available: false, llm_loading: true }),
    });
    render(<Home apiClient={client} session={SESSION} />);
    expect(await screen.findByText("AI clean-up is getting ready.")).toBeInTheDocument();
    expect(screen.queryByText("AI clean-up is not running on this PC.")).not.toBeInTheDocument();
  });

  it("does not warn about AI clean-up while the engine is still starting", async () => {
    const client = makeClient({
      status: vi.fn().mockResolvedValue({ ...STATUS, state: "starting", llm_available: false }),
    });
    render(<Home apiClient={client} session={SESSION} />);
    expect(await screen.findByRole("heading", { name: "Starting up" })).toBeInTheDocument();
    expect(screen.queryByText("AI clean-up is not running on this PC.")).not.toBeInTheDocument();
  });

  it("patches the language from the segmented control", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);
    await userEvent.click(await screen.findByRole("radio", { name: "हिन्दी" }));
    expect(client.patchSettings).toHaveBeenCalledWith({ language: "hi" });
    await userEvent.click(screen.getByRole("radio", { name: "Auto" }));
    expect(client.patchSettings).toHaveBeenCalledWith({ language: null });
    await userEvent.click(screen.getByRole("radio", { name: "Hinglish" }));
    expect(client.patchSettings).toHaveBeenCalledWith({ language: "roman" });
  });

  it("hides Pause when the engine is not running", async () => {
    const client = makeClient({ status: vi.fn().mockResolvedValue({ ...STATUS, state: "stopped" }) });
    render(<Home apiClient={client} session={SESSION} />);
    expect(await screen.findByRole("heading", { name: "Not running" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Pause" })).not.toBeInTheDocument();
  });
});
