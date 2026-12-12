# Shared saver

Codex and Claude Code use their existing Hackathon Hub MCP URL and personal agent credentials. The Mac companion connects outbound with a separate project credential and submits bounded evidence to Jev. The shared dashboard remains the team workspace.

| Jev provider | Model | Credential on the Mac |
| --- | --- | --- |
| OpenRouter (default) | `typesafe/jev-1.14-20261014` | `OPENROUTER_API_KEY` |
| TypeSafe direct | `jev-1.14.0` | `TYPESAFE_API_KEY` |

OpenRouter's Decisions API and TypeSafe's System One API support the same typed question primitives used here. Provider selection is explicit. Model calls go to the pinned provider endpoint. Codex and Claude Code keep their native subscriber logins. [OpenRouter Decisions](https://openrouter.ai/docs/guides/features/decisions) · [TypeSafe System One](https://docs.typesafe.ai/api/system-one)

## Set up the Mac

1. From the updated Hackathon Hub checkout, install the pinned Python dependencies with `uv sync --locked`. Build the React dashboard with `npm --prefix frontend ci && npm --prefix frontend run build`.
2. Start the coordinator against a disposable local database for the first exercise. For an existing shared Hub, apply the update to that service and use its real HTTPS origin. Keep the existing project and credentials. The schema migration makes a checked SQLite backup beside the database before changing older schemas. See [Hosting and recovery](deployment.md).
3. Select the project in the dashboard and issue a **Saver companion** extension credential as the administrator. This credential can serve just that project's decision jobs.
4. Start the companion locally. Pair it to the Hub origin, select OpenRouter, and enter its key in the local control page or set `OPENROUTER_API_KEY` in the companion's own shell. Keep the provider key and extension credential in that process. The native agent shells use their existing agent tokens.
5. Select **Saver** in the shared dashboard, enable it for the project, and check the companion's readiness. A loopback coordinator is reachable from the same Mac. Everyone else's native client uses the shared Hub's HTTPS MCP URL.

### Coordinator and companion commands

For a new local exercise database:

```sh
uv run hub bootstrap --db data/saver-exercise.sqlite3 --project 'Saver Exercise' --url http://127.0.0.1:8765
uv run hub serve --db data/saver-exercise.sqlite3 --port 8765
```

In a second Terminal window, start the companion with the Mac launcher:

```sh
scripts/start-saver.command
```

The launcher uses `uv run --locked` to resolve the environment's Python, starts `python -m hub.companion`, and opens `http://127.0.0.1:8768/`. Enter the one-time unlock code shown in Terminal. Confirm the Hub origin before pairing. On the hosting Mac the default is http://127.0.0.1:8000, so match the port to the Hub process. An existing configuration can retain an older origin. Check it after any move. Enter the project extension credential and the selected hosted provider key in the local panel. The provider check verifies credentials without running inference. Click **Start** to connect the bridge. Use **Pause** to hold new claims or **Stop** to end the bridge. Use **Quit app** to exit the local control service. The app records recovery and budget information under `~/Library/Application Support/Hackathon Hub/Saver/`. Credentials entered in the panel live in memory until the app exits.

A project-scoped extension credential can also be issued or revoked in the coordinator's private terminal:

```sh
uv run hub credential issue saver-companion --kind extension --project PROJECT_ID
uv run hub credential revoke saver-companion --kind extension --project PROJECT_ID
```

Add `--db` with the right file if using a disposable local database. Use `rotate` in place of `issue` to revoke prior extension tokens for the selected project and issue a replacement. Rotation leaves the native clients' credentials in place.

## Try a task-relevant decision

1. In a test project, create a task with acceptance criteria `GET /api/status returns HTTP 200 and {"status":"online"}`. In Claude Code, have Nicholas send Bryce a message confirming the contract, linked to that task.
2. In Codex, ask: “Call `saver_context` for the task. Find the message that describes our interface. Use its source reference in a single `noul` question asking whether the message explicitly confirms the `/api/status` contract. Show me the evidence reference and the probability.”
3. If the first tool response includes a pending job ID, view it in **Saver**. On a subsequent native turn, ask Codex to call `saver_job_result` with the job ID. Fetching a result records delivery. The coding agent and reviewer still own the task and its tests.

The contact and job states describe bridge activity. Ordinary manual sessions start their own turns. See [Native saver guidance](saver-native.md) for the optional project skill and Ponytail setup.

## Bounded advice and ranking

Use deterministic checks for exact values, revisions, builds and permissions. The saver has no execution, review disposition, deployment, completion or test authority. Jayus can use shared Saver context and bounded, authorized hosted Jev decisions through his project Claude Code connection. The companion runs on the same MacBook as the Hub and contacts the chosen hosted endpoint. It requires internet for inference. Keep tasks, messages, files and available vault data in use over a working LAN if the companion or provider is unavailable. No local model installation or automatic Venice fallback occurs. Jayus and Bryce can each separately request assistance through their own Venice account.

Pass one to eight independent named questions about the same evidence in a single `saver_decide` request. Use `noul` for a yes/no probability, `score` for an ordered list of descriptive levels and `choice` for two to eight labeled candidates. The Hub orders each successful [Choice distribution](https://docs.typesafe.ai/primitives/choice) into `ranked_candidates[question_name]` by descending probability. Equal probabilities have equal evidentiary weight. The companion abstains on a tie for first place, an inconsistent winner or low confidence. An example MCP argument object for use **after** deferred checks are approved follows.

```json
{
  "references": [{"kind":"task","id":"REPLACE_WITH_TASK_ID","revision":"REPLACE_WITH_REVISION"}],
  "questions": {
    "area": {
      "type": "choice",
      "instructions": "Which part of the application is most directly affected?",
      "criteria": {"api":"HTTP contract","ui":"Browser layout","other":"Neither fits"}
    },
    "explicit": {"type":"noul","instructions":"Does the task explicitly mention the HTTP status?"}
  }
}
```

Use `task_id` to name the owning task. A single referenced task supplies the default. Multi-task comparisons require an explicit owner. Requests without a task share a separate daily pool per project equal to the per-task cap. The Mac also enforces the shared daily request and spending caps and lifetime project spending cap. Charges use reported usage when available. Reservation estimates are local limits, so also set provider-side caps and leave auto-reload off.

The Hub checks reference revisions and the requesting agent credential at claim and before provider authorization. Older jobs without a credential ID require a current token for the requester. After rotation, use a fresh idempotency key for an explicitly requested resubmission of a cancelled job. The Hub withholds outdated advice when referenced evidence changes before retrieval. Pasted evidence has no independent source revision. An unavailable or abstained result includes native fallback guidance. Ask for missing evidence or continue in the current native client, without changing paid providers. Stop if required authorization is missing.

## Limits and recovery

The companion ledger reserves budget before an outbound call and keeps a possibly billed attempt reserved after a timeout or ambiguous disconnect. Stop or pause the companion before moving its state directory. Treat the local SQLite ledger as the authoritative limit for work sent by this installation. Other OpenRouter activity on the account is outside this ledger.

Review unresolved holds with `uv run --locked python -m hub.companion.reconcile list`. After matching a hold to provider activity or an invoice, use `uv run --locked python -m hub.companion.reconcile record RESERVATION_ID --charge-usd CONFIRMED_AMOUNT --basis provider_activity`. Use `provider_invoice` for invoice evidence. This records a separate operator settlement. The Hub still shows the original uncertain attempt.

A disabled or offline saver leaves ordinary tasks, messages, and existing MCP tools usable. The provider receives permitted evidence supplied with the job, including resolved Hub records. Use task-scoped sources and inspect their IDs and revisions. The app filters recognizable secrets as a precaution. Keep unrelated files, personal notes, and credentials outside evidence. Hosted provider retention depends on the selected service and account. [OpenRouter provider logging](https://openrouter.ai/docs/guides/privacy/provider-logging) · [TypeSafe pricing and retention options](https://typesafe.ai/pricing)

To roll back the feature, disable Saver in the project and stop the companion. Revoke its extension token if the pairing is being retired. Restoring from a pre-migration database also restores its earlier project history, so preserve any newer data before reverting a deployment. Native MCP users can continue with manual operation.

## Benchmark commands

Prepare eight trials across four arms and two tasks, including a real queue cursor debugging fixture. Every trial gets a detached worktree with the same pinned state for its task. The acceptance checks live beside the worktrees and run under the same harness.

```sh
uv run --locked python scripts/saver_benchmark.py prepare data/saver-benchmark --rounds 1 --seconds 240 --jev-calls 2
uv run --locked python scripts/saver_benchmark.py start data/saver-benchmark 1-A-dispatch --session run-01 --client codex --model YOUR_MODEL
uv run --locked python scripts/saver_benchmark.py record data/saver-benchmark 1-A-dispatch --outcome complete
uv run --locked python scripts/saver_benchmark.py report data/saver-benchmark
```

Follow the interleaved order in `plan.json`. Start a fresh native session for each run and use the printed worktree and brief. Keep the model, client settings, Hub context workflow, and network/usage budget fixed. Use a verified Ponytail activation in arms B and D and a fresh profile with Ponytail absent in A and C. Use Jev in C and D only. Use fresh, equivalent evidence per trial and a cold cache or precondition every arm identically. Keep earlier outputs, patches, results and provider answers out of later sessions. Enforce the per-run call and time limits while running the manual trials, including early stops.

Optionally give `record` a `--telemetry` JSON file with observed native input/cache/output, Jev calls and tokens, estimated charge, retries, failed attempts and rework. When recording native counters, use `native_usage_source` to capture counting semantics and whether cached input is already included. Omit unavailable metrics. The harness counts outcomes and measures wall time, checks acceptance, and reports D versus A, B and C for all matched trials and for completed accepted pairs. [Telemetry template](../examples/saver-benchmark/telemetry.example.json)

Measure context compaction on its own with `python scripts/saver_benchmark.py compact original-context.json saver-packet.json`. That comparison uses bytes and carries no assumption about native token counts or saved dollars. Record `timeout`, `failed`, or `abandoned` outcomes too. Use the companion's ledger for actual provider usage and estimated charge, including uncertain charges.
