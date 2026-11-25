// Read an uploaded .xlsx into plain rows of cell values, one array per sheet.
// exceljs is large, so it loads only when a file is actually uploaded.

const MAX_BYTES = 10 * 1024 * 1024

function plain(value) {
  if (value == null) return null
  if (value instanceof Date) return value.toISOString().slice(0, 10)
  if (typeof value === 'object') {
    if (value.richText) return value.richText.map((t) => t.text).join('')
    if ('result' in value) return plain(value.result) // formula
    if (value.text != null) return value.text // hyperlink
    return null
  }
  return typeof value === 'string' ? value.trim() : value
}

export async function readWorkbook(file) {
  if (!/\.xlsx$/i.test(file.name)) throw new Error('Upload an .xlsx file (the R-MPCR template).')
  if (file.size > MAX_BYTES) throw new Error('That file is over 10 MB.')
  const { default: ExcelJS } = await import('exceljs')
  const wb = new ExcelJS.Workbook()
  await wb.xlsx.load(await file.arrayBuffer())
  const sheets = {}
  for (const ws of wb.worksheets) {
    const rows = []
    ws.eachRow({ includeEmpty: false }, (row) => {
      const cells = []
      for (let c = 1; c <= ws.columnCount; c++) cells.push(plain(row.getCell(c).value))
      rows.push(cells)
    })
    sheets[ws.name] = rows
  }
  return sheets
}

export const TEMPLATE_URL = `${import.meta.env.BASE_URL}templates/MPCR_Parameter_Master_Template.xlsx`

// ---------- Machine Master upload template ----------
// The "Machines" sheet has exactly the headers MachineMaster's importer looks for, no data rows
// (an example row would be imported as a real machine), and drop-downs for the coded columns.
// A "How to use" sheet explains each column with an example.

export const MACHINE_COLUMNS = [
  { header: 'Machine Code', width: 16, rule: 'Required. Letters, digits and "-", 2–16 characters. An existing code updates that machine.', example: 'J10-25' },
  { header: 'Machine Name', width: 24, rule: 'Required. Shown on the dashboard card.', example: 'FANUC Machine 1' },
  { header: 'Make', width: 12, rule: 'Optional, default FANUC.', example: 'FANUC' },
  { header: 'Model', width: 22, rule: 'Optional.', example: 'ROBOSHOT α-S100iA' },
  { header: 'Clamp Tonnage (t)', width: 18, rule: 'Optional. A number above 0.', example: 100 },
  { header: 'Line', width: 12, rule: 'Optional.', example: 'Line A' },
  { header: 'Bay', width: 8, rule: 'Optional. A whole number.', example: 3 },
  { header: 'Data Source (MANUAL/AUTO)', width: 26, rule: 'AUTO = the hourly sheet is filled from OPC UA; MANUAL = entered by hand. Default MANUAL.', example: 'AUTO' },
  { header: 'Active (Y/N)', width: 13, rule: 'N hides the machine from the dashboard. Default Y.', example: 'Y' },
]

const TEMPLATE_ROWS = 500 // rows that get the drop-downs and number checks

export async function downloadMachineTemplate() {
  const { default: ExcelJS } = await import('exceljs')
  const wb = new ExcelJS.Workbook()
  wb.creator = 'R-MPCR'

  const ws = wb.addWorksheet('Machines', { views: [{ state: 'frozen', ySplit: 1 }] })
  ws.columns = MACHINE_COLUMNS.map((c) => ({ header: c.header, width: c.width }))
  const head = ws.getRow(1)
  head.font = { bold: true, color: { argb: 'FFFFFFFF' } }
  head.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFE3241F' } }
  head.alignment = { vertical: 'middle' }
  head.height = 22
  MACHINE_COLUMNS.forEach((c, i) => {
    head.getCell(i + 1).note = c.rule
  })

  const list = (values, title) => ({
    type: 'list',
    allowBlank: true,
    formulae: [`"${values.join(',')}"`],
    showErrorMessage: true,
    errorTitle: title,
    error: `Choose ${values.join(' or ')}.`,
  })
  for (let r = 2; r <= TEMPLATE_ROWS + 1; r++) {
    ws.getCell(r, 1).dataValidation = {
      type: 'textLength', operator: 'between', allowBlank: true, formulae: [2, 16],
      showErrorMessage: true, errorTitle: 'Machine Code', error: '2–16 characters: letters, digits and "-".',
    }
    ws.getCell(r, 5).dataValidation = {
      type: 'decimal', operator: 'greaterThan', allowBlank: true, formulae: [0],
      showErrorMessage: true, errorTitle: 'Clamp Tonnage', error: 'A number above 0.',
    }
    ws.getCell(r, 7).dataValidation = {
      type: 'whole', operator: 'greaterThanOrEqual', allowBlank: true, formulae: [1],
      showErrorMessage: true, errorTitle: 'Bay', error: 'A whole number, 1 or more.',
    }
    ws.getCell(r, 8).dataValidation = list(['MANUAL', 'AUTO'], 'Data Source')
    ws.getCell(r, 9).dataValidation = list(['Y', 'N'], 'Active')
  }

  const help = wb.addWorksheet('How to use')
  help.columns = [{ width: 28 }, { width: 90 }, { width: 22 }]
  help.addRow(['R-MPCR · Machine Master upload template']).font = { bold: true, size: 14 }
  help.addRow([])
  help.addRow(['1. Fill one machine per row on the "Machines" sheet, from row 2. Keep the header row as it is.'])
  help.addRow(['2. Settings → Machine Master → Import Excel, pick this file, check the preview, then Apply.'])
  help.addRow(['3. An existing Machine Code updates that machine; an empty cell keeps its current value.'])
  help.addRow(['4. Mold and part are not set here: pick them in the Machine Master (or they follow the tool the machine reports).'])
  help.addRow([])
  const th = help.addRow(['Column', 'Rule', 'Example'])
  th.font = { bold: true, color: { argb: 'FFFFFFFF' } }
  th.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FF1A1A1A' } }
  for (const c of MACHINE_COLUMNS) help.addRow([c.header, c.rule, c.example]).alignment = { wrapText: true, vertical: 'top' }

  const buffer = await wb.xlsx.writeBuffer()
  const url = URL.createObjectURL(new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'R-MPCR_Machine_Master_Template.xlsx'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
