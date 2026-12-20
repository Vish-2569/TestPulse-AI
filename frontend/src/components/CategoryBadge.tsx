type CategoryBadgeProps = {
  category: string | null | undefined
  source: 'ai' | 'rules' | null | undefined
  /** AI category equals the rules category; null when there is nothing to compare. */
  agreement?: boolean | null
}

/** A failure category with where it came from, and whether AI and rules agree. */
export function CategoryBadge({ category, source, agreement = null }: CategoryBadgeProps) {
  if (!category) {
    return <span className="text-xs text-slate-500">Not categorised</span>
  }
  return (
    <span className="inline-flex flex-wrap items-center gap-1 text-xs">
      <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 font-medium text-indigo-800">
        {category.replaceAll('_', ' ')}
      </span>
      {source && (
        <span className="rounded border border-slate-200 px-1.5 py-0.5 font-medium text-slate-600">
          {source === 'ai' ? 'AI' : 'Rules'}
        </span>
      )}
      {agreement === true && (
        <span className="text-green-800" title="AI and rules give the same category">
          <span aria-hidden="true">✓ </span>agree
        </span>
      )}
      {agreement === false && (
        <span className="text-amber-900" title="AI and rules disagree; check the evidence">
          <span aria-hidden="true">⚠ </span>check
        </span>
      )}
    </span>
  )
}
