# codeSense Frontend

React 19 + TypeScript + Vite + Tailwind CSS v4 workspace for **codeSense** (Multimodal Agentic RAG).

## Quick Start

```bash
npm install
npm run dev      # http://localhost:5173 (reads VITE_* from ../.env)
npm run build    # Type-checks and builds production bundle
```

## Offline Mock Preview

To preview the UI without a running backend, set `VITE_USE_MOCK_API=true` in the root `.env` (defaults to `false`).

See [../docs/agent-4-frontend-docs.md](../docs/agent-4-frontend-docs.md) for the full component map, evaluator demo credentials, and walkthrough.
