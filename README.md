# Company Risk Assessment

You are about to pay a UK company. This tool checks that company before the money moves.

You give it a company name or a registration number. It looks up the company and checks three data
sources. The result is a risk tier — `low`, `medium`, `high`, or `insufficient data` — together
with the reasons behind it and how complete the data was. An AI writes a short plain-English
summary of the result. The tier itself is not decided by the AI; the rules that decide it are fixed
and written down.

## How to run

**Before you start, you need:**

- Python 3.12 and `uv`
- Node 20 or newer
- An API key for each of the four sources. The keys are listed in `.env.example`.

Without the keys, the service still runs. The sources fail one by one, the UI shows that each
source failed, and the result is `insufficient data`.

**All keys live in one file: `backend/.env.local`** (this file is not committed to git). The local
backend reads it directly, and Docker Compose reads the same file. `.env.example` shows the
variables and where to get each key.

### Run project with Docker Compose

```bash
docker compose up --build
# frontend http://localhost:5173, backend http://localhost:8000
```

### Run the tests

```bash
cd backend && uv run pytest tests/ -q
```

## How it works

```mermaid
flowchart TD
  A[You enter a company name or number] --> B{How many matches?}
  B -->|None| N[No match — try again]
  B -->|Several| P[You pick the right company]
  B -->|One| C
  P --> C[The check starts]
  C --> D[Three sources run together under one time limit]
  D --> E[Companies House — filings, status, officers]
  D --> F[OpenSanctions — sanctions, PEPs, crime]
  D --> G[News — articles and adverse media]
  G --> H[AI extracts findings; code checks every quote]
  E --> S[Fixed rules score the facts]
  F --> S
  H --> S
  S --> T[AI writes a plain-English summary]
  T --> R[You get the report: risk tier, reasons, data quality]
```

The check is split into two stages.

**Stage 1 — find the company.** You type a name or a number. The tool searches Companies House and
shows one match, several matches, or none. If several companies match, you pick the one you mean.

**Stage 2 — run the check.** The tool sends a number and starts the three sources at the same time,
with one shared time limit. Each source reports back on its own. The result appears as each source
finishes. When all three have finished, the tool shows the final report.

### The sources

| Source | What it provides |
|---|---|
| Companies House | The official UK company register. Status, filings, and officers. |
| OpenSanctions | Sanctions, PEP (politically exposed persons), and crime databases. |
| Tavily news search | News articles about the company. This is the only source that returns free text. |

### What the API endpoints do

| Endpoint | What it does |
|---|---|
| `POST /api/resolve` | Looks up a company by name or number. Returns one match, several, or none. |
| `POST /api/assessments` | Starts a check. Returns a check ID. |
| `GET /api/assessments/{id}/stream` | Runs the check and streams each source result as it arrives. |
| `GET /api/assessments/{id}` | Gets the final report of a finished check. |

I use the AI for only one job: reading the news.

Two of the three sources already return clean facts in JSON. Sending those facts through an AI model
would add risk of error and make the result less repeatable, with no benefit. The news source is
different — it returns sentences like "Acme Ltd was fined £2m after…". That free text is the one
place where AI is genuinely needed.

| Source | What it returns | How it is turned into facts |
|---|---|---|
| Companies House | Facts, already in fields | Fixed rules in code. No AI. |
| OpenSanctions | Facts, already in fields | Fixed rules in code. No AI. |
| News | Sentences | AI extracts findings, then code checks them. |

So the AI does exactly two things. It extracts findings from news articles into a fixed format. It
writes a plain-English summary of a tier that the code already computed. It never structures facts
that are already structured, and it never decides the tier.

**The tier is never shown before all sources finish.** If a running tier appeared early, a green
"low" badge could flash in the window before the sanctions check returns. That is exactly the
false reassurance this tool must avoid. When not enough reliable data exists, the result is
`insufficient data` — the tool says "we do not know" rather than "it looks fine".

### How the score is calculated

Each problem found adds points. The total decides the tier: `≥2 points → medium`, `≥5 points →
high`. Every point appears in the report, so the score can always be checked.

| Signal | Points |
|---|---|
| `dissolved` / `closed` / `converted-closed` | **override → high** + blocking notice |
| `liquidation` / `receivership` / `administration` / `insolvency-proceedings` | +5 |
| `voluntary-arrangement` | +3 |
| Accounts overdue | +2 |
| Confirmation statement overdue | +2 |
| Past insolvency, still trading | +2 |
| Undeliverable registered office | +2 |
| Registered office in dispute | +1 |
| Moderate director overlap (any human director ≥5 active elsewhere) | +1 |
| High director overlap (≥15) | +3 |
| Sanctions / PEP / crime match (OpenSanctions score ≥ 0.7) | +3 |
| Adverse media (≥1 confirmed finding) | +1 (capped) |

Two rules protect the score. First, if either core source (Companies House or OpenSanctions)
cannot be used, the result is `insufficient data`, whatever the points say. Second, corporate
officers and company secretaries do not count toward the director-overlap score — a formation
agent with 300 appointments is normal business.

## Example input and output

These are real reports from the current system. Each file is the full output: the company profile,
the sanctions result, the adverse media, the status of each source, the reasons behind the tier,
the AI summary, and the data-quality score.

| Example | What you typed | Result | Full output |
|---|---|---|---|
| High risk — sanctions | `07784342` · Evraz PLC | **high**, 6 pts — sanctions match + accounts overdue + adverse media | [examples/assess_high_sanctions_evraz.json](examples/assess_high_sanctions_evraz.json) |
| High risk — dissolved | `14171589` · Tunic LTD | **high**, 0 pts — blocking notice: "a payment to this entity should not proceed" | [examples/assess_high_dissolved_tunic.json](examples/assess_high_dissolved_tunic.json) |
| Low risk — clean | `15259143` · Tunic & Co UK Limited | **low**, 0 pts | [examples/assess_low_tunic.json](examples/assess_low_tunic.json) |
| Low risk — director overlap | `00502851` · Greggs PLC | **low**, 1 pt — moderate director overlap | [examples/assess_low_greggs.json](examples/assess_low_greggs.json) |
| Ambiguous name | search "Evraz" | 6 candidates, incl. a dissolved one — disambiguation UI | [examples/resolve_ambiguous_evraz.json](examples/resolve_ambiguous_evraz.json) |

## Choices I made

- **The check starts with a company number, not a name.** Finding the company is one step; checking
  it is a second step. The time limit starts only when the second step begins. So you can take time
  to choose between several matches without using up the check budget.
- **Retry and Refresh are one button.** If a source failed, the button says "Retry" — the sources
  that worked come back from a cache instantly, and only the failed ones run again. If all sources
  worked, the button says "Refresh" — it fetches new data from every source. Both are protected by
  a short wait between requests.
- **The AI models are fixed to specific versions.** They use a fixed output format, a strict retry,
  and a cache keyed by the input. Running the same check twice gives the same result. I moved the
  calls directly to Google's Gemini API because the alternative service I started with set its own
  quotas that I could not control.
- **A finding is only real if it can be checked.** Every quote in the adverse-media section must
  appear word for word in the original article — the code checks this. An article that cannot be
  confirmed as being about this company is shown separately and is never scored.

## What I would do with more time

- **Screen the individual directors**, not only the company, against the sanctions database.
- **Add beneficial-ownership signals** from the UK PSC register.
- **Detect directors who split their appointments across several names.** Companies House keeps no
  verified person ID, so the same person can appear several times under small name variations. The
  current count is a lower bound, and the report says so. This is the one place the system tends to
  under-flag, against the careful bias used everywhere else.
- **Add industry (SIC code) risk.**
- **Support more countries.** The tool is locked to GB for now. The source adapters are already
  organised by country, so a second country would be an addition, not a rewrite.
