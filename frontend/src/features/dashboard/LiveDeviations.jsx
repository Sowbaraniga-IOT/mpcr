import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { getZoom } from '../../utils/scale.js'

const GAP = 10
const TWO_COLUMNS_FROM = 9 // a longer list is shown in columns, so it fits the screen
const THREE_COLUMNS_FROM = 19
const clockOf = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—')

// The machine's parameters that are outside their limits now, in a panel beside its card.
// It lies over the page (so the card keeps its size) and never catches the mouse.
export default function LiveDeviations({ machine, cardRef, onClose }) {
  const ref = useRef(null)
  const [pos, setPos] = useState(null)
  const alerts = machine.liveAlerts
  const count = alerts.length
  const size = count >= THREE_COLUMNS_FROM ? 'live-pop--3' : count >= TWO_COLUMNS_FROM ? 'live-pop--2' : ''

  useLayoutEffect(() => {
    const card = cardRef.current.getBoundingClientRect()
    const box = ref.current.getBoundingClientRect()
    const { innerWidth: w, innerHeight: h } = window
    const clamp = (v, max) => Math.max(GAP, Math.min(v, max - GAP))
    let left = card.right + GAP
    let top = clamp(card.top, h - box.height)
    if (left + box.width > w - GAP) left = card.left - GAP - box.width
    if (left < GAP) {
      // No room on either side (phone): under the card, or above it
      left = clamp(card.left, w - box.width)
      top = card.bottom + GAP + box.height < h ? card.bottom + GAP : clamp(card.top - GAP - box.height, h - box.height)
    }
    const zoom = getZoom() // rects are in screen pixels, styles in page pixels
    setPos({ left: left / zoom, top: top / zoom })
  }, [cardRef, count])

  // The card moves away under the panel when the page scrolls
  useEffect(() => {
    window.addEventListener('scroll', onClose, true)
    window.addEventListener('resize', onClose)
    return () => {
      window.removeEventListener('scroll', onClose, true)
      window.removeEventListener('resize', onClose)
    }
  }, [onClose])

  return createPortal(
    <div
      ref={ref}
      role="tooltip"
      className={`live-pop ${size}`}
      style={pos ?? { left: 0, top: 0, visibility: 'hidden' }}
    >
      <p className="live-pop__title">
        {machine.name} <span>{machine.id}</span>
      </p>
      <p className="live-pop__sub">Out of limits now · {count}</p>
      <ul>
        {alerts.map((a) => (
          <li key={a.key}>
            <strong>{a.label}</strong> <small>since {clockOf(a.since)}</small>
            <br />
            {a.detail}
          </li>
        ))}
      </ul>
    </div>,
    document.body,
  )
}
