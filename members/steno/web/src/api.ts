// Typed calls to the steno API. The types are generated from FastAPI's OpenAPI
// document (`npm run api`), so a route change the page has not caught up with
// fails `tsc`, not the user.
import type { components } from './api.gen.ts'
import { clipProblem } from './format.ts'

type Schemas = components['schemas']
export type Status = Schemas['Status']
export type ProgressRow = Schemas['ProgressRow']
export type Stage = Schemas['Stage']
export type Recordings = Schemas['Recordings']
export type SearchResults = Schemas['SearchResults']
export type Transcript = Schemas['Transcript']
export type Line = Schemas['Line']
export type ReviewStatus = Schemas['ReviewStatus']
export type ReviewItem = Schemas['ReviewItem']
export type VoiceRecord = Schemas['VoiceRecord']
export type LiveSuggestion = Schemas['LiveSuggestion']
export type ReviewCommit = Schemas['ReviewCommit']
export type Action = Schemas['ReviewAction']['action']
export type Speaker = Schemas['Speaker']
export type Suggestion = Schemas['Suggestion']
export type Ledger = Schemas['Ledger']
export type Priority = Schemas['Priority']
export type Ignores = Schemas['Ignores']
export type Absent = Schemas['Absent']
export type Duplicate = Schemas['Duplicate']
export type CatalogEvent = Schemas['Event']
export type Recent = Schemas['Recent']
export type RecordActions = Schemas['RecordActions']
export type Job = Schemas['Job']
export type People = Schemas['People']
export type Person = Schemas['Person']
export type Score = Schemas['Score']
export type Renamed = Schemas['Renamed']

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  // X-Steno: the API refuses writes without it, which a cross-site page cannot add.
  const response = await fetch(path, { ...init, headers: { ...init?.headers, 'X-Steno': '1' } })
  if (!response.ok) {
    // The API's own words when it has them (review errors carry detail.message).
    const detail = await response.json().then((j: { detail?: { message?: string } }) => j.detail, () => undefined)
    throw new Error(detail?.message ?? `${path} answered ${response.status}`)
  }
  return (await response.json()) as T
}

/** Only the parameters that are set: an empty filter is no filter. */
export const query = (params: Record<string, string | number | undefined>) =>
  new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== '')
    .map(([k, v]) => [k, String(v)])).toString()

export const getStatus = () => call<Status>('/api/status')
export const getProgress = () => call<ProgressRow[]>('/api/progress')
export const putGear = (stage: Stage['stage'], gear: Stage['gear']) =>
  call<Stage[]>('/api/gears', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stage, gear } satisfies Schemas['GearSet']),
  })
export const getRecordings = (params: Record<string, string | number | undefined>) =>
  call<Recordings>(`/api/recordings?${query(params)}`)
export const getSearch = (q: string, offset = 0) =>
  call<SearchResults>(`/api/search?${query({ q, offset })}`)
export const getTranscript = (record: string) =>
  call<Transcript>(`/api/transcript?${query({ record })}`)

const send = <T>(path: string, method: string, body?: unknown) =>
  call<T>(path, { method, headers: { 'Content-Type': 'application/json' },
                  body: body === undefined ? undefined : JSON.stringify(body) })

export const getReview = () => call<ReviewStatus>('/api/review')
/** A session on one recording's voice groups. */
export const startReview = (record: string) => send<ReviewStatus>('/api/review', 'POST', { record } satisfies Schemas['ReviewStart'])
export const getVoiceRecords = () => call<VoiceRecord[]>('/api/review/voices')
/** Take back every name this machine gave a recording, and its voiceprints from it. */
export const resetRecording = (record: string) =>
  send<Schemas['ResetDone']>('/api/review/reset', 'POST', { record } satisfies Schemas['ResetAsk'])
/** `new`: the name is a person steno has not seen. */
export type ActOptions = { new?: boolean }
export const actReview = (item: string, action: Action, name?: string, options: ActOptions = {}) =>
  send<ReviewStatus>('/api/review/actions', 'POST', { item, action, name, new: options.new ?? false } satisfies Schemas['ReviewAction'])
export const undoReview = () => send<ReviewStatus>('/api/review/undo', 'POST')
export const commitReview = () => send<ReviewCommit>('/api/review/commit', 'POST')
export const discardReview = () => send<ReviewStatus>('/api/review', 'DELETE')
/** Who an item sounds like now: the library plus voices named earlier in this session. */
export const getSuggestion = (item: string) => call<LiveSuggestion | null>(`/api/review/suggest?${query({ item })}`)
/** The next free "Unnamed voice <Name>", for a voice nobody can name yet. */
/** Say a person is not in the recording under review (`here` takes it back). */
export const notHere = (name: string, here = false) =>
  send<ReviewStatus>('/api/review/not-here', 'POST', { name, here } satisfies Schemas['NotHereAsk'])
export const getPlaceholder = () => call<string>('/api/review/placeholder')
export const getNames = (record?: string) => call<string[]>(`/api/review/names?${query({ record })}`)

/** A clip can be at most 120 s (the API refuses longer); a longer line plays its start. */
const MAX_CLIP = 120

/** Where a line's audio is. The player loads it directly, so play() runs inside the
 *  click: a fetch first would outlive the click's permission to start audio when the
 *  clip comes from the other machine. */
export const clipUrl = (record: string, start: number, end: number, track?: string, even?: boolean) =>
  `/api/clip?${query({ record, start, end: Math.min(end, start + MAX_CLIP), track, even: even ? 'true' : undefined })}`
/** The same span as video (MP4, with the all-track mix), where the recording has video. */
export const videoUrl = (record: string, start: number, end: number, even?: boolean) =>
  `/api/clip/video?${query({ record, start, end: Math.min(end, start + MAX_CLIP), even: even ? 'true' : undefined })}`

/** Why a clip did not play, in the user's terms: the API's reason if it refused, or
 *  the player's own complaint if the audio was fine. */
export async function clipFailure(url: string, played: unknown): Promise<string> {
  const response = await fetch(url).catch(() => undefined)
  if (!response) return 'steno ui is not answering.'
  if (response.ok) return `The browser would not play it (${played instanceof Error ? played.message : String(played)}).`
  let detail: { reason?: string; message?: string } = {}
  try { detail = ((await response.json()) as { detail?: typeof detail }).detail ?? {} } catch { /* not JSON */ }
  return clipProblem(detail.reason, detail.message ?? `HTTP ${response.status}`)
}

// --- housekeeping: the Catalog screen, a recording's actions, People ---------------------

export const getLedger = () => call<Ledger>('/api/retry')
/** No paths: retry every failure. */
export const retry = (paths?: string[]) =>
  send<Schemas['Retried']>('/api/retry', 'POST', { paths } satisfies Schemas['RetryAsk'])
export const getFirst = () => call<Priority[]>('/api/first')
export const addFirst = (paths: string[]) =>
  send<Priority[]>('/api/first', 'POST', { paths } satisfies Schemas['PriorityAdd'])
export const clearFirst = () => send<Priority[]>('/api/first', 'DELETE')
export const getIgnores = () => call<Ignores>('/api/ignore')
export const addIgnore = (pattern: string) =>
  send<Schemas['Ignored']>('/api/ignore', 'POST', { pattern } satisfies Schemas['IgnoreAdd'])
export const addIgnoreSha = (sha: string) =>
  send<Schemas['Ignored']>('/api/ignore-sha', 'POST', { sha } satisfies Schemas['IgnoreShaAdd'])
export const getAbsent = () => call<Absent[]>('/api/absent')
export const getDuplicates = () => call<Duplicate[]>('/api/duplicates')
export const getLog = (limit = 25) => call<CatalogEvent[]>(`/api/log?${query({ limit })}`)
export const getRecent = (limit = 10) => call<Recent[]>(`/api/recent?${query({ limit })}`)

export const getActions = (record: string) => call<RecordActions>(`/api/actions?${query({ record })}`)
/** A link that downloads the record in a derived format. */
export const renderUrl = (record: string, format: 'txt' | 'srt' | 'vtt' | 'tsv') =>
  `/api/render?${query({ record, format })}`
export const dropRecord = (record: string) =>
  send<Schemas['Dropped']>('/api/drop', 'POST', { record } satisfies Schemas['RecordRef'])
export const deleteMedia = (record: string, confirm: string) =>
  send<Schemas['Deleted']>('/api/delete', 'POST', { record, confirm } satisfies Schemas['DeleteMedia'])
export const ignoreRecord = (record: string) =>
  send<Schemas['Ignored']>('/api/ignore/record', 'POST', { record } satisfies Schemas['RecordRef'])
export const groupVoices = (record: string, force: boolean) =>
  send<Job>('/api/voices', 'POST', { record, force } satisfies Schemas['VoicesAsk'])
export const getJob = () => call<Job | null>('/api/job')

export const getPeople = () => call<People>('/api/people')
export const getScorecard = () => call<Score[]>('/api/people/scorecard')
export const renamePerson = (old: string, name: string, newPerson: boolean) =>
  send<Renamed>('/api/people/rename', 'POST',
                { old, new: name, new_person: newPerson, dry_run: false } satisfies Schemas['RenameAsk'])
export const enrolDeferred = () => send<Job>('/api/review/enrol-deferred', 'POST')
