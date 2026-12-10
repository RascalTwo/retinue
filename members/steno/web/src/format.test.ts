import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ago, captureBadges, clipProblem, clock, countsText, decisionText, duration, errorText, eta, fileName, highlight,
         percent, recordedLabel, sizeText, speakerText } from './format.ts'

test('durations read at the precision that matters', () => {
  assert.equal(duration(12), 'under a minute')
  assert.equal(duration(90), '2 min')
  assert.equal(duration(3600), '1 h')
  assert.equal(duration(3 * 3600 + 20 * 60), '3 h 20 min')
  assert.equal(duration(5 * 86400), '5 days')
})

test('no pace means no estimate, never a guess', () => {
  assert.equal(eta(40, null), null)
  assert.equal(eta(40, { seconds_per_file: 90 }), 3600)
  assert.equal(eta(0, { seconds_per_file: 90 }), 0)
})

test('ago is relative to now', () => {
  const now = new Date('2026-09-25T12:00:00Z')
  assert.equal(ago(new Date('2026-09-25T11:59:30Z'), now), 'just now')
  assert.equal(ago(new Date('2026-09-25T09:00:00Z'), now), '3 h ago')
})

test('file names from Mac and PC paths', () => {
  assert.equal(fileName('/home/j/Movies/2026-09-25 10-00-00.mkv'), '2026-09-25 10-00-00.mkv')
  assert.equal(fileName('D:\\media\\call.mkv'), 'call.mkv')
})

test('percent floors, and an empty catalog is complete', () => {
  assert.equal(percent(996, 4), 99)
  assert.equal(percent(0, 0), 100)
  assert.equal(percent(1, 1), 50)
})

test('clock pads minutes and seconds and adds hours past the hour', () => {
  assert.equal(clock(2.9), '00:02')
  assert.equal(clock(605), '10:05')
  assert.equal(clock(3723), '1:02:03')
})

test('a label reads as the name a person gave, their verdict, or unknown', () => {
  assert.equal(speakerText({ name: 'Doe, Jane', source: 'human' }), 'Doe, Jane')
  assert.equal(speakerText(null), 'unknown')
  assert.equal(speakerText({ name: null, source: 'human', verdict: 'several' }), 'several people')
  assert.equal(speakerText({ name: null, source: 'human', verdict: 'reject' }), 'not a person')
})

test('session counts read in a fixed order, with the same words as a decision', () => {
  assert.equal(countsText({ reject: 2, confirm: 1, pending: 3 }), '1 confirmed, 2 not a person')
  assert.equal(countsText({ pending: 4 }), 'no decisions yet')
})

test('errorText reads any thrown value', () => {
  assert.equal(errorText(new Error('boom')), 'boom')
  assert.equal(errorText('plain'), 'plain')
})

test('highlight cuts text at the marks, keeping every character', () => {
  const parts = highlight(' The budget is due', [[5, 11]])
  assert.deepEqual(parts, [{ text: ' The ', mark: false }, { text: 'budget', mark: true },
                           { text: ' is due', mark: false }])
  assert.equal(parts.map(p => p.text).join(''), ' The budget is due')
})

test('a clip failure says what to do about it, and falls back to the message', () => {
  assert.match(clipProblem('peer-unreachable', 'pc is unreachable'), /not answering.*pc is unreachable/)
  assert.equal(clipProblem('weird', 'raw message'), 'raw message')
  assert.equal(clipProblem(undefined, undefined), 'The clip could not be made.')
})

test('recorded dates read as day and minute, or undated', () => {
  assert.equal(recordedLabel('2026-09-01T09:00:00'), '2026-09-01 09:00')
  assert.equal(recordedLabel('2022-03-31'), '2022-03-31')
  assert.equal(recordedLabel(null), 'undated')
})

test('a pending decision reads as the line will', () => {
  assert.equal(decisionText({ action: 'rename', name: 'Moe, Max' }), 'Moe, Max')
  assert.equal(decisionText({ action: 'several', name: null }), 'several people')
  assert.equal(decisionText({ action: 'reject', name: null }), 'not a person')
})

test('capture is neutral badges; a missing track or verdict is none', () => {
  const c = (remote: 'silent' | 'partial' | 'ok' | 'absent-track', video: 'black' | 'partial' | 'ok' | 'none') =>
    captureBadges({ remote, video, checked: '', remote_silent: 0.7, video_black: 0.47 }).map(b => b.label).join()
  assert.equal(c('silent', 'black'), 'no call audio,no screen')
  assert.equal(c('silent', 'partial'), 'no call audio,screen part-time')
  assert.equal(c('partial', 'partial'), 'call audio part-time,screen part-time')
  assert.equal(c('ok', 'ok'), '')
  assert.equal(c('absent-track', 'none'), '')
  assert.equal(captureBadges(null).length, 0)
  assert.equal(captureBadges({ remote: 'ok', video: 'partial', checked: '', remote_silent: 0, video_black: 0.47 })[0]?.title,
               'screen black (47%)')
})

test('sizes read in KB under a megabyte, MB above', () => {
  assert.equal(sizeText(null), '')
  assert.equal(sizeText(1500), '2 KB')
  assert.equal(sizeText(1_572_864), '1.5 MB')
})
