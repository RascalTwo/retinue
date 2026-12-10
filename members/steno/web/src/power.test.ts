import { test } from 'node:test'
import assert from 'node:assert/strict'
import { powerText } from './format.ts'

test('a laptop always shows its battery; a desktop says it is always plugged in', () => {
  assert.equal(powerText({ battery: true, charging: true, percent: 82 }, false), 'Battery 82%, charging')
  assert.equal(powerText({ battery: true, charging: false, percent: 41 }, true), 'On battery, 41%')
  assert.equal(powerText({ battery: true, charging: false, percent: 100 }, false), 'Battery 100%, plugged in')
  assert.equal(powerText({ battery: false, charging: null, percent: null }, false), 'Always plugged in')
})
