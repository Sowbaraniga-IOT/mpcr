import { useEffect, useState } from 'react'
import { loadAudit } from '../../store/store.js'
import { isoDate } from '../../api/client.js'

const AREAS = ['All', 'Shift master', 'Machine master', 'Parameter master', 'Mold changed', 'User management', 'Deviation', 'Parameter log']

// Tool changes the machines report. Older entries were filed under "Machine".
const isMoldChange = (e) => e.area === 'Mold changed' || (e.area === 'Machine' && /tool changed/i.test(e.text))
const inArea = (e, area) => area === 'All' || (area === 'Mold changed' ? isMoldChange(e) : e.area === area)

function when(iso) {
  const d = new Date(iso)
  const pad = (n) => String(n).padStart(2, '0')
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

// Every settings change, newest first (the server keeps them all; the last 2,000 are shown).
export default function AuditTrail() {
  const [area, setArea] = useState('All')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [all, setAll] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let live = true
    setAll(null)
    setError('')
    loadAudit(2000, { from, to })
      .then((list) => live && setAll(list))
      .catch((err) => live && setError(err.message))
    return () => {
      live = false
    }
  }, [from, to])
  const today = isoDate(new Date())
  const entries = (all ?? []).filter((e) => inArea(e, area))
  return (
    <div className="spage spage--wide">
      <div className="spage__main">
        <header className="shead">
          <div>
            <h1>Audit Trail</h1>
            <p>{error ? `Couldn’t load the audit trail: ${error}` : all ? 'Who changed which setting, and when. Newest first.' : 'Loading…'}</p>
          </div>
          <div className="audit-filters">
            <label>
              <span className="mono">From</span>
              <input type="date" className="sinput mono" value={from} max={to || today} onChange={(e) => setFrom(e.target.value)} />
            </label>
            <label>
              <span className="mono">To</span>
              <input type="date" className="sinput mono" value={to} min={from || undefined} max={today} onChange={(e) => setTo(e.target.value)} />
            </label>
            {(from || to) && (
              <button type="button" className="sbtn" onClick={() => (setFrom(''), setTo(''))}>
                Clear dates
              </button>
            )}
            <label>
              <span className="mono">Area</span>
              <select className="sinput mono" style={{ width: 220 }} value={area} onChange={(e) => setArea(e.target.value)} aria-label="Area">
                {AREAS.map((a) => (
                  <option key={a}>{a}</option>
                ))}
              </select>
            </label>
          </div>
        </header>
        <div className="stable stable--tall">
          <table>
            <thead className="mono">
              <tr>
                <th>When</th>
                <th>Who</th>
                <th>Area</th>
                <th>Change</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={i}>
                  <td className="mono">{when(e.at)}</td>
                  <td>
                    {e.by} <span className="stable__muted">· {e.role}</span>
                  </td>
                  <td>{isMoldChange(e) ? 'Mold changed' : e.area}</td>
                  <td style={{ whiteSpace: 'normal' }}>{e.text}</td>
                </tr>
              ))}
              {entries.length === 0 && (
                <tr>
                  <td colSpan={4} className="stable__muted">
                    {from || to ? 'No changes in the chosen dates.' : 'No changes recorded yet.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
