import type { NextRequest } from "next/server"

import { auth } from "@/auth"
import {
  backendConfig,
  backendPath,
  clientIp,
  errorResponse,
  passThrough,
  upstreamHeaders,
} from "@/lib/server/backend"

/**
 * /api/* → BACKEND_URL/* (GET and POST, the only methods the backend allows).
 * Needs a signed-in session; adds X-API-Key (BACKEND_API_KEY), X-Reviewer (the login),
 * X-User-Id and X-Session-Version from the session, plus X-Client-IP, on
 * the server (browser copies of these headers are dropped), and streams the response back unbuffered (SSE for POST /cases/{id}/runs).
 */
async function forward(request: NextRequest, ctx: RouteContext<"/api/[...path]">) {
  const session = await auth()
  const reviewer = session?.user?.name?.trim()
  if (!reviewer) return errorResponse(401, "not_signed_in", "Please sign in again.")

  const config = backendConfig()
  if (!config) {
    return errorResponse(503, "backend_not_configured", "The backend is not configured.")
  }

  const { path } = await ctx.params
  const target = backendPath(path)
  if (!target) return errorResponse(404, "not_found", "No such API route.")

  const hasBody = request.method === "POST"
  let upstream: Response
  try {
    upstream = await fetch(`${config.url}${target}${request.nextUrl.search}`, {
      method: request.method,
      headers: upstreamHeaders(request.headers, config, {
        reviewer,
        userId: session?.user?.id,
        sessionVersion: session?.user?.sessionVersion,
        sessionId: session?.user?.sessionId,
        clientIp: clientIp(request.headers),
      }),
      body: hasBody ? request.body : undefined,
      // @ts-expect-error duplex is required by Node's fetch for a streamed body; not yet in lib.dom
      duplex: hasBody ? "half" : undefined,
      signal: request.signal,
      cache: "no-store",
      redirect: "manual",
    })
  } catch {
    if (request.signal.aborted) return new Response(null, { status: 499 })
    return errorResponse(502, "backend_unreachable", "The backend could not be reached.")
  }
  return passThrough(upstream)
}

export const GET = forward
export const POST = forward
