/**
 * Typed REST client for every `vaani.server` HTTP endpoint (docs/API.md sections 2-7).
 *
 * Every method except `health()` sends `Authorization: Bearer <token>` exactly as the backend
 * expects. The token is never logged here; `VaaniApiClient.debugDescribe()` exists only for an
 * explicit opt-in dev console and is never called automatically.
 */
import { ApiError, parseErrorBody } from "./errors";
import type {
  AddDictionaryTermRequest,
  AddDictionaryTermResponse,
  ClearHistoryResponse,
  DeleteHistoryEntryResponse,
  DevicesResponse,
  DictionaryResponse,
  EngineStatus,
  HealthResponse,
  HistoryResponse,
  RemoveDictionaryTermResponse,
  SessionInfo,
  Settings,
  SettingsPatch,
  SettingsPatchResponse,
  TranscribeFileOptions,
  TranscriptResult,
} from "./types";

export interface HistoryQuery {
  limit?: number;
  offset?: number;
  query?: string;
}

export class VaaniApiClient {
  private readonly baseUrl: string;
  private readonly token: string;

  constructor(session: SessionInfo) {
    this.baseUrl = `http://${session.host}:${session.port}`;
    this.token = session.token;
  }

  /** The `ws://`/`wss://` origin the events module connects to, derived from the same session. */
  get wsBaseUrl(): string {
    return this.baseUrl.replace(/^http/, "ws");
  }

  /** Never includes the token; safe to print unconditionally. */
  debugDescribe(): string {
    return `VaaniApiClient(${this.baseUrl})`;
  }

  health(): Promise<HealthResponse> {
    return this.request<HealthResponse>("GET", "/health", { auth: false });
  }

  status(): Promise<EngineStatus> {
    return this.request<EngineStatus>("GET", "/status");
  }

  startEngine(): Promise<EngineStatus> {
    return this.request<EngineStatus>("POST", "/engine/start");
  }

  stopEngine(): Promise<EngineStatus> {
    return this.request<EngineStatus>("POST", "/engine/stop");
  }

  restartEngine(): Promise<EngineStatus> {
    return this.request<EngineStatus>("POST", "/engine/restart");
  }

  pauseEngine(): Promise<EngineStatus> {
    return this.request<EngineStatus>("POST", "/engine/pause");
  }

  resumeEngine(): Promise<EngineStatus> {
    return this.request<EngineStatus>("POST", "/engine/resume");
  }

  devices(): Promise<DevicesResponse> {
    return this.request<DevicesResponse>("GET", "/devices");
  }

  getSettings(): Promise<Settings> {
    return this.request<Settings>("GET", "/settings");
  }

  patchSettings(patch: SettingsPatch): Promise<SettingsPatchResponse> {
    return this.request<SettingsPatchResponse>("PATCH", "/settings", { body: patch });
  }

  getDictionary(language?: string): Promise<DictionaryResponse> {
    const qs = language ? `?language=${encodeURIComponent(language)}` : "";
    return this.request<DictionaryResponse>("GET", `/dictionary${qs}`);
  }

  addDictionaryTerm(req: AddDictionaryTermRequest): Promise<AddDictionaryTermResponse> {
    return this.request<AddDictionaryTermResponse>("POST", "/dictionary", { body: req });
  }

  removeDictionaryTerm(term: string, language?: string): Promise<RemoveDictionaryTermResponse> {
    const params = new URLSearchParams({ term });
    if (language) {
      params.set("language", language);
    }
    return this.request<RemoveDictionaryTermResponse>("DELETE", `/dictionary?${params.toString()}`);
  }

  getHistory(query: HistoryQuery = {}): Promise<HistoryResponse> {
    const params = new URLSearchParams();
    if (query.limit !== undefined) params.set("limit", String(query.limit));
    if (query.offset !== undefined) params.set("offset", String(query.offset));
    if (query.query) params.set("query", query.query);
    const qs = params.toString();
    return this.request<HistoryResponse>("GET", `/history${qs ? `?${qs}` : ""}`);
  }

  deleteHistoryEntry(id: number): Promise<DeleteHistoryEntryResponse> {
    return this.request<DeleteHistoryEntryResponse>("DELETE", `/history/${id}`);
  }

  clearHistory(): Promise<ClearHistoryResponse> {
    return this.request<ClearHistoryResponse>("DELETE", "/history");
  }

  async transcribeFile(file: Blob, options: TranscribeFileOptions = {}): Promise<TranscriptResult> {
    const params = new URLSearchParams();
    if (options.lang) params.set("lang", options.lang);
    if (options.profile) params.set("profile", options.profile);
    const qs = params.toString();

    const form = new FormData();
    form.append("file", file, "clip.wav");

    const response = await fetch(`${this.baseUrl}/transcribe-file${qs ? `?${qs}` : ""}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${this.token}` },
      body: form,
    });
    return this.handleResponse<TranscriptResult>(response);
  }

  private async request<T>(
    method: string,
    path: string,
    opts: { body?: unknown; auth?: boolean } = {},
  ): Promise<T> {
    const { body, auth = true } = opts;
    const headers: Record<string, string> = {};
    if (auth) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : String(cause);
      throw new ApiError("network", `could not reach the Vaani backend: ${message}`);
    }

    return this.handleResponse<T>(response);
  }

  private async handleResponse<T>(response: Response): Promise<T> {
    if (!response.ok) {
      const body = await parseErrorBody(response);
      throw new ApiError(body.error, body.detail, response.status);
    }
    return (await response.json()) as T;
  }
}
