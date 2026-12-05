import { allRows, check, formatReading, hourLabel, isNumeric, shiftTabs } from '../../store/parameterLog.js'
import { euromapTitle } from '../../store/euromap77.js'

const STATUS_LABELS = {
  open: 'open',
  rejected: 'rejected',
  awaiting: 'awaiting supervisor',
  supervised: 'awaiting manager',
}

const HOUR_TEXT = {
  due: (m) => (m > 0 ? `Due · ${m} min` : `Late · ${-m} min`),
  missed: () => 'Missed',
  later: () => '—',
}

// `onEdit` is set for a logged hour when the user may edit readings after they were submitted,
// for a missed hour when back-dated entries are allowed (Shift Master rules), and for an hour
// only the machine (OPC UA) has filled, so a person can complete it.
// The machine's tries for an hour it could not fill at once (backend: ParameterLog.auto_tries):
// a missed hour says until when it was tried and why not; an hour got later says when.
function TriesNote({ state, tries, idle }) {
  if (state === 'logged' && idle) {
    const what = idle === 'maint' ? 'maint' : 'idle'
    return (
      <small
        className="plog-table__tries is-got"
        title={`The machine was ${idle === 'maint' ? 'in maintenance (setup)' : 'idle'}: only its settings (variables) were logged, no cycle (event) values. Complete the rest by hand if needed.`}
      >
        {what} · settings only
      </small>
    )
  }
  if (!tries) return null
  const title = `Machine (OPC UA) tried from ${tries.from} to ${tries.until}: ${tries.reason}${tries.gotAt ? `. Got the values at ${tries.gotAt}.` : ''}`
  if (tries.gotAt && state === 'logged')
    return <small className="plog-table__tries is-got" title={title}>late · got {tries.gotAt}</small>
  if (tries.gotAt) return null
  if (state === 'missed')
    return (
      <small className="plog-table__tries" title={title}>
        tried {tries.from}–{tries.until}
        <br />
        {tries.reason}
      </small>
    )
  if (state === 'due')
    return (
      <small className="plog-table__tries" title={title}>
        retrying · {tries.reason}
      </small>
    )
  return null
}

function HourHead({ hour, state, initials, minutesToDue, onEdit, auto, tries, idle }) {
  return (
    <th scope="col" className={`plog-table__hour is-${state}`}>
      {hourLabel(hour)}
      <span>{state === 'logged' ? `✓ ${initials}` : HOUR_TEXT[state](minutesToDue)}</span>
      <TriesNote state={state} tries={tries} idle={idle} />
      {onEdit && (
        <button
          type="button"
          className="plog-table__edit mono"
          onClick={onEdit}
          aria-label={`${state === 'missed' ? 'Add' : auto ? 'Complete' : 'Edit'} the ${hourLabel(hour)} reading`}
        >
          {state === 'missed' ? '+ Add' : auto ? '+ Complete' : '✎ Edit'}
        </button>
      )}
    </th>
  )
}

export default function LogTable({
  sections,
  shift,
  hours,
  deviations,
  hourState,
  valueAt,
  initials,
  minutesToDue,
  onFocusDeviation,
  onEditHour,
  isAutoHour = () => false,
  isAutoValue = () => false,
  machineLimitsAt = () => null,
  machineSetAt = () => null,
  triesAt = () => null,
  isIdleHour = () => false,
}) {
  const span = shiftTabs().find((t) => t.key === shift)?.span
  const total = allRows(sections).length
  const summary = Object.entries(STATUS_LABELS)
    .map(([key, label]) => [deviations.filter((d) => d.status === key).length, label])
    .filter(([n]) => n)
  const columns = 4 + hours.length // parameter, unit, tolerance, standard + the hours
  let rowIndex = 0

  return (
    <div className="plog-table">
      <header className="plog-table__bar mono">
        <h2>
          Parameter sheet · {shift === '24H' ? '24 h' : `Shift ${shift}`} · {span} · All {total} parameters
        </h2>
        {deviations.length > 0 && (
          <p className="plog-table__alert">
            ⚠ {deviations.length} deviation{deviations.length > 1 ? 's' : ''}
            {summary.map(([n, label]) => ` · ${n} ${label}`)}
          </p>
        )}
      </header>

      <div className="plog-table__scroll">
        <table>
          <thead className="mono">
            <tr>
              <th scope="col" className="plog-table__param">
                Parameter
              </th>
              <th scope="col">Unit</th>
              <th scope="col" className="num">
                Tole&shy;rance
              </th>
              <th scope="col" className="num plog-table__std">
                Standard value
              </th>
              {hours.map((h) => (
                <HourHead
                  key={h}
                  hour={h}
                  state={hourState(h)}
                  initials={initials(h)}
                  auto={isAutoHour(h)}
                  tries={triesAt(h)}
                  idle={isIdleHour(h)}
                  minutesToDue={minutesToDue}
                  onEdit={onEditHour?.(h) ? () => onEditHour(h)() : null}
                />
              ))}
            </tr>
          </thead>

          {sections.map((section) => (
            <tbody key={section.title}>
              <tr className="plog-table__section">
                <th scope="colgroup" colSpan={columns} className="mono">
                  <span>{section.title}</span>
                </th>
              </tr>
              {section.rows.map((row) => {
                const index = rowIndex++
                const fixed = (v) => (row.na ? 'NA' : row.free ? '' : (row.text ?? v ?? '—'))
                return (
                  <tr key={row.key} className={row.na ? 'is-na' : undefined}>
                    <th scope="row" className="plog-table__param" title={euromapTitle(row.code)}>
                      {row.label}
                    </th>
                    <td className="plog-table__unit mono">{row.unit}</td>
                    <td className="num mono">{row.na ? 'NA' : row.free ? '' : (row.tolText ?? '—')}</td>
                    <td className="num mono plog-table__std plog-table__set">{fixed(row.std)}</td>
                    {hours.map((h) => {
                      const state = hourState(h)
                      if (state === 'later') return <td key={h} />
                      if (state === 'missed') return <td key={h} className="is-missed" />
                      if (row.na)
                        return (
                          <td key={h} className={`num mono is-${state}`}>
                            NA
                          </td>
                        )
                      if (state === 'due') {
                        return (
                          <td key={h} className="is-due">
                            <span className="plog-table__slot" />
                          </td>
                        )
                      }
                      const value = valueAt(row, h, index)
                      const flag = isNumeric(row) && check(row, value)
                      const dev = flag && deviations.find((d) => d.hour === h && d.key === row.key)
                      const auto = value != null && isAutoValue(row, h)
                      // the machine's own monitor limits (shown only; the parameter master decides deviations)
                      const ml = machineLimitsAt(row, h)
                      const mlText = ml && `${ml.lower ?? '—'} – ${ml.upper ?? '—'}`
                      // temperature rows: the machine's set value before the actual ("set / actual")
                      const set = row.group === 'TEMPERATURE' && value != null ? machineSetAt(row, h) : null
                      const title = [
                        set != null && `Set value ${formatReading(row, set)} / actual value ${formatReading(row, value)}`,
                        auto && 'From the machine (OPC UA)',
                        ml && `Machine monitor limits: ${mlText}`,
                      ]
                        .filter(Boolean)
                        .join('\n')
                      return (
                        <td key={h} className={`num mono${auto ? ' is-auto' : ''}${set != null ? ' has-set' : ''}`} title={title || undefined}>
                          {set != null && (
                            <>
                              <span className="plog-table__setv">{formatReading(row, set)}</span>
                              <span className="plog-table__slash">/</span>
                            </>
                          )}
                          {flag ? (
                            <button
                              type="button"
                              className={`plog-table__flag is-${row.zeroTol ? 'changed' : 'limit'}`}
                              onClick={() => dev && onFocusDeviation(dev.id)}
                              title={dev ? 'Show this deviation' : undefined}
                            >
                              {formatReading(row, value)} {flag}
                            </button>
                          ) : (
                            formatReading(row, value)
                          )}
                          {ml && <span className="plog-table__mlim">M {mlText}</span>}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          ))}
        </table>
      </div>
    </div>
  )
}
