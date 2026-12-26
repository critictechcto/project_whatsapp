import { Search, X } from 'lucide-react'
import { useId, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { cn } from '../../../lib/cn'
import { resultLabel, searchHelp } from '../search'
import { helpNavigation } from './context'

type SearchBoxProps = {
  /** `large` on the help home page, `compact` in the header. */
  size?: 'large' | 'compact'
  autoFocus?: boolean
  className?: string
}

/**
 * Instant search over the help guides, in the browser (search.ts). A combobox: type to see results,
 * Up and Down to move through them, Enter to open one (the first when none is chosen), Escape to close
 * the list, then to clear the box. Results are links, so a click or a middle-click opens them as usual.
 * Renders with an empty box, so the prerendered markup and the first client render match.
 */
export function SearchBox({ size = 'compact', autoFocus = false, className }: SearchBoxProps) {
  const id = useId()
  const inputId = `${id}-input`
  const listId = `${id}-results`
  const hintId = `${id}-hint`
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const inputRef = useRef<HTMLInputElement>(null)

  const results = useMemo(() => searchHelp(query), [query])
  const hasQuery = query.trim().length > 0
  const showList = open && hasQuery
  const optionId = (index: number) => `${id}-result-${index}`

  const onChange = (value: string) => {
    setQuery(value)
    setActive(-1)
    setOpen(true)
  }

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    switch (event.key) {
      case 'ArrowDown':
        if (!hasQuery || results.length === 0) return
        event.preventDefault()
        setOpen(true)
        setActive((current) => (current + 1) % results.length)
        return
      case 'ArrowUp':
        if (!hasQuery || results.length === 0) return
        event.preventDefault()
        setOpen(true)
        setActive((current) => (current <= 0 ? results.length - 1 : current - 1))
        return
      case 'Enter': {
        const target = results[active] ?? (showList ? results[0] : undefined)
        if (!target) return
        event.preventDefault()
        helpNavigation.go(target.href)
        return
      }
      case 'Escape':
        if (showList) {
          // Handled here: a surrounding panel must not close on the same key press.
          event.stopPropagation()
          setOpen(false)
          setActive(-1)
        } else if (query) {
          event.stopPropagation()
          setQuery('')
        }
        return
    }
  }

  const large = size === 'large'
  const status = !hasQuery
    ? ''
    : results.length === 0
      ? 'No guides found'
      : `${results.length} ${results.length === 1 ? 'guide' : 'guides'} found`

  return (
    <div className={className}>
      <div className="relative">
        <label htmlFor={inputId} className="sr-only">
          Search the help centre
        </label>
        <Search
          aria-hidden="true"
          className={cn('pointer-events-none absolute top-1/2 -translate-y-1/2 text-muted', large ? 'left-4 size-5' : 'left-3 size-4')}
        />
        <input
          ref={inputRef}
          id={inputId}
          type="text"
          role="combobox"
          aria-expanded={showList && results.length > 0}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={showList && active >= 0 ? optionId(active) : undefined}
          autoComplete="off"
          autoCorrect="off"
          spellCheck={false}
          enterKeyHint="search"
          // The phone search panel opens on request and moves the focus here; never on page load.
          autoFocus={autoFocus}
          placeholder="Search the guides"
          aria-describedby={large ? hintId : undefined}
          value={query}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={onKeyDown}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          className={cn(
            'w-full rounded-md border border-line bg-card text-ink placeholder:text-muted/80',
            'hover:border-ink/30 focus:border-accent focus:outline-none focus-visible:outline-2 focus-visible:outline-offset-0 focus-visible:outline-accent',
            large ? 'h-14 pl-12 pr-12 text-[16px] md:text-[17px]' : 'h-11 pl-9 pr-10 text-[16px] lg:h-10 lg:text-[14.5px]',
          )}
        />
        {query && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setQuery('')
              setActive(-1)
              inputRef.current?.focus()
            }}
            className={cn(
              'absolute top-1/2 grid -translate-y-1/2 place-items-center rounded-md text-muted hover:bg-ink/5 hover:text-ink',
              large ? 'right-1.5 size-11' : 'right-0.5 size-10',
            )}
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        )}

        <div
          id={listId}
          role="listbox"
          aria-label="Search results"
          hidden={!showList || results.length === 0}
          // Keeps the focus in the box while a result is clicked, so the list doesn't close first.
          onMouseDown={(event) => event.preventDefault()}
          className={cn(
            'absolute inset-x-0 top-full z-40 mt-1.5 max-h-[min(26rem,70dvh)] overflow-y-auto rounded-md border border-line bg-card py-1.5',
            'shadow-[0_18px_40px_-24px_rgb(16_39_31/0.45)]',
          )}
        >
          {results.map((result, index) => (
            <a
              key={result.href}
              id={optionId(index)}
              role="option"
              aria-selected={index === active}
              tabIndex={-1}
              href={result.href}
              onMouseMove={() => setActive(index)}
              className={cn(
                'block border-l-[3px] px-4 py-2.5 touch:min-h-11',
                // The chosen result gets a bar as well as a tint, so colour is not the only sign.
                index === active ? 'border-accent bg-accent-soft/70' : 'border-transparent hover:bg-paper-2',
              )}
            >
              <span className="block text-[15px] font-medium leading-snug text-ink">{resultLabel(result)}</span>
              <span className="mt-0.5 block text-[13px] leading-snug text-muted">{result.context}</span>
            </a>
          ))}
        </div>
        {/* Outside the listbox, which may hold only options. */}
        {showList && results.length === 0 && (
          <p className="absolute inset-x-0 top-full z-40 mt-1.5 rounded-md border border-line bg-card px-4 py-3 text-[14.5px] leading-snug text-muted shadow-[0_18px_40px_-24px_rgb(16_39_31/0.45)]">
            No guides match “{query.trim()}”. Try a shorter or simpler word, or contact us below.
          </p>
        )}
      </div>
      {large && (
        <p id={hintId} className="mt-2.5 text-[14px] text-muted">
          Try “OTP”, “card” or “forgot password”.
        </p>
      )}
      <p role="status" className="sr-only">
        {showList ? status : ''}
      </p>
    </div>
  )
}
