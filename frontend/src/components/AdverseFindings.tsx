import type { AdverseFinding, AdverseMediaFindings } from "../api"

interface Props {
  findings: AdverseMediaFindings | null
}

export default function AdverseFindings({ findings }: Props) {
  if (!findings) {
    return <p className="empty-note">No news coverage was retrieved.</p>
  }

  return (
    <>
      {findings.coverage === "none" && findings.findings.length === 0 ? (
        <p className="empty-note">
          No news results were found for this company. Absence of coverage is not evidence of good
          standing — it only means nothing surfaced.
        </p>
      ) : (
        <FindingsList findings={findings.findings} />
      )}

      {findings.unconfirmed_mentions.length > 0 && (
        <div className="unconfirmed">
          <div className="label">
            Unconfirmed mentions — <strong>not scored</strong>
          </div>
          <p className="empty-note" style={{ marginBottom: 12 }}>
            These snippets mention something related but could not be verified as being about this
            company. They are shown for transparency and do not contribute to the risk tier.
          </p>
          <FindingsList findings={findings.unconfirmed_mentions} muted />
        </div>
      )}

      {findings.raw_snippets_preserved && (
        <p className="empty-note" style={{ marginTop: 14 }}>
          Snippet analysis was degraded; raw snippets are preserved in the API response
          (<code>raw_snippets_preserved</code>) for audit.
        </p>
      )}
    </>
  )
}

function FindingsList({ findings, muted = false }: { findings: AdverseFinding[]; muted?: boolean }) {
  if (findings.length === 0) return null
  return (
    <div>
      {findings.map((f, i) => (
        <div className="finding" key={`${f.source_url}-${i}`}>
          <div className="title">
            {f.source_url ? (
              <a href={f.source_url} target="_blank" rel="noopener noreferrer">
                {f.source_title || f.source_url}
              </a>
            ) : (
              f.source_title
            )}
          </div>
          {f.evidence_quote && <blockquote className="quote">“{f.evidence_quote}”</blockquote>}
          <div className="meta">
            {muted && <span>unconfirmed · </span>}
            {f.summary}
            {f.matched_on && ` · matched by ${f.matched_on.replaceAll("_", " ")}`}
          </div>
          {f.topics.length > 0 && (
            <div className="topics">
              {f.topics.map((t) => (
                <span className="topic" key={t}>
                  {t}
                </span>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}