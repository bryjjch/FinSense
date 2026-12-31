# FinSense frontend

React + TypeScript + Vite dashboard: a sentiment heatmap and a ticker lookup.

There is no backend. The app loads one file, `sentiment.json`, from this repo's `data`
branch. The [daily-scores workflow](../.github/workflows/daily-scores.yml) replaces that
file once a day, so new scores appear without a redeploy.

```bash
npm install
npm run dev      # http://localhost:5173
npm run build    # typecheck and bundle to dist/
npm run lint
```

Vercel builds this folder (its Root Directory is `frontend`) and needs no environment
variables.
