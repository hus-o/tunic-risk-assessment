import { useState } from "react"

interface Props {
  onSearch: (q: { company_name?: string; registration_number?: string }) => void
  busy: boolean
  initial?: { company_name?: string; registration_number?: string }
}

export default function QueryForm({ onSearch, busy, initial }: Props) {
  const [name, setName] = useState(initial?.company_name ?? "")
  const [number, setNumber] = useState(initial?.registration_number ?? "")

  function submit(e: React.FormEvent) {
    e.preventDefault()
    onSearch({ company_name: name.trim() || undefined, registration_number: number.trim() || undefined })
  }

  return (
    <form className="query-form" onSubmit={submit}>
      <div className="fields">
        <div>
          <label htmlFor="company_name">Company name</label>
          <input
            id="company_name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Tunic & Co UK Limited"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <div>
          <label htmlFor="registration_number">Registration number</label>
          <input
            id="registration_number"
            value={number}
            onChange={(e) => setNumber(e.target.value)}
            placeholder="e.g. 03767633"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        <div>
          <label htmlFor="jurisdiction">Jurisdiction</label>
          <input id="jurisdiction" className="jurisdiction" value="GB" readOnly aria-label="Jurisdiction fixed to GB" />
        </div>
        <button type="submit" className="btn btn-primary" disabled={busy || (!name.trim() && !number.trim())}>
          {busy ? "Checking…" : "Check"}
        </button>
      </div>
    </form>
  )
}