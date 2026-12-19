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
2. On **Overview**, highlight: live GitHub (`7` docs, `11` commits, `1` PR, `2` commit statuses, `2` simulated deployments), live Jira (`9` issues, `2` comments, `7/7` extracted attachments), synthetic Teams (`3` conversations), ready chunks/embeddings (`BAAI/bge-small-en-v1.5`, 384d), and delivery episodes.
3. Click **Data Sources** to show connected sources, last sync timestamps, and scheduled sync status (`SYNC_SCHEDULER_ENABLED=false` until authorized).
4. Click **Delivery Episodes** to show pre-built cross-source risk summaries.

### Demo B — GitHub Activity & Simulated Deployment Status (2 min)
1. Go to **Ask Sarathi**.
2. Ask:
   - `What changes were committed for PAY-104?`
   - `Has PAY-104 been deployed to production?`
   - `What is the staging deployment status of PAY-104?`
3. **Highlight:** Exact commit SHA, PR `#1`, staging simulated success vs. production simulated failure (explicitly labelled as simulated pilot evidence), and original GitHub URLs in the Evidence Drawer.

### Demo C — Jira Client Comments & Multimodal Attachment OCR (2 min)
1. In **Ask Sarathi**, ask:
   - `What feedback did the client provide for PAY-104?`
   - `What error is shown in checkout-timeout-error.png attached to PAY-104?`
   - `What requirements are mentioned in merchant-requirements.pdf?`
   - `What feedback is documented in client-feedback.docx?`
2. **Highlight:** OCR-extracted error text from `checkout-timeout-error.png`, PDF page-pinned requirements, DOCX feedback, and Evidence Drawer metadata (`filename`, `page_number`, `extraction_method`, `ocr_confidence`, Jira URL).

### Demo D — Cross-Source Release Risk & Readiness (2 min)
1. In **Ask Sarathi**, ask:
   - `Why is PAY-104's Friday release at risk?`
   - `Is PAY-104 ready for production release?`
2. **Highlight:** Correlates GitHub release policy + simulated production deployment failure + Jira comments/attachments/dependencies + Teams blocker.

### Demo E — Exact Jira Lookup & Safe Abstention (1 min)
1. Ask `What is the current status of PAY-1?` (instant SQL lookup, zero Gemini calls).
2. Ask `Who approved the production release for PAY-104?` -> returns `insufficient_evidence` instead of hallucinating.

### Demo F — Microsoft Teams Chatbot via Agents Playground (2–3 min)
1. Open http://127.0.0.1:56150 (Microsoft's local simulator, not the company Teams tenant).
2. Send:
   - `Has PAY-104 been deployed to production?`
   - `What error is shown in checkout-timeout-error.png attached to PAY-104?`
   - `Is PAY-104 ready for production release?`
3. **Highlight:** Adaptive Cards with citations, explicit simulated deployment/CI labels, attachment metadata, and original source links.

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
