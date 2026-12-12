import { useEffect, useRef, type ReactNode } from "react";
import { label, time } from "./api";

export function Status({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "good" | "warn" }) {
  return <span className={`status status-${tone}`}>{children}</span>;
}

export function StateTag({ state }: { state: string }) {
  const attention = ["blocked", "offline", "paused", "failed", "uncertain", "authentication_required", "rate_limited", "permission_required", "urgent", "pending"];
  const positive = ["connected", "active", "in_progress", "ready", "done", "completed", "acknowledged", "live", "live updates"];
  return <Status tone={attention.includes(state) ? "warn" : positive.includes(state) ? "good" : "neutral"}>{label(state)}</Status>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function Stamp({ value }: { value?: string | null }) {
  return value ? <time dateTime={value} className="stamp">{time(value)}</time> : <span className="muted">Unavailable</span>;
}

export function Notice({ message, tone = "info" }: { message: string; tone?: "error" | "info" | "success" }) {
  return <div className={`notice notice-${tone}`} role={tone === "error" ? "alert" : "status"}>{message}</div>;
}

export function Modal({ title, onClose, children, closeDisabled = false }: {
  title: string; onClose: () => void; children: ReactNode; closeDisabled?: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef(onClose);
  useEffect(() => { close.current = onClose; }, [onClose]);
  useEffect(() => {
    const element = dialog.current;
    const previous = document.activeElement;
    if (!element) return;
    element.showModal();
    const cancel = (event: Event) => { event.preventDefault(); close.current(); };
    element.addEventListener("cancel", cancel);
    return () => {
      element.removeEventListener("cancel", cancel);
      element.close();
      if (previous instanceof HTMLElement && previous.isConnected) previous.focus();
    };
  }, []);
  return <dialog ref={dialog} aria-labelledby="dialog-title">
    <header className="dialog-header">
      <h2 id="dialog-title">{title}</h2>
      <button className="button button-quiet" type="button" disabled={closeDisabled} onClick={onClose}>Close</button>
    </header>
    {children}
  </dialog>;
}
