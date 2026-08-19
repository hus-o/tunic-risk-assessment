import { useEffect, useRef, useState } from "react"
import type {
  CompanyCandidate,
  CompanyRiskProfile,
  SourceEvent,
} from "./api"
import {
  createAssessment,
  resolveCompany,
  streamAssessment,
} from "./lib/apiClient"
import Disambiguation from "./components/Disambiguation"
import QueryForm from "./components/QueryForm"
import ResultsPanel from "./components/ResultsPanel"
import SourceStatusList from "./components/SourceStatusList"

type Stage =
  | { kind: "idle" }
  | { kind: "resolving" }
  | { kind: "disambiguating"; candidates: CompanyCandidate[]; query: string }
  | { kind: "assessing"; requestId: string }
  | { kind: "done"; profile: CompanyRiskProfile }

interface Query {
  company_name?: string
  registration_number?: string
}

export default function App() {
  const [stage, setStage] = useState<Stage>({ kind: "idle" })
  const [liveSources, setLiveSources] = useState<SourceEvent[]>([])
  const [error, setError] = useState<string | null>(null)
  const [cooldown, setCooldown] = useState(0)
  const [lastQuery, setLastQuery] = useState<Query>({})
  const abortRef = useRef<() => void>(() => {})
  const cooldownTimer = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      abortRef.current()
      if (cooldownTimer.current) window.clearInterval(cooldownTimer.current)
    }
  }, [])

  function startCooldown(seconds: number) {
    let remaining = seconds
    setCooldown(remaining)
    if (cooldownTimer.current) window.clearInterval(cooldownTimer.current)
    cooldownTimer.current = window.setInterval(() => {
      remaining -= 1
      if (remaining <= 0) {
        window.clearInterval(cooldownTimer.current!)
        cooldownTimer.current = null
        setCooldown(0)
      } else {
        setCooldown(remaining)
      }
    }, 1000)
  }

  function reset(keepQuery: Query = lastQuery) {
    abortRef.current()
    setLiveSources([])
    setError(null)
    setLastQuery(keepQuery)
  }

  async function handleSearch(q: Query) {
    reset(q)
    setStage({ kind: "resolving" })
    try {
      const res = await resolveCompany({ ...q, jurisdiction: "GB" })
      if (res.resolution === "exact" && res.candidates.length > 0) {
        await beginAssessment(res.candidates[0])
      } else if (res.resolution === "ambiguous") {
        setStage({
          kind: "disambiguating",
          candidates: res.candidates,
          query: q.company_name ?? q.registration_number ?? "",
        })
      } else {
        setError(
          `No company matched “${q.company_name ?? q.registration_number}”. Try a broader name, or search again with a registration number.`,
        )
        setStage({ kind: "idle" })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setStage({ kind: "idle" })
    }
  }

  async function beginAssessment(candidate: CompanyCandidate) {
    setLiveSources([])
    setError(null)
    setStage({ kind: "assessing", requestId: "" })
    try {
      const created = await createAssessment({
        registration_number: candidate.registration_number,
        company_name: candidate.company_name,
        jurisdiction: "GB",
      })
      openStream(created.request_id, false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setStage({ kind: "idle" })
    }
  }

  async function retryOrRefresh(refresh: boolean) {
    if (stage.kind === "assessing" && !stage.requestId) return
    const q = lastQuery
    const selected = stage.kind === "done" ? stage.profile.profile : null
    const number = selected?.registration_number ?? q.registration_number
    const name = selected?.company_name ?? q.company_name
    if (!number && !name) return

    setLiveSources([])
    setError(null)
    setStage({ kind: "assessing", requestId: "" })
    try {
      const created = await createAssessment({
        registration_number: number!,
        company_name: name,
        jurisdiction: "GB",
        refresh,
      })
      openStream(created.request_id, refresh)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
      setStage({ kind: "idle" })
    }
  }

  function openStream(requestId: string, refresh: boolean) {
    setStage({ kind: "assessing", requestId })
    startCooldown(5)
    abortRef.current = streamAssessment(
      requestId,
      refresh,
      {
        onOpen: () => setLiveSources([]),
        onSource: (ev) =>
          setLiveSources((prev) => [...prev.filter((e) => e.source !== ev.source), ev]),
        onFinalized: (profile) => {
          setStage({ kind: "done", profile })
          setLiveSources([])
        },
        onError: (err) => {
          setError(err.message)
          setStage({ kind: "idle" })
        },
      },
    )
  }

  interface ActionLabelConfig {
    label: string
    refresh: boolean
  }

  function actionLabel(profile: CompanyRiskProfile): ActionLabelConfig {
    const allOk = profile.sources.every((s) => s.status === "succeeded")
    if (!allOk) return { label: "Retry", refresh: false }
    const t = timeOf(profile)
    return { label: t ? `Refresh — data as of ${t}` : "Refresh data", refresh: true }
  }


  return (
    <div className="layout">
      <aside className="sidebar">
        <header className="masthead">
          <div className="kicker">Payment beneficiary risk check</div>
          <h1>Who are you about to pay?</h1>
          <p>
            Check a UK company before money moves — Companies House, sanctions &amp; crime
            databases, and news.
          </p>
        </header>

        <QueryForm onSearch={handleSearch} busy={stage.kind === "resolving"} />
      </aside>

      <main className="main">
        {error && <div className="error">{error}</div>}

        {stage.kind === "idle" && (
          <div className="idle-panel">
            <p>Search a UK company by name or registration number.</p>
          </div>
        )}

        {stage.kind === "disambiguating" && (
          <Disambiguation
            candidates={stage.candidates}
            query={stage.query}
            onPick={(c) => void beginAssessment(c)}
          />
        )}

        {stage.kind === "assessing" && (
          <>
            <SourceStatusList results={[]} live={liveSources} />
            <div className="tier-area">
              <div className="assessing">Assessing…</div>
            </div>
          </>
        )}

        {stage.kind === "done" && (
          <ResultsPanel
            profile={stage.profile}
            sources={stage.profile.sources}
            liveSources={[]}
            actionLabel={actionLabel(stage.profile).label}
            onAction={() => void retryOrRefresh(actionLabel(stage.profile).refresh)}
            cooldown={cooldown}
          />
        )}
      </main>
    </div>
  )
}

function timeOf(profile: CompanyRiskProfile): string {
  const iso = profile.sources.find((s) => s.fetched_at)?.fetched_at
  if (!iso) return ""
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
}