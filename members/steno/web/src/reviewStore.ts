// The one open review session, shared by the Review screen, the Transcript screen and
// the session banner: whichever screen acts, every other one sees it at once.
import { useSyncExternalStore } from 'react'
import { actReview, commitReview, discardReview, getReview, notHere, startReview, undoReview,
         type Action, type ActOptions, type ReviewCommit, type ReviewItem,
         type ReviewStatus } from './api.ts'
import { errorText } from './format.ts'

type State = { status?: ReviewStatus; error?: string; busy: boolean; generation: number }
let state: State = { busy: false, generation: 0 }
const listeners = new Set<() => void>()
const set = (next: Partial<State>) => {
  state = { ...state, ...next }
  listeners.forEach(l => l())
}

/** The state now, for code that runs after an await (a render's copy may be stale). */
export const snapshot = (): State => state

export function useReview(): State {
  return useSyncExternalStore(l => { listeners.add(l); return () => listeners.delete(l) }, () => state)
}

/** Run one session call; on failure the error is shown and the last good status kept. */
async function run(call: () => Promise<ReviewStatus>): Promise<ReviewStatus | undefined> {
  set({ busy: true })
  try {
    const status = await call()
    set({ status, error: undefined, busy: false })
    return status
  } catch (e) {
    set({ error: errorText(e), busy: false })
    return undefined
  }
}

export const refresh = () => run(getReview)
export const start = (record: string) => run(() => startReview(record))
export const act = (item: string, action: Action, name?: string, options?: ActOptions) =>
  run(() => actReview(item, action, name, options))
export const undo = () => run(undoReview)
export const setNotHere = (name: string, here = false) => run(() => notHere(name, here))
/** `generation` moves when records change underneath, so transcripts reload. A failed
 *  discard changed nothing, so it leaves the generation (and the cursor) alone. */
export async function discard() {
  const status = await run(discardReview)
  if (status) set({ generation: state.generation + 1 })
  return status
}
export async function commit(): Promise<ReviewCommit | undefined> {
  set({ busy: true })
  try {
    const out = await commitReview()
    set({ generation: state.generation + 1, error: undefined })
    await refresh()
    return out
  } catch (e) {
    set({ error: errorText(e), busy: false })
    return undefined
  }
}

export type Decision = NonNullable<ReviewItem['decision']>

/** Decisions not yet committed, by segment id (`record#index`): a voice's decision on each
 *  of its lines, except "several", which splits it (its lines are decided one by one). */
export function pending(status: ReviewStatus | undefined): Map<string, Decision> {
  return new Map((status?.items ?? []).flatMap(i => {
    if (!i.decision) return []
    if (i.kind !== 'group') return [[i.id, i.decision] as const]
    if (i.decision.action === 'several') return []
    const decision = i.decision
    return (i.lines ?? []).map(n => [`${i.record}#${n}`, decision] as const)
  }))
}
