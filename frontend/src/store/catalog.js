// Molds and parts, as in the template's "Molds" and "Parts" sheets. Loaded from the server;
// edits and Excel uploads are saved there.
import { replaceAll } from './store.js'
import { api, save } from '../api/client.js'

export const MOLDS = []
export const PARTS = []

export function hydrateCatalog(molds, parts) {
  replaceAll(MOLDS, molds)
  replaceAll(PARTS, parts)
}

export const partName = (partNo) => PARTS.find((p) => p.partNo === partNo)?.partName ?? ''

// Add or update molds / parts (e.g. from an Excel upload). Lists are updated in place.
export function upsertMolds(list) {
  for (const mold of list) {
    const i = MOLDS.findIndex((m) => m.no === mold.no)
    if (i >= 0) MOLDS[i] = { ...MOLDS[i], ...mold }
    else MOLDS.push(mold)
  }
  save(api.post('/molds/bulk/', { molds: list }))
}

// What the server does when a recipe is saved (masters.link_mold): a mold that lists its machines
// gets this one, a mold without a part gets this part. Local copy only; the server saves its own.
export function linkMold(machineId, moldNo, partNo) {
  const mold = MOLDS.find((m) => m.no === moldNo)
  if (!mold) return
  if (mold.machines?.length && !mold.machines.includes(machineId)) mold.machines = [...mold.machines, machineId]
  if (partNo && !mold.partNo) mold.partNo = partNo
}

export function upsertParts(list) {
  for (const part of list) {
    const i = PARTS.findIndex((p) => p.partNo === part.partNo)
    if (i >= 0) PARTS[i] = { ...PARTS[i], ...part }
    else PARTS.push(part)
  }
  save(api.post('/parts/bulk/', { parts: list }))
}
