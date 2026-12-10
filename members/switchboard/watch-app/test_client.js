// The shared switchboard client against a fake XMLHttpRequest. Run: node test_client.js
var assert = require('assert');
var sent = [], replies = [];
global.XMLHttpRequest = function () {
  var x = this, headers = {};
  x.open = function (method, url) { x.url = url; };
  x.setRequestHeader = function (k, v) { headers[k] = v; };
  x.send = function (body) {
    sent.push({ url: x.url, body: body, headers: headers, timeout: x.timeout });
    var r = replies.shift();
    if (r === 'down') { x.onerror(); return; }
    x.status = r[0]; x.responseText = r[1]; x.onload();
  };
};
var sb = require('./src/pkjs/client')('https://door', 's3cret');
var got;
function call(reply, fn) { replies.push(reply); fn(function () { got = Array.prototype.slice.call(arguments); }); return got; }

assert.deepStrictEqual(call([200, 'Sent to Usher'], function (d) { sb.deliver('hi', '', 'w:1', 'old', d); }), [true, 'Sent to Usher']);
assert.deepStrictEqual(JSON.parse(sent[0].body), { text: 'hi', reply_to: 'w:1', said: 'old' });
assert.strictEqual(sent[0].url, 'https://door/voice');
assert.strictEqual(sent[0].headers.Authorization, 'Bearer s3cret');
assert.deepStrictEqual(JSON.parse(call([200, 'New chat, working...'], function (d) { sb.deliver('x', 'new', '', '', d); }) && sent[1].body), { text: 'x', to: 'new' });
call([200, 'Sent'], function (d) { sb.deliver('', '', '', '', d, { media: [{ id: 'a', size: 1, name: 'x.jpg' }] }); });
assert.deepStrictEqual(JSON.parse(sent[2].body), { text: '', media: [{ id: 'a', size: 1, name: 'x.jpg' }] });
assert.deepStrictEqual(call([200, 'Mac asleep, not sent'], function (d) { sb.deliver('x', '', '', '', d); }), [false, 'Mac asleep, not sent']);
assert.deepStrictEqual(call([500, 'PC error'], function (d) { sb.deliver('x', '', '', '', d); }), [false, 'Not sent (500)']);
assert.deepStrictEqual(call('down', function (d) { sb.deliver('x', '', '', '', d); }), [false, 'Not sent (0)']);

assert.deepStrictEqual(call([200, 'hello there'], function (d) { sb.transcribe(new ArrayBuffer(4), d); }), [true, 'hello there']);
assert.deepStrictEqual(call([200, 'Mac offline, not sent'], function (d) { sb.transcribe(new ArrayBuffer(4), d); }), [false, 'Mac offline, not sent']);
assert.deepStrictEqual(call([200, 'PC offline, not sent'], function (d) { sb.transcribe(new ArrayBuffer(4), d); }), [false, 'PC offline, not sent']);
assert.deepStrictEqual(call([401, 'Refused'], function (d) { sb.transcribe(new ArrayBuffer(4), d); }), [false, 'Transcription failed (401)']);

assert.deepStrictEqual(call([200, '{"text":"a","from":"b","pane":"p"}'], function (d) { sb.latest(true, d); }), [{ text: 'a', from: 'b', pane: 'p' }]);
assert.strictEqual(sent[sent.length - 1].body, 'waiting');
assert.deepStrictEqual(call([200, 'not json'], function (d) { sb.latest(false, d); }), [{}]);
assert.deepStrictEqual(call([200, '[{"pane":"p"}]'], function (d) { sb.sessions(d); }), [[{ pane: 'p' }]]);
assert.deepStrictEqual(call('down', function (d) { sb.sessions(d); }), [[]]);
assert.deepStrictEqual(call([200, '{"from":"x","text":""}'], function (d) { sb.chat('p', d); }), [null]);
assert.deepStrictEqual(call([200, '{"here":"PC","mac":"asleep"}'], function (d) { sb.status(d); }), [{ here: 'PC', mac: 'asleep' }]);
assert.deepStrictEqual(call([200, 'PC offline, not sent'], function (d) { sb.status(d); }), [null]);
assert.deepStrictEqual(call([200, '[{"text":"a","sent":false}]'], function (d) { sb.history(d); }), [[{ text: 'a', sent: false }]]);
assert.strictEqual(sb.estimate(32000), 4640);
console.log('ok');
