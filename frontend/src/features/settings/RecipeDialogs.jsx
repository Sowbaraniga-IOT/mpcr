import { useState } from 'react'
import LogDialog from '../../components/LogDialog.jsx'
import Dropdown from '../../components/Dropdown.jsx'
import { Field } from './ui.jsx'
import { MACHINES } from '../../store/machines.js'
import { MOLDS, PARTS, partName } from '../../store/catalog.js'
import { findRecipe } from '../../store/recipes.js'

const fmtDate = (iso) => (iso ? iso.split('-').reverse().join('.') : '—')
const STATUS = { active: 'sbadge--ok', draft: 'sbadge--warn', archived: 'sbadge--muted', rejected: 'sbadge--accent' }

// Machine + Part No. + Mold picker, used to start a recipe or copy one.
const naturally = new Intl.Collator(undefined, { numeric: true }) // D5-9 before D5-10
const byLabel = (a, b) => naturally.compare(a.label, b.label)
const machineOptions = () => MACHINES.map((m) => ({ value: m.id, label: m.id, hint: m.name })).sort(byLabel)
const moldOptions = () => MOLDS.map((m) => ({ value: m.no, label: m.no, hint: m.description || m.partNo || '' })).sort(byLabel)
const partOptions = () => PARTS.map((p) => ({ value: p.partNo, label: p.partNo, hint: p.partName || '' })).sort(byLabel)

function ComboFields({ combo, onChange }) {
  const set = (key) => (value) => {
    // Picking a mold fills in the part it makes.
    if (key === 'mold') onChange({ ...combo, mold: value, partNo: MOLDS.find((m) => m.no === value)?.partNo ?? combo.partNo })
    else onChange({ ...combo, [key]: value })
  }
  return (
    <div className="scombo">
      <Field label="Machine">
        {(id) => <Dropdown id={id} className="sinput" value={combo.machineId} options={machineOptions()} onChange={set('machineId')} />}
      </Field>
      <Field label="Mold no.">
        {(id) => <Dropdown id={id} className="sinput" value={combo.mold} options={moldOptions()} onChange={set('mold')} />}
      </Field>
      <Field label="Part no.">
        {(id) => <Dropdown id={id} className="sinput" value={combo.partNo} options={partOptions()} onChange={set('partNo')} />}
      </Field>
    </div>
  )
}

function comboNote(combo, sourceId) {
  const target = findRecipe(combo)
  if (!target) return { tone: 'ok', text: 'No recipe for this combination yet: a new recipe (draft v1) is created.' }
  if (target.id === sourceId) return { tone: 'bad', text: 'That is this recipe. Pick another machine, part or mold.' }
  return { tone: 'warn', text: `${target.id} already covers this combination: the values become its next draft version.` }
}

export function NewRecipeDialog({ start, source, onCreate, onClose }) {
  const [combo, setCombo] = useState(start)
  const [from, setFrom] = useState(source ? 'source' : 'defaults')
  const existing = findRecipe(combo)
  return (
    <LogDialog
      title="New recipe"
      submitLabel={existing ? `Open ${existing.id}` : 'Create draft v1'}
      onSubmit={() => {
        onCreate(combo, from)
        return true
      }}
      onClose={onClose}
    >
      <p className="log-dialog__hint">One recipe per Machine + Part No. + Mold. A new recipe starts as draft v1 and needs admin approval.</p>
      <ComboFields combo={combo} onChange={setCombo} />
      <p className="log-dialog__hint">
        Part name: <strong>{partName(combo.partNo) || '—'}</strong>
      </p>
      {existing ? (
        <p className="snotice snotice--warn">{existing.id} already covers this combination. Open it instead.</p>
      ) : (
        <div className="sseg" role="group" aria-label="Start from">
          <button type="button" aria-pressed={from === 'defaults'} onClick={() => setFrom('defaults')}>
            Start from defaults
          </button>
          {source && (
            <button type="button" aria-pressed={from === 'source'} onClick={() => setFrom('source')}>
              Copy {source.id}
            </button>
          )}
        </div>
      )}
    </LogDialog>
  )
}

export function CopyDialog({ recipe, onCopy, onClose }) {
  const [combo, setCombo] = useState({ machineId: recipe.machineId, partNo: recipe.partNo, mold: recipe.mold })
  const note = comboNote(combo, recipe.id)
  return (
    <LogDialog
      title={`Copy ${recipe.id} to…`}
      submitLabel="Copy as draft"
      onSubmit={() => {
        if (note.tone === 'bad') return false
        onCopy(combo)
        return true
      }}
      onClose={onClose}
    >
      <p className="log-dialog__hint">Copies the values on screen to another Machine + Part No. + Mold. Nothing is used until an admin approves it.</p>
      <ComboFields combo={combo} onChange={setCombo} />
      <p className={`snotice snotice--${note.tone}`}>{note.text}</p>
    </LogDialog>
  )
}

export function HistoryDialog({ recipe, viewing, onView, onClose }) {
  return (
    <LogDialog
      title={`History · ${recipe.id} · ${recipe.machineId} · ${recipe.mold}`}
      wide
      onClose={onClose}
      actions={(close) => (
        <button type="button" className="log-dialog__secondary mono" onClick={close}>
          Close
        </button>
      )}
    >
      <div className="stable">
        <table>
          <thead className="mono">
            <tr>
              <th>Version</th>
              <th>Status</th>
              <th>Created</th>
              <th>Approved / decided</th>
              <th>Effective from</th>
              <th>Note</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {[...recipe.versions].reverse().map((v) => (
              <tr key={v.v} className={v.v === viewing ? 'is-selected' : undefined}>
                <td className="mono stable__strong">v{v.v}</td>
                <td>
                  <span className={`sbadge ${STATUS[v.status]}`}>{v.status}</span>
                </td>
                <td>
                  {v.createdBy} · {fmtDate(v.createdAt)}
                </td>
                <td>{v.approvedBy ? `${v.approvedBy} · ${fmtDate(v.approvedAt)}` : '—'}</td>
                <td className="mono">{fmtDate(v.effectiveFrom)}</td>
                <td className="stable__muted">{v.note || '—'}</td>
                <td>
                  <button type="button" className="slink" onClick={() => onView(v.v)}>
                    View →
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </LogDialog>
  )
}

// Cancel + one action that waits for the server; a refusal keeps the dialog open with the reason.
function ServerActions({ close, busy, label, busyLabel, disabled, onRun }) {
  return (
    <>
      <button type="button" className="log-dialog__secondary mono" onClick={close}>
        Cancel
      </button>
      <button type="button" className="log-dialog__primary mono" disabled={busy || disabled} onClick={() => onRun(close)}>
        {busy ? busyLabel : label}
      </button>
    </>
  )
}

function useServerAction(run) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function go(close) {
    setBusy(true)
    setError('')
    try {
      await run()
      close()
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }
  return { busy, error, go }
}

export function EditRecipeDialog({ recipe, onSave, onClose }) {
  const [combo, setCombo] = useState({ machineId: recipe.machineId, partNo: recipe.partNo, mold: recipe.mold })
  const other = findRecipe(combo)
  const clash = other && other.id !== recipe.id
  const same = combo.machineId === recipe.machineId && combo.partNo === recipe.partNo && combo.mold === recipe.mold
  const { busy, error, go } = useServerAction(() => onSave(combo))
  return (
    <LogDialog
      title={`Edit ${recipe.id}`}
      onClose={onClose}
      actions={(close) => <ServerActions close={close} busy={busy} label="Save" busyLabel="Saving…" disabled={clash || same} onRun={go} />}
    >
      <p className="log-dialog__hint">
        Change the Machine + Part No. + Mold this recipe is for. Its versions and values stay as they are; to change values, edit
        the table and save a draft.
      </p>
      <ComboFields combo={combo} onChange={setCombo} />
      <p className="log-dialog__hint">
        Part name: <strong>{partName(combo.partNo) || '—'}</strong>
      </p>
      {clash && <p className="snotice snotice--bad">{other.id} already covers this combination.</p>}
      {error && <p className="snotice snotice--bad">{error}</p>}
    </LogDialog>
  )
}

export function DeleteRecipeDialog({ recipe, onDelete, onClose }) {
  const { busy, error, go } = useServerAction(onDelete)
  const approved = recipe.versions.some((v) => v.status === 'active')
  return (
    <LogDialog
      title={`Delete ${recipe.id}`}
      onClose={onClose}
      actions={(close) => <ServerActions close={close} busy={busy} label="Delete recipe" busyLabel="Deleting…" onRun={go} />}
    >
      <p className="log-dialog__hint">
        Delete <strong>
          {recipe.id} · {recipe.machineId} · {recipe.partNo} · {recipe.mold}
        </strong>{' '}
        with all {recipe.versions.length} version(s)? This can’t be undone.
      </p>
      {approved && (
        <p className="snotice snotice--warn">
          It has an approved version. While {recipe.machineId} runs this part and mold, its parameter sheets (also earlier days)
          show the default standards instead.
        </p>
      )}
      {error && <p className="snotice snotice--bad">{error}</p>}
    </LogDialog>
  )
}

// Batch approval: every draft in the list shown, ticked; untick the ones to leave for later.
// A draft without any standard entered is marked: approving it records readings but checks nothing.
export function BatchApproveDialog({ recipes, onApprove, onClose }) {
  const [picked, setPicked] = useState(() => new Set(recipes.map((r) => r.id)))
  const { busy, error, go } = useServerAction(() => onApprove(recipes.filter((r) => picked.has(r.id))))
  const draftOf = (r) => r.versions.find((v) => v.status === 'draft')
  const filled = (r) => draftOf(r).rows.filter((x) => x.applies && x.check !== 'NA' && x.std != null && x.std !== '').length
  const empty = recipes.filter((r) => picked.has(r.id) && filled(r) === 0).length
  const toggle = (id) =>
    setPicked((s) => {
      const next = new Set(s)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const all = picked.size === recipes.length
  return (
    <LogDialog
      title={`Approve drafts (${picked.size} of ${recipes.length})`}
      onClose={onClose}
      actions={(close) => (
        <ServerActions close={close} busy={busy} disabled={!picked.size} label={`Approve ${picked.size}`} busyLabel="Approving…" onRun={go} />
      )}
    >
      <p className="log-dialog__hint">
        Each ticked draft becomes the active version of its recipe; the version before is archived. Nothing is approved if one of them fails.
      </p>
      <label className="sbatch__all">
        <input type="checkbox" checked={all} onChange={() => setPicked(all ? new Set() : new Set(recipes.map((r) => r.id)))} /> All
      </label>
      <ul className="sbatch">
        {recipes.map((r) => {
          const n = filled(r)
          return (
            <li key={r.id}>
              <label>
                <input type="checkbox" checked={picked.has(r.id)} onChange={() => toggle(r.id)} />
                <span className="mono">
                  {r.id} v{draftOf(r).v} · {r.machineId} · {r.partNo} · {r.mold}
                </span>
                <span className={n ? 'sbatch__ok' : 'sbatch__none'}>{n ? `${n} standards` : 'no standards'}</span>
              </label>
            </li>
          )
        })}
      </ul>
      {empty > 0 && (
        <p className="snotice snotice--warn">
          {empty} ticked draft{empty > 1 ? 's have' : ' has'} no standards entered. Approved, the sheet records the readings but checks nothing, and
          tool changes on those machines are notified.
        </p>
      )}
      {error && <p className="snotice snotice--bad">{error}</p>}
    </LogDialog>
  )
}

// A mold not in the mold master yet: saved there, then picked in the filter.
export function AddMoldDialog({ start, machineId, partNo, onAdd, onClose }) {
  const [mold, setMold] = useState({ no: start, description: '', partNo: partNo || '', onlyHere: false })
  const no = mold.no.trim()
  const error = !no ? 'Enter the mold number.' : MOLDS.some((m) => m.no.toLowerCase() === no.toLowerCase()) ? `Mold ${no} is already in the mold master.` : ''
  const set = (key) => (e) => setMold((m) => ({ ...m, [key]: e.target.type === 'checkbox' ? e.target.checked : e.target.value }))
  return (
    <LogDialog
      title="Add mold"
      submitLabel="Add mold"
      onSubmit={() => {
        if (error) return false
        onAdd({ no, description: mold.description.trim(), cavities: 1, partNo: mold.partNo, machines: mold.onlyHere && machineId ? [machineId] : [] })
        return true
      }}
      onClose={onClose}
    >
      <p className="log-dialog__hint">The mold is added to the mold master (Machine master → molds), where more of its details can be set.</p>
      <div className="scombo">
        <Field label="Mold no.">{(id) => <input id={id} value={mold.no} onChange={set('no')} autoFocus />}</Field>
        <Field label="Description">{(id) => <input id={id} value={mold.description} onChange={set('description')} />}</Field>
        <Field label="Part no. it makes">
          {(id) => (
            <Dropdown
              id={id}
              className="sinput"
              value={mold.partNo}
              options={[{ value: '', label: '— none yet —' }, ...partOptions()]}
              onChange={(partNo) => setMold((m) => ({ ...m, partNo }))}
            />
          )}
        </Field>
      </div>
      {machineId && (
        <label className="log-dialog__hint">
          <input type="checkbox" checked={mold.onlyHere} onChange={set('onlyHere')} /> Runs only on {machineId} (otherwise on any machine)
        </label>
      )}
      {error && no && <p className="snotice snotice--bad">{error}</p>}
    </LogDialog>
  )
}

// A part not in the parts master yet: saved there, then picked in the filter.
export function AddPartDialog({ start, onAdd, onClose }) {
  const [part, setPart] = useState({ partNo: start, partName: '' })
  const no = part.partNo.trim()
  const error = !no ? 'Enter the part number.' : PARTS.some((p) => p.partNo.toLowerCase() === no.toLowerCase()) ? `Part ${no} is already in the parts master.` : ''
  const set = (key) => (e) => setPart((p) => ({ ...p, [key]: e.target.value }))
  return (
    <LogDialog
      title="Add part"
      submitLabel="Add part"
      onSubmit={() => {
        if (error) return false
        onAdd({ partNo: no, partName: part.partName.trim() })
        return true
      }}
      onClose={onClose}
    >
      <p className="log-dialog__hint">The part is added to the parts master. If a mold is picked and makes no part yet, it is set to make this one.</p>
      <div className="scombo">
        <Field label="Part no.">{(id) => <input id={id} value={part.partNo} onChange={set('partNo')} autoFocus />}</Field>
        <Field label="Part name">{(id) => <input id={id} value={part.partName} onChange={set('partName')} />}</Field>
      </div>
      {error && no && <p className="snotice snotice--bad">{error}</p>}
    </LogDialog>
  )
}

export { fmtDate, STATUS }
