import { useEffect, useState } from "react";
import { api, url, type Snapshot } from "./api";
import { duration } from "./AgentStatus";
import { Notice } from "./common";

type Measurements = {
  tasks: { completed: number; timed: number; elapsed_ms: number | null; rework: number };
  jev: { measured: number; mean_ms: number | null; retries: number | null; failures: number; reported: number };
  queue: {samples:number; wait_ms:number|null}; timed_calls:number; mean_service_ms:number|null;
  guidance_bytes:number; guidance_reads:number;
  retrievals: number; bytes: number;
};

export function Metrics({ state }: { state: Snapshot }) {
  const [data, setData] = useState<Measurements>();
  const [error, setError] = useState("");
  const [version, refresh] = useState(0);
  useEffect(() => {
    const request = new AbortController();
    async function read() {
      try {
        const response = await api<Measurements>(url("/api/metrics", state.project.id), "GET", undefined, request.signal);
        if (!request.signal.aborted) { setData(response); setError(""); }
      } catch (reason) {
        if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : "Measurements unavailable");
      }
    }
    void read();
    const timer = setInterval(() => { if (!document.hidden) void read(); }, 30000);
    return () => { request.abort(); clearInterval(timer); };
  }, [state.project.id, version]);

  return <section className="panel" aria-label="Efficiency measurements">
    <header className="panel-header"><h2>Delivery and retrieval</h2>
      <button className="button button-small" onClick={() => refresh(value => value + 1)}>Refresh measurements</button>
    </header>
    {error && <Notice tone="error" message={data ? "Showing previous measurements. " + error : error}/>}
    {!data && !error && <p role="status" className="panel-note">Loading project measurements…</p>}
    {data && <dl className="activity-summary">
      <div><dt>Tasks completed</dt><dd>{data.tasks.completed}</dd></div>
      <div><dt>Mean start to done ({data.tasks.timed} timed)</dt><dd>{data.tasks.elapsed_ms == null ? "Unavailable" : duration(data.tasks.elapsed_ms)}</dd></div>
      <div><dt>Returns from review to work or blocked</dt><dd>{data.tasks.rework}</dd></div>
      <div><dt>Context returned ({data.retrievals} reads)</dt><dd>{data.retrievals ? data.bytes.toLocaleString() + " bytes" : "Unavailable"}</dd></div>
      <div><dt>Mean ready to start ({data.queue.samples} transitions)</dt><dd>{data.queue.wait_ms==null?"Unavailable":duration(data.queue.wait_ms)}</dd></div>
      <div><dt>Mean MCP service time ({data.timed_calls} calls)</dt><dd>{data.mean_service_ms==null?"Unavailable":data.mean_service_ms.toFixed(1)+" ms"}</dd></div>
      <div><dt>Skill and resume reads ({data.guidance_reads})</dt><dd>{data.guidance_reads ? data.guidance_bytes.toLocaleString()+" bytes" : "Unavailable"}</dd></div>
      <div><dt>Mean Jev latency ({data.jev.measured} reported)</dt><dd>{data.jev.mean_ms == null ? "Unavailable" : duration(data.jev.mean_ms)}</dd></div>
      <div><dt>Jev retries reported</dt><dd>{data.jev.retries ?? "Unavailable"}</dd></div>
      <div><dt>Jev error or unavailable results</dt><dd>{data.jev.reported ? data.jev.failures : "Unavailable"}</dd></div>
    </dl>}
    <p className="panel-note">Context counts UTF-8 text from measured MCP Saver, memory, graph, contract, skill and resume reads. The guidance figure is a subset. Service time excludes network latency. Queue time includes only observed ready-to-start transitions. Completion times include waiting. Check independent acceptance results in the benchmark report.</p>
  </section>;
}
