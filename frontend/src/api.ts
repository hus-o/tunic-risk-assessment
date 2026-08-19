// API types mirroring backend/app/schema.py. One shared contract, kept in sync by hand.

export type SourceStatus = "pending" | "succeeded" | "partial" | "failed"
export type RiskTier = "low" | "medium" | "high" | "insufficient_data"

export interface CompanyCandidate {
  company_name: string
  registration_number: string
  company_status: string | null
  registered_address: string | null
  incorporation_date: string | null
}

export interface ResolutionResponse {
  resolution: "exact" | "ambiguous" | "none"
  candidates: CompanyCandidate[]
  query_echo: {
    company_name: string | null
    registration_number: string | null
    jurisdiction: string
  }
}

export interface SourceResult {
  source: string
  status: SourceStatus
  reason: string | null
  detail: string | null
  fetched_at: string | null
  from_cache: boolean
  latency_ms: number | null
}

export interface RiskSignal {
  signal: string
  points: number
  evidence: string
}

export interface AdverseFinding {
  summary: string
  topics: string[]
  source_url: string
  source_title: string
  evidence_quote: string
  matched_on: string | null
  entity_confirmed: boolean
  found_via: string
}

export interface AdverseMediaFindings {
  coverage: "none" | "found"
  findings: AdverseFinding[]
  unconfirmed_mentions: AdverseFinding[]
  queries_used: string[]
  raw_snippets_preserved: string | null
}

export interface SanctionsMatch {
  entity_id: string
  caption: string
  score: number
  topics: string[]
  datasets: string[]
}

export interface SanctionsScreening {
  match_found: boolean
  threshold: number
  matches: SanctionsMatch[]
}

export interface Officer {
  name: string
  officer_role: string
  appointed_on: string | null
  is_corporate: boolean
  other_appointments: number | null
  count_basis: string
}

export interface FilingSignals {
  incorporation_date: string | null
  age_months: number | null
  accounts_overdue: boolean
  confirmation_overdue: boolean
  too_new_to_have_filed: boolean
}

export interface CompanyProfile {
  company_name: string
  registration_number: string
  jurisdiction: string
  company_status: string | null
  company_type: string | null
  registered_address: string | null
  has_insolvency_history: boolean
  undeliverable_registered_office_address: boolean
  registered_office_is_in_dispute: boolean
  filings: FilingSignals
  officers: Officer[]
  officers_truncated: boolean
}

export interface CompanyRiskProfile {
  request_id: string
  generated_at: string
  input_echo: {
    company_name: string | null
    registration_number: string | null
    jurisdiction: string
  }
  name_mismatch_warning: string | null
  profile: CompanyProfile | null
  sanctions: SanctionsScreening | null
  adverse_media: AdverseMediaFindings | null
  sources: SourceResult[]
  risk_tier: RiskTier
  risk_points: number
  risk_breakdown: RiskSignal[]
  blocking_notice: string | null
  completeness_score: number
  narrative: string | null
  model_ids: Record<string, string>
  prompt_versions: Record<string, string>
}

export interface SourceEvent {
  source: string
  status: SourceStatus
  reason: string | null
  detail: string | null
  fetched_at: string | null
  from_cache: boolean
  latency_ms: number | null
  data: CompanyProfile | SanctionsScreening | AdverseMediaFindings | null
}

export type SseEvent =
  | { event: "started"; data: { request_id: string } }
  | { event: "source"; data: SourceEvent }
  | { event: "finalized"; data: CompanyRiskProfile }