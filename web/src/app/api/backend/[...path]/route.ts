import { NextRequest, NextResponse } from "next/server";

export const dynamic = "force-dynamic";

interface RouteContext {
  params: Promise<{ path: string[] }>;
}

const SAFE_SEGMENT_RE = /^[A-Za-z0-9._-]+$/;

function isValidApiV1Path(segments: string[]): boolean {
  if (segments.length < 3) {
    return false;
  }
  if (segments[0] !== "api" || segments[1] !== "v1") {
    return false;
  }
  for (const segment of segments) {
    if (
      !segment ||
      segment === "." ||
      segment === ".." ||
      segment.includes("://") ||
      segment.includes("\\") ||
      !SAFE_SEGMENT_RE.test(segment)
    ) {
      return false;
    }
  }
  return true;
}

async function proxy(
  request: NextRequest,
  context: RouteContext
): Promise<NextResponse> {
  const method = request.method.toUpperCase();
  if (method !== "GET" && method !== "POST") {
    return NextResponse.json(
      { detail: "Method not allowed", code: "METHOD_NOT_ALLOWED" },
      { status: 405 }
    );
  }

  const { path } = await context.params;
  if (!Array.isArray(path) || !isValidApiV1Path(path)) {
    return NextResponse.json(
      { detail: "Invalid backend path", code: "INVALID_PATH" },
      { status: 400 }
    );
  }

  const backendBase = (
    process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8000"
  ).replace(/\/+$/, "");
  const demoKey = process.env.RELAYCORE_DEMO_API_KEY || "";

  const targetUrl = new URL(`${backendBase}/${path.join("/")}`);
  targetUrl.search = request.nextUrl.search;

  const upstreamHeaders = new Headers();
  upstreamHeaders.set("X-RelayCore-Demo-Key", demoKey);
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) {
    upstreamHeaders.set("X-Forwarded-For", forwardedFor);
  }
  const incomingContentType = request.headers.get("content-type");
  if (method === "POST" && incomingContentType) {
    upstreamHeaders.set("Content-Type", incomingContentType);
  }

  try {
    const upstreamResponse = await fetch(targetUrl.toString(), {
      method,
      headers: upstreamHeaders,
      body: method === "POST" ? await request.text() : undefined,
      cache: "no-store",
      signal: AbortSignal.timeout(10000),
    });

    const bodyText = await upstreamResponse.text();
    const contentType =
      upstreamResponse.headers.get("content-type") || "application/json";

    if (!contentType.toLowerCase().includes("application/json")) {
      return NextResponse.json(
        { detail: "Backend returned unexpected response", code: "BACKEND_ERROR" },
        { status: upstreamResponse.ok ? 502 : upstreamResponse.status }
      );
    }

    return new NextResponse(bodyText, {
      status: upstreamResponse.status,
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    });
  } catch {
    return NextResponse.json(
      { detail: "Backend unavailable", code: "BACKEND_UNAVAILABLE" },
      { status: 503 }
    );
  }
}

export async function GET(
  request: NextRequest,
  context: RouteContext
): Promise<NextResponse> {
  return proxy(request, context);
}

export async function POST(
  request: NextRequest,
  context: RouteContext
): Promise<NextResponse> {
  return proxy(request, context);
}
