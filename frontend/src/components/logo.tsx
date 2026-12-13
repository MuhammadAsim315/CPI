export function Logo({ className = "", inverted = false }: { className?: string; inverted?: boolean }) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <span className={`flex h-8 w-8 items-center justify-center rounded-lg ${inverted ? "bg-white/15 text-white" : "bg-brand-600 text-white"}`}>
        <svg viewBox="0 0 24 24" className="h-4.5 w-4.5" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
          <path d="M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6l-8-3Z" />
          <path d="m9 12 2 2 4-4" />
        </svg>
      </span>
      <span className={`text-sm font-semibold leading-tight ${inverted ? "text-white" : "text-slate-900"}`}>
        Policy Intelligence
      </span>
    </span>
  );
}
