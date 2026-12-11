import { useMutation } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { deleteJSON, postFile, postJSON } from '../api/client'
import { useInvalidateAll, useSetup, useWaterImports } from '../api/hooks'
import type { DateOrder, SetupLine, SetupTank, WaterImport, WaterLogImportResult, WaterLogPreview, WaterLogProblem, WaterLogValues, WaterReadingView } from '../api/types'
import { Dialog } from '../components/Dialog'
import { ImportReading, readingFields, SHEET_FILES } from '../components/ImportReading'
import { Card, Row, RowActions, SmallButton, Table } from '../components/setup/Panels'
import { TopBar } from '../components/shell/TopBar'
import { useToast } from '../components/toastContext'
import { ErrorState, Field, LoadingState, Spinner } from '../components/ui'

const KIND: Record<WaterLogProblem['kind'], string> = { skipped: 'Skipped', left_out: 'Left out', note: 'Note' }

function errorText(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

/** "line:L1" or "tank:T-03" as the form fields the API takes. */
function placeFields(place: string): Record<string, string> {
  const [kind, id] = place.split(':')
  if (kind === 'line') return { line_id: id }
  if (kind === 'tank') return { tank_id: id }
  return {}
}

function PlaceOptions({ lines, tanks }: { lines: SetupLine[]; tanks: SetupTank[] }) {
  return (
    <>
      {lines.length > 0 && (
        <optgroup label="Seawater lines">
          {lines.map((line) => <option key={line.id} value={`line:${line.id}`}>{line.name}</option>)}
        </optgroup>
      )}
      {tanks.length > 0 && (
        <optgroup label="Tanks">
          {tanks.map((tank) => <option key={tank.id} value={`tank:${tank.id}`}>{tank.id}</option>)}
        </optgroup>
      )}
    </>
  )
}

function fmt(value: number | null, digits: number) {
  return value === null ? '—' : value.toFixed(digits)
}

function when(iso: string) {
  const at = new Date(iso)
  return `${at.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}, ${at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}`
}

function others(values: WaterLogValues) {
  const extra = Object.entries(values.extra).map(([key, value]) => `${key} ${value}`)
  if (values.alkalinity_umol_kg !== null) extra.unshift(`Alk ${values.alkalinity_umol_kg}`)
  return extra.join(' · ') || '—'
}

function Preview({ preview, onSheet, onDateOrder }: {
  preview: WaterLogPreview
  onSheet: (sheet: string) => void
  onDateOrder: (order: DateOrder) => void
}) {
  const counts = [
    `${preview.rows_read} ${preview.rows_read === 1 ? 'row' : 'rows'} read`,
    `${preview.rows_ready} ${preview.rows_ready === 1 ? 'reading' : 'readings'} ready to import`,
    preview.rows_skipped ? `${preview.rows_skipped} skipped` : null,
    preview.duplicates ? `${preview.duplicates} already imported` : null,
    preview.cells_left_out ? `${preview.cells_left_out} ${preview.cells_left_out === 1 ? 'value' : 'values'} left out` : null,
  ].filter(Boolean)
  return (
    <div className="flex flex-col gap-4 border-t border-divider pt-4">
      <p className="m-0 text-[13px] font-medium">{counts.join(' · ')}</p>
      <ImportReading reading={preview} idPrefix="water" onSheet={onSheet} onDateOrder={onDateOrder} />
      {preview.notes.map((note) => <p key={note} className="m-0 text-[13px] text-ink-3">{note}</p>)}

      <div className="flex flex-col gap-1.5">
        <h3 className="m-0 text-xs font-medium text-ink-4">How the columns were read</h3>
        <div className="rounded-card border border-line">
          <Table columns="minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.4fr)" headers={['Column in the file', 'Read as', '']} empty={null}>
            {preview.columns.map((column, index) => (
              <Row key={index}>
                <span className="mono min-w-0 truncate">{column.header || '(no header)'}</span>
                <span className={column.field ? 'text-ink' : 'text-ink-4'}>{column.field ? column.label : 'Ignored'}</span>
                <span className="min-w-0 text-xs text-ink-4">{column.note}</span>
              </Row>
            ))}
          </Table>
        </div>
      </div>

      {preview.rows.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <h3 className="m-0 text-xs font-medium text-ink-4">
            {preview.rows.length < preview.rows_ready + preview.duplicates ? `The first ${preview.rows.length} rows` : 'Rows'}
          </h3>
          <div className="rounded-card border border-line">
            <Table
              columns="44px 156px 72px 56px 56px 52px 44px 52px minmax(0, 1fr)"
              headers={['Row', 'Taken', 'Where', '°C', 'ppt', 'pH', 'Ω', 'O₂', 'Other']}
              empty={null}
            >
              {preview.rows.map((row) => (
                <Row key={row.row}>
                  <span className="tnum text-ink-4">{row.row}</span>
                  <span className="tnum">{when(row.measured_at)}</span>
                  <span>{row.place_text}</span>
                  <span className="tnum">{fmt(row.temp_c, 1)}</span>
                  <span className="tnum">{fmt(row.salinity_ppt, 1)}</span>
                  <span className="tnum">{fmt(row.ph, 2)}</span>
                  <span className="tnum">{fmt(row.omega_arag, 1)}</span>
                  <span className="tnum">{fmt(row.do_mgl, 1)}</span>
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="min-w-0 truncate text-xs text-ink-3">{others(row)}</span>
                    {row.duplicate && <span className="tag">Already imported</span>}
                  </span>
                </Row>
              ))}
            </Table>
          </div>
        </div>
      )}

      {preview.problems.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <h3 className="m-0 text-xs font-medium text-ink-4">Problems</h3>
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[13px] text-ink-2">
            {preview.problems.map((problem, index) => (
              <li key={index} className="flex gap-2">
                <span className="tnum w-14 flex-none text-ink-4">Row {problem.row}</span>
                <span className="w-16 flex-none text-ink-4">{KIND[problem.kind]}</span>
                <span className="min-w-0">{problem.column ? `${problem.column}: ` : ''}{problem.message}</span>
              </li>
            ))}
            {preview.more_problems > 0 && <li className="text-ink-4">And {preview.more_problems} more.</li>}
          </ul>
        </div>
      )}
    </div>
  )
}

function ImportCard({ lines, tanks }: { lines: SetupLine[]; tanks: SetupTank[] }) {
  const [file, setFile] = useState<File | null>(null)
  const [place, setPlace] = useState('')
  const [sheet, setSheet] = useState('')
  const [dateOrder, setDateOrder] = useState('')
  const input = useRef<HTMLInputElement | null>(null)
  const invalidate = useInvalidateAll()
  const toast = useToast()
  type Options = { where: string; sheet: string; dateOrder: string }
  const fields = (options: Options) => ({ ...placeFields(options.where), ...readingFields(options.sheet, options.dateOrder) })
  const preview = useMutation({
    mutationFn: ({ chosen, ...options }: { chosen: File } & Options) => postFile<WaterLogPreview>('/api/water/preview', chosen, fields(options)),
  })
  const save = useMutation({
    mutationFn: () => postFile<WaterLogImportResult>('/api/water/import', file as File, fields({ where: place, sheet, dateOrder })),
    onSuccess: async (result) => {
      await invalidate()
      const saved = `${result.rows_saved} ${result.rows_saved === 1 ? 'reading' : 'readings'}`
      toast(result.rows_saved ? `Imported ${saved} from ${file?.name}.` : 'Nothing new to import: every row was already saved.')
      reset()
    },
  })
  const reset = () => {
    setFile(null)
    preview.reset()
    save.reset()
  }
  const choose = (chosen: File | undefined) => {
    if (!chosen) return
    setFile(chosen)
    setSheet('')
    setDateOrder('')
    save.reset()
    preview.mutate({ chosen, where: place, sheet: '', dateOrder: '' })
  }
  const changePlace = (where: string) => {
    setPlace(where)
    if (file) preview.mutate({ chosen: file, where, sheet, dateOrder })
  }
  const changeSheet = (next: string) => {
    setSheet(next)
    if (file) preview.mutate({ chosen: file, where: place, sheet: next, dateOrder })
  }
  const changeDateOrder = (next: string) => {
    setDateOrder(next)
    if (file) preview.mutate({ chosen: file, where: place, sheet, dateOrder: next })
  }
  const ready = preview.data?.rows_ready ?? 0
  return (
    <Card
      title="Import a log"
      note="A CSV or Excel file from your water log or spreadsheet. Columns are matched by name: Date, Time, Tank or Line, Temp, Salinity, pH, Omega, DO and Alkalinity, or one column per tank such as T1 Temp. Other number columns keep their own name. Nothing is saved until you press Import."
    >
      <div className="flex flex-col gap-4 p-4">
        <div className="grid grid-cols-2 gap-3 max-[660px]:grid-cols-1">
          <Field id="water-file" label="File">
            <span className="flex min-w-0 items-center gap-2">
              <button id="water-file" type="button" className="ghost flex-none max-[660px]:!h-11" onClick={() => input.current?.click()}>
                Choose a file
              </button>
              <span className="min-w-0 truncate text-[13px] text-ink-3">{file ? file.name : 'No file chosen'}</span>
            </span>
            <input
              ref={input} type="file" accept={SHEET_FILES} hidden
              onChange={(event) => {
                choose(event.target.files?.[0])
                event.target.value = ''
              }}
            />
          </Field>
          <Field id="water-place" label="Where the readings were taken">
            <select id="water-place" className="field max-[660px]:!h-11" value={place} onChange={(e) => changePlace(e.target.value)}>
              <option value="">From the file's Tank or Line column</option>
              <PlaceOptions lines={lines} tanks={tanks} />
            </select>
          </Field>
        </div>

        {preview.isPending && <p role="status" className="m-0 flex items-center gap-2 text-[13px] text-ink-3"><Spinner />Reading the file…</p>}
        {preview.isError && <p role="alert" className="m-0 text-[13px] text-critical-text">{errorText(preview.error, "Couldn't read that file.")}</p>}
        {preview.data && !preview.isPending && <Preview preview={preview.data} onSheet={changeSheet} onDateOrder={changeDateOrder} />}

        {preview.data && !preview.isPending && (
          <div className="flex flex-wrap items-center justify-end gap-3">
            {save.isError && <p role="alert" className="m-0 flex-1 text-[13px] text-critical-text">{errorText(save.error, "That didn't import.")}</p>}
            <button type="button" className="ghost max-[660px]:!h-11" onClick={reset}>Cancel</button>
            <button type="button" className="solid max-[660px]:!h-11" disabled={ready === 0 || save.isPending} onClick={() => save.mutate()}>
              {save.isPending && <Spinner light />}
              {ready === 0 ? 'Nothing to import' : `Import ${ready} ${ready === 1 ? 'reading' : 'readings'}`}
            </button>
          </div>
        )}
      </div>
    </Card>
  )
}

const VALUES: { key: keyof Omit<WaterLogValues, 'extra'>; label: string; placeholder: string }[] = [
  { key: 'temp_c', label: 'Temperature °C', placeholder: '25.0' },
  { key: 'salinity_ppt', label: 'Salinity ppt', placeholder: '29.0' },
  { key: 'ph', label: 'pH', placeholder: '7.95' },
  { key: 'omega_arag', label: 'Ω aragonite', placeholder: '2.9' },
  { key: 'do_mgl', label: 'Oxygen mg/L', placeholder: '7.0' },
]

function localNow() {
  const now = new Date()
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset())
  return now.toISOString().slice(0, 16)
}

function ManualCard({ lines, tanks }: { lines: SetupLine[]; tanks: SetupTank[] }) {
  const [place, setPlace] = useState(lines[0] ? `line:${lines[0].id}` : tanks[0] ? `tank:${tanks[0].id}` : '')
  const [measuredAt, setMeasuredAt] = useState(localNow)
  const [values, setValues] = useState<Record<string, string>>({})
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const save = useMutation({
    mutationFn: () => {
      const numbers = Object.fromEntries(VALUES.map(({ key }) => [key, values[key]?.trim() ? Number(values[key]) : null]))
      return postJSON<WaterReadingView>('/api/water/readings', { ...placeFields(place), measured_at: measuredAt, ...numbers })
    },
    onSuccess: async (result) => {
      await invalidate()
      toast(result.duplicate ? 'That reading was already saved.' : `Reading saved for ${result.place_text}.`)
      setValues({})
    },
  })
  const filled = VALUES.some(({ key }) => values[key]?.trim())
  const valid = place !== '' && measuredAt !== '' && filled && VALUES.every(({ key }) => !values[key]?.trim() || Number.isFinite(Number(values[key])))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  return (
    <Card title="Add a reading" note="One reading typed in by hand. A line's reading counts for every tank on that line.">
      <form onSubmit={submit} className="grid grid-cols-2 gap-3 p-4 max-[660px]:grid-cols-1">
        <Field id="reading-place" label="Where">
          <select id="reading-place" className="field max-[660px]:!h-11" value={place} onChange={(e) => setPlace(e.target.value)}>
            <PlaceOptions lines={lines} tanks={tanks} />
          </select>
        </Field>
        <Field id="reading-at" label="Taken at">
          <input id="reading-at" type="datetime-local" className="field tnum max-[660px]:!h-11" value={measuredAt} max={localNow()} onChange={(e) => setMeasuredAt(e.target.value)} />
        </Field>
        <div className="col-span-full grid grid-cols-5 gap-3 max-[900px]:grid-cols-3 max-[660px]:grid-cols-2">
          {VALUES.map(({ key, label, placeholder }) => (
            <Field key={key} id={`reading-${key}`} label={label}>
              <input
                id={`reading-${key}`} type="number" step="any" inputMode="decimal" className="field tnum max-[660px]:!h-11"
                value={values[key] ?? ''} placeholder={placeholder} onChange={(e) => setValues({ ...values, [key]: e.target.value })}
              />
            </Field>
          ))}
        </div>
        <div className="col-span-full flex flex-wrap items-center justify-end gap-3">
          {save.isError && <p role="alert" className="m-0 flex-1 text-[13px] text-critical-text">{errorText(save.error, "That didn't save.")}</p>}
          <button type="submit" className="solid max-[660px]:!h-11" disabled={!valid || save.isPending}>
            {save.isPending && <Spinner light />}
            Save reading
          </button>
        </div>
      </form>
    </Card>
  )
}

function UndoDialog({ item, onClose }: { item: WaterImport; onClose: () => void }) {
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const undo = useMutation({
    mutationFn: () => deleteJSON(`/api/water/imports/${item.id}`),
    onSuccess: async () => {
      await invalidate()
      toast(`Import of ${item.filename} undone.`)
      onClose()
    },
  })
  const saved = `${item.rows_saved} ${item.rows_saved === 1 ? 'reading' : 'readings'}`
  return (
    <Dialog title={`Undo the import of ${item.filename}?`} onClose={onClose}>
      <form onSubmit={(event) => { event.preventDefault(); undo.mutate() }} className="flex flex-col gap-3 p-4">
        <p className="m-0 text-[13px] leading-normal text-ink-2">This deletes the {saved} it saved. Tanks and line cards go back to the readings they had before. You can import the file again later.</p>
        {undo.isError && <p role="alert" className="m-0 text-[13px] text-critical-text">{errorText(undo.error, "That didn't undo.")}</p>}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" className="ghost max-[660px]:!h-11" onClick={onClose}>Cancel</button>
          <button type="submit" className="solid max-[660px]:!h-11" disabled={undo.isPending}>
            {undo.isPending && <Spinner light />}
            Undo import
          </button>
        </div>
      </form>
    </Dialog>
  )
}

function ImportsCard() {
  const query = useWaterImports()
  const [undoing, setUndoing] = useState<WaterImport | null>(null)
  const imports = query.data?.imports ?? []
  return (
    <Card title="Past imports" note="Undo removes everything an import saved.">
      {query.isError ? (
        <p role="alert" className="m-0 px-4 py-3 text-[13px] text-critical-text">{errorText(query.error, "Couldn't load the imports.")}</p>
      ) : (
        <Table
          columns="minmax(0, 1.6fr) minmax(0, 1fr) minmax(0, 1fr) 64px 72px 72px"
          headers={['File', 'Imported', 'By', 'Saved', 'Skipped', '']}
          empty={query.isPending ? 'Loading…' : imports.length === 0 ? 'No imports yet.' : null}
        >
          {imports.map((item) => (
            <Row key={item.id}>
              <span className="min-w-0 truncate text-ink">{item.filename}</span>
              <span>{item.when_text}</span>
              <span className="min-w-0 truncate">{item.imported_by ?? '—'}</span>
              <span className="tnum">{item.rows_saved}</span>
              <span className="tnum">{item.rows_skipped}</span>
              <RowActions>
                <SmallButton label={`Undo the import of ${item.filename}`} onClick={() => setUndoing(item)}>Undo</SmallButton>
              </RowActions>
            </Row>
          ))}
        </Table>
      )}
      {undoing && <UndoDialog item={undoing} onClose={() => setUndoing(null)} />}
    </Card>
  )
}

export default function WaterLogPage() {
  const query = useSetup()
  if (query.isError) return <><TopBar crumbs={['Water log']} /><ErrorState error={query.error} onRetry={() => query.refetch()} /></>
  if (!query.data) return <><TopBar crumbs={['Water log']} /><LoadingState /></>
  const { lines, tanks } = query.data
  const nowhere = lines.length === 0 && tanks.length === 0
  return (
    <>
      <TopBar crumbs={['Water log']} />
      <div className="flex max-w-[960px] flex-col gap-5 px-7 pt-6 pb-7 max-[660px]:px-4">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-[28px] leading-[1.15] font-semibold tracking-[-0.025em]">Water log</h1>
          <p className="m-0 max-w-[72ch] text-[15px] leading-[1.55] text-ink-2">
            The temperature, salinity, pH, Ω and oxygen readings you already log, by tank or by seawater line. Once saved, they show on the Floor's
            line cards and count in each tank's risk, so corrosive water shows up before the larvae do.
          </p>
        </div>
        {nowhere ? (
          <p className="m-0 text-[13px] text-ink-3">
            Add your seawater lines and tanks in <Link to="/setup" className="text-brand underline-offset-2">Setup</Link> first, so readings have somewhere to go.
          </p>
        ) : (
          <>
            <ImportCard lines={lines} tanks={tanks} />
            <ManualCard lines={lines} tanks={tanks} />
          </>
        )}
        <ImportsCard />
      </div>
    </>
  )
}
