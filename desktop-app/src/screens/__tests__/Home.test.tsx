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

  it("shows the engine status and the hotkey reminder from settings", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    expect(await screen.findByRole("status")).toHaveTextContent("Idle");
    await waitFor(() =>
      expect(screen.getByText("Hold ctrl+win to dictate, right_alt for commands")).toBeInTheDocument(),
    );
  });

  it("falls back to the generic hotkey reminder until settings load", () => {
    const client = makeClient({ getSettings: vi.fn().mockReturnValue(new Promise(() => {})) });
    render(<Home apiClient={client} session={SESSION} />);
    expect(screen.getByText("Hold Ctrl+Win to dictate, Right Alt for commands")).toBeInTheDocument();
  });

  it("lists the last 5 dictations with a copy button", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    expect(await screen.findByText("Meeting at three.")).toBeInTheDocument();
    expect(screen.getByText("LLM")).toBeInTheDocument();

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

  it("patches llm_enabled when the LLM toggle is flipped", async () => {
    const client = makeClient();
    render(<Home apiClient={client} session={SESSION} />);

    const toggle = await screen.findByRole("checkbox", { name: /LLM clean-up/ });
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
});
