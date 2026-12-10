// Tells when you've stopped talking, from the watch's 16 kHz 16-bit mono audio as it arrives.
// Speech is a chunk well above the quietest one heard so far; done is quiet for QUIET_MS after speech.
var QUIET_MS = 5000;
var NOTHING_MS = 10000;  // never started talking: give up
var FLOOR_MIN = 35;      // RMS. Measured 2026-11-14 on a 44 s wrist recording: silence 10-45, normal speech 160-480,
                         // so 3 x 35 = 105 sits between them. 150 (threshold 450) heard only 11% of the speech.
var SHOW_AFTER_MS = 1000;  // a gap between words isn't worth showing
var SPEECH_RATIO = 3;    // shortcut: a fixed ratio over the quietest chunk; tune from the logged levels if it cuts off or never ends

function rms(buffer) {
  var samples = new Int16Array(buffer, 0, buffer.byteLength >> 1);
  var sum = 0;
  for (var i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

// Returns feed(chunk); calls done(reason) once, with 'quiet' or 'nothing'.
// counting(ms) says how long until a quiet stretch sends, once it's worth showing, and 0 when talking resumes.
module.exports = function endpoint(done, counting) {
  var ms = 0, floor = Infinity, lastSpeech = -1, finished = false, shown = false;
  return function feed(chunk) {
    if (finished) return;
    var level = rms(chunk);
    ms += chunk.byteLength / 32;
    if (level > 0) floor = Math.min(floor, level);
    if (level > Math.max(floor, FLOOR_MIN) * SPEECH_RATIO) {
      lastSpeech = ms;
      if (shown && counting) counting(0);
      shown = false;
    } else if (lastSpeech >= 0 && !shown && ms - lastSpeech >= SHOW_AFTER_MS && ms - lastSpeech < QUIET_MS) {
      shown = true;
      if (counting) counting(QUIET_MS - (ms - lastSpeech));
    }
    var reason = lastSpeech >= 0 ? (ms - lastSpeech >= QUIET_MS && 'quiet') : (ms >= NOTHING_MS && 'nothing');
    if (reason) {
      finished = true;
      console.log('endpoint: ' + reason + ' at ' + Math.round(ms) + ' ms, floor ' + Math.round(floor));
      done(reason);
    }
  };
};
