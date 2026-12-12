# Independent revision reviews

Record the implementation owner, branch and full Git commit ID as the final commit of the task. Set the project's GitHub URL for direct commit links. Open **Reviews → Request a review** as the current task owner, Vihaan or Bryce. Supply up to 32,000 characters of nonsecret material. The project team can read this excerpt, its SHA-256, findings and decisions. File attachments retain their own access rules. Exclude credentials and confidential material.

## Choosing a reviewer

The Hub tracks the implementation identity for a recorded revision separately from its current task owner, requester and assigned reviewer. A new request excludes both the recorded author and the current owner. Jayus normally reviews Bryce's and Nicholas's work. Bryce normally reviews Jayus's work. Nicholas can take an independent review when eligible. The requester can choose a different eligible reviewer before sending.

The server checks the same independence rule when the reviewer adds findings or records a decision. This applies to admins as well. A legacy task without per-commit attribution uses its recorded owner. If neither author nor owner is known, establish ownership before requesting a new review. Ineligible historical reviews remain readable and are marked stale. They cannot count as current independent approval.

## Inspecting a revision

Compare the excerpt against the linked commit or run `git show <full-sha>` in the trusted project checkout. Confirm actual Git authorship and decline a review if you contributed to the implementation. The Hub pins the recorded commit and hashes the submitted text. It cannot authenticate Git authorship, detect unreported coauthors or prove the excerpt matches that commit. A changed task version, changed repository URL or cancellation invalidates active review actions. Branch changes outside the Hub become visible after someone updates the task.

The assigned human can add file and line findings and record a decision with a reason. Jayus and Bryce can optionally authorize Venice to analyze the submitted excerpt using their own connection. A response saved as an advisory is visible to the project. Neither a native coding agent nor Venice can make a decision. Each review supports 50 findings. A stale or concurrent decision fails closed. Rejection or requested changes allow one explicit unassigned backlog follow-up. Approval has no effect on tests, task completion, merges, deployments or running agents.

## MCP and dashboard

- `request_review(review)` takes `task_id`, `revision` (40 or 64 lowercase hexadecimal characters), `material`, and optional `reviewer`. Omit the reviewer for the first independent engineer in the order `jayus-reviewer`, `bryce-backend`, `nicholas-frontend`. An explicit conflict is rejected.
- `list_reviews(limit=30)` returns up to 100 recent summaries with stale flags.
- `get_review(review_id)` returns the review including untrusted evidence and findings. Check `stale` before treating any disposition as current.

Dashboard session routes use `?project=<id>`. GET and POST `/api/reviews` list and request. GET `/api/reviews/{id}` reads a record. POST subpaths `/findings`, `/decision` and `/follow-up` add a line note, decide with the inspected revision and current finding count, and add a backlog item respectively. MCP credentials cannot call these session actions.

## Deferred verification

Use disposable projects to verify independent routing for all three engineers, old records, task reassignment, repeated commit IDs, cross-project isolation, duplicate requests, revision links, stale decisions and concurrent follow-ups. Verify that agents cannot make human decisions and a provider outage preserves the human workflow. Check attachment permissions separately. No paid request is needed for the manual decision path.
