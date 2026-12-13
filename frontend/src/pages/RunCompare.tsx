import { Link } from 'react-router-dom'
import { useRunComparison } from '../api/hooks'
import type { CompareFactor, RunComparison } from '../api/types'
import { Card, Row, Table } from '../components/setup/Panels'
import { TopBar } from '../components/shell/TopBar'
import { ErrorState, LoadingState } from '../components/ui'

const SOURCE: Record<string, string> = {
  record: 'Run record', 'run sheet': 'Run sheet', 'water log': 'Water log', 'lab results': 'Lab results', 'algae fed': 'Algae fed',
}
const FACTORS_NOTE = 'Numbers are medians. The p-value is how often a gap this large would turn up if good and bad were shuffled at random; small means less likely to be chance.'

function pText(p: number | null) {
  if (p === null) return '—'
  return p < 0.001 ? 'under 0.001' : p.toFixed(p < 0.01 ? 3 : 2)
}

function NumberFacts({ factor }: { factor: CompareFactor }) {
  return (
    <dl className="m-0 grid grid-cols-6 gap-x-4 gap-y-2 text-[13px] max-[900px]:grid-cols-3">
      {[
        ['Good runs', String(factor.n_good)],
        ['Bad runs', String(factor.n_bad)],
        ['Median, good', factor.median_good_text ?? '—'],
        ['Median, bad', factor.median_bad_text ?? '—'],
        ['Difference', factor.difference_text ?? '—'],
        ['p-value', pText(factor.p_value)],
      ].map(([label, value]) => (
        <div key={label} className="flex flex-col gap-0.5">
          <dt className="text-xs text-ink-4">{label}</dt>
          <dd className="tnum m-0 text-ink">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function CategoryTable({ factor }: { factor: CompareFactor }) {
  return (
    <div className="rounded-card border border-line">
      <Table columns="minmax(0, 1.6fr) 72px 72px 96px" headers={['Value', 'Good', 'Bad', 'Share bad']} empty={null}>
        {factor.rows.map((row) => (
          <Row key={row.value}>
            <span className="min-w-0 truncate text-ink">{row.value}</span>
            <span className="tnum">{row.good}</span>
            <span className="tnum">{row.bad}</span>
            <span className="tnum">{Math.round(row.share_bad)}%</span>
          </Row>
        ))}
      </Table>
    </div>
  )
}

function FactorBlock({ factor }: { factor: CompareFactor }) {
  const quiet = factor.evidence === 'too_little_data' || factor.evidence === 'no_variation'
  return (
    <section aria-label={factor.label} className="flex flex-col gap-2.5 border-t border-divider px-4 py-4 first:border-t-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className={`m-0 text-sm font-semibold ${quiet ? 'text-ink-3' : ''}`}>{factor.label}</h3>
        <span className="text-xs text-ink-4">{SOURCE[factor.source] ?? factor.source}</span>
        <span className="tag ml-auto">{factor.evidence_label}</span>
      </div>
      <p className="m-0 max-w-[80ch] text-[13px] leading-normal text-ink-2">{factor.sentence}</p>
      {factor.kind === 'number' ? <NumberFacts factor={factor} /> : factor.rows.length > 0 && <CategoryTable factor={factor} />}
      {factor.p_value !== null && factor.kind === 'category' && (
        <p className="m-0 text-xs text-ink-4">p-value {pText(factor.p_value)} · {factor.method}</p>
      )}
    </section>
  )
}

function Summary({ data }: { data: RunComparison }) {
  const counts = [
    ['Runs compared', data.n_runs],
    ['Good', data.n_good],
    ['Poor', data.n_poor],
    ['Crashed', data.n_crashed],
  ] as const
  return (
    <div className="flex flex-col gap-3">
      <dl className="m-0 flex flex-wrap gap-x-8 gap-y-2">
        {counts.map(([label, value]) => (
          <div key={label} className="flex flex-col gap-0.5">
            <dt className="text-xs text-ink-4">{label}</dt>
            <dd className="tnum m-0 text-[22px] font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
      <ul className="m-0 flex max-w-[80ch] list-none flex-col gap-1.5 p-0 text-[13px] leading-normal text-ink-2">
        {data.notes.map((note, index) => (
          <li key={note} className={index === 0 && !data.enough_runs ? 'font-medium text-ink' : undefined}>{note}</li>
        ))}
      </ul>
    </div>
  )
}

export default function RunComparePage() {
  const query = useRunComparison()
  const crumbs = ['Runs', 'Compare']
  if (query.isError) return <><TopBar crumbs={crumbs} /><ErrorState error={query.error} onRetry={() => query.refetch()} /></>
  if (!query.data) return <><TopBar crumbs={crumbs} /><LoadingState label="Comparing runs…" /></>
  const data = query.data
  return (
    <>
      <TopBar crumbs={crumbs} />
      <div className="flex max-w-[1040px] flex-col gap-5 px-7 pt-6 pb-7 max-[660px]:px-4">
        <div className="flex flex-col gap-1.5">
          <Link to="/runs" className="text-[13px] text-brand underline-offset-2">All runs</Link>
          <h1 className="text-[28px] leading-[1.15] font-semibold tracking-[-0.025em]">What the bad runs had in common</h1>
          <p className="m-0 max-w-[72ch] text-[15px] leading-[1.55] text-ink-2">
            Finished runs split into good and bad (poor or crashed), and how each factor differed between them, grouped by where it comes from, the clearest difference first in each group.
            A difference is a lead to check, not a cause.
          </p>
        </div>
        <Summary data={data} />
        {data.n_runs === 0 ? (
          <p className="m-0 text-[13px] text-ink-3">
            No finished runs with an outcome yet. <Link to="/runs" className="text-brand underline-offset-2">Import a past season</Link> to compare.
          </p>
        ) : (
          data.groups.map((group, index) => (
            <Card key={group.key} title={group.label} note={index === 0 ? FACTORS_NOTE : undefined}>
              <div className="flex flex-col">
                {data.factors.filter((factor) => factor.group === group.key).map((factor) => <FactorBlock key={factor.key} factor={factor} />)}
              </div>
            </Card>
          ))
        )}
      </div>
    </>
  )
}
