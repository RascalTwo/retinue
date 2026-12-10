// The screens' arithmetic and wording, kept out of components so it can be tested alone.
import type { components } from './api.gen.ts'

type Speaker = components['schemas']['Speaker']

/** An error's message, whatever was thrown. */
export function errorText(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

/** "3 h 20 min", "12 min", "under a minute". */
export function duration(seconds: number): string {
  if (seconds < 60) return 'under a minute'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  if (hours >= 48) return `${Math.round(hours / 24)} days`
  const rest = minutes % 60
  return rest ? `${hours} h ${rest} min` : `${hours} h`
}

/** Seconds left at the sweep's measured median, or null when it has not measured one. */
export function eta(queued: number, pace: { seconds_per_file: number } | null): number | null {
  return pace ? queued * pace.seconds_per_file : null
}

/** "just now", "4 min ago", "3 h ago", "2 days ago". */
export function ago(then: Date, now: Date = new Date()): string {
  const seconds = (now.getTime() - then.getTime()) / 1000
  return seconds < 60 ? 'just now' : `${duration(seconds)} ago`
}

/** The last component of a path from either machine: the PC sends backslashes. */
export function fileName(path: string): string {
  return path.split(/[\\/]/).pop() || path
}

/** Whole-percent share done, floored so 99.6% never reads as finished. */
export function percent(done: number, queued: number): number {
  const total = done + queued
  return total ? Math.floor((100 * done) / total) : 100
}

/** "04:05", or "1:02:03" past the hour: a transcript line's timestamp. */
export function clock(seconds: number): string {
  const s = Math.floor(seconds)
  const mm = String(Math.floor(s / 60) % 60).padStart(2, '0')
  const ss = String(s % 60).padStart(2, '0')
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mm}:${ss}` : `${mm}:${ss}`
}

/** "2026-09-01 09:00" from the API's recorded ("…T09:00:00", a bare day, or null). */
export function recordedLabel(recorded: string | null): string {
  return recorded ? recorded.replace('T', ' ').slice(0, 16) : 'undated'
}

type Speakerish = Pick<Speaker, 'name' | 'source' | 'verdict'> | null

/** What each review answer reads as: one map for the counts, a decision and a verdict. */
const ANSWER = { confirm: 'confirmed', rename: 'renamed', several: 'several people', reject: 'not a person', unknown: 'unknown person' } as const
type Answer = keyof typeof ANSWER

/** "1 confirmed, 2 not a person", in a fixed order; "no decisions yet" when empty. */
export function countsText(counts: Record<string, number>): string {
  return (Object.keys(ANSWER) as Answer[]).filter(k => counts[k])
    .map(k => `${counts[k]} ${ANSWER[k]}`).join(', ') || 'no decisions yet'
}

/** A label in words: the name a person gave, their verdict, or "unknown". */
export function speakerText(speaker: Speakerish): string {
  if (speaker?.verdict) return ANSWER[speaker.verdict]
  return speaker?.name ?? 'unknown'
}

/** Text cut at the search's [start, end) marks: highlighted and plain runs in order. */
export function highlight(text: string, marks: [number, number][]): { text: string; mark: boolean }[] {
  const out: { text: string; mark: boolean }[] = []
  let at = 0
  for (const [a, b] of marks) {
    if (a > at) out.push({ text: text.slice(at, a), mark: false })
    out.push({ text: text.slice(a, b), mark: true })
    at = b
  }
  if (at < text.length) out.push({ text: text.slice(at), mark: false })
  return out
}

/** A clip failure the user can act on, from /api/clip's detail.reason. */
/** The Status screen's power line: a laptop always shows its battery; a machine
 *  without one says so plainly. */
export function powerText(p: { battery: boolean; charging: boolean | null; percent: number | null },
                          onBattery: boolean): string {
  if (!p.battery) return 'Always plugged in'
  const pct = p.percent === null ? '' : `${p.percent}%`
  if (onBattery) return pct ? `On battery, ${pct}` : 'On battery'
  return `Battery${pct ? ` ${pct}` : ''}, ${p.charging ? 'charging' : 'plugged in'}`
}

export function clipProblem(reason: string | undefined, message: string | undefined): string {
  const why: Record<string, string> = {
    'peer-unreachable': 'The machine holding this recording is not answering (asleep, or off the tailnet).',
    'no-peer-host': 'This recording lives on another machine, and this one has no media_hosts entry to reach it.',
    'media-absent': 'The recording itself is gone; only its transcript is left.',
    'ffmpeg-missing': 'ffmpeg is not installed where the recording lives.',
    'no-such-record': 'There is no such record.',
  }
  const known = reason ? why[reason] : undefined
  return known ? `${known}${message ? ` (${message})` : ''}` : message || 'The clip could not be made.'
}

/** A decision as the line will read once committed. */
export function decisionText(d: { action: string; name: string | null }): string {
  return d.action === 'several' || d.action === 'reject' || d.action === 'unknown' ? ANSWER[d.action] : d.name ?? '?'
}

type RecordCapture = components['schemas']['RecordCapture']

/** What a recording's call audio and screen carried, as neutral badges. Sources off is a
 *  choice (battery, in person), not a fault. No verdict, no call track or no video: none. */
export function captureBadges(c: RecordCapture | null): { label: string; title: string }[] {
  if (!c) return []
  const share = (f: number | null) => f === null ? '' : ` (${Math.round(f * 100)}%)`
  const out = []
  if (c.remote === 'silent') out.push({ label: 'no call audio', title: `call audio silent${share(c.remote_silent)}` })
  if (c.remote === 'partial') out.push({ label: 'call audio part-time', title: `call audio silent${share(c.remote_silent)}` })
  if (c.video === 'black') out.push({ label: 'no screen', title: `screen black${share(c.video_black)}` })
  if (c.video === 'partial') out.push({ label: 'screen part-time', title: `screen black${share(c.video_black)}` })
  return out
}

/** "812 KB", "1.5 MB": a file's size, or '' when unknown. */
export const sizeText = (bytes: number | null) =>
  bytes === null ? '' : bytes < 1_048_576 ? `${Math.ceil(bytes / 1024).toLocaleString()} KB`
    : `${(bytes / 1_048_576).toLocaleString(undefined, { maximumFractionDigits: 1 })} MB`
