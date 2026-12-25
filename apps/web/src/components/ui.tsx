import Link from "next/link";
import { useId, type ComponentProps, type ReactNode } from "react";

type Tone = "primary" | "quiet" | "danger";

const tones: Record<Tone, string> = {
  primary:
    "bg-signal text-abyss hover:bg-[#6fe0f4] disabled:bg-signal/40 disabled:text-abyss/70 font-semibold",
  quiet: "border border-line-strong text-frost hover:border-mist hover:bg-raised disabled:opacity-50",
  danger: "border border-danger/50 text-danger hover:bg-danger/10 disabled:opacity-50",
};

const base =
  "inline-flex items-center justify-center gap-2 rounded-md px-4 h-10 text-sm transition-colors disabled:cursor-not-allowed";

export function Button({ tone = "primary", className = "", ...props }: ComponentProps<"button"> & { tone?: Tone }) {
  return <button className={`${base} ${tones[tone]} ${className}`} {...props} />;
}

export function LinkButton({
  tone = "primary",
  className = "",
  ...props
}: ComponentProps<typeof Link> & { tone?: Tone }) {
  return <Link className={`${base} ${tones[tone]} ${className}`} {...props} />;
}

/**
 * A DOM id unique to this component instance. Pages you've visited stay mounted but hidden
 * (cacheComponents), so a fixed id can appear twice and a label would point at the hidden copy.
 */
export function useFieldId(name: string): string {
  return `${name}-${useId()}`;
}

export function Field({
  label,
  hint,
  error,
  id,
  ...props
}: ComponentProps<"input"> & { label: string; hint?: string; error?: string; id: string }) {
  const inputId = useFieldId(id);
  const describedBy = [hint && `${inputId}-hint`, error && `${inputId}-error`].filter(Boolean).join(" ") || undefined;
  return (
    <div className="grid content-start gap-1.5">
      <label htmlFor={inputId} className="text-sm text-mist">
        {label}
      </label>
      <input
        id={inputId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className="h-11 rounded-md border border-line-strong bg-deep px-3 text-frost placeholder:text-dim focus:border-signal focus:outline-none aria-invalid:border-danger"
        {...props}
      />
      {hint && (
        <p id={`${inputId}-hint`} className="text-xs text-dim">
          {hint}
        </p>
      )}
      {error && (
        <p id={`${inputId}-error`} className="text-sm text-danger">
          {error}
        </p>
      )}
    </div>
  );
}

export function Wordmark({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-2 font-semibold tracking-tight ${className}`}>
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5">
        <circle cx="12" cy="12" r="3.2" fill="var(--color-flare)" />
        <circle cx="12" cy="12" r="8.5" fill="none" stroke="var(--color-signal)" strokeWidth="1.6" />
        <circle cx="20.5" cy="12" r="1.8" fill="var(--color-agent)" />
      </svg>
      CortexBI
    </span>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-mist">
      <span className="size-4 animate-spin rounded-full border-2 border-line-strong border-t-signal" aria-hidden="true" />
      {label}
    </span>
  );
}

const noticeTones = {
  danger: "border-danger/40 text-danger bg-danger/5",
  warning: "border-flare/50 text-frost bg-flare/5",
  info: "border-line-strong text-mist bg-deep",
};

/** danger: something the person must fix; warning: it still works, but needs attention; info: just so you know. */
export function Notice({ tone = "danger", children }: { tone?: keyof typeof noticeTones; children: ReactNode }) {
  const style = noticeTones[tone];
  return (
    <p role={tone === "danger" ? "alert" : "status"} className={`rounded-md border px-3 py-2 text-sm ${style}`}>
      {children}
    </p>
  );
}

export function PageHeader({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4 border-b border-line pb-6">
      <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
      {children && <div className="flex flex-wrap items-center gap-3">{children}</div>}
    </header>
  );
}
