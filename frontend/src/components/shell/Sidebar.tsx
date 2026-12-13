import { LogOut } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { useFloor, useSession, useSignOut } from '../../api/hooks'
import { LevelSwatch } from '../ui'

const ICON = { width: 16, height: 16, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.75, 'aria-hidden': true } as const

const NAV: { to: string; label: string; end?: boolean; icon: ReactNode }[] = [
  {
    to: '/', label: 'Floor', end: true,
    icon: <svg {...ICON}><rect x="3" y="3" width="18" height="18" rx="2" /><circle cx="9" cy="9" r="2.5" /><circle cx="15.5" cy="9" r="2.5" /><path d="M3 14h18" /></svg>,
  },
  {
    to: '/advisor', label: 'Advisor',
    icon: <svg {...ICON}><path d="M9.5 18h5M10.5 21h3" /><path d="M12 3a6 6 0 0 0-4 10.5c.8.8 1.3 1.6 1.4 2.5h5.2c.1-.9.6-1.7 1.4-2.5A6 6 0 0 0 12 3z" /></svg>,
  },
  {
    to: '/checks', label: 'Checks',
    icon: <svg {...ICON}><path d="M9 3h6M10 3v6l-5 9a2 2 0 0 0 2 3h10a2 2 0 0 0 2-3l-5-9V3" /></svg>,
  },
  {
    to: '/decisions', label: 'Decisions',
    icon: <svg {...ICON}><path d="M4 13h4l2 3h4l2-3h4" /><path d="M5 13l2-8h10l2 8v6H5z" /></svg>,
  },
  {
    to: '/photos', label: 'Photo library',
    icon: <svg {...ICON}><rect x="3" y="5" width="18" height="14" rx="2" /><circle cx="9" cy="11" r="2" /><path d="M21 17l-5-5-8 7" /></svg>,
  },
  {
    to: '/water', label: 'Water log',
    icon: <svg {...ICON}><path d="M12 3c3.5 4.2 6 7.6 6 10.5a6 6 0 0 1-12 0C6 10.6 8.5 7.2 12 3z" /><path d="M9.5 14.5a2.5 2.5 0 0 0 2.5 2.5" /></svg>,
  },
  {
    to: '/runs', label: 'Runs',
    icon: <svg {...ICON}><path d="M4 5h16M4 12h16M4 19h10" /><path d="M18 16l2 3-2 3" /></svg>,
  },
  {
    to: '/setup', label: 'Setup',
    icon: <svg {...ICON}><path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4" /></svg>,
  },
]

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { data } = useFloor()
  const location = useLocation()
  const activeRoom = location.pathname === '/' ? new URLSearchParams(location.search).get('room') : null
  const waiting = data?.decisions_waiting ?? 0
  const user = data?.user
  const { data: session } = useSession()
  const signOut = useSignOut()
  return (
    <div className="flex h-full flex-col gap-5 px-3 py-4">
      <div className="flex items-center gap-2.5 rounded-control px-2 py-1.5">
        <span className="grid h-7 w-7 flex-none place-items-center rounded-control bg-brand">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2" aria-hidden="true">
            <circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3" />
          </svg>
        </span>
        <span className="flex min-w-0 flex-1 flex-col leading-[1.25]">
          <span className="truncate text-[13px] font-semibold">{data?.hatchery.name ?? 'Thetis'}</span>
          {data?.seeded && <span className="truncate text-xs text-ink-4">Thetis</span>}
        </span>
      </div>

      <nav aria-label="Main" className="flex flex-col gap-0.5">
        {NAV.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            onClick={onNavigate}
            className={({ isActive }) =>
              `nav flex h-8 items-center gap-2.5 rounded-control px-2.5 text-sm no-underline max-[899px]:h-11 ${isActive ? 'font-medium text-ink' : 'text-ink-2'}`
            }
          >
            {({ isActive }) => (
              <>
                <span className={isActive ? 'text-brand' : ''}>{item.icon}</span>
                <span className="flex-1">{item.label}</span>
                {item.to === '/decisions' && waiting > 0 && (
                  <span
                    aria-label={`${waiting} ${waiting === 1 ? 'decision' : 'decisions'} waiting`}
                    className="tnum box-border grid h-5 min-w-5 place-items-center rounded-full bg-ink px-1.5 text-[11px] font-semibold text-white"
                  >
                    {waiting}
                  </span>
                )}
              </>
            )}
          </NavLink>
        ))}
      </nav>

      {data && data.rooms.length > 0 && (
        <div className="flex flex-col gap-0.5">
          <span className="px-2.5 pb-2 text-xs font-medium text-ink-4">Rooms</span>
          {data.rooms.map((room) => {
            const isActive = activeRoom === room.id
            return (
              <Link
                key={room.id}
                to={isActive ? '/' : `/?room=${room.id}`}
                onClick={onNavigate}
                aria-current={isActive ? 'page' : undefined}
                className={`nav flex h-8 items-center gap-2.5 rounded-control px-2.5 text-[13px] no-underline max-[899px]:h-11 ${isActive ? 'font-medium text-ink' : 'text-ink-2'}`}
              >
                <LevelSwatch level={room.worst_level} size={8} />
                <span className="flex-1">{room.name}</span>
                <span className="tnum text-xs text-ink-4">{room.tank_count}</span>
              </Link>
            )
          })}
        </div>
      )}

      <div className="mt-auto flex flex-col gap-0.5">
        {user && user.name && (
          <div className="flex items-center gap-2.5 px-2.5 py-2">
            <span className="grid h-7 w-7 flex-none place-items-center rounded-full bg-[#D9E1E6] text-[11px] font-semibold text-ink-2">{user.initials}</span>
            <span className="flex flex-col leading-[1.25]">
              <span className="text-[13px] font-medium">{user.name}</span>
              <span className="text-xs text-ink-4">{user.role}</span>
            </span>
          </div>
        )}
        {session?.required && (
          <button
            type="button"
            className="nav flex h-8 items-center gap-2.5 rounded-control border-0 bg-transparent px-2.5 text-left text-[13px] text-ink-2 max-[899px]:h-11"
            disabled={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            <LogOut size={16} strokeWidth={1.75} aria-hidden="true" />
            Sign out
          </button>
        )}
      </div>
    </div>
  )
}
