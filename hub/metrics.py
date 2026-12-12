"""Operational measurements. No model prompts, inferred token counts or subscriber pricing."""

from fastapi import Depends

from .membership import member
from .models import Identifier
from .store import Actor, entities


def register_http(app, store, human):
    @app.get("/api/metrics")
    def metrics(project: Identifier, actor: Actor = Depends(human)):
        with store.read() as db:
            member(db, actor, project)
            usage = entities(db, project, "mcp_usage")
            # Group repeated saves in one state so editing review text is not counted as rework.
            work = db.execute(
                """WITH changes AS (
                    SELECT at, id, json_extract(detail,'$.task_id') task,
                           json_extract(detail,'$.status') status
                    FROM events WHERE project_id=? AND kind LIKE 'task.%'
                    AND json_extract(detail,'$.status') IS NOT NULL
                ), transitions AS (
                    SELECT *, lag(status) OVER (PARTITION BY task ORDER BY id) previous FROM changes
                ), tasks AS (
                    SELECT task, min(CASE WHEN status='done' THEN at END) done,
                           min(CASE WHEN status='in_progress' THEN at END) started,
                           sum(CASE WHEN previous='review' AND status IN ('in_progress','blocked')
                               THEN 1 ELSE 0 END) rework
                    FROM transitions GROUP BY task
                )
                SELECT count(done) completed, count(CASE WHEN started<=done THEN 1 END) timed,
                    avg(CASE WHEN started<=done THEN (julianday(done)-julianday(started))*86400000 END) elapsed_ms,
                    coalesce(sum(rework),0) rework FROM tasks""",
                (project,),
            ).fetchone()
            jev = db.execute(
                """WITH observations AS (
                SELECT json_extract(a.data,'$.result.latency_ms') latency,
                       json_extract(a.data,'$.result.status') status,
                       json_extract(a.data,'$.result.retry_count') retries
                FROM saver_attempts a JOIN saver_jobs j ON a.job_id=j.id WHERE j.project_id=?
                )
                SELECT count(latency) measured, avg(latency) mean_ms, sum(retries) retries,
                       count(CASE WHEN status IN ('error','unavailable') THEN 1 END) failures,
                       count(status) reported FROM observations""",
                (project,),
            ).fetchone()
            queue = db.execute(
                """WITH flow AS (
                SELECT id,at,json_extract(detail,'$.task_id') task, json_extract(detail,'$.status') stage,
                 lag(json_extract(detail,'$.status')) OVER(PARTITION BY json_extract(detail,'$.task_id') ORDER BY id) prev
                FROM events WHERE project_id=? AND kind LIKE 'task.%'
                  AND json_extract(detail,'$.status') IS NOT NULL
                ), spans AS (
                 SELECT at,stage,lead(at) OVER(PARTITION BY task ORDER BY id) finish,
                 lead(stage) OVER(PARTITION BY task ORDER BY id) next_stage FROM (
                   SELECT * FROM flow WHERE prev IS NULL OR stage<>prev
                 )
                ) SELECT count(*) samples,avg((julianday(finish)-julianday(at))*86400000) wait_ms
                   FROM spans WHERE stage='ready' AND next_stage='in_progress' AND finish>=at""",
                (project,),
            ).fetchone()
            timed = sum(item.get("timed_calls", 0) for item in usage)
            return {
                "queue": dict(queue),
                "timed_calls": timed,
                "mean_service_ms": sum(item.get("service_ms", 0) for item in usage) / timed
                if timed
                else None,
                "guidance_bytes": sum(item.get("guidance_bytes", 0) for item in usage),
                "guidance_reads": sum(item.get("guidance_reads", 0) for item in usage),
                "tasks": dict(work),
                "jev": dict(jev),
                "retrievals": sum(item.get("retrievals", 0) for item in usage),
                "bytes": sum(item.get("retrieved_bytes", 0) for item in usage),
            }
