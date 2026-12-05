import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import './Dropdown.css'

const GAP = 4 // between the field and its list
const EDGE = 8 // the list keeps this far from the window edges
const MAX_LIST = 320

// A searchable dropdown that replaces a native <select> for long lists.
// A native list is drawn by the browser: it spills over the page and dialogs and can't be styled.
// This one opens right under its field (or above it when there is no room below), at least
// `minWidth` wide, stays inside the window and scrolls. Its list is position: fixed but rendered
// in place, so inside a modal <dialog> it sits above the backdrop and isn't cut off by the
// dialog's scrolling.
//
// options: [{ value, label, hint? }] — `hint` is shown muted after the label and is searched too.
export default function Dropdown({
  id,
  value,
  options,
  onChange,
  placeholder = 'Select…',
  className = '',
  ariaLabel,
  disabled = false,
  minWidth = 260,
  searchable = options.length > 8,
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [pos, setPos] = useState(null)
  const rootRef = useRef(null)
  const btnRef = useRef(null)
  const listRef = useRef(null)
  const listId = useId()

  const selected = options.find((o) => o.value === value)
  const q = query.trim().toLowerCase()
  const shown = q ? options.filter((o) => `${o.label} ${o.hint ?? ''}`.toLowerCase().includes(q)) : options

  // Place the list against the field, inside the window.
  useLayoutEffect(() => {
    if (!open) return
    function place() {
      const r = btnRef.current.getBoundingClientRect()
      const vw = window.innerWidth
      const vh = window.innerHeight
      const width = Math.min(Math.max(r.width, minWidth), vw - 2 * EDGE)
      const left = Math.min(Math.max(r.left, EDGE), vw - width - EDGE)
      const below = vh - r.bottom - GAP - EDGE
      const above = r.top - GAP - EDGE
      const up = below < 200 && above > below
      setPos({
        left,
        width,
        maxHeight: Math.min(MAX_LIST + (searchable ? 48 : 0), up ? above : below),
        ...(up ? { bottom: vh - r.top + GAP } : { top: r.bottom + GAP }),
      })
    }
    place()
    window.addEventListener('resize', place)
    window.addEventListener('scroll', place, true) // any scrolling parent, the dialog included
    return () => {
      window.removeEventListener('resize', place)
      window.removeEventListener('scroll', place, true)
    }
  }, [open, minWidth, searchable])

  // A click outside closes the list.
  useEffect(() => {
    if (!open) return
    const close = (e) => !rootRef.current.contains(e.target) && setOpen(false)
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [open])

  // Opening starts on the current value.
  useEffect(() => {
    if (open) setActive(Math.max(0, shown.findIndex((o) => o.value === value)))
    else setQuery('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // Keep the highlighted row in view.
  useEffect(() => {
    if (open) listRef.current?.children[active]?.scrollIntoView({ block: 'nearest' })
  }, [open, active])

  function pick(o) {
    onChange(o.value)
    setOpen(false)
    btnRef.current.focus()
  }

  function onKeyDown(e) {
    if (!open) {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key) && e.target === btnRef.current) {
        e.preventDefault()
        setOpen(true)
      }
      return
    }
    if (e.key === 'Escape') {
      e.preventDefault() // closes the list, not the dialog around it
      e.stopPropagation()
      setOpen(false)
      btnRef.current.focus()
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((i) => Math.min(i + 1, shown.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => Math.max(i - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault() // never submits the form around it
      if (shown[active]) pick(shown[active])
    } else if (e.key === 'Tab') {
      setOpen(false)
    }
  }

  const fullText = selected ? [selected.label, selected.hint].filter(Boolean).join(' · ') : ''

  return (
    <div className="dd" ref={rootRef} onKeyDown={onKeyDown}>
      <button
        ref={btnRef}
        id={id}
        type="button"
        className={`dd__btn ${className}`}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title={fullText || undefined}
        disabled={disabled}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="dd__value">
          {selected ? (
            <>
              {selected.label}
              {selected.hint && <span className="dd__hint"> · {selected.hint}</span>}
            </>
          ) : (
            <span className="dd__placeholder">{value ? value : placeholder}</span>
          )}
        </span>
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" className="dd__chev">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>

      {open && pos && (
        <div className={`dd__panel ${pos.bottom != null ? 'is-up' : ''}`} style={pos}>
          {searchable && (
            <input
              type="search"
              className="dd__search mono"
              placeholder="Type to search…"
              aria-label="Search"
              aria-controls={listId}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setActive(0)
              }}
              autoFocus
            />
          )}
          <ul id={listId} ref={listRef} role="listbox" className="dd__list" tabIndex={searchable ? -1 : 0} autoFocus={!searchable}>
            {shown.map((o, i) => (
              <li
                key={o.value}
                role="option"
                aria-selected={o.value === value}
                className={`dd__opt mono ${i === active ? 'is-active' : ''}`}
                title={[o.label, o.hint].filter(Boolean).join(' · ')}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => e.preventDefault()} // keep focus in the search box
                onClick={() => pick(o)}
              >
                <span className="dd__label">{o.label}</span>
                {o.hint && <span className="dd__hint">{o.hint}</span>}
              </li>
            ))}
            {shown.length === 0 && <li className="dd__none mono">No match</li>}
          </ul>
          <div className="dd__count mono">
            {q ? `${shown.length} of ${options.length}` : `${options.length} item${options.length === 1 ? '' : 's'}`}
          </div>
        </div>
      )}
    </div>
  )
}
