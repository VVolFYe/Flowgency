import { NextResponse } from "next/server";

const COMMANDS = new Set(["start", "pause", "resume", "reset", "stop", "speed"]);
const BACKEND_URL = (process.env.BACKEND_URL || process.env.NEXT_PUBLIC_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export async function POST(request: Request, { params }: { params: Promise<{ command: string }> }) {
  const { command } = await params;
  if (!COMMANDS.has(command)) return NextResponse.json({ detail: "Unknown simulation command" }, { status: 404 });

  let body: string | undefined;
  try {
    body = request.headers.get("content-length") === "0" ? undefined : await request.text();
    if (body === "") body = undefined;
  } catch {
    return NextResponse.json({ detail: "Invalid command body" }, { status: 400 });
  }

  // The backend rate-limits per client IP; behind Caddy this header carries the visitor's address.
  const forwardedFor = request.headers.get("x-forwarded-for");

  try {
    const response = await fetch(`${BACKEND_URL}/api/simulation/${command}`, {
      method: "POST",
      headers: {
        ...(body ? { "Content-Type": "application/json" } : {}),
        ...(forwardedFor ? { "X-Forwarded-For": forwardedFor } : {}),
      },
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    const responseBody = await response.text();
    return new NextResponse(responseBody, { status: response.status, headers: { "Content-Type": response.headers.get("content-type") || "application/json" } });
  } catch {
    return NextResponse.json({ detail: `Cannot reach the Flowgency backend at ${BACKEND_URL}` }, { status: 503 });
  }
}
