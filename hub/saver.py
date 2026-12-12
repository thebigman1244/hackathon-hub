"""Durable, project-scoped job delivery for the shared saver."""

import json
import re
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError

from .coordination import project_by_id, project_scope
from .jev_contract import Contract, DecisionInput, DecisionResult, ModelName, Provider, Questions
from .models import Identifier
from .saver_context import Reference, compact, evidence_packet, fingerprint, record
from .store import Actor, HubError, Store, after, cursor, emit, entity, new_id, now, redact, save

HEARTBEAT_AGE = timedelta(seconds=24)
LEASE_TIME = timedelta(seconds=45)
JOB_TIME = timedelta(minutes=5)
MAX_ACTIVE = 24
MAX_ATTEMPTS = 3
ACTIVE = ("queued", "companion_received", "provider_requested")
RESULTS = ("result_stored", "result_delivered")
SAVER_PROTOCOL = "hh-extension/1"
SAVER_SUBJECT = "saver-companion"
MODEL_PINS = {"typesafe": "jev-1.14.0", "openrouter": "typesafe/jev-1.14-20261014"}
PONYTAIL_MODES = Literal["off", "lite", "full", "ultra"]


FALLBACK = (
    "Use native reasoning over the source evidence. Keep permission, review and test gates in place."
)


# Early exit for obvious requests to give an advisory model operational authority.
# All decisions remain data only, regardless of how a question is phrased.
AUTHORITY_REQUEST = re.compile(
    r"\b(?:approve|authorize|grant|permit|certify|allow|execute|skip|bypass)\b.{0,56}"
    r"\b(?:execution|permissions?|commands?|shell|deployments?|merges?|reviews?|security|tests?|checks?)\b"
    r"|\b(?:is|declare|mark)\s+(?:(?:the|this)\s+)?(?:project|release|software|code|system)\s+"
    r"(?:(?:as|fully)\s+)?(?:complete|finished|done|secure|safe|ready to deploy)\b",
    re.IGNORECASE | re.DOTALL,
)


def decline(reason: str, status: str = "abstain") -> dict:
    return {"status": status, "reason": reason, "fallback": FALLBACK, "advisory_only": True}


def advisory(result: dict) -> dict:
    """Derive ordering from existing Choice probabilities without making another paid request."""
    response = {**result, "advisory_only": True}
    if result["status"] != "ok":
        return {**response, "fallback": FALLBACK}
    rankings = {}
    for name, answer in result["answers"].items():
        if answer["type"] == "choice":
            options = sorted(answer["probabilities"].items(), key=lambda item: (-item[1], item[0]))
            rankings[name] = [
                {"candidate": label, "probability": probability} for label, probability in options
            ]
    if rankings:
        response["ranked_candidates"] = rankings
    return response


class CompanionUpdate(Contract):
    protocol: Literal["hh-extension/1"]
    device_id: Identifier
    ready: bool
    paused: bool
    provider: Provider = "openrouter"
    model: ModelName | None = None
    provider_status: Annotated[str, StringConstraints(max_length=160)] | None = None
    limits: Annotated[dict[Identifier, str | int | float | bool | None], Field(max_length=24)] | None = (
        None
    )


class CompanionDevice(Contract):
    device_id: Identifier


class JobAttempt(CompanionDevice):
    attempt_id: Identifier


class JobResult(JobAttempt):
    result: DecisionResult


class SaverSettings(Contract):
    enabled: bool | None = None
    agent_id: Identifier | None = None
    ponytail_mode: PONYTAIL_MODES | None = None


def setting(db, pid: str, kind: str, id_: str) -> dict | None:
    row = db.execute(
        "SELECT data FROM entities WHERE project_id=? AND kind=? AND id=?",
        (pid, kind, id_),
    ).fetchone()
    return json.loads(row[0]) if row else None


def enabled(db, pid: str) -> bool:
    return bool((setting(db, pid, "saver_config", "saver") or {}).get("enabled"))


def companion(db, pid: str) -> dict | None:
    info = setting(db, pid, "saver_companion", SAVER_SUBJECT)
    if info is None:
        return None
    cred = db.execute(
        "SELECT 1 FROM extension_credentials WHERE id=? AND revoked_at IS NULL AND expires_at>?",
        (info["credential_id"], now()),
    ).fetchone()
    info["connected"] = info["last_contact"] >= after(-HEARTBEAT_AGE) and cred is not None
    return info


def available(info: dict | None) -> bool:
    if not info or not info["connected"] or not info["ready"] or info["paused"]:
        return False
    return MODEL_PINS.get(info["provider"]) == info["model"]


def visible_companion(info: dict | None) -> dict | None:
    if info is None:
        return None
    fields = (
        "connected",
        "last_contact",
        "ready",
        "paused",
        "provider",
        "model",
        "provider_status",
        "limits",
    )
    result = {key: info[key] for key in fields}
    result["ready"] = available(info)
    return result


def load_job(db, pid: str, job_id: str) -> dict:
    row = db.execute("SELECT data FROM saver_jobs WHERE project_id=? AND id=?", (pid, job_id)).fetchone()
    if row is None:
        raise HubError(404, "Saver job not found")
    return json.loads(row[0])


def current_sources(db, actor: Actor, job: dict) -> bool:
    try:
        for ref in job["source_refs"]:
            record(db, actor, job["project_id"], Reference.model_validate(ref))
    except HubError as exc:
        if exc.status not in (404, 409):
            raise
        return False
    return True


def eligible_request(db, job: dict) -> bool:
    """Recheck the requester and evidence before disclosing a job or authorizing spend."""
    pid, user = job["project_id"], job["requester"]
    # Legacy v1 jobs predate credential IDs. Require a current project token for their owner.
    credential = db.execute(
        """SELECT c.id FROM credentials c LEFT JOIN credentials p ON c.parent_id=p.id
        WHERE c.project_id=? AND c.subject=? AND c.role='agent'
        AND c.revoked_at IS NULL AND c.expires_at>? AND c.id=coalesce(?,c.id)
        AND (c.parent_id IS NULL OR (p.revoked_at IS NULL AND p.expires_at>?)) LIMIT 1""",
        (pid, user, now(), job.get("requester_credential_id"), now()),
    ).fetchone()
    if not credential:
        return False
    requester = Actor(user, user, "agent", pid, user, credential[0])
    return current_sources(db, requester, job)


def save_job(db, job: dict) -> None:
    db.execute(
        "UPDATE saver_jobs SET data=?,status=? WHERE project_id=? AND id=?",
        (compact(job), job["status"], job["project_id"], job["id"]),
    )


def change(db, job: dict, status: str, actor_id: str) -> None:
    job["status"] = status
    save_job(db, job)
    emit(db, job["project_id"], f"saver.job.{status}", actor_id, job_id=job["id"])


def load_attempt(db, actor: Actor, job: dict, payload: JobAttempt) -> dict:
    row = db.execute(
        "SELECT data FROM saver_attempts WHERE id=? AND job_id=? AND device_id=? AND credential_id=?",
        (payload.attempt_id, job["id"], payload.device_id, actor.credential_id),
    ).fetchone()
    if row is None:
        raise HubError(404, "Saver attempt not found")
    return json.loads(row[0])


def save_attempt(db, attempt: dict) -> None:
    db.execute("UPDATE saver_attempts SET data=? WHERE id=?", (compact(attempt), attempt["id"]))


def may_retry(job: dict) -> bool:
    return job["attempt"] < MAX_ATTEMPTS and (
        job["status"] in ("uncertain", "expired")
        or (job["status"] in RESULTS and job["result"]["status"] in ("unavailable", "error"))
    )


def refresh_jobs(db, pid: str) -> None:
    stamp = now()
    rows = db.execute(
        "SELECT data FROM saver_jobs WHERE project_id=? AND status IN ('queued','companion_received','provider_requested')",
        (pid,),
    )
    for row in rows.fetchall():
        job = json.loads(row[0])
        expired = job["deadline"] <= stamp
        lease_lost = bool(job["lease_until"] and job["lease_until"] <= stamp)
        if not expired and not lease_lost:
            continue
        before = job["status"]
        if before == "provider_requested":
            change(db, job, "uncertain", "saver")
        elif expired or job["attempt"] >= MAX_ATTEMPTS:
            change(db, job, "expired", "saver")
        else:
            job.update(attempt_id=None, lease_until=None)
            change(db, job, "queued", "saver")


def requester(actor: Actor, job: dict) -> bool:
    return job["requester"] in (actor.id, actor.agent_id)


def project_job(job: dict, actor: Actor, is_enabled: bool) -> dict:
    keys = (
        "id",
        "requester",
        "task_id",
        "status",
        "created_at",
        "deadline",
        "model",
        "provider",
        "resolved_model",
        "source_refs",
        "delivered_at",
        "attempt",
    )
    result = job.get("result")
    may_manage = requester(actor, job) or actor.role == "admin"
    return {
        **{name: job[name] for name in keys},
        "result": result if requester(actor, job) else None,
        "last_result_status": result["status"] if result else None,
        "last_error_code": result.get("error_code") if result else None,
        "can_retry": may_manage and is_enabled and may_retry(job),
        "can_cancel": may_manage and job["status"] in ACTIVE,
    }


def summary(db, pid: str) -> dict:
    values = dict(
        requests=0,
        reported_requests=0,
        input_tokens=0,
        output_tokens=0,
        estimated_usd=0.0,
        provider_reported_usd=0.0,
        provider_charge_reports=0,
        estimated_reports=0,
        cache_hits=0,
        abstentions=0,
        uncertain=0,
        retries=0,
    )
    rows = db.execute(
        """SELECT a.data, a.id, j.status, j.data AS job
        FROM saver_attempts a JOIN saver_jobs j ON j.id=a.job_id
        WHERE j.project_id=?""",
        (pid,),
    )
    for row in rows:
        attempt = json.loads(row["data"])
        job = json.loads(row["job"])
        result = attempt.get("result")
        if result is None:
            if attempt.get("requested_at") and (
                job["attempt_id"] != row["id"] or row["status"] in ("uncertain", "cancelled", "expired")
            ):
                values["uncertain"] += 1
            continue
        usage = result.get("usage")
        values["requests"] += result.get("request_count", int(result.get("provider_request", False)))
        values["retries"] += result.get("retry_count", 0)
        values["cache_hits"] += int(result["cache_hit"])
        values["abstentions"] += int(result["status"] == "abstain")
        values["uncertain"] += int(result["uncertain"])
        if usage and not result["cache_hit"]:
            values["reported_requests"] += 1
            for key in ("input_tokens", "output_tokens", "estimated_usd", "provider_reported_usd"):
                values[key] += usage.get(key) or 0
            values["provider_charge_reports"] += int(usage.get("provider_reported_usd") is not None)
            values["estimated_reports"] += int(usage.get("estimated_usd") is not None)
    return values


class Saver:
    def __init__(self, store: Store):
        self.store = store

    def status(self, actor: Actor, project: str | None, *, dashboard: bool = False) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project)
            refresh_jobs(db, pid)
            info = companion(db, pid)
            is_enabled = enabled(db, pid)
            result = {
                "protocol": SAVER_PROTOCOL,
                "enabled": is_enabled,
                "ready": is_enabled and available(info),
                "companion": visible_companion(info),
            }
            if not dashboard:
                return result
            jobs = [
                project_job(job, actor, is_enabled)
                for row in db.execute(
                    "SELECT data FROM saver_jobs WHERE project_id=? AND (? OR requester IN (?,?)) ORDER BY created_at DESC,rowid DESC LIMIT 80",
                    (pid, actor.role == "admin", actor.id, actor.agent_id),
                )
                if (job := json.loads(row[0]))
            ]
            ponytail = []
            for row in db.execute(
                "SELECT id FROM entities WHERE project_id=? AND kind='agent' ORDER BY rowid", (pid,)
            ):
                agent_id = row["id"]
                report = setting(db, pid, "skill_report", f"{agent_id}-Ponytail") or {}
                installed = report.get("installed") == "installed"
                preference = setting(db, pid, "saver_ponytail", agent_id) or {}
                ponytail.append(
                    {
                        "agent_id": agent_id,
                        "requested": preference.get("requested", "off"),
                        "installed_version": "5.3.3" if installed else None,
                        "effective": report["active"]
                        if installed and report["active"] != "unverified"
                        else None,
                        "source": f"Operator report {report['at']}" if report else "unverified",
                    }
                )
            result.update(jobs=jobs, usage=summary(db, pid), pony_tail=ponytail)
            return result

    def configure(self, actor: Actor, project: str | None, body: SaverSettings) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project)
            if body.enabled is not None:
                if actor.role != "admin":
                    raise HubError(403, "Administrator access is required")
                save(db, pid, "saver_config", {"id": "saver", "enabled": body.enabled})
                emit(db, pid, "saver.configured", actor.id, enabled=body.enabled)
            if body.agent_id or body.ponytail_mode:
                if not (body.agent_id and body.ponytail_mode):
                    raise HubError(422, "Provide both the agent and requested Ponytail mode")
                if actor.role != "admin" and actor.agent_id != body.agent_id:
                    raise HubError(403, "Only the agent's own operator can change this preference")
                entity(db, pid, "agent", body.agent_id)
                save(db, pid, "saver_ponytail", {"id": body.agent_id, "requested": body.ponytail_mode})
                emit(db, pid, "saver.ponytail_requested", actor.id, agent_id=body.agent_id)
        return self.status(actor, project, dashboard=True)

    def register(self, actor: Actor, body: CompanionUpdate) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            prior = companion(db, pid)
            if (
                prior
                and prior["connected"]
                and (
                    prior["device_id"] != body.device_id or prior["credential_id"] != actor.credential_id
                )
            ):
                raise HubError(409, "An existing saver companion is connected")
            if body.ready and MODEL_PINS[body.provider] != body.model:
                raise HubError(422, "The ready companion must advertise the supported model pin")
            info = {
                **body.model_dump(),
                "id": SAVER_SUBJECT,
                "credential_id": actor.credential_id,
                "last_contact": now(),
            }
            if prior is None or any(
                prior.get(key) != info[key]
                for key in ("device_id", "provider", "model", "ready", "paused", "provider_status")
            ):
                emit(
                    db,
                    pid,
                    "saver.companion_status",
                    actor.id,
                    ready=info["ready"],
                    paused=info["paused"],
                )
            save(db, pid, "saver_companion", info)
            return {
                "project_id": pid,
                "project_name": project_by_id(db, pid)["name"],
                "enabled": enabled(db, pid),
                "cursor": cursor(db, pid),
            }

    def events(self, actor: Actor, after_id: int) -> dict:
        with self.store.read() as db:
            pid = actor.project_id
            if after_id > cursor(db, pid):
                raise HubError(409, "Delivery cursor is ahead of this project")
            entries = [
                {"id": row["id"], "kind": row["kind"], "job_id": json.loads(row["detail"]).get("job_id")}
                for row in db.execute(
                    "SELECT id,kind,detail FROM events WHERE project_id=? AND id>? AND kind LIKE 'saver.job.%' ORDER BY id LIMIT 100",
                    (pid, after_id),
                )
            ]
            return {"cursor": entries[-1]["id"] if entries else after_id, "events": entries}

    def enqueue(
        self,
        actor: Actor,
        questions: Questions,
        evidence: str | None,
        references: list[Reference],
        task_id: str | None,
        idempotency_key: str | None,
    ) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            if actor.role != "agent" or not pid:
                raise HubError(403, "A project MCP credential is required for Jev decisions")
            if not references and not (evidence or "").strip():
                return decline("Supply evidence or a versioned project reference.")
            tasks = {ref.id for ref in references if ref.kind == "task"}
            if not task_id and len(tasks) > 1:
                return decline("Identify the task that owns this multi-task comparison.")
            task_id = task_id or next(iter(tasks), None)
            if task_id:
                entity(db, pid, "task", task_id)
            state, sources = evidence_packet(db, actor, pid, evidence, references)
            raw_questions = {
                key: question.model_dump(exclude_none=True) for key, question in questions.items()
            }
            safe_questions = redact(raw_questions)
            if (
                raw_questions != safe_questions
                or "[redacted]" in state
                or redact(compact(raw_questions)) != compact(raw_questions)
            ):
                return decline(
                    "A credential filter matched the input. Select clean evidence and questions."
                )
            for question in safe_questions.values():
                if AUTHORITY_REQUEST.search(question["instructions"]):
                    return decline(
                        "Ask about evidence. Humans and native tools own operational decisions."
                    )
                if question["type"] in ("score", "choice"):
                    options = question["criteria"]
                    labels = list(options.values()) if isinstance(options, dict) else options
                    if len(set(label.casefold() for label in labels)) != len(labels):
                        return decline("Use distinct labels for each candidate or rubric level.")
            request_hash = fingerprint([task_id, state, sources, safe_questions])
            refresh_jobs(db, pid)
            if idempotency_key:
                prior = db.execute(
                    """SELECT id AS job_id,request_hash FROM saver_jobs WHERE project_id=? AND requester=? AND idempotency_key=?
                    UNION ALL SELECT job_id,request_hash FROM saver_keys WHERE project_id=? AND requester=? AND key=?""",
                    (pid, actor.id, idempotency_key, pid, actor.id, idempotency_key),
                ).fetchone()
                if prior:
                    if prior["request_hash"] != request_hash:
                        raise HubError(409, "This idempotency key was used for other evidence")
                    return {"status": "pending", "job_id": prior["job_id"]}
            info = companion(db, pid)
            if not enabled(db, pid):
                return decline("The project saver is disabled.", "unavailable")
            if not available(info):
                return decline("The project companion is offline, paused, or unready.", "unavailable")
            model = info["model"]
            provider = info["provider"]
            payload = {"model": model, "state": state, "questions": safe_questions}
            try:
                DecisionInput.model_validate(payload)
            except ValidationError as exc:
                raise HubError(
                    422, "Decision evidence or questions failed validation after filtering"
                ) from exc
            if len(compact(payload).encode()) > 16_384:
                raise HubError(422, "Decision input exceeds the 16 KiB limit")
            hash_ = fingerprint([state, sources])
            cache = fingerprint([pid, provider, model, "jev.decide", "policy/v1", safe_questions, hash_])
            auto_key = f"auto:{request_hash}:{cache}"
            key = idempotency_key or auto_key
            prior = db.execute(
                """SELECT id FROM saver_jobs
                WHERE project_id=? AND requester=? AND (idempotency_key=? OR (cache_key=? AND request_hash=? AND status IN ('queued','companion_received','provider_requested')))
                ORDER BY created_at LIMIT 1""",
                (pid, actor.id, key, cache, request_hash),
            ).fetchone()
            if prior:
                if idempotency_key:
                    db.execute(
                        "INSERT OR IGNORE INTO saver_keys (project_id,requester,key,request_hash,job_id) VALUES (?,?,?,?,?)",
                        (pid, actor.id, key, request_hash, prior["id"]),
                    )
                return {"status": "pending", "job_id": prior["id"]}
            active_count = db.execute(
                "SELECT COUNT(*) FROM saver_jobs WHERE project_id=? AND status IN ('queued','companion_received','provider_requested')",
                (pid,),
            ).fetchone()[0]
            if active_count >= MAX_ACTIVE:
                return decline("The project decision queue is full.", "unavailable")
            job = {
                "id": new_id("jev"),
                "project_id": pid,
                "requester": actor.id,
                "requester_credential_id": actor.credential_id,
                "task_id": task_id,
                "operation": "jev.decide",
                "status": "queued",
                "created_at": now(),
                "deadline": after(JOB_TIME),
                "model": model,
                "provider": provider,
                "source_refs": sources,
                "evidence_hash": hash_,
                "input": payload,
                "attempt": 0,
                "attempt_id": None,
                "lease_until": None,
                "resolved_model": None,
                "result": None,
                "delivered_at": None,
                "supplied_evidence": bool(evidence),
            }
            db.execute(
                """INSERT INTO saver_jobs (id,project_id,requester,idempotency_key,request_hash,cache_key,status,created_at,data)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    job["id"],
                    pid,
                    actor.id,
                    key,
                    request_hash,
                    cache,
                    "queued",
                    job["created_at"],
                    compact(job),
                ),
            )
            emit(db, pid, "saver.job.queued", actor.id, job_id=job["id"])
            return {"status": "pending", "job_id": job["id"]}

    def fetch(self, actor: Actor, job_id: str, *, deliver: bool = True) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            refresh_jobs(db, pid)
            job = load_job(db, pid, job_id)
            if not requester(actor, job):
                raise HubError(404, "Saver job not found")
            result = {
                "job_id": job["id"],
                "job_status": job["status"],
                "source_refs": job["source_refs"],
                "provider": job["provider"],
                "requested_model": job["model"],
                "supplied_evidence_already_in_context": job.get("supplied_evidence", False),
            }
            if job["status"] not in RESULTS:
                if job["status"] in ACTIVE:
                    return {**result, "status": "pending"}
                reasons = {
                    "uncertain": "The companion may have reached the provider. Review before retrying.",
                    "expired": "The request expired before a current result was stored.",
                    "cancelled": "The request was cancelled.",
                }
                return {**result, **decline(reasons[job["status"]], "unavailable")}
            if not current_sources(db, actor, job):
                return {
                    **result,
                    **decline("A source changed or became unavailable. Refresh the evidence."),
                }
            if deliver and not job["delivered_at"]:
                job["delivered_at"] = now()
                change(db, job, "result_delivered", actor.id)
                result["job_status"] = "result_delivered"
            return {**result, **advisory(job["result"])}

    def claim(self, actor: Actor, device_id: str) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            info = companion(db, pid)
            if (
                not info
                or info["device_id"] != device_id
                or info["credential_id"] != actor.credential_id
            ):
                raise HubError(409, "Register this companion before claiming work")
            refresh_jobs(db, pid)
            if not available(info) or not enabled(db, pid):
                return {"job": None}
            rows = db.execute(
                "SELECT data,cache_key FROM saver_jobs WHERE project_id=? AND status='queued' ORDER BY created_at,rowid",
                (pid,),
            )
            for row in rows.fetchall():
                job = json.loads(row["data"])
                if (job["provider"], job["model"]) != (info["provider"], info["model"]):
                    continue
                if not eligible_request(db, job):
                    change(db, job, "cancelled", "saver")
                    continue
                attempt_id = new_id("attempt")
                attempt = {"id": attempt_id, "received_at": now(), "requested_at": None, "result": None}
                db.execute(
                    "INSERT INTO saver_attempts VALUES (?,?,?,?,?)",
                    (attempt_id, job["id"], actor.credential_id, device_id, compact(attempt)),
                )
                job.update(
                    attempt=job["attempt"] + 1, attempt_id=attempt_id, lease_until=after(LEASE_TIME)
                )
                change(db, job, "companion_received", actor.id)
                names = (
                    "id",
                    "attempt_id",
                    "project_id",
                    "task_id",
                    "deadline",
                    "operation",
                    "provider",
                    "evidence_hash",
                    "input",
                )
                return {
                    "job": {
                        **{key: job[key] for key in names},
                        "cache_key": row["cache_key"],
                        "evidence_refs": job["source_refs"],
                    }
                }
            return {"job": None}

    def attempt_transition(
        self, actor: Actor, job_id: str, body: JobAttempt, *, provider_requested: bool
    ) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            refresh_jobs(db, pid)
            job = load_job(db, pid, job_id)
            attempt = load_attempt(db, actor, job, body)
            live = job["attempt_id"] == attempt["id"] and job["status"] in (
                "companion_received",
                "provider_requested",
            )
            if not live:
                return {"current": False, "state": job["status"]}
            info = companion(db, pid)
            if (
                not info
                or not info["connected"]
                or info["credential_id"] != actor.credential_id
                or info["device_id"] != body.device_id
            ):
                return {"current": False, "state": job["status"]}
            if provider_requested and (not enabled(db, pid) or not available(info)):
                return {"current": False, "state": job["status"]}
            if provider_requested and not eligible_request(db, job):
                change(db, job, "cancelled", "saver")
                return {"current": False, "state": job["status"]}
            if provider_requested and not attempt["requested_at"]:
                attempt["requested_at"] = now()
                save_attempt(db, attempt)
                change(db, job, "provider_requested", actor.id)
            job["lease_until"] = after(LEASE_TIME)
            save_job(db, job)
            return {"current": True, "state": job["status"], "lease_until": job["lease_until"]}

    def report(self, actor: Actor, job_id: str, body: JobResult) -> dict:
        with self.store.transaction() as db:
            pid = actor.project_id
            refresh_jobs(db, pid)
            job = load_job(db, pid, job_id)
            attempt = load_attempt(db, actor, job, body)
            data = redact(body.result.model_dump(exclude_none=True))
            result = DecisionResult.model_validate(data)
            if result.provider and result.provider != job["provider"]:
                raise HubError(422, "Result belongs to a different provider")
            allowed_models = {job["model"]}
            if job["provider"] == "openrouter":
                allowed_models.add("typesafe/jev-1.14")
            if result.model is not None and result.model not in allowed_models:
                raise HubError(422, "Result resolved to a different model")
            try:
                result.check_answers(DecisionInput.model_validate(job["input"]))
            except ValueError as exc:
                raise HubError(422, str(exc)) from exc
            data["provider"] = job["provider"]
            current = job["attempt_id"] == attempt["id"]
            if attempt["result"] is not None:
                if attempt["result"] != data:
                    raise HubError(409, "Conflicting result for an existing attempt")
                return {"current": bool(attempt["accepted"] and current), "state": job["status"]}
            if data["provider_request"] and not attempt["requested_at"]:
                raise HubError(422, "Record the provider request before reporting its result")
            if data["status"] == "ok" and not (attempt["requested_at"] or data["cache_hit"]):
                raise HubError(422, "An ok result requires a provider request or a validated cache hit")
            live = current and job["status"] in ("companion_received", "provider_requested")
            attempt.update(result=data, accepted=live, result_at=now())
            save_attempt(db, attempt)
            if not live:
                emit(
                    db,
                    pid,
                    "saver.job.late_result",
                    actor.id,
                    job_id=job["id"],
                    attempt_id=attempt["id"],
                )
                return {"current": False, "state": job["status"]}
            job.update(result=data, resolved_model=data.get("model"), lease_until=None)
            status = "uncertain" if data["uncertain"] else "result_stored"
            change(db, job, status, actor.id)
            return {"current": True, "state": status}

    def control(self, actor: Actor, project: str | None, job_id: str, *, retry: bool) -> dict:
        with self.store.transaction() as db:
            pid = project_scope(db, actor, project)
            refresh_jobs(db, pid)
            job = load_job(db, pid, job_id)
            if not (requester(actor, job) or actor.role == "admin"):
                raise HubError(404, "Saver job not found")
            if retry:
                if not enabled(db, pid) or not may_retry(job):
                    raise HubError(409, "This decision is not eligible for retry")
                job.update(
                    attempt_id=None,
                    lease_until=None,
                    deadline=after(JOB_TIME),
                    result=None,
                    resolved_model=None,
                    delivered_at=None,
                )
                change(db, job, "queued", actor.id)
            elif job["status"] in ACTIVE:
                change(db, job, "cancelled", actor.id)
            elif job["status"] != "cancelled":
                raise HubError(409, "Only an active decision can be cancelled")
            return project_job(job, actor, enabled(db, pid))
