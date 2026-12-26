import Link from "next/link";
import { useId, type ComponentProps, type ReactNode } from "react";

type Tone = "primary" | "quiet" | "danger";

const tones: Record<Tone, string> = {
  primary: "bg-signal text-on-signal hover:bg-signal/85 disabled:bg-signal/35 font-medium",
  quiet: "border border-line-strong bg-deep text-frost hover:border-mist hover:bg-raised disabled:opacity-50",
  danger: "border border-danger/50 text-danger hover:bg-danger/10 disabled:opacity-50",
};

const base =
  "inline-flex items-center justify-center gap-2 rounded-full px-5 h-10 text-sm transition-colors disabled:cursor-not-allowed";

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
        className="h-11 rounded-md border border-line-strong bg-deep px-3.5 text-frost transition-colors placeholder:text-dim hover:border-mist focus:border-signal focus:outline-none aria-invalid:border-danger"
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
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-6">
        <rect width="24" height="24" rx="7" fill="var(--color-signal)" />
        <circle cx="12" cy="12" r="5.2" fill="none" stroke="var(--color-on-signal)" strokeWidth="1.8" />
        <circle cx="12" cy="12" r="2" fill="var(--color-ember)" />
      </svg>
      CortexBI
    </span>
  );
}

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span role="status" className="inline-flex items-center gap-2 text-sm text-mist">
      <span className="size-4 animate-spin rounded-full border-2 border-line-strong border-t-ember" aria-hidden="true" />
      {label}
    </span>
  );
}

const noticeTones = {
  danger: "border-danger/40 text-danger bg-danger/5",
  warning: "border-flare/50 text-frost bg-flare/5",
  info: "border-line text-mist bg-deep",
};

/** danger: something the person must fix; warning: it still works, but needs attention; info: just so you know. */
export function Notice({ tone = "danger", children }: { tone?: keyof typeof noticeTones; children: ReactNode }) {
  const style = noticeTones[tone];
  return (
    <p role={tone === "danger" ? "alert" : "status"} className={`rounded-lg border px-4 py-3 text-sm ${style}`}>
      {children}
    </p>
  );
}

export function PageHeader({
  title,
  description,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4 pb-2">
      <div className="min-w-0 max-w-3xl">
        <h1 className="display text-[clamp(2.25rem,4.2vw,3.25rem)]">{title}</h1>
        {description && <p className="mt-3 max-w-2xl text-mist">{description}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-3">{children}</div>}
    </header>
  );
}

/**
 * One figure with its label. `strong` inverts the tile (black on white, white on black): use it
 * on at most one tile in a row, for the figure that matters most.
 */
export function Tile({
  label,
  value,
  detail,
  strong = false,
  children,
}: {
  label: ReactNode;
  value: ReactNode;
  detail?: ReactNode;
  strong?: boolean;
  children?: ReactNode;
}) {
  return (
    <div
      className={`flex min-w-0 flex-col rounded-2xl p-5 ${
        strong ? "bg-signal text-on-signal" : "border border-line bg-deep shadow-card"
      }`}
    >
      <p className={`text-sm ${strong ? "text-on-signal/70" : "text-mist"}`}>{label}</p>
      <p className="title mt-6 text-[2rem] tabular-nums">{value}</p>
      {detail && <p className={`mt-1 text-sm ${strong ? "text-on-signal/70" : "text-dim"}`}>{detail}</p>}
      {children}
    </div>
  );
}
