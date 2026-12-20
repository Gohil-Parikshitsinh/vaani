import { afterEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { Overlay } from "../Overlay";
import type { VaaniEvent } from "../../api/types";

vi.mock("../../api/session", () => ({
  discoverSession: vi.fn().mockResolvedValue({ token: "tok", host: "127.0.0.1", port: 8765 }),
}));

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

function fakeControls() {
  return {
    show: vi.fn().mockResolvedValue(undefined),
    hide: vi.fn().mockResolvedValue(undefined),
  };
}

describe("Overlay", () => {
  afterEach(() => {
    onEventCallback = undefined;
  });

  it("renders nothing while idle", async () => {
    render(<Overlay windowControls={fakeControls()} />);
    await waitFor(() => expect(onEventCallback).toBeDefined());
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows 'Listening...' and calls show() once dictation starts", async () => {
    const controls = fakeControls();
    render(<Overlay windowControls={controls} />);
    await waitFor(() => expect(onEventCallback).toBeDefined());

    onEventCallback!({ type: "state", state: "dictating" });

    expect(await screen.findByText("Listening...")).toBeInTheDocument();
    await waitFor(() => expect(controls.show).toHaveBeenCalled());
  });

  it("shows 'Writing it down...' on the processing state", async () => {
    render(<Overlay windowControls={fakeControls()} />);
    await waitFor(() => expect(onEventCallback).toBeDefined());

    onEventCallback!({ type: "state", state: "processing" });

    expect(await screen.findByText("Writing it down...")).toBeInTheDocument();
  });

  it("shows an error message, then hides again once the state returns to idle", async () => {
    const controls = fakeControls();
    render(<Overlay windowControls={controls} />);
    await waitFor(() => expect(onEventCallback).toBeDefined());

    onEventCallback!({ type: "error", code: "mic", message: "Microphone unavailable" });
    expect(await screen.findByText("Microphone unavailable")).toBeInTheDocument();

    onEventCallback!({ type: "state", state: "idle" });
    await waitFor(() => expect(screen.queryByText("Microphone unavailable")).not.toBeInTheDocument());
    await waitFor(() => expect(controls.hide).toHaveBeenCalled());
  });
});
