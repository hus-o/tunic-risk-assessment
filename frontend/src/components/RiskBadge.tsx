import type { RiskTier } from "../api"

interface Props {
  tier: RiskTier
  points: number
  completeness: number
  provisional?: boolean
}

export default function RiskBadge({ tier, points, completeness, provisional }: Props) {
  const label =
    tier === "insufficient_data"
      ? "Insufficient data"
      : tier === "high"
        ? "High risk"
        : tier === "medium"
          ? "Medium risk"
          : "Low risk"

  const pct = Math.round(completeness * 100)

  return (
    <>
      <div className="verdict-badge">
        <span className={`risk-badge ${tier}`}>{label}</span>
        {tier !== "insufficient_data" && (
          <div className="tier-meta">
            {points} point{points === 1 ? "" : "s"} · data completeness {pct}%
          </div>
        )}
      </div>
      {tier === "insufficient_data" && (
        <div className="tier-meta">Not enough core data to score — do not interpret as low risk</div>
      )}
      {provisional && tier !== "insufficient_data" && (
        <div className="tier-meta provisional">
          Provisional — at least one source did not fully settle
        </div>
      )}
    </>
  )
}