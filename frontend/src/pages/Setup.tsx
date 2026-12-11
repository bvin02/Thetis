import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { CSSProperties, FormEvent, ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { postJSON } from '../api/client'
import { useInvalidateAll, useSetup } from '../api/hooks'
import type { Consent, SetupHatchery, SetupLine, SetupRoom, SetupTank } from '../api/types'
import { DeleteDialog, LineDialog, RoomDialog, TankDialog } from '../components/setup/SetupDialogs'
import { TopBar } from '../components/shell/TopBar'
import { StartBatchDialog } from '../components/tank/BatchDialogs'
import { useToast } from '../components/toastContext'
import { ErrorState, Field, LoadingState, Spinner } from '../components/ui'

type Open =
  | { type: 'room'; room?: SetupRoom }
  | { type: 'line'; line?: SetupLine }
  | { type: 'tank'; tank?: SetupTank }
  | { type: 'delete'; path: string; label: string; blocker: string | null }
  | { type: 'batch'; tankId: string }

const STATUS: Record<string, string> = { active: 'Active', empty: 'Empty', cleaning: 'Cleaning' }

function Card({ title, note, action, children }: { title: string; note?: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-card border border-line">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-divider px-4 py-3">
        <div className="flex min-w-0 flex-[1_1_240px] flex-col gap-0.5">
          <h2 className="text-sm font-semibold">{title}</h2>
          {note && <span className="text-xs leading-[1.45] text-ink-4">{note}</span>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

/** Rows share the header's columns. With no rows, the empty text stands in. */
function Table({ columns, headers, empty, children }: { columns: string; headers: string[]; empty: string | null; children: ReactNode }) {
  if (empty) return <p className="m-0 px-4 py-3 text-[13px] text-ink-3">{empty}</p>
  return (
    <div className="overflow-x-auto">
      <div className="flex min-w-[600px] flex-col text-[13px]" style={{ '--cols': columns } as CSSProperties}>
        <div aria-hidden="true" className="grid gap-3 border-b border-divider px-4 py-2.5 text-xs text-ink-4 [grid-template-columns:var(--cols)]">
          {headers.map((header, index) => <span key={index}>{header}</span>)}
        </div>
        <div className="flex flex-col">{children}</div>
      </div>
    </div>
  )
}

function Row({ children }: { children: ReactNode }) {
  return <div className="grid min-h-10 items-center gap-3 border-t border-divider px-4 py-1.5 text-ink-2 [grid-template-columns:var(--cols)] first:border-t-0">{children}</div>
}

function RowActions({ children }: { children: ReactNode }) {
  return <span className="flex justify-end gap-1.5">{children}</span>
}

function SmallButton({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return <button type="button" className="ghost !h-7 !px-2.5 !text-xs" aria-label={label} onClick={onClick}>{children}</button>
}

function HatcheryCard({ hatchery }: { hatchery: SetupHatchery | null }) {
  const [name, setName] = useState(hatchery?.name ?? '')
  const [userName, setUserName] = useState(hatchery?.user_name ?? '')
  const [initials, setInitials] = useState(hatchery?.user_initials ?? '')
  const [role, setRole] = useState(hatchery?.user_role ?? '')
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const save = useMutation({
    mutationFn: () => postJSON('/api/setup/hatchery', { name, user_name: userName, user_initials: initials, user_role: role }, 'PUT'),
    onSuccess: async () => {
      await invalidate()
      toast('Hatchery details saved.')
    },
  })
  const valid = name.trim() !== '' && userName.trim() !== '' && role.trim() !== ''
  const changed = !hatchery || name !== hatchery.name || userName !== hatchery.user_name || initials !== hatchery.user_initials || role !== hatchery.user_role
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  const guess = userName.trim().split(/\s+/).slice(0, 2).map((part) => part[0] ?? '').join('').toUpperCase()
  return (
    <Card title="Hatchery" note="The name shows in the sidebar. Your name is recorded on the checks you save and the decisions you make.">
      <form onSubmit={submit} className="grid grid-cols-2 gap-3 p-4 max-[660px]:grid-cols-1">
        <Field id="hatchery-name" label="Hatchery name">
          <input id="hatchery-name" className="field max-[660px]:!h-11" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder="Cove Shellfish" />
        </Field>
        <Field id="user-name" label="Your name">
          <input id="user-name" className="field max-[660px]:!h-11" value={userName} maxLength={60} onChange={(e) => setUserName(e.target.value)} placeholder="Sam Lee" />
        </Field>
        <Field id="user-role" label="Your role">
          <input id="user-role" className="field max-[660px]:!h-11" value={role} maxLength={60} onChange={(e) => setRole(e.target.value)} placeholder="Hatchery manager" />
        </Field>
        <Field id="user-initials" label="Initials (optional)">
          <input id="user-initials" className="field max-[660px]:!h-11" value={initials} maxLength={3} onChange={(e) => setInitials(e.target.value.toUpperCase())} placeholder={guess || 'SL'} />
        </Field>
        <div className="col-span-full flex flex-wrap items-center justify-end gap-3">
          {save.isError && <p role="alert" className="m-0 flex-1 text-[13px] text-critical-text">{save.error instanceof Error ? save.error.message : "That didn't save."}</p>}
          <button type="submit" className="solid max-[660px]:!h-11" disabled={!valid || !changed || save.isPending}>
            {save.isPending && <Spinner light />}
            Save details
          </button>
        </div>
      </form>
    </Card>
  )
}

function ConsentCard({ consent, canChange }: { consent: Consent; canChange: boolean }) {
  const invalidate = useInvalidateAll()
  const toast = useToast()
  const change = useMutation({
    mutationFn: (on: boolean) => postJSON<Consent>('/api/setup/consent', { on }, 'PUT'),
    onSuccess: async (result) => {
      await invalidate()
      toast(result.on ? 'Sharing for model training is on.' : 'Sharing for model training is off. Nothing more will be used.')
    },
  })
  return (
    <Card title="Sharing for model training" action={<span className="tag">{consent.on ? 'On' : 'Off'}</span>}>
      <div className="flex flex-col items-start gap-3 p-4">
        <p className="m-0 max-w-[72ch] text-[13px] leading-normal text-ink-2">{consent.text}</p>
        <span className="text-xs text-ink-4">{consent.status_text}</span>
        {change.isError && <p role="alert" className="m-0 text-[13px] text-critical-text">{change.error instanceof Error ? change.error.message : "That didn't save."}</p>}
        {consent.on ? (
          <button type="button" className="ghost max-[660px]:!h-11" disabled={change.isPending} onClick={() => change.mutate(false)}>
            {change.isPending && <Spinner />}
            Turn off
          </button>
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="solid max-[660px]:!h-11" disabled={!canChange || change.isPending} onClick={() => change.mutate(true)}>
              {change.isPending && <Spinner light />}
              Agree and turn on
            </button>
            {!canChange && <span className="text-xs text-ink-4">Save the hatchery details first, so the record shows who agreed.</span>}
          </div>
        )}
      </div>
    </Card>
  )
}

export default function SetupPage() {
  const query = useSetup()
  const [open, setOpen] = useState<Open | null>(null)
  const close = () => setOpen(null)

  if (query.isError) return <><TopBar crumbs={['Setup']} /><ErrorState error={query.error} onRetry={() => query.refetch()} /></>
  if (!query.data) return <><TopBar crumbs={['Setup']} /><LoadingState /></>
  const { hatchery, rooms, lines, tanks, consent } = query.data
  const roomName = Object.fromEntries(rooms.map((r) => [r.id, r.name]))
  const lineName = Object.fromEntries(lines.map((l) => [l.id, l.name]))
  const remove = (path: string, label: string, blocker: string | null) => setOpen({ type: 'delete', path, label, blocker })

  return (
    <>
      <TopBar crumbs={['Setup']} />
      <div className="flex max-w-[960px] flex-col gap-5 px-7 pt-6 pb-7 max-[660px]:px-4">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-[28px] leading-[1.15] font-semibold tracking-[-0.025em]">Setup</h1>
          <p className="m-0 max-w-[72ch] text-[15px] leading-[1.55] text-ink-2">Your hatchery, its rooms, seawater lines and tanks, and what Thetis may do with your photos.</p>
        </div>

        <HatcheryCard key={hatchery ? `${hatchery.name}|${hatchery.user_name}|${hatchery.user_initials}|${hatchery.user_role}` : 'new'} hatchery={hatchery} />
        <ConsentCard consent={consent} canChange={hatchery !== null} />

        <Card
          title="Rooms"
          note="Larval rooms and setting rooms follow different rules."
          action={<button type="button" className="ghost max-[660px]:!h-11" onClick={() => setOpen({ type: 'room' })}>Add room</button>}
        >
          <Table
            columns="64px minmax(0, 1.4fr) 96px minmax(0, 1fr) 128px"
            headers={['Id', 'Name', 'Kind', 'Tanks', '']}
            empty={rooms.length === 0 ? 'No rooms yet.' : null}
          >
            {rooms.map((room) => (
              <Row key={room.id}>
                <span className="mono font-semibold text-ink">{room.id}</span>
                <span className="min-w-0">{room.name}</span>
                <span>{room.kind === 'setting' ? 'Setting' : 'Larval'}</span>
                <span className="min-w-0">{room.tank_ids.join(', ') || '—'}</span>
                <RowActions>
                  <SmallButton label={`Edit ${room.name}`} onClick={() => setOpen({ type: 'room', room })}>Edit</SmallButton>
                  <SmallButton label={`Delete ${room.name}`} onClick={() => remove(`/api/setup/rooms/${room.id}`, room.name, room.delete_blocker)}>Delete</SmallButton>
                </RowActions>
              </Row>
            ))}
          </Table>
        </Card>

        <Card
          title="Seawater lines"
          note="Tanks on one line share its water, so a water problem on a line shows on all of them."
          action={<button type="button" className="ghost max-[660px]:!h-11" onClick={() => setOpen({ type: 'line' })}>Add line</button>}
        >
          <Table
            columns="64px minmax(0, 1.4fr) minmax(0, 1.4fr) 128px"
            headers={['Id', 'Name', 'Feeds', '']}
            empty={lines.length === 0 ? 'No seawater lines yet.' : null}
          >
            {lines.map((line) => (
              <Row key={line.id}>
                <span className="mono font-semibold text-ink">{line.id}</span>
                <span className="min-w-0">{line.name}</span>
                <span className="min-w-0">{line.tank_ids.join(', ') || '—'}</span>
                <RowActions>
                  <SmallButton label={`Edit ${line.name}`} onClick={() => setOpen({ type: 'line', line })}>Edit</SmallButton>
                  <SmallButton label={`Delete ${line.name}`} onClick={() => remove(`/api/setup/lines/${line.id}`, line.name, line.delete_blocker)}>Delete</SmallButton>
                </RowActions>
              </Row>
            ))}
          </Table>
        </Card>

        <Card
          title="Tanks"
          note="Tanks added here show on every page and in the Floor's Table view. They aren't drawn on the floor plan."
          action={
            <button type="button" className="ghost max-[660px]:!h-11" disabled={rooms.length === 0} onClick={() => setOpen({ type: 'tank' })}>
              Add tank
            </button>
          }
        >
          <Table
            columns="80px minmax(0, 1.2fr) minmax(0, 1fr) 84px 72px 208px"
            headers={['Tank', 'Room', 'Line', 'Volume', 'Status', '']}
            empty={tanks.length > 0 ? null : rooms.length === 0 ? 'Add a room first, then its tanks.' : 'No tanks yet.'}
          >
            {tanks.map((tank) => (
              <Row key={tank.id}>
                <Link to={`/tanks/${tank.id}`} className="mono font-semibold text-ink underline-offset-2">{tank.id}</Link>
                <span className="min-w-0">{roomName[tank.room_id] ?? tank.room_id}</span>
                <span className="min-w-0">{tank.line_id ? lineName[tank.line_id] ?? tank.line_id : 'No line'}</span>
                <span className="tnum">{tank.volume_l.toLocaleString('en-US')} L</span>
                <span>{STATUS[tank.status] ?? tank.status}</span>
                <RowActions>
                  {tank.status !== 'active' && <SmallButton label={`Start a batch in ${tank.id}`} onClick={() => setOpen({ type: 'batch', tankId: tank.id })}>Start batch</SmallButton>}
                  <SmallButton label={`Edit ${tank.id}`} onClick={() => setOpen({ type: 'tank', tank })}>Edit</SmallButton>
                  <SmallButton label={`Delete ${tank.id}`} onClick={() => remove(`/api/setup/tanks/${tank.id}`, tank.id, tank.delete_blocker)}>Delete</SmallButton>
                </RowActions>
              </Row>
            ))}
          </Table>
        </Card>
      </div>

      {open?.type === 'room' && <RoomDialog room={open.room} onClose={close} />}
      {open?.type === 'line' && <LineDialog line={open.line} onClose={close} />}
      {open?.type === 'tank' && <TankDialog tank={open.tank} rooms={rooms} lines={lines} onClose={close} />}
      {open?.type === 'delete' && <DeleteDialog path={open.path} label={open.label} blocker={open.blocker} onClose={close} />}
      {open?.type === 'batch' && <StartBatchDialog tankId={open.tankId} onClose={close} />}
    </>
  )
}
