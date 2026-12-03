# QA Acceptance Criteria — Merchant Checkout

## Mandatory Verification Before Production Promotion

Every payment checkout change requires live sandbox verification against the partner test gateway. Unit mocks alone are **not sufficient** to clear the release gate.

### Required Evidence
- Successful card authorization and refund round-trip in the partner staging environment.
- Timeout and 429 rate-limit backoff verification logs.
- Written QA approval recorded prior to the Friday deployment window.
