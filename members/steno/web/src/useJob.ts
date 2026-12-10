// The one long job (grouping a recording's voices, deferred enrolment), shared by the
// Transcript and People screens. The server runs it on a thread; the page only polls.
import { getJob, type Job } from './api.ts'
import { usePoll } from './usePoll.ts'

const POLL_MS = 2_000

export type JobState = ReturnType<typeof useJob>

export function useJob() {
  const { data, error, refresh, setData } = usePoll(getJob, POLL_MS)
  const running = data?.state === 'running'
  /** Show a job just started at once, without waiting for the next poll. */
  const started = (job: Job) => { setData(job); refresh() }
  return { job: data ?? null, error, running, started }
}

const KIND = { voices: 'Grouping voices', 'enrol-deferred': 'Deferred enrolment' } as const

/** "Grouping voices on 2026-09-01 09-00-00.mp4: 6 voices, 40 overlapping lines." */
export function jobText(job: Job): string {
  const what = `${KIND[job.kind]}${job.record ? ` on ${job.record.split('/').pop()?.replace(/\.json$/, '')}` : ''}`
  if (job.state === 'running') return `${what} is running…`
  if (job.state === 'failed') return `${what} failed: ${job.error ?? 'no reason given'}`
  const r = job.result
  if (r && 'groups' in r) return `${what}: ${r.groups} voices, ${r.alone} overlapping lines. Name them under Review.`
  if (r && 'voiceprints' in r) return `${what}: ${r.message}${r.not_enrolled.length ? `; ${r.not_enrolled.length} not enrolled` : ''}.`
  return `${what} finished.`
}
