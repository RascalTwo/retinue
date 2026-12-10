// node test_endpoint.js — the fast mode's "done talking" rule, on made-up audio.
var assert = require('assert');
var endpoint = require('./src/pkjs/endpoint');

function chunk(level, ms) {  // a square wave at that RMS
  var samples = new Int16Array(16 * ms);
  for (var i = 0; i < samples.length; i++) samples[i] = i % 2 ? level : -level;
  return samples.buffer;
}

var counts;  // what the countdown was told, as [ms left, when]
function run(plan) {  // plan: [[level, ms], ...] fed in 100 ms chunks; returns [reason, ms when it fired]
  var got = null, at = 0;
  counts = [];
  var feed = endpoint(function (reason) { got = got || [reason, at]; }, function (left) { counts.push([left, at]); });
  plan.forEach(function (step) {
    for (var t = 0; t < step[1]; t += 100) { at += 100; feed(chunk(step[0], 100)); }
  });
  return got;
}

assert.deepStrictEqual(run([[100, 500], [3000, 2000], [100, 6000]]), ['quiet', 7500]);
assert.deepStrictEqual(counts, [[4000, 3500]], 'the countdown shows after 1 s of quiet');
assert.deepStrictEqual(run([[100, 500], [3000, 1000], [100, 3000], [3000, 1000], [100, 4900]]), null, 'a 3 s pause keeps listening');
assert.deepStrictEqual(counts, [[4000, 2500], [0, 4600], [4000, 6500]], 'talking again hides it');
assert.deepStrictEqual(run([[100, 12000]]), ['nothing', 10000]);
assert.deepStrictEqual(counts, [], 'no countdown before you talk');
assert.deepStrictEqual(run([[0, 300], [10, 2000], [40, 9000]]), ['nothing', 10000], 'hiss is not speech');
assert.deepStrictEqual(run([[10, 500], [160, 3000], [40, 6000]]), ['quiet', 8500], 'a normal wrist voice (~160) is speech');
console.log('ok');
