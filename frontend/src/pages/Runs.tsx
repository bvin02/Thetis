import { useMutation } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { deleteJSON, postFile } from '../api/client'
import { useInvalidateAll, useRunImports, useRuns } from '../api/hooks'
import type { DateOrder, RunImport, RunResult, RunSheetImportResult, RunSheetPreview, RunView, WaterLogProblem } from '../api/types'
import { Dialog } from '../components/Dialog'
import { ImportReading, readingFields, SHEET_FILES } from '../components/ImportReading'
import { Card, Row, RowActions, SmallButton, Table } from '../components/setup/Panels'
import { TopBar } from '../components/shell/TopBar'
import { useToast } from '../components/toastContext'
import { ErrorState, Field, LoadingState, Spinner } from '../components/ui'

const KIND: Record<WaterLogProblem['kind'], string> = { skipped: 'Skipped', left_out: 'Left out', note: 'Note' }

export const RESULT_TEXT: Record<RunResult, string> = { good: 'Good', poor: 'Poor', crashed: 'Crashed' }

function errorText(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

export function count(value: number | null) {
  return value === null ? '—' : value.toLocaleString('en-US')
}

export function day(iso: string | null) {
  if (!iso) return '—'
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
}

export function ResultTag({ run }: { run: Pick<RunView, 'result' | 'status'> }) {
  if (run.status === 'active') return <span className="text-ink-4">Running</span>
  if (!run.result) return <span className="text-ink-4">Not recorded</span>
  return <span className={run.result === 'good' ? 'text-ink-2' : 'font-medium text-ink'}>{RESULT_TEXT[run.result]}</span>
}

function Preview({ preview, onSheet, onDateOrder }: {
  preview: RunSheetPreview
  onSheet: (sheet: string) => void
  onDateOrder: (order: DateOrder) => void
}) {
  const counts = [
    `${preview.rows_read} ${preview.rows_read === 1 ? 'row' : 'rows'} read`,
    `${preview.rows_ready} ready to import`,
    preview.rows_skipped ? `${preview.rows_skipped} skipped` : null,
    preview.duplicates ? `${preview.duplicates} already imported` : null,
    preview.cells_left_out ? `${preview.cells_left_out} ${preview.cells_left_out === 1 ? 'value' : 'values'} left out` : null,
  ].filter(Boolean)
  return (
    <div className="flex flex-col gap-4 border-t border-divider pt-4">
      <p className="m-0 text-[13px] font-medium">{counts.join(' · ')}</p>
      <ImportReading reading={preview} idPrefix="runs" onSheet={onSheet} onDateOrder={onDateOrder} />
      {preview.notes.map((note) => <p key={note} className="m-0 text-[13px] text-ink-3">{note}</p>)}
      {preview.tanks_to_create.length > 0 && (
        <p className="m-0 text-[13px] text-ink-3">
          New tanks to add, with no place on the floor plan: <span className="text-ink">{preview.tanks_to_create.join(', ')}</span>.
        </p>
      )}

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
              columns="44px minmax(0, 1fr) 72px 112px 112px 76px minmax(0, 1fr) 96px"
              headers={['Row', 'Run', 'Tank', 'Spawned', 'Ended', 'Result', 'Broodstock', 'Stocked']}
              empty={null}
            >
              {preview.rows.map((row) => (
                <Row key={row.row}>
                  <span className="tnum text-ink-4">{row.row}</span>
                  <span className="flex min-w-0 items-center gap-2">
                    <span className="min-w-0 truncate text-ink">{row.code}</span>
                    {row.duplicate && <span className="tag">Already imported</span>}
                  </span>
                  <span>{row.tank_id}{row.new_tank ? ' (new)' : ''}</span>
                  <span className="tnum">{day(row.spawn_date)}</span>
                  <span className="tnum">{day(row.end_date)}</span>
                  <span>{RESULT_TEXT[row.result]}</span>
                  <span className="min-w-0 truncate">{row.broodstock ?? '—'}</span>
                  <span className="tnum">{count(row.stocked)}</span>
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

function ImportCard() {
  const [file, setFile] = useState<File | null>(null)
  const [createTanks, setCreateTanks] = useState(true)
  const [sheet, setSheet] = useState('')
  const [dateOrder, setDateOrder] = useState('')
  const input = useRef<HTMLInputElement | null>(null)
  const invalidate = useInvalidateAll()
  const toast = useToast()
  type Options = { create: boolean; sheet: string; dateOrder: string }
  const fields = (options: Options) => ({ create_tanks: options.create ? 'true' : 'false', ...readingFields(options.sheet, options.dateOrder) })
  const preview = useMutation({
    mutationFn: ({ chosen, ...options }: { chosen: File } & Options) => postFile<RunSheetPreview>('/api/runs/preview', chosen, fields(options)),
  })
  const save = useMutation({
    mutationFn: () => postFile<RunSheetImportResult>('/api/runs/import', file as File, fields({ create: createTanks, sheet, dateOrder })),
    onSuccess: async (result) => {
      await invalidate()
      const saved = `${result.rows_saved} ${result.rows_saved === 1 ? 'run' : 'runs'}`
      toast(result.rows_saved ? `Imported ${saved} from ${file?.name}.` : 'Nothing new to import: every run was already saved.')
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
    preview.mutate({ chosen, create: createTanks, sheet: '', dateOrder: '' })
  }
  const changeCreate = (create: boolean) => {
    setCreateTanks(create)
    if (file) preview.mutate({ chosen: file, create, sheet, dateOrder })
  }
  const changeSheet = (next: string) => {
    setSheet(next)
    if (file) preview.mutate({ chosen: file, create: createTanks, sheet: next, dateOrder })
  }
  const changeDateOrder = (next: string) => {
    setDateOrder(next)
    if (file) preview.mutate({ chosen: file, create: createTanks, sheet, dateOrder: next })
  }
  const ready = preview.data?.rows_ready ?? 0
  return (
    <Card
      title="Import a past season"
      note="A CSV or Excel file with one row per run. Columns are matched by name: Run, Tank, Spawn date, End date, Broodstock, Stocked, Set, Outcome, Crash day, Algae and Notes. Other columns keep their own name. Nothing is saved until you press Import."
    >
      <div className="flex flex-col gap-4 p-4">
        <div className="grid grid-cols-2 gap-3 max-[660px]:grid-cols-1">
          <Field id="runs-file" label="File">
            <span className="flex min-w-0 items-center gap-2">
              <button id="runs-file" type="button" className="ghost flex-none max-[660px]:!h-11" onClick={() => input.current?.click()}>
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
          <label className="flex items-start gap-2 self-end pb-1.5 text-[13px] text-ink-2">
            <input type="checkbox" className="mt-0.5" checked={createTanks} onChange={(e) => changeCreate(e.target.checked)} />
            <span>Add tanks the sheet names that aren't set up yet. Otherwise their rows are skipped.</span>
          </label>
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
              {ready === 0 ? 'Nothing to import' : `Import ${ready} ${ready === 1 ? 'run' : 'runs'}`}
            </button>
          </div>
        )}
      </div>
    </Card>
  )
}

function UndoDialog({ item, onClose }: { item: RunImport; onClose: () => void }) {
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const undo = useMutation({
    mutationFn: () => deleteJSON(`/api/runs/imports/${item.id}`),
    onSuccess: async () => {
      await invalidate()
      toast(`Import of ${item.filename} undone.`)
      onClose()
    },
  })
  const saved = `${item.rows_saved} ${item.rows_saved === 1 ? 'run' : 'runs'}`
  const tanks = item.created_tanks.length ? ` and the tanks it added (${item.created_tanks.join(', ')}), unless something else now uses them` : ''
  return (
    <Dialog title={`Undo the import of ${item.filename}?`} onClose={onClose}>
      <form onSubmit={(event) => { event.preventDefault(); undo.mutate() }} className="flex flex-col gap-3 p-4">
        <p className="m-0 text-[13px] leading-normal text-ink-2">
          This deletes the {saved} it saved, with any algae and lab results added to them{tanks}. You can import the file again later.
        </p>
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
  const query = useRunImports()
  const [undoing, setUndoing] = useState<RunImport | null>(null)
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

function RunsCard({ runs }: { runs: RunView[] }) {
  return (
    <Card title="Runs" note="Every larval run, current and past, newest first. Open one to see its whole record.">
      <Table
        columns="minmax(0, 1.2fr) 64px 112px 112px 88px minmax(0, 1fr) 96px 88px"
        headers={['Run', 'Tank', 'Spawned', 'Ended', 'Result', 'Broodstock', 'Stocked', 'Set']}
        empty={runs.length === 0 ? 'No runs yet. Import a past season, or start a batch in a tank.' : null}
      >
        {runs.map((run) => (
          <Row key={run.id}>
            <span className="flex min-w-0 items-center gap-2">
              <Link to={`/runs/${run.id}`} className="min-w-0 truncate text-brand underline-offset-2">{run.code}</Link>
              {run.is_example && <span className="tag">Example data</span>}
            </span>
            <span>{run.tank_id}</span>
            <span className="tnum">{day(run.spawn_date)}</span>
            <span className="tnum">{run.status === 'active' ? '—' : day(run.closed_on)}</span>
            <ResultTag run={run} />
            <span className="min-w-0 truncate">{run.broodstock_source ?? '—'}</span>
            <span className="tnum">{count(run.stocked)}</span>
            <span className="tnum">{count(run.set_count)}</span>
          </Row>
        ))}
      </Table>
    </Card>
  )
}

export default function RunsPage() {
  const query = useRuns()
  if (query.isError) return <><TopBar crumbs={['Runs']} /><ErrorState error={query.error} onRetry={() => query.refetch()} /></>
  if (!query.data) return <><TopBar crumbs={['Runs']} /><LoadingState /></>
  const runs = query.data.runs
  const finished = runs.filter((run) => run.status === 'closed' && run.result).length
  return (
    <>
      <TopBar crumbs={['Runs']} />
      <div className="flex max-w-[1040px] flex-col gap-5 px-7 pt-6 pb-7 max-[660px]:px-4">
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
          <div className="flex min-w-0 flex-[1_1_480px] flex-col gap-1.5">
            <h1 className="text-[28px] leading-[1.15] font-semibold tracking-[-0.025em]">Runs</h1>
            <p className="m-0 max-w-[72ch] text-[15px] leading-[1.55] text-ink-2">
              One record per larval run: broodstock, algae fed, the water during the run, checks, lab results and how it went. With a season
              of runs recorded, Compare shows what the bad runs had in common.
            </p>
          </div>
          <Link to="/runs/compare" className="ghost inline-flex items-center no-underline max-[660px]:!h-11">
            Compare good and bad runs{finished ? ` (${finished})` : ''}
          </Link>
        </div>
        <RunsCard runs={runs} />
        <ImportCard />
        <ImportsCard />
      </div>
    </>
  )
}
