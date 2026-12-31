/**
 * Passes on a TinyASR language model. The browser does not fetch it from GitHub itself because download managers
 * grab addresses ending in ".gz", which leaves the page with nothing. The worker checks the file's SHA-256.
 * grab addresses ending in ".gz", which leaves the page with nothing. The worker checks the file's SHA-256.
 *
 * GET /voice-model/en or /voice-model/hi, called by public/voice/worker.js when voice typing starts. The worker keeps
 * its own copy of the file, so this normally runs once per language. Needs no sign-in: the models are public files.
 */
const COMMIT = "c2e03f26442ab2e4b9e14c3919a85eede2f86d84"; // same as public/voice/worker.js
// The only files that can be asked for. Never build the address from what the caller sent.
const FILES: Record<string, string> = { en: "en-ru-uk.tzf.gz", hi: "hi-mr-ur.tzf.gz" };

export async function GET(request: Request, { params }: { params: Promise<{ lang: string }> }) {
  const { lang } = await params;
  // hasOwn, so names every object has (like "constructor") are not accepted as a language.
  if (!Object.hasOwn(FILES, lang)) return new Response("Unknown language", { status: 404 });
  try {
    const res = await fetch(`https://raw.githubusercontent.com/dkaraush/tinyasr/${COMMIT}/models/${FILES[lang]}`, {
      cache: "no-store",
      // Stops the download from GitHub when the browser gives up.
      signal: request.signal,
    });
    if (!res.ok || !res.body) return new Response("The voice model is not available", { status: 502 });
    // Stream it through instead of holding about 30 MB in memory. The bytes stay gzipped; the worker unpacks them.
    return new Response(res.body, { headers: { "content-type": "application/x-tinyasr-model", "cache-control": "no-store" } });
  } catch {
    return new Response("The voice model is not available", { status: 502 });
  }
}
