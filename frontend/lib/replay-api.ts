import { NextResponse } from "next/server";

const BACKEND_URL = (
  process.env.BACKEND_URL || process.env.NEXT_PUBLIC_BACKEND_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

export async function proxyReplayRequest(path: string, request: Request) {
  const range = request.headers.get("range");
  try {
    const response = await fetch(`${BACKEND_URL}${path}`, {
      headers: range ? { Range: range } : {},
      cache: "no-store",
    });
    const headers = new Headers();
    for (const name of [
      "accept-ranges",
      "cache-control",
      "content-disposition",
      "content-length",
      "content-range",
      "content-type",
    ]) {
      const value = response.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new NextResponse(response.body, { status: response.status, headers });
  } catch {
    return NextResponse.json(
      { detail: `Cannot reach the Flowgency backend at ${BACKEND_URL}` },
      { status: 503 },
    );
  }
}
