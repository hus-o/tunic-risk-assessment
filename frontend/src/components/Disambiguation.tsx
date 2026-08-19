import type { CompanyCandidate } from "../api"

interface Props {
  candidates: CompanyCandidate[]
  query: string
  onPick: (c: CompanyCandidate) => void
}

function statusChip(status: string | null): string {
  if (!status) return ""
  const s = status.toLowerCase()
  if (["dissolved", "liquidation", "receivership", "administration"].includes(s)) return "dissolved"
  if (s === "active") return "active"
  return ""
}

export default function Disambiguation({ candidates, query, onPick }: Props) {
  return (
    <div className="section">
      <div className="section-head">
        <h2>Which company did you mean?</h2>
        <span className="aside">“{query}”</span>
      </div>
      <p className="empty-note" style={{ marginBottom: 16 }}>
        Multiple companies match. Select the one you&rsquo;re paying.
      </p>
      <ul className="candidates">
        {candidates.map((c) => (
          <li key={c.registration_number} onClick={() => onPick(c)} role="button" tabIndex={0}>
            <div className="cname">{c.company_name}</div>
            <div className="cmeta">
              <span>{c.registration_number}</span>
              <span className={`status-chip ${statusChip(c.company_status)}`}>
                {c.company_status ?? "status unknown"}
              </span>
              {c.registered_address && <span>{c.registered_address}</span>}
            </div>
          </li>
        ))}
      </ul>
    </div>
  )
}