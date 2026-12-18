# Sarathi — Manager Live Demonstration Guide (10–15 Minutes)

## 1. Pre-Verified Local URLs & Login
- **React Dashboard:** http://127.0.0.1:5173
- **FastAPI Backend (private):** http://127.0.0.1:8000/health/ready
- **Teams Bot Endpoint (private):** http://127.0.0.1:3978/health/live
- **Microsoft 365 Agents Playground (local Teams simulator):** http://localhost:56150
- **Demo Sign-In:** Click **Delivery Analyst** (`demo-analyst` -> `demo-payment` workspace).

---

## 2. Step-by-Step Demonstration Flow

### Demo A — React Dashboard & Connected Sources (2 min)
1. Open http://127.0.0.1:5173 and click **Delivery Analyst**.
2. On **Overview**, highlight: live GitHub (`7` docs), live Jira (`9` issues), synthetic Teams (`3` conversations), ready chunks/embeddings (`BAAI/bge-small-en-v1.5`, 384d), and delivery episodes.
3. Click **Data Sources** to show connected sources, last sync timestamps, and scheduled sync status (`SYNC_SCHEDULER_ENABLED=false` until authorized).
4. Click **Delivery Episodes** to show pre-built cross-source risk summaries.

### Demo B — Exact Jira Lookup (Zero LLM Calls) (2 min)
1. Go to **Ask Sarathi**.
2. Ask:
   > `What is the current status of PAY-1?`
3. **Highlight:** Instant deterministic SQL lookup (`exact_jira` route), zero Gemini/LLM calls, real Jira citation (`PAY-1`).

### Demo C — Cross-Source Intelligence (3 min)
1. In **Ask Sarathi**, ask:
   > `Why is PAY-104's Friday release at risk even though Jira says In Progress?`
2. **Highlight:** Correlates GitHub release policy + Jira status/dependencies + Teams standup blocker (`missing sandbox credentials`). Click **View evidence** to open the Evidence Drawer and verify citations (`[E1]..[En]`).

### Demo D — Dependency & Blocker Analysis (2 min)
1. In **Ask Sarathi**, ask:
   > `Which Jira ticket blocks PAY-104 and how does that affect QA acceptance?`
2. **Highlight:** Bidirectional `EntityLink` dependency retrieval (`PAY-106` -> `PAY-104` -> QA acceptance criteria).

### Demo E — Insufficient Evidence & Safe Abstention (1 min)
1. In **Ask Sarathi**, ask:
   > `Who approved the production release for PAY-104?`
2. **Highlight:** Returns `insufficient_evidence` instead of hallucinating an approver.

### Demo F — Microsoft Teams Chatbot via Agents Playground (2–3 min)
1. Open http://localhost:56150 (note: this is Microsoft's local simulator, not the company Teams tenant).
2. Send `@Sarathi What is the current status of PAY-104?` -> show Adaptive Card reply with Jira citation.
3. Explain: once Entra app registration & Teams sideloading are approved, the exact same bot replies to `@Sarathi` in the PearlThoughts Teams channel.

### Demo G — Security & Operational Readiness (2 min)
- **Workspace Isolation & RLS:** PostgreSQL `ENABLE` + `FORCE ROW LEVEL SECURITY` (`sarathi_app` role); `6/6` cross-workspace queries blocked (`403`).
- **AI Provenance Guard:** Company data is strictly blocked from free-tier Gemini (`APP_MODE=live` requires approved internal/enterprise LLM).
- **Quality & Ops:** `79/79` automated tests passing, `60`-question evaluation complete, `pg_dump`/`pg_restore` verified.

---

## 3. Fallback Options (If Internet or Gemini Quota Is Unavailable)
- **Exact Jira SQL lookups** (`What is the current status of PAY-1?`) work 100% offline with zero LLM calls.
- Show verified live screenshots in `docs/test-reports/screenshots/`:
  - `11-jira-live-react-grounded.png`
  - `12-jira-live-playground-cross-source.png`
  - `13-github-live-cross-source.png`
- Explicitly label screenshots as previously recorded live runs.

---

## 4. Required Next Company Permissions
1. **Microsoft Entra:** Application Developer permission (or admin app registration) for `myOrg` bot + SPA PKCE.
2. **Microsoft Teams & Graph:** Pilot channel approval + `ChannelMessage.Read.Group` consent + custom app upload.
3. **Enterprise LLM & Hosting:** Approved internal/enterprise LLM (for non-synthetic company data) + HTTPS endpoint for `:3978` and frontend.

---

## 5. Future Startup & Shutdown Commands
- **Start:** `.\scripts\start_local.ps1` + `.\scripts\start_teams_bot.ps1` + `agentsplayground.cmd -e http://127.0.0.1:3978/api/messages -c msteams`
- **Stop:** `.\scripts\stop_local.ps1` + `.\scripts\stop_teams_bot.ps1`
