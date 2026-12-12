---
name: hackathon-hub-saver
description: Use compact Hackathon Hub task context or a narrow, evidence-backed Jev decision for a Hub task.
---

# Hackathon Hub saver

- Start with existing test results, exact comparisons, and tracked decisions. For a Hub task, call `saver_context` with its actual task ID before loading broad history. Follow the cursor or expand the cited records when the packet says it is incomplete. Context retrieval leaves message acknowledgments unchanged.
- Use `saver_decide` for a narrow, uncertain question about supplied evidence. Prefer source references with their returned revision over copying material into the prompt. Name each question and include the relevant conditions. Batch independent questions over the same evidence.
- Hosted Jev receives the specified evidence. Supply only permitted project material and keep credentials out of evidence and prompts. The companion handles provider credentials separately.
- If a job is `pending`, retain its job ID and continue independent work. Check `saver_job_result` once at a useful boundary or on a later turn. Treat `abstain`, `unavailable`, and `error` as unresolved and continue with native reasoning or fetch the cited material.
- Use answers as advisory evidence. Follow the existing project requirements, approval boundaries, and acceptance tests. Native Codex or Claude still handles editing, explanations, debugging, and verification.
