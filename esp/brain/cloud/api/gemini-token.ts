/**
 * Vercel serverless endpoint. The long-lived Gemini API key stays in the
 * server's environment; the ESP32 receives only a one-use, short-lived token.
 */
export async function POST(request: Request): Promise<Response> {
  const apiKey = process.env.GEMINI_API_KEY;
  const deviceToken = process.env.BRAIN_DEVICE_TOKEN;
  if (!apiKey || !deviceToken) {
    return Response.json({ error: "Token service is not configured" }, { status: 503 });
  }

  const authorization = request.headers.get("authorization") ?? "";
  const expected = `Bearer ${deviceToken}`;
  if (!constantTimeEqual(authorization, expected)) {
    return Response.json({ error: "Unauthorized" }, { status: 401 });
  }

  const now = Date.now();
  const expires = new Date(now + 30 * 60 * 1000).toISOString();
  const newSessionExpires = new Date(now + 60 * 1000).toISOString();
  try {
    const upstream = await fetch("https://generativelanguage.googleapis.com/v1beta/auth_tokens", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-goog-api-key": apiKey,
      },
      body: JSON.stringify({
        uses: 1,
        expireTime: expires,
        newSessionExpireTime: newSessionExpires,
        fieldMask: "model,generationConfig.responseModalities",
        bidiGenerateContentSetup: {
          model: "models/gemini-3.8-live",
          generationConfig: { responseModalities: ["AUDIO"] },
        },
      }),
      cache: "no-store",
      signal: AbortSignal.timeout(12000),
    });
    const payload: unknown = await upstream.json();
    if (!upstream.ok) {
      console.error("Gemini token provisioning failed", upstream.status, payload);
      return Response.json({ error: "Gemini could not issue a Live token" }, { status: 502 });
    }
    if (!payload || typeof payload !== "object" ||
        typeof (payload as { name?: unknown }).name !== "string") {
      console.error("Gemini token provisioning response had no token name");
      return Response.json({ error: "Gemini returned an invalid token response" }, { status: 502 });
    }
    return Response.json(
      { token: (payload as { name: string }).name },
      { headers: { "cache-control": "no-store" } },
    );
  } catch (error) {
    console.error("Gemini token endpoint request failed", error);
    return Response.json({ error: "Gemini token service is temporarily unavailable" }, { status: 502 });
  }
}

function constantTimeEqual(actual: string, expected: string): boolean {
  let mismatch = actual.length ^ expected.length;
  const size = Math.max(actual.length, expected.length);
  for (let i = 0; i < size; i++) {
    mismatch |= (actual.charCodeAt(i) || 0) ^ (expected.charCodeAt(i) || 0);
  }
  return mismatch === 0;
}
