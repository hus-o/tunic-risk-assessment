import type { SourceEvent, SourceResult } from "../api"

interface SourceLabels {
  companies_house: string
  opensanctions: string
  news: string
}


const SOURCE_LABELS: SourceLabels = {
  companies_house: "Companies House",
  opensanctions: "Sanctions & crime",
  news: "News & adverse media",
}



interface Props {
  results: SourceResult[]
  live: SourceEvent[]
}

export default function SourceStatusList({ results, live }: Props) {
  const names = Array.from(
    new Set([...results.map((r) => r.source), ...live.map((e) => e.source)]),
  )

  function merged(name: string): SourceResult | SourceEvent {
    // Prefer live events so in-flight sources stay pending instead of vanishing.
    const liveEv = live.find((e) => e.source === name)
    if (liveEv) return liveEv
    const result = results.find((r) => r.source === name)
    if (result) return result
    return {
      source: name,
      status: "pending",
      reason: null,
      detail: null,
      fetched_at: null,
      from_cache: false,
      latency_ms: null,
    }
  }

  if (names.length === 0) return null

  return (
    <div className="section">
      <div className="section-head">
        <h2>Sources</h2>
      </div>
      <ul className="source-list">
        {names.map((name) => {
          const r = merged(name)
          const label = name in SOURCE_LABELS ? SOURCE_LABELS[name as keyof SourceLabels] : name
          const detail =
            r.status === "failed" && r.reason
              ? `${r.reason.replaceAll("_", " ")}${r.detail ? ` — ${r.detail}` : ""}`
              : r.status === "partial" && r.detail
                ? r.detail
                : ""
          return (
            <li key={name}>
              <div className="source-name">{label}</div>
              <span className={`badge ${r.status}`}>
                {r.status === "pending" && <span className="badge-dot" />}
                {r.status}
              </span>
              {detail && <div className="source-detail">{detail}</div>}
            </li>
          )
        })}
      </ul>
    </div>
  )
}