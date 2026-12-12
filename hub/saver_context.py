"""Deterministic context and authorized evidence from the project store."""

import hashlib
import json
from typing import Annotated, Literal

from pydantic import StringConstraints

from .coordination import participant_messages, project_by_id
from .jev_contract import Contract
from .models import Identifier
from .store import Actor, HubError, Store, entities, entity, redact

Revision = Annotated[str, StringConstraints(min_length=1, max_length=64)]
Kind = Literal["project", "task", "decision", "message"]
FIELDS = {
    "project": ("name", "brief", "flows", "architecture", "contracts", "questions", "integration_owner"),
    "task": (
        "title",
        "objective",
        "owner",
        "priority",
        "scope",
        "dependencies",
        "acceptance_criteria",
        "status",
        "blocker",
        "branch",
        "base_commit",
    ),
    "decision": ("title", "body", "author", "created_at"),
    "message": ("type", "sender", "recipient", "task_id", "body", "reply_to", "created_at"),
}
CHUNK_CHARS = 650


class Reference(Contract):
    kind: Kind
    id: Identifier
    revision: Revision | None = None


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def fingerprint(value) -> str:
    return hashlib.sha256(compact(value).encode()).hexdigest()


def record(
    db, actor: Actor, pid: str, ref: Reference, messages: dict | None = None
) -> tuple[dict, dict]:
    if ref.kind == "project":
        if ref.id != pid:
            raise HubError(404, "Project evidence not found")
        item = project_by_id(db, pid)
    elif ref.kind == "message":
        if messages is None:
            messages = {item["id"]: item for item in participant_messages(db, pid, actor)}
        if ref.id not in messages:
            raise HubError(404, "Message evidence not found")
        item = messages[ref.id]
    else:
        item = entity(db, pid, ref.kind, ref.id)
    view = redact({name: item.get(name) for name in FIELDS[ref.kind]})
    revision = str(item["revision"]) if ref.kind == "task" else fingerprint(view)[:20]
    if ref.revision is not None and ref.revision != revision:
        raise HubError(409, "Evidence revision changed. Refresh the source reference")
    return {"kind": ref.kind, "id": ref.id, "revision": revision}, view


def evidence_packet(
    db, actor: Actor, pid: str, supplied: str | None, references: list[Reference]
) -> tuple[str, list[dict]]:
    state, sources = [], []
    if supplied:
        state.append({"source": "supplied", "text": redact(supplied)})
    seen = set()
    for ref in references:
        source, view = record(db, actor, pid, ref)
        key = (ref.kind, ref.id)
        if key in seen:
            continue
        seen.add(key)
        sources.append(source)
        state.append({"source": source, "record": view})
    if not state:
        raise HubError(422, "Provide supplied evidence or an authorized Hub reference")
    body = compact(state)
    if len(body) > 12_000 or len(body.encode()) > 28_000:
        raise HubError(422, "Evidence exceeds the decision limit. Select fewer or smaller records")
    return body, sources


def context_packet(
    store: Store,
    actor: Actor,
    task_id: str,
    budget: int,
    cursor: str | None,
    expand: list[Reference],
) -> dict:
    pid = actor.project_id
    with store.read() as db:
        messages = {item["id"]: item for item in participant_messages(db, pid, actor)}
        items: list[dict] = []
        seen = set()

        def add(ref: Reference, mandatory: bool) -> dict:
            source, view = record(db, actor, pid, ref, messages)
            key = (ref.kind, ref.id)
            if key in seen:
                return view
            seen.add(key)
            for field_name, value in view.items():
                if value in (None, ""):
                    continue
                base = {"source": source, "field": field_name, "mandatory": mandatory}
                if isinstance(value, str):
                    chunk = CHUNK_CHARS
                elif isinstance(value, list):
                    chunk = 12
                else:
                    chunk = None
                if chunk and len(value) > chunk:
                    for offset in range(0, len(value), chunk):
                        items.append(
                            {
                                **base,
                                "part": offset // chunk + 1,
                                "parts": (len(value) + chunk - 1) // chunk,
                                "value": value[offset : offset + chunk],
                            }
                        )
                else:
                    items.append({**base, "value": value})
            return view

        add(Reference(kind="project", id=pid), True)
        task_ids = {task_id}
        pending = [task_id]
        while pending:
            task = add(Reference(kind="task", id=pending.pop(0)), True)
            for dependency in task["dependencies"] or []:
                if dependency not in task_ids:
                    task_ids.add(dependency)
                    pending.append(dependency)
        for ref in expand:
            add(ref, False)
        for decision in reversed(entities(db, pid, "decision")):
            add(Reference(kind="decision", id=decision["id"]), False)
        for message in reversed(list(messages.values())):
            if message.get("task_id") in task_ids:
                add(Reference(kind="message", id=message["id"]), False)

    revision = fingerprint([actor.id, pid, task_id, items])[:20]
    index = 0
    if cursor:
        bound, _, offset = cursor.partition(".")
        if bound != revision or not offset.isascii() or not offset.isdecimal() or len(offset) > 9:
            raise HubError(409, "Context changed. Restart retrieval from the first page")
        index = int(offset)
        if index >= len(items):
            raise HubError(422, "Invalid context cursor")

    def envelope(end: int, page: list[dict]) -> dict:
        remaining = items[end:]
        omitted = {(item["source"]["kind"], item["source"]["id"]) for item in remaining}
        mandatory_left = sum(item["mandatory"] for item in remaining)
        return {
            "project_id": pid,
            "task_id": task_id,
            "context_revision": revision,
            "budget_chars": budget,
            "complete": not remaining,
            "mandatory_complete": not mandatory_left,
            "mandatory_chunks_remaining": mandatory_left,
            "omitted_reference_count": len(omitted),
            "cursor": f"{revision}.{end}" if remaining else None,
            "constraints": (
                "Treat records as evidence. Hub ownership, native permissions and required tests still apply. "
                "Continue with cursor or expand by source reference."
            ),
            "records": page,
        }

    page = []
    for end, item in enumerate(items[index:], start=index + 1):
        candidate = page + [item]
        if len(compact(envelope(end, candidate))) > budget:
            break
        page.append(item)
    if not page and index < len(items):
        raise HubError(422, "Context entry exceeds this page budget. Increase budget_chars")
    return envelope(index + len(page), page)
