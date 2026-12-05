import { useEffect, useId, useRef, useState } from 'react'
import { ReadOnlyNote, Toggle } from './ui.jsx'
import ImportDialog from './ImportDialog.jsx'
import {
  AddMoldDialog,
  AddPartDialog,
  BatchApproveDialog,
  CopyDialog,
  DeleteRecipeDialog,
  EditRecipeDialog,
  HistoryDialog,
  NewRecipeDialog,
  STATUS,
  fmtDate,
} from './RecipeDialogs.jsx'
import { TEMPLATE_URL, readWorkbook } from './excel.js'
import { MACHINES } from '../../store/machines.js'
import { MOLDS, PARTS, partName, upsertMolds, upsertParts } from '../../store/catalog.js'
import { CHECK_TYPES, GROUPS, SERIES, countsOf, defOf } from '../../store/parameters.js'
import {
  RECIPES,
  activeVersion,
  applyStandardsImport,
  approveDraft,
  approveDrafts,
  reloadRecipes,
  copyRows,
  createRecipe,
  defaultRowOf,
  isBlank,
  defaultRows,
  deleteRecipe,
  draftVersion,
  findRecipe,
  latestVersion,
  moveRecipe,
  planStandardsImport,
  recipeById,
  resizeRows,
  rejectDraft,
  sameRows,
  saveDraft,
  withStandard,
} from '../../store/recipes.js'
import { logChange } from '../../store/store.js'
import { euromapNode, euromapShort, euromapTitle } from '../../store/euromap77.js'

const naturally = new Intl.Collator(undefined, { numeric: true }) // J10-9 before J10-10
const runsOn = (mold, machineId) => !mold.machines?.length || mold.machines.includes(machineId) // no list = any machine

// A filter dropdown whose list opens inside the page, under its button and no wider than it
// (a native <select> list is drawn by the browser and spills over the page border).
// With `onAdd`, the list ends in "+ Add …" (prefilled with what was searched for) to create a
// value that isn't in the master yet.
function FilterSelect({ label, value, options, onChange, labelOf = (o) => o, dimmed = () => false, onAdd, addLabel }) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const ref = useRef(null)
  const listId = useId()

  useEffect(() => {
    if (!open) return
    function close(e) {
      if (e.type === 'keydown' ? e.key === 'Escape' : !ref.current.contains(e.target)) setOpen(false)
    }
    document.addEventListener('mousedown', close)
    document.addEventListener('keydown', close)
    return () => {
      document.removeEventListener('mousedown', close)
      document.removeEventListener('keydown', close)
    }
  }, [open])

  const pick = (v) => {
    onChange(v)
    setOpen(false)
    setQuery('')
  }
  const q = query.trim().toLowerCase()
  const shown = options.filter((o) => !q || String(labelOf(o)).toLowerCase().includes(q))

  return (
    <div className="sfilter" ref={ref}>
      <button
        type="button"
        className="sinput mono sfilter__btn"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="sfilter__value">{value === 'all' ? label : value}</span>
        <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" className="icon">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {open && (
        <div id={listId} className="sfilter__panel">
          {(options.length > 8 || onAdd) && (
            <input
              type="search"
              className="sfilter__search mono"
              placeholder={`Search ${label.toLowerCase()}…`}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              autoFocus
            />
          )}
          <ul role="listbox" aria-label={label} className="sfilter__list">
            {[['all', `All (${options.length})`], ...shown.map((o) => [o, labelOf(o)])].map(([v, text]) => (
              <li key={v} role="option" aria-selected={value === v}>
                <button type="button" className={`mono ${v !== 'all' && dimmed(v) ? 'is-dim' : ''}`} onClick={() => pick(v)}>
                  {text}
                </button>
              </li>
            ))}
            {shown.length === 0 && <li className="sfilter__none mono">No match</li>}
          </ul>
          {onAdd && !options.some((o) => String(o).toLowerCase() === q) && (
            <button
              type="button"
              className="sfilter__add mono"
              onClick={() => {
                setOpen(false)
                setQuery('')
                onAdd(query.trim())
              }}
            >
              + {addLabel}
              {query.trim() && ` “${query.trim()}”`}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

const num = (text) => (text === '' || text == null ? null : Number(text))

// What a row turns into when its check type changes.
function withCheck(row, check) {
  if (check === row.check) return row
  if (check === 'NA') return { ...row, check, applies: false }
  const base = row.check === 'NA' || row.check === 'TEXT' || check === 'TEXT' ? defaultRowOf(row.code) : row
  if (check === 'TEXT') return { ...row, check, lower: null, std: null, upper: null, applies: true }
  const std = typeof base.std === 'number' ? base.std : null
  if (std == null) return { ...row, check, lower: null, std: null, upper: null, applies: true } // no standard yet
  if (check === 'EXACT') return { ...row, check, lower: std, std, upper: std, applies: true }
  if (check === 'MAX ONLY') return { ...row, check, lower: null, std, upper: base.upper ?? std, applies: true }
  if (check === 'MIN ONLY') return { ...row, check, lower: base.lower ?? std, std, upper: null, applies: true }
  return { ...row, check, lower: base.lower ?? std, std, upper: base.upper ?? std, applies: true }
}

// Problems that stop a save: limits that don't hold their standard, empty values.
function rowError(r) {
  if (!r.applies || r.check === 'NA') return null
  if (isBlank(r.std)) return null // no standard: the reading is shown, not checked
  if (r.check === 'TEXT') return null
  if (r.check !== 'MAX ONLY' && (r.lower == null || Number.isNaN(r.lower))) return 'Lower limit is required'
  if (r.check !== 'MIN ONLY' && (r.upper == null || Number.isNaN(r.upper))) return 'Upper limit is required'
  if (r.lower != null && r.lower > r.std) return 'Lower limit is above the standard'
  if (r.upper != null && r.upper < r.std) return 'Upper limit is below the standard'
  return null
}

// "55 ± 10 → 45 / 65"
function toleranceHint(r) {
  if (isBlank(r.std)) return 'no standard: the sheet shows the reading and does not check it'
  if (r.check === 'EXACT') return `exact: any change from ${r.std} is a deviation`
  if (r.check === 'MAX ONLY') return `max only: up to ${r.upper}`
  if (r.check === 'MIN ONLY') return `min only: down to ${r.lower}`
  if (r.check === 'RANGE') {
    const up = +(r.upper - r.std).toFixed(4)
    const down = +(r.std - r.lower).toFixed(4)
    return up === down ? `tolerance auto-fills limits (${r.std} ± ${up} → ${r.lower} / ${r.upper})` : `limits ${r.lower} / ${r.upper}`
  }
  return ''
}

const versionToView = (recipe) => (draftVersion(recipe) ?? activeVersion(recipe) ?? latestVersion(recipe)).v

// How many zones and profile stages this recipe has. Changing a number adds or removes
// the numbered rows in the table below; new stages start from the default standards.
function StageCounts({ rows, saved, editable, onChange }) {
  const counts = countsOf(rows)
  const before = countsOf(saved)
  return (
    <section className="sbox sstages">
      <h2 className="sbox__title mono">Zones &amp; stages</h2>
      <div className="sstages__grid">
        {SERIES.map((s) => (
          <label key={s.key} className={`sstages__item ${counts[s.key] !== before[s.key] ? 'is-changed' : ''}`}>
            <span>{s.label}</span>
            {editable ? (
              <input
                className="sinput mono"
                type="number"
                min="1"
                max={s.max}
                value={counts[s.key]}
                onChange={(e) => {
                  const n = Math.round(Number(e.target.value))
                  if (n >= 1 && n <= s.max) onChange({ ...counts, [s.key]: n })
                }}
              />
            ) : (
              <strong className="mono">{counts[s.key]}</strong>
            )}
          </label>
        ))}
      </div>
    </section>
  )
}

// Machine → part → mold → recipe, for the recipes around the selected one.
function MatchDiagram({ recipe }) {
  const related = RECIPES.filter((r) => r.machineId === recipe.machineId || r.partNo === recipe.partNo)
    .sort((a, b) => a.machineId.localeCompare(b.machineId) || a.partNo.localeCompare(b.partNo) || a.mold.localeCompare(b.mold))
    .slice(0, 6)
  return (
    <section className="sbox smatch">
      <h2 className="sbox__title mono">How standards are matched</h2>
      <div className="smatch__rows">
        {related.map((r, i) => {
          const prev = related[i - 1]
          const sameMachine = prev?.machineId === r.machineId
          const samePart = sameMachine && prev?.partNo === r.partNo
          return (
            <div key={r.id} className="smatch__row mono">
              <span className={sameMachine ? 'is-cont' : ''}>{sameMachine ? '' : r.machineId}</span>
              <span className={samePart ? 'is-cont' : ''}>{samePart ? '' : r.partNo}</span>
              <span>{r.mold}</span>
              <span className={`smatch__recipe ${r.id === recipe.id ? 'is-current' : ''}`}>{r.id}</span>
            </div>
          )
        })}
      </div>
      <p className="mono smatch__legend">Machine → Part no. → Mold → Recipe</p>
      <p className="smatch__text">
        Same machine + same part + other mold = other recipe. Parameter Log, Report and alerts read limits only from here.
      </p>
    </section>
  )
}

// With no recipe left (all deleted, or none yet) there is nothing to open: offer to start one.
export default function ParameterMaster(props) {
  const [, setVersion] = useState(0)
  const refresh = () => setVersion((v) => v + 1)
  useEffect(() => {
    reloadRecipes().then(refresh, () => {}) // the list as it is now, not as it was at sign-in
  }, [])
  if (!RECIPES.length) return <NoRecipes {...props} onCreated={refresh} />
  return <RecipeEditor {...props} onEmpty={refresh} />
}

function NoRecipes({ user, canEdit, onCreated }) {
  const [creating, setCreating] = useState(false)
  const machine = MACHINES[0]
  const mold = MOLDS[0]
  return (
    <div className="spage spage--wide">
      <div className="spage__main">
        <header className="shead">
          <div>
            <h1>Parameter Master</h1>
            <p>The only source of standard values. One recipe per Machine + Part No. + Mold.</p>
          </div>
          {canEdit && machine && mold && (
            <div className="shead__actions">
              <button type="button" className="sbtn sbtn--primary" onClick={() => setCreating(true)}>
                + New recipe
              </button>
            </div>
          )}
        </header>
        <p className="stable__muted">No recipes yet. Every machine is checked against the default standards.</p>
      </div>
      {creating && (
        <NewRecipeDialog
          start={{ machineId: machine.id, partNo: mold.partNo ?? PARTS[0]?.partNo ?? '', mold: mold.no }}
          onCreate={(combo) => {
            const created = createRecipe(combo, defaultRows(MACHINES.find((m) => m.id === combo.machineId)), user, 'Started from defaults')
            logChange(user, 'Parameter master', `Created ${created.id} for ${combo.machineId} · ${combo.partNo} · ${combo.mold} (draft v1)`)
            onCreated()
          }}
          onClose={() => setCreating(false)}
        />
      )}
    </div>
  )
}

function RecipeEditor({ user, canEdit, recipeId, onChange, onEmpty }) {
  const [, setVersion] = useState(0)
  const refresh = () => setVersion((v) => v + 1)
  const isAdmin = user.role === 'Admin'
  const [filters, setFilters] = useState({ machine: 'all', part: 'all', mold: 'all' })
  const [selectedId, setSelectedId] = useState(() => recipeById(recipeId)?.id ?? RECIPES[0].id)
  const recipe = recipeById(selectedId)
  const [viewing, setViewing] = useState(() => versionToView(recipe))
  const version = recipe.versions.find((v) => v.v === viewing) ?? latestVersion(recipe)
  const [rows, setRows] = useState(() => structuredClone(version.rows))
  const [editingCode, setEditingCode] = useState(null)
  const [dialog, setDialog] = useState(null) // 'new' | 'copy' | 'history' | 'edit' | 'delete' | 'batch'
  const [adding, setAdding] = useState(null) // { kind: 'mold' | 'part', text }
  const [importing, setImporting] = useState(null)
  const [message, setMessage] = useState(null) // { tone, text }
  const fileInput = useRef(null)

  const editable = canEdit && (version.status === 'active' || version.status === 'draft')
  const dirty = !sameRows(rows, version.rows)
  const errors = Object.fromEntries(rows.map((r) => [r.code, rowError(r)]).filter(([, e]) => e))
  const draft = draftVersion(recipe)
  const active = activeVersion(recipe)
  const nextV = draft ? draft.v : latestVersion(recipe).v + 1
  const machine = MACHINES.find((m) => m.id === recipe.machineId)
  const inUse = machine && machine.partNo === recipe.partNo && machine.mold === recipe.mold

  // Changes since the last save are lost when switching recipe or version.
  function open(id, v) {
    const r = recipeById(id)
    const nextVersion = v ?? versionToView(r)
    setSelectedId(id)
    setViewing(nextVersion)
    setRows(structuredClone(r.versions.find((x) => x.v === nextVersion).rows))
    setEditingCode(null)
    setMessage(null)
  }

  function confirmLeave() {
    return !dirty || window.confirm('Discard the changes you have not saved?')
  }

  function updateRow(code, change) {
    setRows((list) => list.map((r) => (r.code === code ? change(r) : r)))
    setEditingCode(code)
  }

  function handleSave() {
    if (Object.keys(errors).length) {
      setMessage({ tone: 'bad', text: `Fix ${Object.keys(errors).length} parameter${Object.keys(errors).length > 1 ? 's' : ''} first (marked in red).` })
      return
    }
    const oldCounts = countsOf(version.rows)
    const newCounts = countsOf(rows)
    const changed = [
      ...SERIES.filter((s) => oldCounts[s.key] !== newCounts[s.key]).map((s) => `${s.label} ${oldCounts[s.key]} → ${newCounts[s.key]}`),
      ...rows
        .filter((r) => {
          const old = version.rows.find((x) => x.code === r.code)
          return old && JSON.stringify(r) !== JSON.stringify(old)
        })
        .map((r) => defOf(r.code).label),
    ]
    const saved = saveDraft(recipe, structuredClone(rows), user, `Changed: ${changed.join(', ')}`)
    logChange(user, 'Parameter master', `${recipe.id} v${saved.v} draft saved (${changed.join(', ')})`)
    open(recipe.id, saved.v)
    setMessage({ tone: 'warn', text: `Saved as v${saved.v} draft. ${isAdmin ? 'Approve it to make it active.' : 'An admin has to approve it before it is used.'}` })
    onChange()
  }

  function handleApprove() {
    approveDraft(recipe, user)
    logChange(user, 'Parameter master', `${recipe.id} v${draft.v} approved and active`)
    open(recipe.id, draft.v)
    setMessage({ tone: 'ok', text: `v${draft.v} is now active. Parameter log and report use it from now on.` })
    onChange()
  }

  function handleReject() {
    const note = window.prompt(`Why is ${recipe.id} v${draft.v} rejected?`, '')
    if (note == null) return
    rejectDraft(recipe, user, note.trim() || 'Rejected by admin')
    logChange(user, 'Parameter master', `${recipe.id} v${draft.v} rejected${note.trim() ? `: ${note.trim()}` : ''}`)
    open(recipe.id)
    setMessage({ tone: 'bad', text: `v${draft.v} rejected.` })
  }

  function handleCreate(combo, from) {
    const existing = findRecipe(combo)
    if (existing) return open(existing.id)
    const base = from === 'source' ? rows : defaultRows(MACHINES.find((m) => m.id === combo.machineId))
    const created = createRecipe(combo, structuredClone(base), user, from === 'source' ? `Copied from ${recipe.id}` : 'Started from defaults')
    logChange(user, 'Parameter master', `Created ${created.id} for ${combo.machineId} · ${combo.partNo} · ${combo.mold} (draft v1)`)
    setFilters({ machine: 'all', part: 'all', mold: 'all' })
    open(created.id)
    setMessage({ tone: 'warn', text: `${created.id} created as draft v1.` })
  }

  // "+ New recipe" starts at the machine picked in the filter (else the open recipe's machine),
  // with that machine's current mold and part when it has them.
  // A mold and part picked in the filters are used as they are.
  function newRecipeStart() {
    const id = filters.machine !== 'all' ? filters.machine : recipe.machineId
    const pickedMold = filters.mold !== 'all' ? MOLDS.find((x) => x.no === filters.mold) : null
    const pickedPart = filters.part !== 'all' ? filters.part : null
    if (id === recipe.machineId && !pickedMold && !pickedPart) {
      return { machineId: id, partNo: recipe.partNo, mold: MOLDS.find((m) => !findRecipe({ ...recipe, mold: m.no }))?.no ?? recipe.mold }
    }
    const m = MACHINES.find((x) => x.id === id)
    const mold = pickedMold ?? MOLDS.find((x) => x.no === m?.mold) ?? MOLDS.find((x) => runsOn(x, id)) ?? MOLDS[0]
    return { machineId: id, partNo: pickedPart || mold?.partNo || m?.partNo || PARTS[0]?.partNo || '', mold: mold?.no ?? '' }
  }

  // "+ Add mold / part" in the filters: saved to the mold / part master, then picked.
  function handleAddMold(mold) {
    upsertMolds([mold])
    logChange(user, 'Parameter master', `Added mold ${mold.no}${mold.partNo ? ` (part ${mold.partNo})` : ''}`)
    setFilters((f) => ({ ...f, mold: mold.no, part: 'all' }))
    setMessage({ tone: 'ok', text: `Mold ${mold.no} added to the mold master.` })
  }

  function handleAddPart(part) {
    upsertParts([part])
    const mold = filters.mold !== 'all' ? MOLDS.find((x) => x.no === filters.mold) : null
    if (mold && !mold.partNo) upsertMolds([{ ...mold, partNo: part.partNo }]) // the picked mold makes this part
    logChange(user, 'Parameter master', `Added part ${part.partNo}${part.partName ? ` · ${part.partName}` : ''}`)
    setFilters((f) => ({ ...f, part: part.partNo }))
    setMessage({ tone: 'ok', text: `Part ${part.partNo} added to the parts master.` })
  }

  // A recipe with an approved version is changed or deleted by an admin only (the server checks too).
  const canManage = canEdit && (!active || isAdmin)

  async function handleMove(combo) {
    const before = `${recipe.machineId} · ${recipe.partNo} · ${recipe.mold}`
    await moveRecipe(recipe, combo)
    logChange(user, 'Parameter master', `Recipe ${recipe.id}: ${before} → ${combo.machineId} · ${combo.partNo} · ${combo.mold}`)
    setFilters({ machine: 'all', part: 'all', mold: 'all' })
    setMessage({ tone: 'ok', text: `${recipe.id} is now for ${combo.machineId} · ${combo.partNo} · ${combo.mold}.` })
    onChange?.()
  }

  // Batch approval of the drafts in the list shown (the filters pick which).
  async function handleBatchApprove(picked) {
    const { approved, skipped } = await approveDrafts(picked)
    setDialog(null)
    open(selectedId)
    const done = approved.length ? `${approved.length} recipe${approved.length > 1 ? 's' : ''} approved: ${approved.join(', ')}. They are active now.` : 'Nothing to approve.'
    const already = skipped.length ? ` Already approved before (no draft any more): ${skipped.join(', ')}.` : ''
    setMessage({ tone: 'ok', text: done + already })
    onChange?.()
  }

  async function openBatch() {
    if (!confirmLeave()) return
    try {
      await reloadRecipes() // drafts approved meanwhile drop out of the list
    } catch {
      /* offline: the list as loaded */
    }
    setVersion((v) => v + 1)
    setDialog('batch')
  }

  async function handleDelete() {
    const gone = recipe
    await deleteRecipe(gone)
    logChange(user, 'Parameter master', `Deleted recipe ${gone.id} (${gone.machineId} · ${gone.partNo} · ${gone.mold})`)
    setDialog(null)
    if (!RECIPES.length) return onEmpty()
    open(RECIPES[0].id)
    setMessage({ tone: 'ok', text: `${gone.id} deleted.` })
    onChange?.()
  }

  function handleCopy(combo) {
    const target = copyRows(structuredClone(rows), combo, user, `Copied from ${recipe.id} v${version.v}`)
    logChange(user, 'Parameter master', `Copied ${recipe.id} v${version.v} → ${target.id} (${combo.machineId} · ${combo.partNo} · ${combo.mold}) as draft`)
    setFilters({ machine: 'all', part: 'all', mold: 'all' })
    open(target.id)
    setMessage({ tone: 'warn', text: `Copied to ${target.id} as draft v${draftVersion(target).v}.` })
  }

  async function handleFile(file) {
    setMessage(null)
    try {
      const sheets = await readWorkbook(file)
      if (!sheets.Parameter_Standards) throw new Error('No sheet called "Parameter_Standards". Use the R-MPCR template.')
      const { groups, errors: problems } = planStandardsImport(sheets.Parameter_Standards, MACHINES.map((m) => m.id))
      setImporting({ fileName: file.name, groups, errors: problems, sheets })
    } catch (err) {
      setMessage({ tone: 'bad', text: err.message })
    }
  }

  function applyImport() {
    const { groups, sheets, fileName } = importing
    // Molds and parts from the same workbook keep the dropdowns in step.
    const moldRows = (sheets.Molds ?? []).slice(1).filter((r) => r[0])
    upsertMolds(moldRows.map((r) => ({ no: String(r[0]), description: r[1] ?? '', cavities: Number(r[2]) || 1, partNo: String(r[3] ?? ''), machines: String(r[4] ?? '').split(',').map((s) => s.trim()).filter(Boolean), life: Number(r[5]) || null })))
    const partRows = (sheets.Parts ?? []).slice(1).filter((r) => r[0])
    upsertParts(partRows.map((r) => ({ partNo: String(r[0]), partName: r[1] ?? '', material: r[2] ?? '', customer: r[3] ?? '' })))
    for (const g of groups) if (g.partName && !PARTS.some((p) => p.partNo === g.combo.partNo)) upsertParts([{ partNo: g.combo.partNo, partName: g.partName }])
    applyStandardsImport(groups, user)
    const changed = groups.filter((g) => g.action !== 'unchanged')
    logChange(user, 'Parameter master', `Excel upload ${fileName}: ${changed.length} recipe(s) saved as draft for approval`)
    open(recipe.id)
    setMessage({ tone: 'warn', text: `${changed.length} recipe${changed.length === 1 ? '' : 's'} uploaded as draft${changed.length === 1 ? '' : 's'}. An admin approves each before it is used.` })
    refresh()
  }

  const list = RECIPES.filter(
    (r) =>
      (filters.machine === 'all' || r.machineId === filters.machine) &&
      (filters.part === 'all' || r.partNo === filters.part) &&
      (filters.mold === 'all' || r.mold === filters.mold),
  )
  const withRecipe = new Set(RECIPES.map((r) => r.machineId))
  const listDrafts = list.filter((r) => draftVersion(r))
  // Machine → Mold → Part, any combination: a machine runs many molds and parts, and a mold or
  // part runs on many machines. Every list holds its whole master; the values that go with the
  // choices to the left (set up for that machine, made by that mold, or in one of its recipes)
  // come first, the rest follow marked "other". Values without a recipe there are greyed.
  const pickedMachineRow = MACHINES.find((m) => m.id === filters.machine)
  const pickedMold = MOLDS.find((x) => x.no === filters.mold)
  const byMachine = RECIPES.filter((r) => filters.machine === 'all' || r.machineId === filters.machine)
  const byMold = byMachine.filter((r) => filters.mold === 'all' || r.mold === filters.mold)
  const moldsWithRecipe = new Set(byMachine.map((r) => r.mold))
  const partsWithRecipe = new Set(byMold.map((r) => r.partNo))
  const linkedMolds = new Set(
    filters.machine === 'all'
      ? MOLDS.map((x) => x.no)
      : [...MOLDS.filter((x) => runsOn(x, filters.machine)).map((x) => x.no), ...moldsWithRecipe, pickedMachineRow?.mold].filter(Boolean),
  )
  const linkedParts = new Set(
    filters.machine === 'all' && filters.mold === 'all'
      ? PARTS.map((p) => p.partNo)
      : [
          ...partsWithRecipe,
          ...(pickedMold ? [pickedMold.partNo] : MOLDS.filter((x) => linkedMolds.has(x.no)).map((x) => x.partNo)),
          filters.mold === 'all' && pickedMachineRow?.partNo,
        ].filter(Boolean),
  )
  const ordered = (all, linked) =>
    [...new Set([...all, ...linked])].sort((a, b) => linked.has(b) - linked.has(a) || naturally.compare(a, b))
  const moldOptions = ordered(MOLDS.map((x) => x.no), linkedMolds)
  const partOptions = ordered(PARTS.map((p) => p.partNo), linkedParts)
  // What the picked machine runs now, as it reports it (the bridge keeps its mold / part on it).
  const live = new Set(pickedMachineRow?.tool ? [pickedMachineRow.mold, pickedMachineRow.livePart && pickedMachineRow.partNo].filter(Boolean) : [])
  const optionLabel = (linked, withRecipe) => (v) => {
    const text = !linked.has(v) ? `${v} · other` : withRecipe.has(v) ? v : `${v} · no recipe`
    return live.has(v) ? `${text} · live` : text
  }
  const inMaster = new Set(MACHINES.map((m) => m.id))
  const allMachines = [...inMaster].sort(naturally.compare) // the machine master only
  const orphans = RECIPES.filter((r) => !inMaster.has(r.machineId)).length
  const picked = [filters.machine, filters.mold, filters.part].filter((v) => v !== 'all').join(' · ')
  const editingRow = rows.find((r) => r.code === editingCode)

  return (
    <div className="spage spage--wide">
      <div className="spage__main">
        <header className="shead">
          <div>
            <h1>Parameter Master</h1>
            <p>The only source of standard values. One recipe per Machine + Part No. + Mold.</p>
          </div>
          <div className="shead__actions">
            <a className="sbtn" href={TEMPLATE_URL} download="R-MPCR_Parameter_Master_Template.xlsx">
              ⭳ Template .xlsx
            </a>
            {canEdit && (
              <>
                <button type="button" className="sbtn" onClick={() => fileInput.current.click()}>
                  ⭱ Upload Excel
                </button>
                <input
                  ref={fileInput}
                  type="file"
                  accept=".xlsx"
                  className="visually-hidden"
                  tabIndex={-1}
                  onChange={(e) => {
                    if (e.target.files[0]) handleFile(e.target.files[0])
                    e.target.value = ''
                  }}
                />
                <button type="button" className="sbtn sbtn--primary" onClick={() => confirmLeave() && setDialog('new')}>
                  + New recipe
                </button>
              </>
            )}
            {isAdmin && (
              <button
                type="button"
                className="sbtn"
                disabled={!listDrafts.length}
                title={listDrafts.length ? 'Approve several drafts at once (the filters pick which)' : 'No drafts in the list shown'}
                onClick={openBatch}
              >
                ✓ Batch approve ({listDrafts.length})
              </button>
            )}
          </div>
        </header>
        {!canEdit && <ReadOnlyNote>You can look at the standards. Changing them needs the “Parameter standards” permission.</ReadOnlyNote>}

        <div className="sparams">
          {/* ---------- Recipe list ---------- */}
          <div className="sparams__list">
            <div className="sparams__filters">
              {/* Machines: every machine in the machine master; one without a recipe is marked. */}
              <FilterSelect
                label="Machine"
                value={filters.machine}
                options={allMachines}
                labelOf={(id) => (withRecipe.has(id) ? id : `${id} · no recipe`)}
                dimmed={(id) => !withRecipe.has(id)}
                onChange={(v) => setFilters({ machine: v, mold: 'all', part: 'all' })}
              />
              <FilterSelect
                label="Mold"
                value={filters.mold}
                options={moldOptions}
                labelOf={optionLabel(linkedMolds, moldsWithRecipe)}
                dimmed={(no) => !moldsWithRecipe.has(no)}
                onChange={(v) => setFilters((f) => ({ ...f, mold: v, part: 'all' }))}
                onAdd={canEdit ? (text) => setAdding({ kind: 'mold', text }) : undefined}
                addLabel="Add mold"
              />
              <FilterSelect
                label="Part no."
                value={filters.part}
                options={partOptions}
                labelOf={optionLabel(linkedParts, partsWithRecipe)}
                dimmed={(no) => !partsWithRecipe.has(no)}
                onChange={(v) => setFilters((f) => ({ ...f, part: v }))}
                onAdd={canEdit ? (text) => setAdding({ kind: 'part', text }) : undefined}
                addLabel="Add part"
              />
            </div>
            {orphans > 0 && filters.machine === 'all' && (
              <p className="snotice snotice--warn">
                {orphans} recipe{orphans === 1 ? ' is' : 's are'} for a machine not in the machine master (marked “no machine”). They are
                never used; edit them onto a real machine or delete them.
              </p>
            )}
            <div className="sparams__cards">
              {list.map((r) => {
                const a = activeVersion(r)
                const d = draftVersion(r)
                const applied = (a ?? d ?? latestVersion(r)).rows.filter((x) => x.applies && x.check !== 'NA').length
                return (
                  <button
                    key={r.id}
                    type="button"
                    className={`srecipe ${r.id === selectedId ? 'is-selected' : ''}`}
                    onClick={() => r.id !== selectedId && confirmLeave() && open(r.id)}
                  >
                    <span className="srecipe__top">
                      <span className="mono srecipe__id">{r.id}</span>
                      <span className="mono srecipe__combo">
                        {r.machineId} · {r.mold}
                      </span>
                      {!inMaster.has(r.machineId) && (
                        <span className="sbadge sbadge--accent" title={`${r.machineId} is not in the machine master`}>
                          no machine
                        </span>
                      )}
                      {d ? <span className="sbadge sbadge--warn">v{d.v} draft</span> : a && <span className="sbadge sbadge--ok">v{a.v} active</span>}
                    </span>
                    <span className="srecipe__bottom">
                      <span>
                        Part {r.partNo} · {partName(r.partNo)}
                      </span>
                      <span className="mono">{d ? <em>needs approval</em> : `${applied} of ${(a ?? d ?? latestVersion(r)).rows.length} params`}</span>
                    </span>
                  </button>
                )
              })}
              {list.length === 0 && (
                <div className="snotice snotice--warn">
                  <p>No recipe for {picked} yet{filters.machine !== 'all' ? ': its sheets use the default standards' : ''}.</p>
                  {canEdit && filters.machine !== 'all' && (
                    <button type="button" className="sbtn sbtn--small sbtn--primary" onClick={() => confirmLeave() && setDialog('new')}>
                      + New recipe for {picked}
                    </button>
                  )}
                </div>
              )}
            </div>
            <MatchDiagram recipe={recipe} />
          </div>

          {/* ---------- Selected recipe ---------- */}
          <div className="sparams__editor">
            <header className="sbox seditor__head">
              <div>
                <h2 className="mono">
                  {recipe.id} · {recipe.machineId} · {recipe.partNo} · {recipe.mold}
                </h2>
                <p>
                  {partName(recipe.partNo)} · v{version.v} <span className={`sbadge ${STATUS[version.status]}`}>{version.status}</span>
                  {version.status === 'active' && ` since ${fmtDate(version.effectiveFrom)} · approved by ${version.approvedBy}`}
                  {version.status === 'draft' && ` · by ${version.createdBy}${active ? ` · v${active.v} stays in use until approved` : ''}`}
                  {' · '}
                  {rows.length} parameters ·{' '}
                  {inUse ? <strong>in use on {machine.id}</strong> : <span className="stable__muted">not {machine?.id ?? 'the machine'}’s current mold</span>}
                </p>
              </div>
              <div className="seditor__actions">
                {canManage && (
                  <>
                    <button type="button" className="sbtn sbtn--small" onClick={() => confirmLeave() && setDialog('edit')}>
                      ✎ Edit
                    </button>
                    <button type="button" className="sbtn sbtn--small sbtn--danger" onClick={() => confirmLeave() && setDialog('delete')}>
                      🗑 Delete
                    </button>
                  </>
                )}
                <button type="button" className="sbtn sbtn--small" disabled={!canEdit} onClick={() => setDialog('copy')}>
                  Copy to…
                </button>
                <button type="button" className="sbtn sbtn--small" onClick={() => confirmLeave() && setDialog('history')}>
                  History
                </button>
                {dirty && (
                  <button type="button" className="sbtn sbtn--small" onClick={() => open(recipe.id, version.v)}>
                    Discard
                  </button>
                )}
                {editable && (
                  <button type="button" className="sbtn sbtn--small sbtn--primary" disabled={!dirty} onClick={handleSave}>
                    {version.status === 'draft' ? `Save draft v${version.v}` : `Save as v${nextV}`}
                  </button>
                )}
                {isAdmin && version.status === 'draft' && !dirty && (
                  <>
                    <button type="button" className="sbtn sbtn--small" onClick={handleReject}>
                      Reject
                    </button>
                    <button type="button" className="sbtn sbtn--small sbtn--ok" onClick={handleApprove}>
                      ✓ Approve v{version.v}
                    </button>
                  </>
                )}
              </div>
            </header>
            {message && <p className={`snotice snotice--${message.tone}`}>{message.text}</p>}
            {version.status === 'active' && draft && (
              <p className="snotice snotice--warn">
                v{draft.v} is waiting for approval.{' '}
                <button type="button" className="slink" onClick={() => confirmLeave() && open(recipe.id, draft.v)}>
                  Open v{draft.v} →
                </button>
              </p>
            )}

            <StageCounts
              rows={rows}
              saved={version.rows}
              editable={editable}
              onChange={(counts) => {
                setRows((list) => resizeRows(list, counts, machine))
                setEditingCode(null)
              }}
            />

            <div className="stable sparams__table">
              <table>
                <thead className="mono">
                  <tr>
                    <th>Parameter</th>
                    <th>Code</th>
                    <th>Unit</th>
                    <th>Check</th>
                    <th className="num">Lower limit</th>
                    <th className="num">Standard</th>
                    <th className="num">Upper limit</th>
                    <th>Applies</th>
                  </tr>
                </thead>
                {GROUPS.map((g) => (
                  <tbody key={g.key}>
                    <tr className="sparams__group">
                      <th colSpan={8} className="mono">
                        {g.title}
                      </th>
                    </tr>
                    {rows
                      .filter((r) => defOf(r.code).group === g.key)
                      .map((r) => {
                        const def = defOf(r.code)
                        const off = !r.applies || r.check === 'NA'
                        const changed = JSON.stringify(r) !== JSON.stringify(version.rows.find((x) => x.code === r.code))
                        const cls = [off && 'is-off', changed && 'is-changed', errors[r.code] && 'is-error', editingCode === r.code && 'is-editing'].filter(Boolean).join(' ')
                        const numberInput = (key, value, disabled) =>
                          disabled || !editable ? (
                            <span>{off ? 'NA' : (value ?? '—')}</span>
                          ) : (
                            <input
                              className="sparams__input mono"
                              type="number"
                              step="any"
                              value={value ?? ''}
                              placeholder={key === 'std' ? '—' : undefined}
                              aria-label={`${def.label} ${key}`}
                              onFocus={() => setEditingCode(r.code)}
                              onChange={(e) =>
                                updateRow(r.code, (row) => (key === 'std' ? withStandard(row, num(e.target.value)) : { ...row, [key]: num(e.target.value) }))
                              }
                            />
                          )
                        return (
                          <tr key={r.code} className={cls} title={errors[r.code] ?? undefined}>
                            <td>{def.label}</td>
                            <td className="mono stable__muted" title={euromapTitle(r.code)}>
                              {r.code}
                              {euromapShort(r.code) && (
                                <span className={`sparams__node${euromapNode(r.code).verify ? ' is-verify' : ''}`}>{euromapShort(r.code)}</span>
                              )}
                            </td>
                            <td className="mono stable__muted">{def.unit}</td>
                            <td>
                              {editable ? (
                                <select
                                  className="sparams__check mono"
                                  value={off ? 'NA' : r.check}
                                  aria-label={`${def.label} check type`}
                                  onChange={(e) => updateRow(r.code, (row) => withCheck(row, e.target.value))}
                                >
                                  {CHECK_TYPES.map((c) => (
                                    <option key={c}>{c}</option>
                                  ))}
                                </select>
                              ) : (
                                <span className="mono">{off ? 'NA' : r.check}</span>
                              )}
                            </td>
                            {r.check === 'TEXT' && !off ? (
                              <>
                                <td className="num mono">{r.std}</td>
                                <td className="num mono">
                                  {editable ? (
                                    <input
                                      className="sparams__input mono"
                                      value={r.std ?? ''}
                                      placeholder="—"
                                      aria-label={`${def.label} mode`}
                                      onFocus={() => setEditingCode(r.code)}
                                      onChange={(e) => updateRow(r.code, (row) => withStandard(row, e.target.value))}
                                    />
                                  ) : (
                                    r.std
                                  )}
                                </td>
                                <td className="num mono">{r.std}</td>
                              </>
                            ) : (
                              <>
                                <td className="num mono">{numberInput('lower', r.lower, off || r.check === 'EXACT' || r.check === 'MAX ONLY')}</td>
                                <td className="num mono sparams__std">{numberInput('std', r.std, off)}</td>
                                <td className="num mono">{numberInput('upper', r.upper, off || r.check === 'EXACT' || r.check === 'MIN ONLY')}</td>
                              </>
                            )}
                            <td>
                              <Toggle
                                small
                                checked={!off}
                                disabled={!editable}
                                onChange={(on) => updateRow(r.code, (row) => (on ? withCheck({ ...row, check: 'NA' }, defaultRowOf(row.code).check === 'NA' ? 'RANGE' : defaultRowOf(row.code).check) : { ...row, applies: false, check: 'NA' }))}
                                label={off ? 'No' : 'Yes'}
                              />
                            </td>
                          </tr>
                        )
                      })}
                  </tbody>
                ))}
              </table>
            </div>
            <p className="sparams__footer mono">
              {editingRow
                ? `Editing: ${defOf(editingRow.code).label} · ${errors[editingRow.code] ?? toleranceHint(editingRow)}${editable ? ` · saving creates ${version.status === 'draft' ? `draft v${version.v}` : `v${nextV}`} for admin approval` : ''}`
                : editable
                  ? 'Click a value to edit. Changing a standard moves its limits with it (same tolerance).'
                  : `Viewing v${version.v} (${version.status}) · read only`}
            </p>
          </div>
        </div>
      </div>

      {dialog === 'new' && (
        <NewRecipeDialog
          start={newRecipeStart()}
          source={recipe}
          onCreate={handleCreate}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog === 'copy' && <CopyDialog recipe={recipe} onCopy={handleCopy} onClose={() => setDialog(null)} />}
      {adding?.kind === 'mold' && (
        <AddMoldDialog
          start={adding.text}
          machineId={filters.machine !== 'all' ? filters.machine : null}
          partNo={filters.part !== 'all' ? filters.part : ''}
          onAdd={handleAddMold}
          onClose={() => setAdding(null)}
        />
      )}
      {adding?.kind === 'part' && <AddPartDialog start={adding.text} onAdd={handleAddPart} onClose={() => setAdding(null)} />}
      {dialog === 'edit' &&<EditRecipeDialog recipe={recipe} onSave={handleMove} onClose={() => setDialog(null)} />}
      {dialog === 'batch' && <BatchApproveDialog recipes={listDrafts} onApprove={handleBatchApprove} onClose={() => setDialog(null)} />}
      {dialog === 'delete' && <DeleteRecipeDialog recipe={recipe} onDelete={handleDelete} onClose={() => setDialog(null)} />}
      {dialog === 'history' && (
        <HistoryDialog
          recipe={recipe}
          viewing={version.v}
          onView={(v) => {
            open(recipe.id, v)
            setDialog(null)
          }}
          onClose={() => setDialog(null)}
        />
      )}
      {importing && (
        <ImportDialog
          title='Upload Parameter Master · sheet "Parameter_Standards"'
          fileName={importing.fileName}
          items={importing.groups.map((g) => ({
            key: `${g.combo.machineId}|${g.combo.partNo}|${g.combo.mold}`,
            label: `${g.recipe?.id ?? 'New recipe'} · ${g.combo.machineId} · ${g.combo.partNo} · ${g.combo.mold}`,
            detail: g.missingCount > 0 ? `${g.missingCount} parameter(s) not in the sheet keep their current values` : `${g.rows.length} parameters`,
            action: g.action,
          }))}
          errors={importing.errors}
          note="Uploaded recipes become drafts. Nothing changes in the parameter log until an admin approves them."
          onApply={applyImport}
          onClose={() => setImporting(null)}
        />
      )}
    </div>
  )
}
