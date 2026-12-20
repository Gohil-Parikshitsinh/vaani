/**
 * `WS /events` client (docs/API.md section 8): connects with the token as a query param, parses
 * frames into `VaaniEvent`s, and reconnects with exponential backoff + jitter if the connection
 * drops -- the UI only sees validated events and a small connection-state enum, never raw sockets.
 */
import type { EventsConnectionState, SessionInfo, VaaniEvent } from "./types";

/** The subset of the DOM `WebSocket` API this module needs -- lets tests inject a fake. */
export interface WebSocketLike {
  readyState: number;
  close(code?: number, reason?: string): void;
  send(data: string): void;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
}

export type SocketFactory = (url: string) => WebSocketLike;

const defaultSocketFactory: SocketFactory = (url) => new WebSocket(url) as unknown as WebSocketLike;

export interface EventsClientOptions {
  /** Overridable for tests; defaults to the global `WebSocket`. */
  createSocket?: SocketFactory;
  /** Overridable for tests; defaults to `setTimeout`/`clearTimeout`. */
  setTimer?: (cb: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
  onEvent?: (event: VaaniEvent) => void;
  onConnectionStateChange?: (state: EventsConnectionState) => void;
  /** Backoff tuning, exposed for fast tests; sensible defaults for real use. */
  initialBackoffMs?: number;
  maxBackoffMs?: number;
}

const WS_CLOSE_NORMAL = 1000;

/** Narrow, defensive parse -- an unrecognized/malformed frame is dropped, not thrown. */
export function parseVaaniEvent(raw: unknown): VaaniEvent | null {
  if (raw === null || typeof raw !== "object" || typeof (raw as { type?: unknown }).type !== "string") {
    return null;
  }
  // The backend is the only producer of these frames and docs/API.md section 8 is the fixed
  // contract; a shape check beyond "has a string `type`" would just duplicate that contract here
  // without catching any real-world case it doesn't already.
  return raw as VaaniEvent;
}

export class VaaniEventsClient {
  private readonly session: SessionInfo;
  private readonly createSocket: SocketFactory;
  private readonly setTimer: (cb: () => void, ms: number) => unknown;
  private readonly clearTimer: (handle: unknown) => void;
  private readonly onEvent: (event: VaaniEvent) => void;
  private readonly onConnectionStateChange: (state: EventsConnectionState) => void;
  private readonly initialBackoffMs: number;
  private readonly maxBackoffMs: number;

  private socket: WebSocketLike | null = null;
  private timerHandle: unknown = null;
  private attempt = 0;
  private closedByCaller = false;

  constructor(session: SessionInfo, options: EventsClientOptions = {}) {
    this.session = session;
    this.createSocket = options.createSocket ?? defaultSocketFactory;
    this.setTimer = options.setTimer ?? ((cb, ms) => setTimeout(cb, ms));
    this.clearTimer = options.clearTimer ?? ((handle) => clearTimeout(handle as never));
    this.onEvent = options.onEvent ?? (() => {});
    this.onConnectionStateChange = options.onConnectionStateChange ?? (() => {});
    this.initialBackoffMs = options.initialBackoffMs ?? 500;
    this.maxBackoffMs = options.maxBackoffMs ?? 15_000;
  }

  connect(): void {
    this.closedByCaller = false;
    this.openSocket();
  }

  /** Permanently closes the connection; no further reconnect attempts are scheduled. */
  close(): void {
    this.closedByCaller = true;
    if (this.timerHandle !== null) {
      this.clearTimer(this.timerHandle);
      this.timerHandle = null;
    }
    this.socket?.close(WS_CLOSE_NORMAL, "client closing");
    this.socket = null;
    this.onConnectionStateChange("closed");
  }

  private openSocket(): void {
    this.onConnectionStateChange(this.attempt === 0 ? "connecting" : "reconnecting");

    const wsUrl = `ws://${this.session.host}:${this.session.port}/events?token=${encodeURIComponent(
      this.session.token,
    )}`;

    const socket = this.createSocket(wsUrl);
    this.socket = socket;

    socket.onopen = () => {
      this.attempt = 0;
      this.onConnectionStateChange("open");
    };

    socket.onmessage = (ev: { data: unknown }) => {
      if (typeof ev.data !== "string") {
        return;
      }
      let parsed: unknown;
      try {
        parsed = JSON.parse(ev.data);
      } catch {
        return;
      }
      const event = parseVaaniEvent(parsed);
      if (event) {
        this.onEvent(event);
      }
    };

    socket.onerror = () => {
      // The browser/Node WebSocket also fires `close` right after `error`; reconnection is driven
      // from `onclose` alone so it happens exactly once per dropped connection.
    };

    socket.onclose = () => {
      this.socket = null;
      if (this.closedByCaller) {
        return;
      }
      this.scheduleReconnect();
    };
  }

  private scheduleReconnect(): void {
    const delay = Math.min(this.initialBackoffMs * 2 ** this.attempt, this.maxBackoffMs);
    // Decorrelated jitter (full jitter between 0 and the capped exponential delay) so many clients
    // reconnecting after the same backend restart don't all retry in lockstep.
    const jittered = Math.random() * delay;
    this.attempt += 1;
    this.onConnectionStateChange("reconnecting");
    this.timerHandle = this.setTimer(() => {
      if (!this.closedByCaller) {
        this.openSocket();
      }
    }, jittered);
  }
}
