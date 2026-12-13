import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { deleteJSON, postJSON } from '../../api/client'
import { useInvalidateAll } from '../../api/hooks'
import type { SetupLine, SetupRoom, SetupTank } from '../../api/types'
import { Dialog } from '../Dialog'
import { useToast } from '../toastContext'
import { Field, Spinner } from '../ui'

/** Saves, then refreshes every page and says what changed. */
function useSave<T>(send: () => Promise<T>, done: string, onClose: () => void) {
  const invalidate = useInvalidateAll()
  const toast = useToast()
  return useMutation({
    mutationFn: send,
    onSuccess: async () => {
      await invalidate()
      toast(done)
      onClose()
    },
  })
}

function Footer({ error, pending, disabled, label, onClose }: { error: unknown; pending: boolean; disabled: boolean; label: string; onClose: () => void }) {
  return (
    <>
      {error != null && <p role="alert" className="m-0 text-[13px] text-critical-text">{error instanceof Error ? error.message : "That didn't save."}</p>}
      <div className="flex justify-end gap-2 pt-1">
        <button type="button" className="ghost max-[660px]:!h-11" onClick={onClose}>Cancel</button>
        <button type="submit" className="solid max-[660px]:!h-11" disabled={disabled || pending}>
          {pending && <Spinner light />}
          {label}
        </button>
      </div>
    </>
  )
}

/** Only when adding: an id can't change once pages, batches and checks use it. */
function IdField({ id, value, onChange, placeholder, hint }: { id: string; value: string; onChange: (value: string) => void; placeholder: string; hint: string }) {
  return (
    <Field id={id} label="Id">
      <input
        id={id} className="field mono max-[660px]:!h-11" value={value} maxLength={12}
        onChange={(e) => onChange(e.target.value.toUpperCase())} placeholder={placeholder} aria-describedby={`${id}-hint`}
      />
      <span id={`${id}-hint`} className="text-xs text-ink-4">{hint}</span>
    </Field>
  )
}

export function RoomDialog({ room, onClose }: { room?: SetupRoom; onClose: () => void }) {
  const [id, setId] = useState(room?.id ?? '')
  const [name, setName] = useState(room?.name ?? '')
  const [kind, setKind] = useState(room?.kind ?? 'larval')
  const [caption, setCaption] = useState(room?.caption ?? '')
  const body = { name, kind, caption: caption.trim() || null }
  const save = useSave(
    () => (room ? postJSON(`/api/setup/rooms/${room.id}`, body, 'PUT') : postJSON('/api/setup/rooms', { id, ...body })),
    room ? `${name.trim()} saved.` : `${name.trim()} added.`,
    onClose,
  )
  const valid = id.trim() !== '' && name.trim() !== ''
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  return (
    <Dialog title={room ? `Edit ${room.name}` : 'Add a room'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3 p-4">
        {!room && <IdField id="room-id" value={id} onChange={setId} placeholder="C" hint="A short code, such as C. Letters, digits and dashes." />}
        <Field id="room-name" label="Name">
          <input id="room-name" className="field max-[660px]:!h-11" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder="Larval room C" />
        </Field>
        <Field id="room-kind" label="Kind">
          <select id="room-kind" className="field max-[660px]:!h-11" value={kind} onChange={(e) => setKind(e.target.value as SetupRoom['kind'])}>
            <option value="larval">Larval room</option>
            <option value="setting">Setting room</option>
          </select>
        </Field>
        <Field id="room-caption" label="Caption (optional)">
          <input id="room-caption" className="field max-[660px]:!h-11" value={caption} maxLength={40} onChange={(e) => setCaption(e.target.value)} placeholder="4 × 1,000 L" />
        </Field>
        <Footer error={save.error} pending={save.isPending} disabled={!valid} label={room ? 'Save room' : 'Add room'} onClose={onClose} />
      </form>
    </Dialog>
  )
}

export function LineDialog({ line, onClose }: { line?: SetupLine; onClose: () => void }) {
  const [id, setId] = useState(line?.id ?? '')
  const [name, setName] = useState(line?.name ?? '')
  const save = useSave(
    () => (line ? postJSON(`/api/setup/lines/${line.id}`, { name }, 'PUT') : postJSON('/api/setup/lines', { id, name })),
    line ? `${name.trim()} saved.` : `${name.trim()} added.`,
    onClose,
  )
  const valid = /^L[1-9][0-9]{0,2}$/.test(id.trim()) && name.trim() !== ''
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  return (
    <Dialog title={line ? `Edit ${line.name}` : 'Add a seawater line'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3 p-4">
        {!line && <IdField id="line-id" value={id} onChange={setId} placeholder="L3" hint="L and a number, such as L3. Advice calls it Line 3." />}
        <Field id="line-name" label="Name">
          <input id="line-name" className="field max-[660px]:!h-11" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} placeholder="Line 3" />
        </Field>
        <Footer error={save.error} pending={save.isPending} disabled={!valid} label={line ? 'Save line' : 'Add line'} onClose={onClose} />
      </form>
    </Dialog>
  )
}

export function TankDialog({ tank, rooms, lines, onClose }: { tank?: SetupTank; rooms: SetupRoom[]; lines: SetupLine[]; onClose: () => void }) {
  const [id, setId] = useState(tank?.id ?? '')
  const [roomId, setRoomId] = useState(tank?.room_id ?? rooms[0]?.id ?? '')
  const [lineId, setLineId] = useState(tank?.line_id ?? '')
  const [volume, setVolume] = useState(tank ? String(tank.volume_l) : '')
  const body = { room_id: roomId, line_id: lineId || null, volume_l: Number(volume) }
  const save = useSave(
    () => (tank ? postJSON(`/api/setup/tanks/${tank.id}`, body, 'PUT') : postJSON('/api/setup/tanks', { id, ...body })),
    tank ? `${tank.id} saved.` : `${id.trim()} added. Start a batch in it from its page.`,
    onClose,
  )
  const valid = id.trim() !== '' && roomId !== '' && Number(volume) > 0
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (valid) save.mutate()
  }
  return (
    <Dialog title={tank ? `Edit ${tank.id}` : 'Add a tank'} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3 p-4">
        {!tank && <IdField id="tank-id" value={id} onChange={setId} placeholder="T-11" hint="As it's marked on the tank, such as T-11." />}
        <Field id="tank-room" label="Room">
          <select id="tank-room" className="field max-[660px]:!h-11" value={roomId} onChange={(e) => setRoomId(e.target.value)}>
            {rooms.map((room) => <option key={room.id} value={room.id}>{room.name}</option>)}
          </select>
        </Field>
        <Field id="tank-line" label="Seawater line">
          <select id="tank-line" className="field max-[660px]:!h-11" value={lineId} onChange={(e) => setLineId(e.target.value)}>
            <option value="">No line</option>
            {lines.map((line) => <option key={line.id} value={line.id}>{line.name}</option>)}
          </select>
        </Field>
        <Field id="tank-volume" label="Volume (L)">
          <input id="tank-volume" type="number" min="1" step="any" inputMode="decimal" className="field tnum max-[660px]:!h-11" value={volume} onChange={(e) => setVolume(e.target.value)} placeholder="2000" />
        </Field>
        <Footer error={save.error} pending={save.isPending} disabled={!valid} label={tank ? 'Save tank' : 'Add tank'} onClose={onClose} />
      </form>
    </Dialog>
  )
}

export function DeleteDialog({ path, label, blocker, onClose }: { path: string; label: string; blocker: string | null; onClose: () => void }) {
  const remove = useSave(() => deleteJSON(path), `${label} deleted.`, onClose)
  const submit = (event: FormEvent) => {
    event.preventDefault()
    remove.mutate()
  }
  if (blocker) {
    return (
      <Dialog title={`Can't delete ${label}`} onClose={onClose}>
        <div className="flex flex-col gap-3 p-4">
          <p className="m-0 text-[13px] leading-normal text-ink-2">{blocker}</p>
          <div className="flex justify-end pt-1">
            <button type="button" className="ghost max-[660px]:!h-11" onClick={onClose}>Close</button>
          </div>
        </div>
      </Dialog>
    )
  }
  return (
    <Dialog title={`Delete ${label}?`} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3 p-4">
        <p className="m-0 text-[13px] leading-normal text-ink-2">Nothing else refers to it, so nothing else changes. This can't be undone.</p>
        <Footer error={remove.error} pending={remove.isPending} disabled={false} label="Delete" onClose={onClose} />
      </form>
    </Dialog>
  )
}
