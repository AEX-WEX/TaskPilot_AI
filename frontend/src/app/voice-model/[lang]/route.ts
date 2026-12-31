/**
 * Passes on a TinyASR language model. The browser does not fetch it from GitHub itself because download managers
 * grab addresses ending in ".gz", which leaves the page with nothing. The worker checks the file's SHA-256.
 */
const COMMIT = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"; // same as public/voice/worker.js
const FILES: Record<string, string> = { en: "en-ru-uk.tzf.gz", hi: "hi-mr-ur.tzf.gz" };

export async function GET(request: Request, { params }: { params: Promise<{ lang: string }> }) {
  const { lang } = await params;
  if (!Object.hasOwn(FILES, lang)) return new Response("Unknown language", { status: 404 });
  try {
    const res = await fetch(`https://raw.githubusercontent.com/dkaraush/tinyasr/${COMMIT}/models/${FILES[lang]}`, {
      cache: "no-store",
      signal: request.signal,
    });
    if (!res.ok || !res.body) return new Response("The voice model is not available", { status: 502 });
    return new Response(res.body, { headers: { "content-type": "application/x-tinyasr-model", "cache-control": "no-store" } });
  } catch {
    return new Response("The voice model is not available", { status: 502 });
  }
}
