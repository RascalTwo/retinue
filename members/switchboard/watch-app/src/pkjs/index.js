// Collects the watch's audio, gets it transcribed on my own machines, and sends only what I approve.
var endpoint = require('./endpoint');
var switchboard = require('./client')(require('./config'), require('./secret'));

var chunks = [];
var heard = '';
var replyTo = '';
var sendTo = '';  // 'operator' or 'new', from the list
var sessions = [];
var waiting = false;
var said = '';
var fast = false;  // opened with hold-Down: stops when you go quiet and sends without asking
var feed = null;

function tell(message) {
  Pebble.sendAppMessage(message, null, function () { console.log('watch did not take a message'); });
}

function joined() {
  var total = chunks.reduce(function (n, c) { return n + c.byteLength; }, 0);
  var bytes = new Uint8Array(total), at = 0;
  chunks.forEach(function (c) { bytes.set(new Uint8Array(c), at); at += c.byteLength; });
  return bytes.buffer;
}

function showAnswer(latest) {
  replyTo = latest.pane;
  sendTo = '';
  said = latest.text;
  tell({ Answer: latest.text.substring(0, 6000), From: latest.from.substring(0, 60) });
}

// Ask until the answer arrives. Saying "waiting" holds the notification back, which would cover this app.
function waitForAnswer() {
  waiting = true;
  switchboard.latest(true, function (latest) {
    if (!waiting) return;
    if (latest.text) {
      waiting = false;
      showAnswer(latest);
    } else {
      setTimeout(function () { if (waiting) waitForAnswer(); }, 3000);
    }
  });
}

// One row at a time: each waits for the watch to take the last. A busy watch says no, so try again.
function sendRow(i, tries) {
  if (i >= sessions.length) return;
  var row = sessions[i];
  Pebble.sendAppMessage({
    SessionCount: sessions.length,
    SessionIndex: i,
    SessionName: row.name.substring(0, 38),
    SessionInfo: row.info.substring(0, 30)
  }, function () { sendRow(i + 1, 0); }, function () {
    if ((tries || 0) < 5) { setTimeout(function () { sendRow(i, (tries || 0) + 1); }, 300); }
  });
}

// Show what I haven't read; with nothing new, or no connection, go straight to listening.
Pebble.addEventListener('ready', function () {
  switchboard.latest(false, function (latest) {
    if (latest.text) {
      showAnswer(latest);
    } else {
      tell({ Ready: 1 });
    }
  });
});

Pebble.addEventListener('audiostreamstart', function () {
  chunks = [];
  feed = fast ? endpoint(function () { tell({ StopNow: 1 }); }, function (left) { tell({ Quiet: left }); }) : null;
});

Pebble.addEventListener('audiostream', function (e) {
  chunks.push(e.data);
  if (feed) feed(e.data);
});

Pebble.addEventListener('audiostreamstop', function () {
  var audio = joined();
  console.log('recorded ' + audio.byteLength + ' bytes');
  if (!audio.byteLength) { tell({ Transcript: '' }); return; }
  tell({ Estimate: switchboard.estimate(audio.byteLength) });
  switchboard.transcribe(audio, function (ok, text) {
    if (ok) {
      heard = text;
      if (fast && text) {
        deliver();
      } else {
        tell({ Transcript: text.substring(0, 2000) });
      }
    } else {
      tell({ Status: text, Failed: 1 });
    }
  });
});

// Hand the transcript on, then wait for the answer. In fast mode the watch also shows what it heard.
function deliver() {
  switchboard.deliver(heard, sendTo, replyTo, said, function (ok, text) {
    if (!ok) {
      tell({ Status: text, Failed: 1 });  // offline, or the Mac asleep
    } else {
      tell(fast ? { Status: text, Transcript: heard.substring(0, 2000) } : { Status: text });
      waitForAnswer();
    }
  });
}

Pebble.addEventListener('appmessage', function (e) {
  if (e.payload.Fast) {  // a fresh message, not a reply to whatever was unread
    fast = true;
    replyTo = sendTo = said = '';
    return;
  }
  if (e.payload.ListSessions) {
    waiting = false;  // a notification takes over if an answer lands while you're in the list
    switchboard.sessions(function (rows) {
      sessions = rows;
      sendRow(0, 0);
    });
    return;
  }
  if (e.payload.Pick !== undefined) {
    var pick = e.payload.Pick;
    replyTo = pick >= 3 ? sessions[pick - 3].pane : '';
    sendTo = pick === 1 ? 'operator' : pick === 2 ? 'new' : '';
    said = '';
    if (pick >= 3 && !e.payload.Approve) {
      switchboard.chat(replyTo, function (c) {
        showAnswer(c || { from: sessions[pick - 3].name, text: 'Could not load it. Select still talks to it.', pane: replyTo });
      });
      return;
    }
  }
  if (e.payload.Approve) deliver();
});
