import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { ChangeEvent, FormEvent, ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { deleteJSON, postJSON } from '../api/client'
import { useInvalidateAll, useRun } from '../api/hooks'
import type { RunDetail } from '../api/types'
import { Card, Row, RowActions, SmallButton, Table } from '../components/setup/Panels'
import { TopBar } from '../components/shell/TopBar'
import { useToast } from '../components/toastContext'
import { ErrorState, Field, LoadingState, Spinner } from '../components/ui'
import { RESULT_TEXT, count, day } from './Runs'

const OUTCOME: Record<string, string> = {
  moved_to_setting: 'Moved to setting', harvested: 'Harvested', crashed: 'Crashed', discarded: 'Discarded',
}

function errorText(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

function today() {
  const now = new Date()
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset())
  return now.toISOString().slice(0, 10)
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <span className="text-xs text-ink-4">{label}</span>
      <span className="min-w-0 text-[13px] text-ink">{children}</span>
    </div>
  )
}

function resultText(run: RunDetail) {
  if (run.status === 'active') return 'Still running'
  if (!run.result) return 'Not recorded'
  const from = run.result_from === 'outcome' ? ' (from how it ended)' : ''
  return `${RESULT_TEXT[run.result]}${from}`
}

function RecordCard({ run }: { run: RunDetail }) {
  const extras = Object.entries(run.extra)
  return (
    <Card title="Record" note={run.imported ? 'Imported from a past-season sheet.' : undefined}>
      <div className="grid grid-cols-4 gap-x-4 gap-y-3 p-4 max-[900px]:grid-cols-2">
        <Fact label="Tank">{run.tank_id}{run.line_id ? ` · line ${run.line_id}` : ''}</Fact>
        <Fact label="Spawned">{day(run.spawn_date)}</Fact>
        <Fact label="Ended">{run.status === 'active' ? 'Running' : day(run.closed_on)}</Fact>
        <Fact label="Result">{resultText(run)}</Fact>
        <Fact label="How it ended">{run.outcome ? OUTCOME[run.outcome] ?? run.outcome : '—'}</Fact>
        <Fact label="Broodstock">{run.broodstock_source ?? '—'}</Fact>
        <Fact label="Stocked">{count(run.stocked)}</Fact>
        <Fact label="Set or eyed">{count(run.set_count)}</Fact>
        <Fact label="Crash day">{run.crash_day === null ? '—' : `Day ${run.crash_day}`}</Fact>
        {extras.map(([key, value]) => (
          <Fact key={key} label={key.replace(/_/g, ' ')}>{String(value)}</Fact>
        ))}
        {run.note && <div className="col-span-full"><Fact label="Note">{run.note}</Fact></div>}
      </div>
    </Card>
  )
}

function WaterCard({ run }: { run: RunDetail }) {
  const { water } = run
  const note = water.window
    ? `From ${water.readings} ${water.readings === 1 ? 'reading' : 'readings'} in the water log and checks for ${run.tank_id} or its line, ${day(water.window[0])} to ${day(water.window[1])}.`
    : undefined
  return (
    <Card title="Water during the run" note={note}>
      {water.rows.length ? (
        <div className="grid grid-cols-3 gap-x-4 gap-y-3 p-4 max-[660px]:grid-cols-2">
          {water.rows.map((row) => <Fact key={row.key} label={row.label}><span className="tnum">{row.value}</span></Fact>)}
        </div>
      ) : (
        <p className="m-0 px-4 py-3 text-[13px] text-ink-3">{water.note ?? 'No water readings for this run.'}</p>
      )}
    </Card>
  )
}

function ChecksCard({ run }: { run: RunDetail }) {
  return (
    <Card title="Checks">
      <Table
        columns="64px minmax(0, 1fr) 80px 96px 88px 72px"
        headers={['Day', 'Sampled', 'Dead', 'Abnormal', 'Length', 'Gut']}
        empty={run.checks.length === 0 ? 'No checks were saved for this run.' : null}
      >
        {run.checks.map((check) => (
          <Row key={check.id}>
            <span className="tnum">{check.day}</span>
            <Link to={`/checks/${check.id}`} className="tnum text-brand underline-offset-2">{day(check.sampled_at.slice(0, 10))}</Link>
            <span className="tnum">{check.pct_dead === null ? '—' : `${check.pct_dead.toFixed(1)}%`}</span>
            <span className="tnum">{check.pct_abnormal === null ? '—' : `${check.pct_abnormal.toFixed(1)}%`}</span>
            <span className="tnum">{check.mean_len_um === null ? '—' : `${Math.round(check.mean_len_um)} µm`}</span>
            <span className="tnum">{check.gut === null ? '—' : check.gut.toFixed(2)}</span>
          </Row>
        ))}
      </Table>
    </Card>
  )
}

function useRemove(url: string, what: string) {
  const invalidate = useInvalidateAll()
  const toast = useToast()
  return useMutation({
    mutationFn: () => deleteJSON(url),
    onSuccess: async () => {
      await invalidate()
      toast(`${what} removed.`)
    },
  })
}

function RemoveButton({ url, what, label }: { url: string; what: string; label: string }) {
  const remove = useRemove(url, what)
  return <SmallButton label={label} onClick={() => remove.mutate()}>{remove.isPending ? 'Removing…' : 'Remove'}</SmallButton>
}

function AlgaeCard({ run }: { run: RunDetail }) {
  const [form, setForm] = useState({ fed_on: '', species_or_strain: '', culture_batch: '', amount: '', note: '' })
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const save = useMutation({
    mutationFn: () => postJSON(`/api/runs/${run.id}/algae`, { ...form, fed_on: form.fed_on || null }),
    onSuccess: async () => {
      await invalidate()
      toast('Feeding saved.')
      setForm({ fed_on: '', species_or_strain: '', culture_batch: '', amount: '', note: '' })
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (form.species_or_strain.trim()) save.mutate()
  }
  const set = (key: keyof typeof form) => (event: ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: event.target.value })
  return (
    <Card title="Algae fed">
      <Table
        columns="112px minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 0.8fr) minmax(0, 1fr) 80px"
        headers={['Fed on', 'Species or strain', 'Culture batch', 'Amount', 'Note', '']}
        empty={run.algae.length === 0 ? 'No feedings recorded.' : null}
      >
        {run.algae.map((feed) => (
          <Row key={feed.id}>
            <span className="tnum">{day(feed.fed_on)}</span>
            <span className="min-w-0 truncate text-ink">{feed.species_or_strain}</span>
            <span className="min-w-0 truncate">{feed.culture_batch ?? '—'}</span>
            <span className="min-w-0 truncate">{feed.amount ?? '—'}</span>
            <span className="min-w-0 truncate">{feed.note ?? '—'}</span>
            <RowActions><RemoveButton url={`/api/runs/${run.id}/algae/${feed.id}`} what="Feeding" label={`Remove ${feed.species_or_strain}`} /></RowActions>
          </Row>
        ))}
      </Table>
      <form onSubmit={submit} className="grid grid-cols-5 gap-3 border-t border-divider p-4 max-[900px]:grid-cols-2 max-[660px]:grid-cols-1">
        <Field id="feed-on" label="Fed on">
          <input id="feed-on" type="date" className="field tnum max-[660px]:!h-11" value={form.fed_on} max={today()} min={run.spawn_date} onChange={set('fed_on')} />
        </Field>
        <Field id="feed-name" label="Species or strain">
          <input id="feed-name" className="field max-[660px]:!h-11" value={form.species_or_strain} placeholder="Chaetoceros calcitrans" onChange={set('species_or_strain')} />
        </Field>
        <Field id="feed-culture" label="Culture batch">
          <input id="feed-culture" className="field max-[660px]:!h-11" value={form.culture_batch} onChange={set('culture_batch')} />
        </Field>
        <Field id="feed-amount" label="Amount">
          <input id="feed-amount" className="field max-[660px]:!h-11" value={form.amount} placeholder="40 L" onChange={set('amount')} />
        </Field>
        <Field id="feed-note" label="Note">
          <input id="feed-note" className="field max-[660px]:!h-11" value={form.note} onChange={set('note')} />
        </Field>
        <div className="col-span-full flex flex-wrap items-center justify-end gap-3">
          {save.isError && <p role="alert" className="m-0 flex-1 text-[13px] text-critical-text">{errorText(save.error, "That didn't save.")}</p>}
          <button type="submit" className="solid max-[660px]:!h-11" disabled={!form.species_or_strain.trim() || save.isPending}>
            {save.isPending && <Spinner light />}
            Add feeding
          </button>
        </div>
      </form>
    </Card>
  )
}

function LabCard({ run }: { run: RunDetail }) {
  const empty = { sampled_on: today(), test: '', result: '', lab: '', note: '' }
  const [form, setForm] = useState(empty)
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const save = useMutation({
    mutationFn: () => postJSON(`/api/runs/${run.id}/labs`, form),
    onSuccess: async () => {
      await invalidate()
      toast('Lab result saved.')
      setForm(empty)
    },
  })
  const valid = form.sampled_on !== '' && form.test.trim() !== '' && form.result.trim() !== ''
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  const set = (key: keyof typeof form) => (event: ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: event.target.value })
  return (
    <Card title="Lab results" note="Results as the lab wrote them, for the record and for later comparison.">
      <Table
        columns="112px minmax(0, 1fr) minmax(0, 1.2fr) minmax(0, 0.8fr) minmax(0, 1fr) 80px"
        headers={['Sampled', 'Test', 'Result', 'Lab', 'Note', '']}
        empty={run.labs.length === 0 ? 'No lab results recorded.' : null}
      >
        {run.labs.map((lab) => (
          <Row key={lab.id}>
            <span className="tnum">{day(lab.sampled_on)}</span>
            <span className="min-w-0 truncate text-ink">{lab.test}</span>
            <span className="min-w-0 truncate">{lab.result}</span>
            <span className="min-w-0 truncate">{lab.lab ?? '—'}</span>
            <span className="min-w-0 truncate">{lab.note ?? '—'}</span>
            <RowActions><RemoveButton url={`/api/runs/${run.id}/labs/${lab.id}`} what="Lab result" label={`Remove ${lab.test}`} /></RowActions>
          </Row>
        ))}
      </Table>
      <form onSubmit={submit} className="grid grid-cols-5 gap-3 border-t border-divider p-4 max-[900px]:grid-cols-2 max-[660px]:grid-cols-1">
        <Field id="lab-on" label="Sampled on">
          <input id="lab-on" type="date" className="field tnum max-[660px]:!h-11" value={form.sampled_on} max={today()} onChange={set('sampled_on')} />
        </Field>
        <Field id="lab-test" label="Test">
          <input id="lab-test" className="field max-[660px]:!h-11" value={form.test} placeholder="TCBS plate count" onChange={set('test')} />
        </Field>
        <Field id="lab-result" label="Result">
          <input id="lab-result" className="field max-[660px]:!h-11" value={form.result} placeholder="120 CFU/mL" onChange={set('result')} />
        </Field>
        <Field id="lab-lab" label="Lab">
          <input id="lab-lab" className="field max-[660px]:!h-11" value={form.lab} onChange={set('lab')} />
        </Field>
        <Field id="lab-note" label="Note">
          <input id="lab-note" className="field max-[660px]:!h-11" value={form.note} onChange={set('note')} />
        </Field>
        <div className="col-span-full flex flex-wrap items-center justify-end gap-3">
          {save.isError && <p role="alert" className="m-0 flex-1 text-[13px] text-critical-text">{errorText(save.error, "That didn't save.")}</p>}
          <button type="submit" className="solid max-[660px]:!h-11" disabled={!valid || save.isPending}>
            {save.isPending && <Spinner light />}
            Add lab result
          </button>
        </div>
      </form>
    </Card>
  )
}

export default function RunDetailPage() {
  const { id } = useParams()
  const query = useRun(id)
  const crumbs = ['Runs', query.data?.code ?? 'Run']
  if (query.isError) return <><TopBar crumbs={crumbs} /><ErrorState error={query.error} onRetry={() => query.refetch()} /></>
  if (!query.data) return <><TopBar crumbs={crumbs} /><LoadingState /></>
  const run = query.data
  return (
    <>
      <TopBar crumbs={crumbs} />
      <div className="flex max-w-[1040px] flex-col gap-5 px-7 pt-6 pb-7 max-[660px]:px-4">
        <div className="flex flex-col gap-1.5">
          <Link to="/runs" className="text-[13px] text-brand underline-offset-2">All runs</Link>
          <h1 className="flex flex-wrap items-center gap-3 text-[28px] leading-[1.15] font-semibold tracking-[-0.025em]">
            {run.code}
            {run.is_example && <span className="tag">Example data</span>}
          </h1>
          <p className="m-0 text-[15px] text-ink-2">{run.tank_id} · spawned {day(run.spawn_date)} · {resultText(run).toLowerCase()}</p>
        </div>
        <RecordCard run={run} />
        <WaterCard run={run} />
        <ChecksCard run={run} />
        <AlgaeCard run={run} />
        <LabCard run={run} />
      </div>
    </>
  )
}
