import type {
  CompanyCandidate,
  CompanyRiskProfile,
  ResolutionResponse,
  SourceEvent,
} from "../api"

// Empty string = same origin (Vite and nginx both proxy /api). Set VITE_API_BASE otherwise.
const API_BASE = import.meta.env.VITE_API_BASE ?? ""

export type ApiRequestBody =

  | { company_name?: string; registration_number?: string; jurisdiction?: string }
  | {
      registration_number: string
      company_name?: string
      jurisdiction?: string
      refresh?: boolean
    }

async function post<T>(path: string, body: ApiRequestBody): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })

  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const err = (await res.json()) as { detail?: string; message?: string }
      detail = err.detail ?? err.message ?? detail
    } catch {
      // keep default detail
    }
    throw new Error(detail)
  }
  return (await res.json()) as T
}

export async function resolveCompany(query: {
  company_name?: string
  registration_number?: string
  jurisdiction?: string
}): Promise<ResolutionResponse> {
  return post<ResolutionResponse>("/api/resolve", query)
}

export async function createAssessment(input: {
  registration_number: string
  company_name?: string
  jurisdiction?: string
  refresh?: boolean
}): Promise<{ request_id: string; stream_url: string }> {
  return post<{ request_id: string; stream_url: string }>("/api/assessments", input)
}

export async function fetchAssessment(requestId: string): Promise<CompanyRiskProfile> {
  const res = await fetch(`${API_BASE}/api/assessments/${requestId}`)
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`)
  return (await res.json()) as CompanyRiskProfile
}

/** SSE stream with no auto-reconnect — a drop before `finalized` is an error the user retries. */
export function streamAssessment(
  requestId: string,
  refresh: boolean,
  handlers: {
    onSource: (ev: SourceEvent) => void
    onFinalized: (profile: CompanyRiskProfile) => void
    onError: (err: Error) => void
    onOpen: () => void
  },
): () => void {
  const controller = new AbortController()
  let closed = false

  const abort = () => {
    closed = true
    controller.abort()
  }

  void (async () => {
    try {
      const res = await fetch(
        `${API_BASE}/api/assessments/${requestId}/stream?refresh=${refresh}`,
        {
          headers: { Accept: "text/event-stream" },
          signal: controller.signal,
        },
      )
      if (!res.ok || !res.body) {
        throw new Error(`Stream failed (${res.status})`)
      }
      handlers.onOpen()

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ""

      while (!closed) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })

        let sep = buffer.indexOf("\n\n")
        while (sep !== -1) {
          const chunk = buffer.slice(0, sep)
          buffer = buffer.slice(sep + 2)
          handleChunk(chunk, handlers, requestId)
          sep = buffer.indexOf("\n\n")
        }
      }
    } catch (err) {
      if (!closed) handlers.onError(err instanceof Error ? err : new Error(String(err)))
    }
  })()

  return abort
}

function handleChunk(
  chunk: string,
  handlers: {
    onSource: (ev: SourceEvent) => void
    onFinalized: (profile: CompanyRiskProfile) => void
  },
  requestId: string,
): void {
  let eventName = "message"
  let data = ""
  for (const line of chunk.split("\n")) {
    if (line.startsWith("event:")) eventName = line.slice(6).trim()
    else if (line.startsWith("data:")) data += line.slice(5).trim()
  }
  if (!data) return

  let payload: unknown
  try {
    payload = JSON.parse(data)
  } catch {
    return
  }

  if (eventName === "source") {
    handlers.onSource(payload as SourceEvent)
  } else if (eventName === "finalized") {
    const profile = payload as CompanyRiskProfile
    if (profile.request_id === requestId) {
      handlers.onFinalized(profile)
    }
  }
}


export { API_BASE }

export type { CompanyCandidate }