// Tests for lib/api.ts: query strings, request format, and how each kind of failure becomes an ApiError.

import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, API_BASE, api, attachmentUrl, errorMessage, qs, request } from "@/lib/api";

/** Replaces fetch with one that always gives this response. Returns the mock, to inspect the calls. */
function mockFetch(status: number, body: unknown, headers: Record<string, string> = { "content-type": "application/json" }) {
  const text = body === undefined ? "" : typeof body === "string" ? body : JSON.stringify(body);
  const fn = vi.fn().mockImplementation(async () => new Response(status === 204 ? null : text, { status, headers }));
  vi.stubGlobal("fetch", fn);
  return fn;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("qs", () => {
  it("drops empty values and encodes arrays as repeated params", () => {
    expect(qs({})).toBe("");
    expect(qs({ a: undefined, b: null, c: "", d: 0, e: false })).toBe("?d=0&e=false");
    expect(qs({ search: "hello world", tag: ["a", "b"], limit: 50 })).toBe("?search=hello+world&tag=a&tag=b&limit=50");
  });
});

describe("request", () => {
  it("sends credentials and JSON headers and parses the response", async () => {
    const fetchMock = mockFetch(200, { items: [1, 2], total: 2 });
    const data = await request<{ items: number[]; total: number }>("/tasks");
    expect(data).toEqual({ items: [1, 2], total: 2 });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`${API_BASE}/tasks`);
    expect(init).toMatchObject({ method: "GET", credentials: "include", cache: "no-store" });
    expect(init.headers).toEqual({ Accept: "application/json" });
    expect(init.body).toBeUndefined();
  });

  it("serialises JSON bodies and supports FormData uploads", async () => {
    const fetchMock = mockFetch(201, { id: "t1" });
    await api.post("/tasks", { title: "Buy milk" });
    let [, init] = fetchMock.mock.calls[0];
    expect(init.method).toBe("POST");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ title: "Buy milk" });

    const fd = new FormData();
    fd.append("file", new Blob(["hello"]), "notes.txt");
    mockFetch(201, { id: "a1" });
    const fetchUpload = globalThis.fetch as unknown as ReturnType<typeof vi.fn>;
    await api.upload("/tasks/t1/attachments", fd);
    [, init] = fetchUpload.mock.calls[0];
    expect(init.body).toBe(fd);
    // The browser must set this header itself, with the multipart boundary.
    expect(init.headers["Content-Type"]).toBeUndefined();
  });

  it("exposes typed helpers for each verb", async () => {
    const fetchMock = mockFetch(200, { ok: true });
    await api.get("/x");
    await api.patch("/x", { a: 1 });
    await api.put("/x", { a: 2 });
    await api.del("/x");
    expect(fetchMock.mock.calls.map(([, init]) => init.method)).toEqual(["GET", "PATCH", "PUT", "DELETE"]);
    const second = fetchMock.mock.calls[1][1];
    expect(JSON.parse(second.body)).toEqual({ a: 1 });
    expect(attachmentUrl("att-1")).toBe(`${API_BASE}/tasks/attachments/att-1/download`);
  });

  it("returns undefined for 204 responses", async () => {
    mockFetch(204, undefined);
    await expect(api.del("/tasks/t1")).resolves.toBeUndefined();
  });

  it("maps the API error envelope to ApiError", async () => {
    mockFetch(409, { error: { code: "dependency_cycle", message: "Circular dependency detected.", details: { path: ["a", "b"] } } });
    const err = (await request("/tasks").catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({
      status: 409,
      code: "dependency_cycle",
      message: "Circular dependency detected.",
      details: { path: ["a", "b"] },
    });
  });

  it("understands FastAPI validation and detail errors", async () => {
    mockFetch(422, {
      error: {
        code: "validation_error",
        message: "title: String should have at least 1 character",
        details: [{ field: "title", message: "String should have at least 1 character" }],
      },
    });
    const err = (await request("/tasks").catch((e) => e)) as ApiError;
    expect(err.status).toBe(422);
    expect(err.code).toBe("validation_error");
    expect(err.message).toContain("title");

    // Legacy FastAPI shapes are still handled gracefully.
    mockFetch(400, { detail: "Plain detail message" });
    const plain = (await request("/x").catch((e) => e)) as ApiError;
    expect(plain).toMatchObject({ status: 400, code: "http_error", message: "Plain detail message" });

    mockFetch(422, { detail: [{ loc: ["body", "title"], msg: "field required" }] });
    const arr = (await request("/x").catch((e) => e)) as ApiError;
    expect(arr).toMatchObject({ status: 422, code: "validation_error", message: "title: field required" });
  });

  it("falls back to sensible messages for bare status codes", async () => {
    const grab = async () => (await request("/x").catch((e) => e)) as ApiError;
    mockFetch(401, {});
    expect((await grab()).code).toBe("unauthorized");
    mockFetch(401, {});
    expect((await grab()).message).toBe("Please sign in to continue.");
    mockFetch(429, {});
    expect((await grab()).code).toBe("rate_limited");
    mockFetch(500, "<html>oops</html>", { "content-type": "text/html" });
    expect((await grab()).code).toBe("server_error");
    mockFetch(418, "plain text");
    expect((await grab()).message).toBe("Request failed (418).");
  });

  it("turns network failures into a friendly ApiError and rethrows aborts", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = (await request("/tasks").catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 0, code: "network_error" });
    expect(err.message).toContain("backend running");

    const abort = new DOMException("Aborted", "AbortError");
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(abort));
    await expect(request("/tasks")).rejects.toBe(abort);
  });

  it("extracts human messages from any error value", () => {
    expect(errorMessage(new ApiError("Nope", 400, "bad_request"))).toBe("Nope");
    expect(errorMessage(new Error("Boom"))).toBe("Boom");
    expect(errorMessage("weird")).toBe("Something went wrong.");
    expect(errorMessage(null)).toBe("Something went wrong.");
  });
});
