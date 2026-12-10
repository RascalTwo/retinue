// The open review session, on every screen: how many decisions wait, and Done / Discard.
// Both ask first, in a native modal <dialog> (never alert/confirm: those block the tab and
// cannot be styled or tested); showModal() traps focus, makes the page inert and closes on Esc.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { ReviewCommit } from './api.ts'
import { countsText } from './format.ts'
import { commit, discard, undo, useReview } from './reviewStore.ts'

/** A modal dialog while mounted. Focus goes to its first control, and back to whatever
 *  opened it when it closes (if that is still on the page). */
export function Modal({ kind, onClose, children }: { kind: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    const opener = document.activeElement
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      dialog?.close()
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
    }
  }, [])
  return (
    <dialog ref={ref} className="modal" aria-labelledby="modal-title" data-modal={kind}
            onCancel={e => { e.preventDefault(); onClose() }}>
      {children}
    </dialog>
  )
}

export function SessionBar() {
  const { status, error, busy } = useReview()
  const [modal, setModal] = useState<'done' | 'discard'>()
  const [result, setResult] = useState<ReviewCommit>()
  const counts = status?.counts ?? {}
  const decided = status?.open ? status.items.length - (counts.pending ?? 0) : 0
  const close = () => { setModal(undefined); setResult(undefined) }
  const open = modal || result

  return (
    <>
      {status?.open && (
        <div className="session" data-session={decided}>
          <span role="status"><strong>Review session</strong> · {decided} decision{decided === 1 ? '' : 's'} not yet committed
            {decided ? ` (${countsText(counts)})` : ''}</span>
          <span className="row">
            <button type="button" disabled={!decided || busy} onClick={() => void undo()}>Undo</button>
            <button type="button" data-open="discard" onClick={() => setModal('discard')}>Discard</button>
            <button type="button" className="primary" data-open="done" onClick={() => setModal('done')}>Done</button>
          </span>
        </div>
      )}
      {error && <p className="problem" role="alert" data-review-error>{error}</p>}
      {open && (
        <Modal kind={result ? 'result' : modal ?? ''} onClose={close}>
            {result ? (
              <>
                <h2 id="modal-title">Committed</h2>
                <p>{result.message}</p>
                <p className="hint">{result.commit ? `One git commit, ${result.commit.slice(0, 10)}.` : 'Nothing changed, so no commit.'}</p>
                {result.not_enrolled.length > 0 && (
                  <p className="hint">{result.not_enrolled.length} voiceprint{result.not_enrolled.length === 1 ? '' : 's'} not taken
                    ({[...new Set(result.not_enrolled.map(m => m.reason.split(':')[0]))].join(', ')}); the labels are saved.</p>
                )}
                {result.stale.length > 0 && <p className="warn">{result.stale.length} line(s) changed since, left alone.</p>}
                <div className="row"><button type="button" className="primary" onClick={close}>Close</button></div>
              </>
            ) : modal === 'done' ? (
              <>
                <h2 id="modal-title">Save this review?</h2>
                <p>{countsText(counts)}.</p>
                <p className="hint">The labels go into the transcripts as one git commit. Voiceprints are
                  taken only from lines you confirmed or renamed.</p>
                <div className="row">
                  <button type="button" onClick={close}>Keep reviewing</button>
                  <button type="button" className="primary" data-modal-confirm disabled={busy}
                          onClick={() => void commit().then(r => { setModal(undefined); setResult(r) })}>
                    Save {decided} decision{decided === 1 ? '' : 's'}
                  </button>
                </div>
              </>
            ) : (
              <>
                <h2 id="modal-title">Throw this review away?</h2>
                <p>{decided ? `${countsText(counts)} will be forgotten.` : 'No decisions yet.'}</p>
                <p className="hint">Nothing was written to the transcripts, so nothing needs undoing.</p>
                <div className="row">
                  <button type="button" onClick={close}>Keep reviewing</button>
                  <button type="button" className="danger" data-modal-confirm disabled={busy}
                          onClick={() => void discard().then(close)}>Discard</button>
                </div>
              </>
            )}
        </Modal>
      )}
    </>
  )
}
