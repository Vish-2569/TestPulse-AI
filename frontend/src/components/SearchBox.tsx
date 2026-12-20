import { useEffect, useRef, useState } from 'react'

export const SEARCH_DEBOUNCE_MS = 300

type SearchBoxProps = { id: string; placeholder: string; value: string; onSearch: (value: string) => void }

/** A search input that reports its trimmed value 300 ms after the user stops typing. */
export function SearchBox({ id, placeholder, value, onSearch }: SearchBoxProps) {
  const [text, setText] = useState(value)
  const [synced, setSynced] = useState(value)
  // Follow outside changes to the URL (e.g. "Clear filters") without fighting the user's typing.
  if (value !== synced) {
    setSynced(value)
    setText(value)
  }
  // Only typing restarts the timer; a new onSearch function from a re-render must not.
  const onSearchRef = useRef(onSearch)
  useEffect(() => {
    onSearchRef.current = onSearch
  })
  useEffect(() => {
    if (text.trim() === value) return
    const timer = setTimeout(() => onSearchRef.current(text.trim()), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [text, value])
  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <label htmlFor={id} className="text-xs font-medium text-slate-600">
        Search
      </label>
      <input
        id={id}
        type="search"
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder={placeholder}
        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm"
      />
    </div>
  )
}
