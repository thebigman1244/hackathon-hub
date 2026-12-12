# Sentinel Hacks implementation review

Compared December 11, 2026 against checkout `c3d11df`. The [team playbook](../EVENT_PLAYBOOK.md) covers the operating schedule. [Implementation status](../IMPLEMENTATION_STATUS.md) separates local checks from rollout.

| Existing behavior | Decision and reason |
| --- | --- |
| FastAPI, authenticated Streamable HTTP MCP, SQLite transactions, React dashboard on the MacBook | Preserve the coordinator. The proposal's Node description applies poorly here. Extend project records in schema 7. Avoid competing servers or a new language runtime. |
| Identity-scoped tasks, cycle checks, claims, runners and role-based drafts | Keep stable IDs and capabilities. Default the dashboard to hybrid. Retain the legacy layers API default. Offer vertical slices, shared foundations and explicit cross-task edges. Human review of drafts matters because keyword inference can miss a dependency. |
| Pinned reviews and Git references | Add declared path and branch conflict checks, reassignment evidence, review-required tasks and human release decisions. No Git execution or remote permission changes. |
| Existing wizard, subscriptions, Jev and optional personal Venice | Keep native sign-in. Add owner-reported capacity and separate readiness checks. Missing usage stays unknown. Zero allowance requires owner confirmation to resume. No account sharing, automatic model switch or balance assumptions. |
| Existing file grants, inbox replay, Obsidian vault, Graphify and recovery | Add versioned fixtures, targeted change notices, structured handoffs, checkpoint references and an event brief usable offline. Keep Git authoritative for source, the Hub for live state and the vault for curated evidence. |
| Five tool integrations and broad ECC checklists | Retain short general guidance. Add explicit inventory for two optional collections, task-ranked metadata, per-guide retrieval and digest-based resume. Skip global plugin installation, hooks and paid routing. |

## Research decisions

The following revisions document design references. The bundled guides are original text with no imported third-party skills, scripts or dependencies. Third-party licenses still apply to any separate installation. Check each package before adoption.

- [ECC](https://github.com/affaan-m/ECC/tree/4adeee6732a12d1540f49a4d50a38ce8c97f9a53) separates language guidance and reusable workflows. Use the existing registry pin and short task-specific instructions. Running additional background agents would duplicate Hub ownership and dispatch.
- [Superpowers](https://github.com/obra/superpowers/tree/522986dabe61efd8bee711a6ffe30df679cf6195) informs reproduction, focused failing tests and independent checks. Keep formal design steps proportional to risk and leave human gates intact.
- [Agent Skills specification](https://agentskills.io/specification) and [reference repository](https://github.com/agentskills/agentskills/tree/83021e2be457a9b6679148719c1f6074f0ad975e) inform progressive disclosure and portable SKILL.md folders. One self-contained guide per folder makes rollback possible without scripts.
- [Anthropic skills](https://github.com/anthropics/skills/tree/c82f95bc9d46711013adb11f692bcd915f559ce0) illustrate domain-specific artifacts and checks. Avoid assuming one license covers every example.
- [Vercel agent-skills](https://github.com/vercel-labs/agent-skills/tree/18e8440f8e9eebe072fe1617bf19af957e942a97) informs framework-specific prioritization. Check the project's actual framework and version first.
- [OpenAI skills](https://github.com/openai/skills/tree/49f948faa9258a0c61caceaf225e179651397431) informs selective discovery and installation. Keep the catalog available through MCP even when local skill discovery is unavailable.

## Operating the changes

1. Use Setup and Capacity after upgrading both components together. Confirm identity on each device. The Skills registry accepts owner reports. Only record activation observed in that client.
2. In Event plan, confirm the date, rules, real deadline and owners. Leave the plan disabled on unrelated projects. The [organizer](https://www.sentinelhacks.tech/) lists a tentative schedule. The 3:30 PM Pacific freeze is the team's target. Deadline and AI or prepared-code permissions need confirmation.
3. Draft one outcome per line in distribution. Confirm each owner, dependencies, expected paths, branch, acceptance checks, interface version and review requirement. Keep independent fixture-backed work parallel. Use literal repository-relative paths. The Hub checks overlapping declared scopes for active tasks. It cannot lock a local editor, discover undeclared edits or confirm a remote branch.
4. Publish the fixture under Contracts, reference the exact version and send one handoff at meaningful transitions. Record a checkpoint before a transfer. Consult [task guidance](skills.md) on demand. Runners still require their existing opt-in and native execution permissions.
5. Verify the diff and checks against Git before review. The human release owner independently decides whether to authorize a specific approved revision. Jayus defaults to primary, Bryce to backup. Neither the current owner nor recorded author can authorize their own release. The decision is a record. Actual merging and deployment remain separate human actions.
6. Freeze gates new starts and scope changes. It cannot stop already running clients. Review active tasks, pause work explicitly, and record scoped emergency corrections. Save the offline brief before network loss. Follow [recovery](recovery.md) with one authoritative writer.

## Evidence and limits

Run `python -m scripts.measure_guidance` from the repository in the Hub environment. This checks known routes and UTF-8 document sizes. These deliberately selected regression cases cannot establish recommendation accuracy on unseen work. Byte counts exclude MCP wrapping and provider instructions. They cannot establish token, latency or cost savings. Use the [paired manifest](../examples/sentinel-benchmark/manifest.json) for future measurements.

To opt out, leave Event disabled, choose layers, stop requesting guides and remove only local folders you added. Keep existing evidence. For a full reversal use matching pre-upgrade source and data as described in [implementation status](../IMPLEMENTATION_STATUS.md). Old code cannot enforce these new gates.
