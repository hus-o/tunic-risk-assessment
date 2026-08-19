# Frontend

React + Vite + TypeScript frontend for the Company Risk Assessment tool.

```bash
npm install
npm run dev     # http://localhost:5173, /api proxied to http://localhost:8000
npm run build   # type-check + production build to dist/
npm run lint    # oxlint
```

Production uses the nginx Docker image (`Dockerfile`), which serves the static build and reverse
proxies `/api` to the backend container — same-origin, no CORS needed.

## Structure

- `src/api.ts` — shared types mirroring `backend/app/schema.py`
- `src/lib/apiClient.ts` — HTTP + SSE client (no auto-reconnect by design)
- `src/components/` — QueryForm, Disambiguation, SourceStatusList, RiskBadge,
  ResultsPanel, AdverseFindings