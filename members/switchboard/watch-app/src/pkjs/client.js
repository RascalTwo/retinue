// Talks to switchboard through its public door. Shared by the watch app and concierge's phone page,
// so both send, transcribe and read answers the same way. Plain ES5 + XMLHttpRequest: the Pebble app runs this too.

// Bark (2026-11-14, through switchboard): ~4.5 s whatever the length, plus ~0.11 s per second of audio to
// transcribe and ~0.03 s to upload it. Fits recordings of 3-44 s within about a second.
function estimate(bytes) {
  return Math.round(4500 + 0.14 * bytes / 32);
}

// What switchboard says when a message went somewhere; anything else (Mac asleep, offline) means not sent.
function wasSent(status, text) {
  return status === 200 && (text.indexOf('Sent') === 0 || text.indexOf('New chat') === 0 || text.indexOf('Tab closed') === 0);
}

// The door says this, with a 200, when it can't reach switchboard: the watch shows a 2xx body, and nothing else.
function offline(text) {
  return text.indexOf('Mac offline') === 0 || text.indexOf('PC offline') === 0;
}

function parse(status, text) {
  try { return status === 200 ? JSON.parse(text) : null; } catch (e) { return null; }
}

module.exports = function client(base, secret) {
  function post(path, body, type, done, timeout) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', base + path);
    xhr.timeout = timeout || 150000;
    xhr.setRequestHeader('Authorization', 'Bearer ' + secret);
    xhr.setRequestHeader('Content-Type', type);
    xhr.onload = function () { done(xhr.status, xhr.responseText); };
    xhr.onerror = xhr.ontimeout = function () { done(0, 'No connection, not sent'); };
    xhr.send(body);
  }

  return {
    post: post,
    // The unread answer, or {}. waiting: you're sitting there for one, which holds the notification back.
    latest: function (waiting, done) {
      post('/latest', waiting ? 'waiting' : '', waiting ? 'text/plain' : 'application/json', function (status, text) {
        done(parse(status, text) || {});
      }, 6000);
    },
    sessions: function (done) {
      post('/sessions', '', 'application/json', function (status, text) { done(parse(status, text) || []); }, 8000);
    },
    // The session's recent conversation, newest first, or null.
    chat: function (pane, done) {
      post('/chat', pane, 'text/plain', function (status, text) {
        var c = parse(status, text);
        done(c && c.text ? c : null);
      }, 15000);
    },
    // done(ok, text): text is the transcript, or why it failed.
    transcribe: function (audio, done) {
      post('/audio', audio, 'application/octet-stream', function (status, text) {
        var ok = status === 200 && !offline(text);
        done(ok, ok ? text : status === 200 ? text : 'Transcription failed (' + status + ')');
      });
    },
    // to: 'operator' or 'new'; replyTo: a pane, with said, what it last told you. done(ok, confirmation).
    // extra: what only the phone sends, typed (not said) and media.
    deliver: function (text, to, replyTo, said, done, extra) {
      var body = { text: text };
      for (var k in extra) { body[k] = extra[k]; }
      if (to) { body.to = to; }
      if (replyTo) { body.reply_to = replyTo; body.said = said; }
      post('/voice', JSON.stringify(body), 'application/json', function (status, reply) {
        done(wasSent(status, reply), status === 200 ? reply : 'Not sent (' + status + ')');
      });
    },
    // Every transcription, newest first, each marked sent or not.
    history: function (done) {
      post('/history', '', 'application/json', function (status, text) { done(parse(status, text) || []); }, 15000);
    },
    // { here, mac: 'awake' | 'asleep' }, or null when switchboard can't be reached.
    status: function (done) {
      post('/status', '', 'application/json', function (status, text) { done(parse(status, text)); }, 8000);
    },
    estimate: estimate
  };
};
