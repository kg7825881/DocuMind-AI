import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { api, body, type Service, type Usage } from '../../api/client.ts'
import { SelectField } from '../../ui/Field.tsx'
import { count, formatDate, formatDuration, formatNumber, formatTime } from '../../ui/format.ts'
import { Waiting } from '../../ui/Notice.tsx'
import { Page, Section } from '../../ui/Page.tsx'
import { DailyChart } from './DailyChart.tsx'

export function OverviewPage() {
  const [days, setDays] = useState(30)
  return (
    <Page title="Overview">
      <Health />
      <Library />
      <Section
        title="Usage"
        actions={
          <SelectField
            label="Period"
            value={days}
            onChange={(event) => setDays(Number(event.target.value))}
          >
            <option value={7}>7 days</option>
            <option value={30}>30 days</option>
            <option value={90}>90 days</option>
          </SelectField>
        }
      >
        <UsageNumbers days={days} />
      </Section>
      <Citations days={days} />
    </Page>
  )
}

function Facts({ children }: { children: ReactNode }) {
  return (
    <dl className="grid gap-x-8 gap-y-3 rounded-lg bg-paper p-5 sm:grid-cols-2 lg:grid-cols-3">
      {children}
    </dl>
  )
}

function Fact({ name, children, note }: { name: string; children: ReactNode; note?: ReactNode }) {
  return (
    <div>
      <dt className="text-muted">{name}</dt>
      <dd>
        <span className="text-lg font-bold">{children}</span>
        {note && <span className="block text-[0.95rem]">{note}</span>}
      </dd>
    </div>
  )
}

const serviceNames: Record<string, { name: string; effect: string }> = {
  answering: { name: 'Answering model', effect: 'Questions fail until it is back.' },
  embedding: {
    name: 'Search model',
    effect: 'New documents wait, and questions are searched by keyword only.',
  },
  reranking: { name: 'Reranking model', effect: 'Answers are less precise.' },
  storage: { name: 'File storage', effect: 'Files cannot be uploaded or opened.' },
  cache: { name: 'Cache and queue', effect: 'Processing starts later than usual.' },
}

const statusNames: Record<Service['status'], string> = {
  working: 'Working',
  down: 'Not responding',
  not_configured: 'Switched off',
}

function Health() {
  const health = useQuery({
    queryKey: ['admin', 'health'],
    queryFn: () => body(api.GET('/api/v1/admin/health')),
    refetchInterval: 30_000,
  })
  if (!health.data) {
    return (
      <Section title="Services">
        <Waiting query={health} what="the state of each service" />
      </Section>
    )
  }
  const { services, queue } = health.data
  const waited = queue.oldest_waiting_seconds ?? 0
  return (
    <Section title="Services">
      <Facts>
        {services.map(({ name, status }) => (
          <Fact
            key={name}
            name={serviceNames[name]?.name ?? name}
            note={status !== 'working' && serviceNames[name]?.effect}
          >
            <span className={status === 'down' ? 'text-bad' : ''}>{statusNames[status]}</span>
          </Fact>
        ))}
        <Fact
          name="Processing queue"
          note={
            waited > 300 &&
            `The oldest has waited ${Math.round(waited / 60)} minutes. Check that the worker runs.`
          }
        >
          {queue.waiting + queue.running === 0
            ? 'Empty'
            : `${formatNumber(queue.running)} running, ${formatNumber(queue.waiting)} waiting`}
        </Fact>
      </Facts>
    </Section>
  )
}

function Library() {
  const query = useQuery({
    queryKey: ['admin', 'overview'],
    queryFn: () => body(api.GET('/api/v1/admin/overview')),
  })
  const overview = query.data
  return (
    <Section title="Library">
      {!overview && <Waiting query={query} what="the library" />}
      {overview && (
        <>
          <Facts>
            <Fact name="Documents ready">{formatNumber(overview.documents_ready)}</Fact>
            <Fact name="Being processed">{formatNumber(overview.documents_processing)}</Fact>
            <Fact name="Failed">{formatNumber(overview.documents_failed)}</Fact>
            <Fact name="Deleted, can be restored">
              {formatNumber(overview.documents_deleted)}
            </Fact>
            <Fact name="Collections">{formatNumber(overview.collections)}</Fact>
            <Fact name="Active people">{formatNumber(overview.people)}</Fact>
          </Facts>
          {overview.failures.length > 0 && (
            <div className="mt-4">
              <h3 className="font-bold">Newest failures</h3>
              <ul className="mt-1 divide-y divide-line">
                {overview.failures.map((failure) => (
                  <li key={failure.document_id} className="py-2">
                    <Link
                      to={`/documents/${failure.document_id}`}
                      className="font-semibold underline underline-offset-4"
                    >
                      {failure.title}
                    </Link>
                    , {formatDate(failure.failed_at)}
                    <span className="block">
                      {failure.error_detail}
                      {failure.active_version !== null &&
                        ` Version ${failure.active_version} is still in use.`}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </Section>
  )
}

function UsageNumbers({ days }: { days: number }) {
  const query = useQuery({
    queryKey: ['admin', 'usage', days],
    queryFn: () => body(api.GET('/api/v1/admin/usage', { params: { query: { days } } })),
    placeholderData: keepPreviousData,
  })
  const usage = query.data
  if (!usage) return <Waiting query={query} what="usage" />
  if (usage.totals.questions === 0) return <p>Nobody asked a question in this period.</p>
  return (
    <>
      <DailyChart days={usage.days} />
      <div className="mt-4">
        <Outcomes usage={usage} />
      </div>
      {usage.comments.length > 0 && (
        <div className="mt-6">
          <h3 className="font-bold">Comments on answers</h3>
          <p className="text-muted">Without who wrote them, or the question.</p>
          <ul className="mt-1 divide-y divide-line">
            {usage.comments.map((comment, index) => (
              <li key={index} className="py-2">
                <p className="max-w-prose whitespace-pre-wrap [overflow-wrap:anywhere]">
                  {comment.comment}
                </p>
                <p className="text-muted">
                  {comment.rating === 'up' ? 'Helpful' : 'Not helpful'},{' '}
                  {formatTime(comment.created_at)}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  )
}

function Outcomes({ usage }: { usage: Usage }) {
  const { totals, search, answer } = usage
  const share = (part: number) => `${Math.round((100 * part) / totals.questions)}% of questions`
  return (
    <Facts>
      <Fact name="Questions" note={`from ${count(usage.people, 'person', 'people')}`}>
        {formatNumber(totals.questions)}
      </Fact>
      <Fact name="Answered with sources" note={share(totals.grounded)}>
        {formatNumber(totals.grounded)}
      </Fact>
      <Fact name="Not found in the documents" note={share(totals.declined)}>
        {formatNumber(totals.declined)}
      </Fact>
      <Fact name="Answered without a source">{formatNumber(totals.uncited)}</Fact>
      <Fact name="Failed">{formatNumber(totals.failed)}</Fact>
      <Fact name="Stopped by the person">{formatNumber(totals.cancelled)}</Fact>
      {search && (
        <Fact name="Time to find passages" note={`95% within ${formatDuration(search.p95)}`}>
          {formatDuration(search.median)}
        </Fact>
      )}
      {answer && (
        <Fact name="Time to a full answer" note={`95% within ${formatDuration(answer.p95)}`}>
          {formatDuration(answer.median)}
        </Fact>
      )}
      <Fact
        name="Tokens"
        note={`${formatNumber(totals.input_tokens)} read, ${formatNumber(totals.output_tokens)} written`}
      >
        {formatNumber(totals.input_tokens + totals.output_tokens)}
      </Fact>
      <Fact name="Rated helpful">{formatNumber(usage.rated_up)}</Fact>
      <Fact name="Rated not helpful">{formatNumber(usage.rated_down)}</Fact>
      <Fact name="With part of the search down">{formatNumber(usage.degraded)}</Fact>
    </Facts>
  )
}

function Citations({ days }: { days: number }) {
  const query = useQuery({
    queryKey: ['admin', 'citations', days],
    queryFn: () =>
      body(api.GET('/api/v1/admin/documents/usage', { params: { query: { days } } })),
    placeholderData: keepPreviousData,
  })
  const usage = query.data
  if (!usage) return <Waiting query={query} what="cited documents" />
  return (
    <div className="mt-10 grid gap-8 md:grid-cols-2">
      <Section title="Most cited documents">
        {usage.most_cited.length === 0 && <p>No answer cited a document in this period.</p>}
        <ul>
          {usage.most_cited.map((document) => (
            <li key={document.document_id} className="flex justify-between gap-4 py-1">
              <Link
                to={`/documents/${document.document_id}`}
                className="min-w-0 underline underline-offset-4 [overflow-wrap:anywhere]"
              >
                {document.title}
              </Link>
              <span className="whitespace-nowrap">{count(document.answers, 'answer')}</span>
            </li>
          ))}
        </ul>
      </Section>
      <div>
        <Section title="Never cited">
          {usage.never_cited_total === 0 ? (
            <p>Every document was cited.</p>
          ) : (
            <p className="mb-1 text-muted">
              {count(usage.never_cited_total, 'document')}
              {usage.never_cited_total > usage.never_cited.length && ', the oldest first'}
            </p>
          )}
          <ul>
            {usage.never_cited.map((document) => (
              <li key={document.document_id} className="py-1">
                <Link
                  to={`/documents/${document.document_id}`}
                  className="underline underline-offset-4 [overflow-wrap:anywhere]"
                >
                  {document.title}
                </Link>
              </li>
            ))}
          </ul>
        </Section>
      </div>
    </div>
  )
}
