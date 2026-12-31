"use client";

/**
 * Thin fetch wrapper for the TaskPilot API. Every backend call in the app goes through `api` or `request`.
 *
 * The browser calls the same-origin Next.js proxy at /api/backend/* (see next.config.ts), which forwards to
 * FastAPI, so the httpOnly auth cookie is always first-party and no CORS preflight is needed.
 * Every failure is thrown as an `ApiError`, so callers handle one error type. Cancelled requests are the exception.
 */
export const API_BASE = "/api/backend/v1";

/**
 * A failed request. `status` is the HTTP status (0 when the server could not be reached), `code` is the
 * machine-readable reason, and `message` is safe to show to the user.
 */
export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;

  constructor(message: string, status: number, code = "error", details: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export type QueryValue = string | number | boolean | null | undefined | string[];

/** Builds a query string. Empty values are left out; an array becomes a repeated parameter (tag=a&tag=b). */
export function qs(params: Record<string, QueryValue>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, String(x)));
    else sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  /** For file uploads. When set, `body` is ignored. */
  formData?: FormData;
  signal?: AbortSignal;
}

/** Turns an error response into a readable message, whatever shape the body has. */
function extractErrorMessage(payload: unknown, status: number): { message: string; code: string; details: unknown } {
  if (payload && typeof payload === "object") {
    const p = payload as Record<string, any>;
    // FastAPI HTTPException / validation errors
    if (typeof p.detail === "string") return { message: p.detail, code: "http_error", details: null };
    // Validation errors come as a list; the first one is enough for a toast.
    if (Array.isArray(p.detail)) {
      const first = p.detail[0];
      const loc = Array.isArray(first?.loc) ? first.loc.filter((x: unknown) => x !== "body").join(".") : "";
      const msg = first?.msg ? `${loc ? loc + ": " : ""}${first.msg}` : "Please check the values you entered.";
      return { message: msg, code: "validation_error", details: p.detail };
    }
    // Our own error format, produced by the handlers in backend/app/main.py.
    if (p.error && typeof p.error === "object") {
      return {
        message: String(p.error.message || "Something went wrong."),
        code: String(p.error.code || "error"),
        details: p.error.details ?? null,
      };
    }
  }
  // The body gave no message (for example an HTML page from a proxy), so go by the status.
  if (status === 401) return { message: "Please sign in to continue.", code: "unauthorized", details: null };
  if (status === 429) return { message: "Too many requests — give it a moment and try again.", code: "rate_limited", details: null };
  if (status >= 500) return { message: "The server hit a problem. Please try again.", code: "server_error", details: null };
  return { message: `Request failed (${status}).`, code: "error", details: null };
}

/** Sends one request and returns the parsed JSON. Throws `ApiError` on any HTTP or network failure. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", body, formData, signal } = options;
  const headers: Record<string, string> = { Accept: "application/json" };
  let payload: BodyInit | undefined;
  if (formData) {
    // No Content-Type here: the browser must add it itself, together with the multipart boundary.
    payload = formData;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: payload,
      credentials: "include",
      signal,
      cache: "no-store",
    });
  } catch (err) {
    // A cancelled request is not a failure. TanStack Query must see the original error.
    if ((err as Error)?.name === "AbortError") throw err;
    throw new ApiError("Can't reach the TaskPilot server. Is the backend running?", 0, "network_error");
  }

  // 204 No Content, e.g. after a delete.
  if (res.status === 204) return undefined as T;

  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      // Not JSON; keep the raw text so the status code can still be handled below.
      data = text;
    }
  }
  if (!res.ok) {
    const { message, code, details } = extractErrorMessage(data, res.status);
    throw new ApiError(message, res.status, code, details);
  }
  return data as T;
}

/** One helper per HTTP method. `post` sends an empty object when there is no body. */
export const api = {
  get: <T>(path: string, signal?: AbortSignal) => request<T>(path, { signal }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body: body ?? {} }),
  patch: <T>(path: string, body: unknown) => request<T>(path, { method: "PATCH", body }),
  put: <T>(path: string, body: unknown) => request<T>(path, { method: "PUT", body }),
  del: <T = void>(path: string) => request<T>(path, { method: "DELETE" }),
  upload: <T>(path: string, formData: FormData) => request<T>(path, { method: "POST", formData }),
};

/** Text for a toast from any thrown value. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error) return err.message;
  return "Something went wrong.";
}

/** Download URL for an attachment. Used as a plain link, so the browser sends the cookie and saves the file. */
export function attachmentUrl(attachmentId: string): string {
  return `${API_BASE}/tasks/attachments/${attachmentId}/download`;
}
