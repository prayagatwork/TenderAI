# TenderAI Web

React and TypeScript dashboard for the enterprise bid desk.

## Local Run

```bash
cd apps/web
npm install
npm run dev
```

Set `VITE_API_URL` if the API is not running at `http://localhost:8000`.

```bash
VITE_API_URL=http://localhost:8000 npm run dev
```

For an operator deployment, complete OIDC sign-in in the host shell and pass the short-lived access token to `setAccessToken`. Tokens stay in memory and are never compiled into the browser bundle or written to browser storage.
