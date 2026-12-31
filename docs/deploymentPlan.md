# Deployment plan: backend on Render, frontend on Vercel

Status: code changes 1 to 3 are made. The code is on GitHub. Nothing is deployed yet.

## 1. Target shape

```
Browser ──> Vercel (webapp/static: index.html, app.js, app.css)
               │  /api/* is rewritten (proxied) to Render
               ▼
            Render web service (python -m webapp)
               └── MCP servers (airline, itinerary) as stdio child processes
```

The frontend calls relative paths (`/api/state`, `/api/turn`, ...). Proxying through a
Vercel rewrite keeps one origin, so `app.js` needs no change and no CORS is added.

The MCP servers are not separate services. The backend starts them itself.

## 2. Decide before deploying: who can use it

The app has one demo user and no login (see `webapp/server.py`). On a public
URL, every visitor shares one session and can:

- read each other's chat turns and saved preferences
- reset the chat, or press Approve on a pending (mock) booking
- spend your model quota

| Option | Effort | Result |
|---|---|---|
| A. Run `--scripted` in public | none | No key, no quota, no traces. Replies are scripted. |
| B. Real model behind a shared password (HTTP Basic on `/api/*`) | small code change | Only people with the password can use it. |
| C. Real model, open | none | Anyone with the link can do all of the above. |

Recommended: deploy with A first to prove the setup, then move to B.
Per-visitor sessions would be a larger redesign and are out of scope.

## 3. Code changes needed

Without 1 and 2 the backend does not work on Render.

| # | File | Problem | Change |
|---|---|---|---|
| 1 | `webapp/__main__.py` | Binds to `127.0.0.1:8000` | Read `HOST` (default `127.0.0.1`) and `PORT` (default `8000`) |
| 2 | `webapp/__main__.py` | `TrustedHostMiddleware` allows only localhost, so Render gets HTTP 400 | Pass `hosts` to `create_app`: localhost, `RENDER_EXTERNAL_HOSTNAME`, and any names in `ALLOWED_HOSTS` |
| 3 | `webapp/static/vercel.json` (new) | Vercel needs to know where the API is | Add the rewrites in step 6 |
| 4 | `webapp/server.py` | Only for option B | Add the password check; leave `/` open for the health check |

Changes 1 to 3 are done. `allowed_hosts()` in `webapp/server.py` builds the host list.
In `vercel.json`, `YOUR-SERVICE` is still a placeholder: replace it with the Render hostname.
Change 4 is not made.

## 4. GitHub repository

Deploy from https://github.com/mustafahita94/AI-Agent-Harness, branch `main`. Render and
Vercel both connect to it.

The repository is public. Before each push, check that `.env` is not tracked:
`git ls-files .env` must print nothing.

Locally, this repository is the remote `mine`, and the working branch is `my-build`.
`origin` still points to `Adm28/BuildAgentHarness-Starter`. To publish later changes:

```powershell
git push mine my-build:main
```

## 5. Render (backend)

New > Web Service > connect the repository.

| Setting | Value |
|---|---|
| Runtime | Python |
| Root directory | leave empty (repository root) |
| Build command | `pip install -r requirements.txt && python -m venv mcp/.venv && mcp/.venv/bin/pip install -r mcp/requirements.txt` |
| Start command | `python -m webapp --scripted` (first deploy), later `python -m webapp` |
| Health check path | `/` |
| Instances | 1. Sessions are held in memory, so do not scale out. |

The second virtual environment is required: the app uses `mcp==1.30.0` and the MCP servers
use `mcp==2.3.0`.

Environment variables:

| Name | Value |
|---|---|
| `PYTHON_VERSION` | `3.14.4` (matches your local environment) |
| `HOST` | `0.0.0.0` |
| `OPENAI_API_KEY` | your Groq key (secret) |
| `OPENAI_BASE_URL` | `https://api.groq.com/openai/v1` |
| `OPENAI_MODEL` | `openai/gpt-oss-20b` |
| `LANGSMITH_TRACING` | `true` |
| `LANGSMITH_API_KEY` | your key (secret) |
| `LANGSMITH_PROJECT` | `travel-companion` |
| `LANGSMITH_ENDPOINT` | only if your local `.env` sets a value |
| `TRAVEL_REACT_*`, `TRAVEL_MODEL_*` | copy from your local `.env` |

`PORT` and `RENDER_EXTERNAL_HOSTNAME` are set by Render. The `LANGFUSE_*` keys are only
used by `evals/`, so leave them out. In scripted mode no keys are needed.

## 6. Vercel (frontend)

`webapp/static/vercel.json`, with your Render hostname:

```json
{
  "rewrites": [
    { "source": "/api/:path*", "destination": "https://YOUR-SERVICE.onrender.com/api/:path*" },
    { "source": "/static/:path*", "destination": "/:path*" }
  ]
}
```

The second rule is needed because `index.html` loads `/static/app.js` and `/static/app.css`.

Add New > Project > import the same repository.

| Setting | Value |
|---|---|
| Framework preset | Other |
| Root directory | `webapp/static` |
| Build command | none |
| Environment variables | none. No secrets go to Vercel. |

## 7. Order of work

1. Done: code changes 1 to 3.
2. Commit and push to `main`.
3. Create the Render service in scripted mode and note its hostname.
4. Put that hostname in `vercel.json`, push, then create the Vercel project.
5. Run the checks in step 8.
6. Add change 4 if you chose option B, add the keys, and remove `--scripted`.

## 8. Checks after deploying

| Check | Expected |
|---|---|
| `curl -i https://YOUR-SERVICE.onrender.com/api/state` | 200 with JSON |
| `curl -i https://YOUR-APP.vercel.app/api/state` | 200 with the same JSON. A 400 "Invalid host header" means the forwarded `Host` is not allowed: add it to `ALLOWED_HOSTS`. |
| Send a flight search on the Vercel URL | Timeline events appear one by one, not all at the end |
| Run a trip plan | Finishes without a 502 or 504 |
| Book a flight and press Approve | A booking reference is shown |
| Render logs | No memory restarts, no tracebacks |

## 9. Limits to expect

- **Sleep:** a free Render service stops after 15 minutes without traffic and takes about
  a minute to wake. The free plan gives 750 hours a month per workspace.
- **Data is lost** on every restart, redeploy or sleep: chats, bookings, preferences and
  the app's daily model-usage count. Acceptable for a demo with mock data.
- **Proxy timeout:** Vercel limits a proxied request to 120 seconds. A trip plan is also
  allowed 120 seconds, and rate-limit waits count against it. The docs do not say whether a
  streaming reply that has started is cut at that point. If long plans break, either lower
  `TRAVEL_PLAN_MAX_SECONDS` to 100, or call Render directly from `app.js` and add CORS.
- **Memory:** the free instance has 512 MB. Measured locally in scripted mode, the app and
  its two MCP servers use about 285 MB, and approving a booking briefly starts a third
  server (about 75 MB more). It should fit, but the real model mode was not measured.

## 10. Rollback

Both platforms can redeploy an earlier deployment from their dashboards. To take the demo
offline, suspend the Render service.

## Sources

- https://render.com/docs/free
- https://render.com/docs/python-version
- https://render.com/docs/health-checks
- https://vercel.com/docs/limits
- https://vercel.com/docs/routing/rewrites
