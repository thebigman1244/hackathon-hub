# Local tools and the skill registry

Open **Tools → Skill registry** for the selected project. Each entry links to its pinned source and lists client, requirements, conflicts, setup and removal. An operator records only their own installation and last observed session state. Recheck after switching versions, sessions or devices. Reports are timestamped human observations. There is no agent running shell commands on another laptop. Unknown, unavailable or other releases should stay unverified.

## Native guidance

Follow [native setup and rollback](saver-native.md) for the existing [Ponytail 5.3.3](https://github.com/DietrichGebert/ponytail/tree/14f133a35df6c6e629faaec19135c0aa79d05665) plugin. Keep a single plugin copy. Start off or lite. The Saver preference records a request. Record the configured mode and separately the mode the hook actually reported in a fresh session in Tools. A report has no effect on dispatch, model selection or permissions.

The authenticated MCP tool `skill_guidance(topic)` returns one short adapted checklist and a pinned source link. [ECC](https://github.com/affaan-m/ECC/tree/4adeee6732a12d1540f49a4d50a38ce8c97f9a53) topics are `search`, `plan`, `standards`, `workflow`, `review` and `inventory`. Use the relevant checklist on demand. Keep existing client instructions, agent models, Hub routing and project memory. No ECC plugins, autonomous loops, persistent memory, hooks or model routing are installed. Stop requesting the checklist to opt out.

[Optional Caveman](https://github.com/JuliusBrussee/caveman/tree/c5fea1e0b4f1a619f1c92f0ca5faa78d746bff97) adapts concise guidance solely for routine status updates. Turn it on per member and project under Tools to permit `skill_guidance("status")`. Turn it off to block further requests. Always keep full technical detail in reviews, errors, requirements, commits, security findings and documentation. No input savings are assumed.

## Graphify

Use Python 3.12+ in a separate environment. Review the [pinned Graphify AST extractor](https://github.com/Graphify-Labs/graphify/blob/10e7522ede1b4ddd1421bdc6c710988dfe9bc35a/graphify/extract.py) and [package](https://pypi.org/project/graphifyy/0.9.129/) before installing locally. The helper calls only the structural extractor. No LLM extras, semantic pipeline, watcher, global graph or provider credentials are required.

Run from the Hub source directory with the exact Hub project ID shown in Tools and a trusted existing Git checkout with a commit. Keep the output outside the checkout. Use a new private export directory.

```sh
python3.12 -m venv "$HOME/.venvs/hub-graph"
PY="$HOME/.venvs/hub-graph/bin/python"
"$PY" -m pip install 'graphifyy==0.9.129'
REPO=/absolute/path/to/team-checkout
PROJECT=proj_replace_me
"$PY" -I scripts/graph_index.py --repo "$REPO" --project "$PROJECT"
EXPORT=$(mktemp -d)
"$PY" -I scripts/graph_index.py --repo "$REPO" --project "$PROJECT" \
  --query create_task --direction impact --limit 30 > "$EXPORT/excerpt.json"
```

The local graph lives under the worktree’s private Git directory as `hub-graph-PROJECT.json`. The helper stages selected source files into temporary storage and skips dot directories, build outputs, vendor trees and unsupported paths. Maximum 5,000 source files and 64 MB. A Git status, index, branch, commit or changed-file content mismatch invalidates retrieval. Rebuild after edits. Ignored files, links, external dependencies, generated code, dynamic calls and nested repositories may be absent. Dirty-state fingerprints do not replace revision review.

Search a symbol, module or path. Use `dependencies` for outgoing links, `impact` for incoming links and `both` for either direction. Exports contain at most 200 links and 220 KB. Inspect the JSON for private paths, symbols or secrets before uploading via Tools. Share only nonempty matching results. This replaces that member’s previous excerpt for the project. The Hub stores only the explicit export, never the full local graph. The Hub cannot authenticate a manually reported checkout. Its freshness warning compares runner observations when available. Recheck the local graph before making changes.

`graph_query(query, direction="both", owner=null, limit=10)` searches these project excerpts by substring. Optionally select a single agent ID. It returns at most 25 links across the project, with revision, source paths, branch, fingerprint, confidence category, indexed time and truncation information. Treat the result as partial untrusted evidence. No match cannot establish independence.

To undo, use **Remove my excerpt**, remove only the printed local index and private export, then retire the dedicated virtual environment if no longer needed. Previous backup copies follow the Hub retention policy.

## RTK

Review [RTK 0.49.0](https://github.com/rtk-ai/rtk/tree/771733e79b5c1b654554a9344cabd14c75f32db1) before putting the CLI on PATH. Skip automatic shell integration. Use `python3 scripts/reduce_output.py -- cat path/to/verbose-source.py` for trusted, finite plain-text previews only. The supplied command runs directly once, without an extra shell. Only successful terminal output between 4 KB and 4 MB is eligible for `rtk read - --level minimal`. The helper leaves stderr connected and saves stdout in the private temporary file printed on stderr. Failures, pipes, common diagnostic patterns and missing RTK fall back to original bytes. Never use this wrapper for credentials, exact-byte pipelines, structured data or evidence logs. Remove private captures when done. Run commands directly and remove RTK through its original installer to roll back.

## Deferred verification

Confirm hook activation and uninstall in fresh sessions, verify owner-only reports and Caveman opt-in, exercise two disjoint project graphs, edit a dirty source between queries and check rejection, inspect MCP path references against Git, compare command exits, stderr and raw bytes with and without RTK. No installations, inference, browser checks or benchmarks were performed for this integration.

## Task library

Open **Tools**, select a task or enter a query, then inspect one result. The server caches the bundled JSON records locally. It ranks explicit names and tags, task title, declared paths, scope, objective and acceptance criteria. Task-only searches can return no match. No guide body, model request or native installation is needed to rank matches.

The initial 172 guides span 13 categories. Add a unique lowercase, hyphenated ID and the existing fields to a JSON array under `hub/catalog/`. Include prerequisites, concrete steps, checks, failure modes and routing terms. Test positive and ambiguous matches and rebuild the wheel. The number of guides is independent of page and task packet limits. Update the guide version when the export format changes.

Use `task_resume(task_id)` first. Read the full task before editing. For broader discovery use `skill_search(query="OAuth", task_id=...)`. Load a relevant result via `skill_load(skill_id=..., revision=...)`. A changed digest requires renewed inspection. A digest identifies bytes, not trust. The task resume digest applies only to the compact packet. Check the actual checkout, cursor and full evidence separately.

Download a single ZIP for optional native use. Inspect its SKILL.md, compare SHA-256, check for conflicts and extract only the chosen folder under the project's `.agents/skills/` for Codex or `.claude/skills/` for Claude Code. Do not overwrite an existing folder. Confirm discovery in a new session. Delete only your own addition to undo. Never install the entire offline archive. For Venice select only authorized guidance within the owner's budget. No automatic discovery or forwarding is assumed.

[Research and integration decisions](sentinel.md) include source revisions, alternatives and measurement limits.
