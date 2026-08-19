import type { CompanyRiskProfile, RiskSignal, SourceEvent, SourceResult } from "../api"
import AdverseFindings from "./AdverseFindings"
import RiskBadge from "./RiskBadge"
import SourceStatusList from "./SourceStatusList"

interface Props {
  profile: CompanyRiskProfile
  sources: SourceResult[]
  liveSources: SourceEvent[]
  actionLabel: string
  onAction: () => void
  cooldown: number
}

export default function ResultsPanel({
  profile,
  sources,
  liveSources,
  actionLabel,
  onAction,
  cooldown,
}: Props) {
  return (
    <>
      <div className="results-toolbar">
        <button className="btn btn-ghost btn-small" disabled={cooldown > 0} onClick={onAction}>
          {actionLabel}
        </button>
        {cooldown > 0 && <span className="cooldown">available in {cooldown}s</span>}
      </div>

      {profile.blocking_notice && <div className="blocking-notice">{profile.blocking_notice}</div>}

      {profile.name_mismatch_warning && (
        <div className="mismatch">{profile.name_mismatch_warning}</div>
      )}

      <div className="verdict">
        <RiskBadge
          tier={profile.risk_tier}
          points={profile.risk_points}
          completeness={profile.completeness_score}
          provisional={sources.some((s) => s.status !== "succeeded")}
        />

        {profile.narrative && <p className="narrative">{profile.narrative}</p>}

        <div className="verdict-divider" />

        <div className="verdict-head">
          <h2>Why this tier</h2>
          <span className="aside">{profile.risk_points} points awarded</span>
        </div>
        <Breakdown signals={profile.risk_breakdown} />
      </div>

      <div className="section">
        <div className="section-head">
          <h2>Company</h2>
        </div>
        {profile.profile ? (
          <CompanyFacts profile={profile.profile} />
        ) : (
          <p className="empty-note">No company profile was returned.</p>
        )}
      </div>

      <SourceStatusList results={sources} live={liveSources} />

      <div className="section">
        <div className="section-head">
          <h2>Adverse media</h2>
        </div>
        <AdverseFindings findings={profile.adverse_media} />
      </div>
    </>
  )
}

function Breakdown({ signals }: { signals: RiskSignal[] }) {
  if (signals.length === 0) {
    return (
      <p className="empty-note">
        No risk signals were scored — every checked source came back clean.
      </p>
    )
  }
  return (
    <ul className="breakdown">
      {signals.map((s) => (
        <li key={s.signal}>
          <span className={`pts ${s.points === 0 ? "zero" : ""}`}>
            {s.points > 0 ? `+${s.points}` : "0"}
          </span>
          <div className="sig">
            <span className="signal">{signalLabel(s.signal)}</span>
            {s.evidence && signalLabel(s.signal) !== s.evidence && (
              <div className="evidence">{s.evidence}</div>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

function signalLabel(signal: string): string {
  return signal.replaceAll("_", " ")
}

function CompanyFacts({ profile }: { profile: NonNullable<CompanyRiskProfile["profile"]> }) {
  return (
    <dl className="facts">
      <FactRow label="Legal name" value={profile.company_name} />
      <FactRow label="Registration" value={profile.registration_number} />
      <FactRow label="Status" value={profile.company_status ?? "unknown"} />
      <FactRow label="Type" value={profile.company_type ?? "unknown"} />
      <FactRow label="Registered office" value={profile.registered_address ?? "unknown"} />
      <FactRow label="Directors" value={directorSummary(profile)} />
    </dl>
  )
}

function FactRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="fact-row">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  )
}

function directorSummary(profile: NonNullable<CompanyRiskProfile["profile"]>): string {
  if (profile.officers.length === 0) return "none listed"
  const humans = profile.officers.filter((o) => !o.is_corporate).length
  const corps = profile.officers.length - humans
  let s = `${profile.officers.length} listed (${humans} individual`
  if (corps) s += `, ${corps} corporate`
  s += ")"
  if (profile.officers_truncated) s += " · truncated"
  return s
}