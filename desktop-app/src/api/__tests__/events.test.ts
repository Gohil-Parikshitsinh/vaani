import { describe, expect, it, vi } from "vitest";
import { VaaniEventsClient, parseVaaniEvent, type WebSocketLike } from "../events";
import type { EventsConnectionState, SessionInfo, VaaniEvent } from "../types";

const SESSION: SessionInfo = { token: "tok_abc", host: "127.0.0.1", port: 8765 };

/** A controllable fake WebSocket the test drives by hand (open/message/close/error). */
class FakeSocket implements WebSocketLike {
  readyState = 0;
  onopen: ((ev: unknown) => void) | null = null;
  onclose: ((ev: unknown) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  closeCalls = 0;

  close(): void {
    this.closeCalls += 1;
    this.readyState = 3;
  }

  send(): void {
    // not needed by this client -- the server doesn't require client frames.
  }

  open(): void {
    this.readyState = 1;
    this.onopen?.(undefined);
  }

  message(data: unknown): void {
    this.onmessage?.({ data: typeof data === "string" ? data : JSON.stringify(data) });
  }

  drop(): void {
    this.readyState = 3;
    this.onclose?.(undefined);
  }
}

function buildHarness() {
  const sockets: FakeSocket[] = [];
  const urls: string[] = [];
  const createSocket = (url: string): WebSocketLike => {
    urls.push(url);
    const socket = new FakeSocket();
    sockets.push(socket);
    return socket;
  };

  const timers: { cb: () => void; ms: number }[] = [];
  const setTimer = (cb: () => void, ms: number) => {
    const handle = { cb, ms };
    timers.push(handle);
    return handle;
  };
  const clearTimer = vi.fn();

  const events: VaaniEvent[] = [];
  const states: EventsConnectionState[] = [];

  const client = new VaaniEventsClient(SESSION, {
    createSocket,
    setTimer,
    clearTimer,
    onEvent: (e) => events.push(e),
    onConnectionStateChange: (s) => states.push(s),
    initialBackoffMs: 100,
    maxBackoffMs: 1000,
  });

  return { client, sockets, urls, timers, clearTimer, events, states };
}

describe("parseVaaniEvent", () => {
  it("accepts a well-formed frame", () => {
    expect(parseVaaniEvent({ type: "state", state: "idle" })).toEqual({ type: "state", state: "idle" });
  });

  it("rejects frames without a string type", () => {
    expect(parseVaaniEvent({})).toBeNull();
    expect(parseVaaniEvent(null)).toBeNull();
    expect(parseVaaniEvent("just a string")).toBeNull();
    expect(parseVaaniEvent({ type: 42 })).toBeNull();
  });
});

describe("VaaniEventsClient", () => {
  it("connects to the /events URL with the token as a query param", () => {
    const sockets: string[] = [];
    const client = new VaaniEventsClient(SESSION, {
      createSocket: (url) => {
        sockets.push(url);
        return new FakeSocket();
      },
    });
    client.connect();
    expect(sockets[0]).toBe("ws://127.0.0.1:8765/events?token=tok_abc");
  });

  it("reports connecting -> open and forwards parsed events", () => {
    const { client, sockets, states, events } = buildHarness();
    client.connect();
    expect(states).toEqual(["connecting"]);

    sockets[0].open();
    expect(states).toEqual(["connecting", "open"]);

    sockets[0].message({ type: "state", state: "dictating" });
    expect(events).toEqual([{ type: "state", state: "dictating" }]);
  });

  it("drops malformed JSON frames without throwing", () => {
    const { client, sockets, events } = buildHarness();
    client.connect();
    sockets[0].open();
    expect(() => sockets[0].message("not json")).not.toThrow();
    expect(events).toEqual([]);
  });

  it("schedules a reconnect with exponential backoff after an unexpected close", () => {
    const { client, sockets, timers, states } = buildHarness();
    client.connect();
    sockets[0].open();

    sockets[0].drop();
    expect(states.at(-1)).toBe("reconnecting");
    expect(timers).toHaveLength(1);
    expect(timers[0].ms).toBeLessThanOrEqual(100); // first backoff: at most initialBackoffMs

    timers[0].cb();
    expect(sockets).toHaveLength(2);

    sockets[1].drop();
    expect(timers).toHaveLength(2);
    expect(timers[1].ms).toBeLessThanOrEqual(200); // second backoff: at most 2x initial
  });

  it("caps backoff at maxBackoffMs after repeated drops", () => {
    const { client, sockets, timers } = buildHarness();
    client.connect();
    sockets[0].open();

    for (let i = 0; i < 8; i += 1) {
      sockets.at(-1)!.drop();
      timers.at(-1)!.cb();
    }
    expect(timers.at(-1)!.ms).toBeLessThanOrEqual(1000);
  });

  it("does not reconnect after close() is called by the caller, and clears the pending timer", () => {
    const { client, sockets, timers, states, clearTimer } = buildHarness();
    client.connect();
    sockets[0].open();
    sockets[0].drop();
    expect(timers).toHaveLength(1);

    client.close();
    expect(states.at(-1)).toBe("closed");
    expect(clearTimer).toHaveBeenCalledWith(timers[0]);

    // Even if the (real, now-cleared) timer's callback still ran somehow, the guard inside it must
    // refuse to open a new socket once the caller has closed the client.
    timers[0].cb();
    expect(sockets).toHaveLength(1);
  });
});
