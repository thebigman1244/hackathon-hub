# Optional Venice assistance and review

Only Bryce and Jayus have Venice controls. Each uses their own human Hub session. The profile, encrypted key, UTC day limits and usage ledger follow that human across authorized projects. Selecting a model cannot switch a Codex or Claude provider. There is no Venice MCP endpoint or autonomous Venice runner.

## Host setup

1. Use a trusted Hub with HTTPS for remote access. Keep request and response body logging disabled on the host and reverse proxy. Do not run agent workloads with access to the Hub service environment.
2. Generate a dedicated Fernet key using the locked backend environment. For a local shell you can set it without printing the secret.

   ```sh
   export HUB_VENICE_MASTER_KEY="$(.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
   ```

   Generate once per deployment. Use the service's protected secret settings to persist the value and keep a recovery copy in a separate secret manager. A fresh value cannot decrypt existing connections. Never put this secret in frontend variables, Git, deployment templates, shared files or backup archives.
3. Start the Hub in live mode. Demo mode and a missing or malformed master key block new connections and provider requests. Local operators with access to both the host key and database are trusted. SQLite stores authenticated ciphertext that includes the owning human ID.
4. Each eligible person signs into Settings, saves **their own** Venice inference key in the password field and enables the connection. Leave spending and request limits at zero until ready. Browse the catalog, search and save one model. A saved key alone does not confirm provider access.

5. Choose **Verify key and model** to check the saved connection. The Hub checks [Venice access](https://docs.venice.ai/api-reference/endpoint/api_keys/rate_limits) and matches the selected model against live pricing and context limits. This sends no project text and requests no generation. The Hub discards provider balances and account details. Use an inference-only key without administrative permissions.
6. Optionally verify inference by authorizing a single paid request after setting both limits. Bryce or Jayus can select Explain code and submit a small example. For an assigned review, check the exact excerpt first. Jayus uses Claude Code for engineering. Venice remains optional and does not establish native readiness.

Verification lasts up to 24 hours. Replacing the key, changing the model or output limit, disabling the connection or encountering a provider error clears verification. Catalog browsing alone cannot establish access. An access check cannot guarantee a generation will succeed.

## Use

- Bryce and Jayus can each send a manually selected question and material for explanation, architecture advice, backend help, code review, a proposed patch or analysis of the submitted material. The result is advisory text. The Hub cannot apply it to files or execute commands.
- For assigned reviews, inspect the full Git revision and the submitted excerpt. The excerpt is supplied by the requester and may omit relevant files. The Hub compares the review with the recorded task and revision. It cannot establish that an excerpt matches Git. Approve sending the excerpt only after checking for secrets, personal data and competition restrictions. Only the assigned reviewer can request a review analysis. The Hub rechecks the review before saving model findings. A stale or closed review may reject findings after the request was charged.
- The model receives a short task instruction, a Hub checklist adapted from the review, planning, workflow or coding standards guidance, and the selected text. Review findings are project-visible, separate from human decisions and test evidence. Standalone responses are returned directly to the caller. Accounting stores no prompt or response text. Redaction covers known patterns and is no substitute for human review.
- The Hub contacts the [Venice model catalog](https://docs.venice.ai/api-reference/endpoint/models/list) and [chat completions API](https://docs.venice.ai/api-reference/endpoint/chat/completions). It asks for no storage, disables search and scraping, and supplies no tools, external model fallbacks or automatic retries. Check provider privacy terms and the selected model before sharing code.

## Limits and accounting

Catalog requests use the authenticated text catalog. The Hub accepts online text entries with a supported plain model ID, context size and both USD token rates. It refreshes pricing for each authorized generation. A missing model, unavailable price or change in settings stops submission. The user can set an output ceiling of 64–4,096 tokens, including any billed reasoning. Provider and model limits still apply.

The two daily limits start at zero. Both must be positive. The local ceilings are 100 inference attempts and $25 estimated usage per person per UTC day. Free catalog reads do not consume attempts. The Hub reserves the published cost of the entire input context plus the requested output ceiling before dispatch. This conservative hold can block a small prompt on a large-context model. Select a less expensive model if needed. Concurrent reservations are serialized in SQLite. Reusing a submitted request ID cannot issue a second generation.

The Hub rounds to microdollars, using published USD rates per million tokens and the provider's prompt and completion counters. When available it takes the greater of that estimate and the returned positive USD cost. These figures may differ from actual charges, discounts or DIEM payments. Token totals include only reported counters. Unknown costs, failed calls and interrupted requests retain their reservations until the end of the UTC day. Never assume a timeout was free. Compare the provider ledger before retrying or restoring. Hub limits only govern this Hub's submissions. Set separate provider-side limits and keep automatic purchases disabled.

## Disable, revoke and recover

Clear the enable checkbox and save to pause requests. Replacing the key overwrites the active ciphertext. Removing it deletes the Hub connection and settings while preserving usage and existing findings. Neither action cancels an in-flight request. Revoke the key at Venice to invalidate it everywhere, including older backups. To retire the integration, remove both connections, revoke their provider keys and remove the master key from the service. Before restoring an older database keep the master key withheld, reconcile spending and reset connections as necessary. A host key change requires re-entry of each API key unless the original host key is restored securely.

## Deferred checks

After testing is authorized, use distinct human sessions to check access denial for other members, catalog refresh, per-member model selection, key replacement and removal, concurrency at the spending cap, duplicate request IDs, 429 and timeout behavior, stale review rejection and accounting. With consent, compare one small request against Venice billing and verify no secrets appear in logs, API responses or exported records. No provider or browser tests ran during this implementation.

## Dashboard API

All endpoints require the current human session, a `project` query parameter and an `X-Hub-Actor` header matching the human ID in the signed-in dashboard. This prevents an old tab from using another account after a cookie change. The server derives ownership from that session. No endpoint accepts a target account ID or returns a stored key.

| Method and route | Behavior |
| --- | --- |
| `GET /api/venice` | Personal settings, encrypted-storage availability, last provider check and today's aggregate usage. No provider call. |
| `PATCH /api/venice` | Update any of `key`, `enabled`, `daily_usd`, `daily_requests`, `max_tokens`, `model`. Omit the key to preserve it. |
| `DELETE /api/venice` | Remove this person's connection and settings. |
| `GET /api/venice/models` | Request the live catalog for this connection. Returns IDs, names, context limits and input/output USD prices per million tokens. |
| `POST /api/venice/verify` | Check key access and the saved model without inference. Returns personal status with UTC `verified_at` and separate `inference_at`. Missing or expired evidence is null. |
| `POST /api/venice/run` | Supply a fresh UUID v4 `request_id`, explicit `authorized` true, saved `model` and `purpose`. For an assigned review use `review` with `review_id` and exact `revision`. Otherwise Bryce or Jayus supplies `material` up to 32,000 characters with purpose `explain`, `backend`, `architecture`, `research`, `patch` or `review`. Returns advisory text, model and nullable USD estimate. |
