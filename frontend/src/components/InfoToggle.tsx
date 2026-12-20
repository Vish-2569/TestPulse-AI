type InfoToggleProps = {
  /** Accessible name of the "?" button, e.g. "How is “Flakiness” calculated?". */
  label: string
  children: string
  /** Which edge the popover is anchored to; use "left" when the "?" sits near a left edge. */
  align?: 'left' | 'right'
}

/** A "?" that reveals a short explanation (native <details>: keyboard and screen-reader friendly). */
export function InfoToggle({ label, children, align = 'right' }: InfoToggleProps) {
  return (
    <details className="relative inline-block">
      <summary
        aria-label={label}
        className="flex size-6 cursor-pointer list-none items-center justify-center rounded-full border border-slate-300 text-xs font-semibold text-slate-600 hover:bg-slate-100 [&::-webkit-details-marker]:hidden"
      >
        ?
      </summary>
      <p
        className={`absolute z-10 mt-2 w-64 rounded-md border border-slate-200 bg-white p-3 text-xs leading-relaxed font-normal text-slate-700 shadow-lg ${
          align === 'right' ? 'right-0' : 'left-0'
        }`}
      >
        {children}
      </p>
    </details>
  )
}
