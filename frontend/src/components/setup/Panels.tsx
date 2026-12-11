import type { CSSProperties, ReactNode } from 'react'

/** The titled panels and tables of Setup and the Water log. */
export function Card({ title, note, action, children }: { title: string; note?: ReactNode; action?: ReactNode; children: ReactNode }) {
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
export function Table({ columns, headers, empty, children }: { columns: string; headers: string[]; empty: string | null; children: ReactNode }) {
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

export function Row({ children }: { children: ReactNode }) {
  return <div className="grid min-h-10 items-center gap-3 border-t border-divider px-4 py-1.5 text-ink-2 [grid-template-columns:var(--cols)] first:border-t-0">{children}</div>
}

export function RowActions({ children }: { children: ReactNode }) {
  return <span className="flex justify-end gap-1.5">{children}</span>
}

export function SmallButton({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return <button type="button" className="ghost !h-7 !px-2.5 !text-xs" aria-label={label} onClick={onClick}>{children}</button>
}
