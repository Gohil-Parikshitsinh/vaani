import type { ApiErrorBody, ApiErrorCode } from "./types";

/** Thrown for every non-2xx HTTP response; also used for network-level failures (code "network"). */
export class ApiError extends Error {
  readonly code: ApiErrorCode | "network";
  readonly status: number | null;

  constructor(code: ApiErrorCode | "network", detail: string, status: number | null = null) {
    super(detail);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
  }
}

/** Best-effort parse of the backend's fixed `{error, detail}` error shape; never throws. */
export async function parseErrorBody(response: Response): Promise<ApiErrorBody> {
  try {
    const data: unknown = await response.json();
    if (
      data !== null &&
      typeof data === "object" &&
      "error" in data &&
      "detail" in data &&
      typeof (data as Record<string, unknown>).detail === "string"
    ) {
      return data as ApiErrorBody;
    }
  } catch {
    // body wasn't JSON (or was empty) -- fall through to a generic message below.
  }
  return { error: "internal_error", detail: `request failed with status ${response.status}` };
}
