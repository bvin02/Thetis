import type { DateOrder, SheetReading } from '../api/types'
import { Field } from './ui'

/** What an import's file input takes. .xls is listed so choosing one shows the server's "save it as .xlsx" message. */
export const SHEET_FILES = '.csv,.tsv,.txt,.xlsx,.xlsm,.xls,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

const ORDER_LABEL: Record<DateOrder, string> = {
  mdy: 'Month first: 03/04/2026 is Mar 4',
  dmy: 'Day first: 03/04/2026 is 3 Apr',
  ymd: 'Year first: 26/03/04 is Mar 4, 2026',
}

/** The options an import is read with, as form fields: only the ones chosen, so the server reads the rest from the file. */
export function readingFields(sheet: string, dateOrder: string): Record<string, string> {
  return { ...(sheet ? { sheet } : {}), ...(dateOrder ? { date_order: dateOrder } : {}) }
}

function rowsText(rows: number[]) {
  return rows.length > 1 ? `rows ${rows[0]} to ${rows[rows.length - 1]}` : `row ${rows[0]}`
}

/** How the file was read (sheet, delimiter, header row, date order), with the two choices a file can't settle alone. */
export function ImportReading({ reading, idPrefix, onSheet, onDateOrder }: {
  reading: SheetReading
  idPrefix: string
  onSheet: (sheet: string) => void
  onDateOrder: (order: DateOrder) => void
}) {
  const { source } = reading
  const file = source.kind === 'xlsx' ? `Sheet ${source.sheet}` : `CSV with ${source.delimiter}, ${source.encoding}`
  const units = source.units_row ? `, units on row ${source.units_row}` : ''
  const choices = source.sheets.length > 1 || reading.date_order_how !== 'not_needed'
  return (
    <div className="flex flex-col gap-3">
      {choices && (
        <div className="grid grid-cols-2 gap-3 max-[660px]:grid-cols-1">
          {source.sheets.length > 1 && (
            <Field id={`${idPrefix}-sheet`} label="Sheet">
              <select id={`${idPrefix}-sheet`} className="field max-[660px]:!h-11" value={source.sheet ?? ''} onChange={(e) => onSheet(e.target.value)}>
                {source.sheets.map((name) => <option key={name} value={name}>{name}</option>)}
              </select>
            </Field>
          )}
          {reading.date_order_how !== 'not_needed' && (
            <Field id={`${idPrefix}-dates`} label="Dates">
              <select
                id={`${idPrefix}-dates`} className="field max-[660px]:!h-11" value={reading.date_order}
                onChange={(e) => onDateOrder(e.target.value as DateOrder)}
              >
                {(Object.keys(ORDER_LABEL) as DateOrder[]).map((order) => <option key={order} value={order}>{ORDER_LABEL[order]}</option>)}
              </select>
            </Field>
          )}
        </div>
      )}
      <p className="m-0 text-[13px] text-ink-3">
        {file}, header on {rowsText(source.header_rows)}{units}.{reading.date_order_note ? ` ${reading.date_order_note}` : ''}
      </p>
    </div>
  )
}
