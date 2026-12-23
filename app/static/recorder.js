// The meeting recorder (templates/meetings/recorder.html; see PLAN-MEETING-TRANSCRIBE.md).
//
// Records the microphone in segments of about 45 seconds, each a complete audio file, and
// sends each to /meetings/session/audio, which answers with the words. Silent segments are
// not sent. The words are kept here, in this browser (localStorage, one entry per meeting),
// as "[H:MM:SS] text" lines timed from the meeting's start, until the host sends them to the
// recap. The server keeps neither the audio nor the text.
(function () {
  var root = document.getElementById('recorder');
  if (!root || root.dataset.ready !== 'yes') return;

  var SEGMENT_MS = 45000;
  var SILENCE = 0.006;        // loudest moment in a segment below this = nobody spoke
  var MIN_SEGMENT_MS = 1000;
  var TRIES = 3;
  var PREFIX = 'traction.recording.';
  var KEEP_MS = 7 * 24 * 3600 * 1000;   // text nobody sent or discarded is dropped after a week

  var serverOffset = Number(root.dataset.nowMs) - Date.now();
  var startedMs = Number(root.dataset.startedMs);
  var meetingId = root.dataset.meetingId;
  var $ = function (id) { return document.getElementById(id); };

  var stream, context, analyser, recorder, mime, wakeLock;
  var active = false, segmentTimer = null, meterTimer = null, clockTimer = null;
  var sessionStart = 0, segmentPeak = 0;
  var queue = [], failed = [], busy = false;
  var lines = [];

  function now() { return Date.now() + serverOffset; }
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function clock(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    return Math.floor(s / 60) + ':' + pad(s % 60);
  }
  function hms(seconds) {
    var s = Math.max(0, Math.floor(seconds));
    return Math.floor(s / 3600) + ':' + pad(Math.floor(s / 60) % 60) + ':' + pad(s % 60);
  }
  function csrf() {
    var m = document.cookie.match(/(?:^|; )csrf_token=([^;]*)/);
    return m ? decodeURIComponent(m[1]) : '';
  }
  function status(text) { var el = $('rec-status'); if (el) { el.textContent = text; el.hidden = !text; } }

  // --- what has been heard so far, kept on this device -------------------------------------

  function storageKey() { return PREFIX + meetingId; }
  function load() {
    try {
      var raw = localStorage.getItem(storageKey());
      var saved = raw ? JSON.parse(raw) : null;
      lines = saved && Date.now() - saved.saved < KEEP_MS ? saved.lines : [];
      if (saved && !lines.length) localStorage.removeItem(storageKey());
    } catch (e) { lines = []; }
  }
  function save() {
    try {
      if (lines.length) localStorage.setItem(storageKey(), JSON.stringify({ saved: Date.now(), lines: lines }));
      else localStorage.removeItem(storageKey());
    } catch (e) { status('This browser could not keep the text. Send it to the recap soon.'); }
  }
  function text() {
    return lines.map(function (l) { return '[' + hms(l.at) + '] ' + l.text; }).join('\n');
  }

  function render() {
    var panel = $('rec-saved');
    if (!panel) return;
    var words = lines.reduce(function (n, l) { return n + l.text.split(/\s+/).length; }, 0);
    panel.hidden = !lines.length && !failed.length;
    $('rec-count').textContent = words.toLocaleString() + ' word' + (words === 1 ? '' : 's') + ' heard';
    $('rec-last').textContent = lines.length ? 'Latest: "' + lines[lines.length - 1].text.slice(0, 140) + '"' : '';
    $('rec-text').value = text();
    var waiting = active || busy || queue.length > 0;
    $('rec-submit').disabled = !lines.length || waiting || !meetingId;
    var bad = $('rec-failed');
    bad.hidden = !failed.length;
    $('rec-failed-text').textContent = failed.length
      ? failed.length + ' piece' + (failed.length === 1 ? '' : 's') + ' of audio could not be turned into text.' : '';
  }

  // --- sending segments --------------------------------------------------------------------

  function upload(item, attempt) {
    return fetch('/meetings/session/audio', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': item.blob.type || mime || 'audio/webm', 'X-CSRF-Token': csrf() },
      body: item.blob
    }).then(function (res) {
      var json = (res.headers.get('content-type') || '').indexOf('json') >= 0;
      if (res.ok && json) return res.json();
      if (!json) throw { fatal: true, message: 'You have been signed out. Sign in again; the text so far is kept.' };
      return res.json().then(function (body) {
        throw { fatal: res.status < 500, message: body.detail || 'The recording service failed.' };
      });
    }).catch(function (err) {
      if (err && err.fatal) throw err;
      if (attempt + 1 < TRIES) {
        return new Promise(function (r) { setTimeout(r, 2000 * (attempt + 1)); })
          .then(function () { return upload(item, attempt + 1); });
      }
      throw { fatal: false, message: (err && err.message) || 'Could not reach the server.' };
    });
  }

  function pump() {
    if (busy || !queue.length) { render(); return; }
    busy = true;
    var item = queue.shift();
    upload(item, 0).then(function (body) {
      var words = (body.text || '').trim();
      if (words) {
        lines.push({ at: item.at, text: words });
        lines.sort(function (a, b) { return a.at - b.at; });
        save();
      }
    }).catch(function (err) {
      failed.push(item);
      status(err.message);
    }).then(function () { busy = false; pump(); });
    render();
  }

  function handle(blob, startedAt, peak) {
    if (now() - startedAt < MIN_SEGMENT_MS) return;
    if (peak < SILENCE) return;
    queue.push({ blob: blob, at: Math.max(0, (startedAt - startedMs) / 1000) });
    pump();
  }

  // --- recording ---------------------------------------------------------------------------

  function pickMime() {
    var options = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus', 'audio/webm'];
    for (var i = 0; i < options.length; i++) {
      if (window.MediaRecorder && MediaRecorder.isTypeSupported(options[i])) return options[i];
    }
    return '';
  }

  function startSegment() {
    var began = now();
    var chunks = [];
    segmentPeak = 0;
    var rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    recorder = rec;
    rec.ondataavailable = function (e) { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = function () {
      var peak = segmentPeak;
      var blob = new Blob(chunks, { type: rec.mimeType || mime });
      if (active) startSegment();   // the next piece starts at once; sending happens meanwhile
      handle(blob, began, peak);
    };
    rec.start();
    segmentTimer = setTimeout(function () { if (rec.state !== 'inactive') rec.stop(); }, SEGMENT_MS);
  }

  function watchLevel() {
    var data = new Float32Array(analyser.fftSize);
    meterTimer = setInterval(function () {
      analyser.getFloatTimeDomainData(data);
      var sum = 0;
      for (var i = 0; i < data.length; i++) sum += data[i] * data[i];
      var rms = Math.sqrt(sum / data.length);
      if (rms > segmentPeak) segmentPeak = rms;
      $('rec-level').style.width = Math.min(100, rms * 500) + '%';
    }, 100);
  }

  function holdScreenOn() {
    if (!('wakeLock' in navigator)) return;
    navigator.wakeLock.request('screen').then(function (lock) { wakeLock = lock; }, function () {});
  }

  function begin() {
    if (!navigator.mediaDevices || !window.MediaRecorder) {
      status('This browser cannot record audio. Try Chrome, Edge, Firefox or Safari.');
      return;
    }
    navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true }
    }).then(function (s) {
      stream = s;
      mime = pickMime();
      context = new (window.AudioContext || window.webkitAudioContext)();
      analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      context.createMediaStreamSource(stream).connect(analyser);
      stream.getTracks().forEach(function (t) { t.onended = function () { if (active) end('The microphone was disconnected.'); }; });
      active = true;
      sessionStart = Date.now();
      watchLevel();
      startSegment();
      holdScreenOn();
      clockTimer = setInterval(function () { $('rec-clock').textContent = clock((Date.now() - sessionStart) / 1000); }, 500);
      $('rec-toggle').setAttribute('aria-pressed', 'true');
      $('rec-toggle-label').textContent = 'Stop recording';
      status('Recording. Words appear below about a minute behind.');
      render();
    }, function () {
      status('The microphone is blocked. Allow it for this site in the browser, then try again.');
    });
  }

  function end(message) {
    active = false;
    clearTimeout(segmentTimer);
    clearInterval(meterTimer);
    clearInterval(clockTimer);
    if (recorder && recorder.state !== 'inactive') recorder.stop();   // sends the last piece
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); });
    if (context) context.close();
    if (wakeLock) { wakeLock.release().catch(function () {}); wakeLock = null; }
    $('rec-level').style.width = '0';
    $('rec-toggle').setAttribute('aria-pressed', 'false');
    $('rec-toggle-label').textContent = lines.length ? 'Record again' : 'Start recording';
    status(message || 'Stopped. Finish the meeting, then send the text to the recap.');
    render();
  }

  // --- the page's controls -----------------------------------------------------------------

  var toggle = $('rec-toggle');
  if (toggle) toggle.addEventListener('click', function () { if (active) end(); else begin(); });

  $('rec-retry').addEventListener('click', function () {
    queue = queue.concat(failed);
    failed = [];
    status('');
    pump();
  });
  $('rec-discard').addEventListener('click', function () {
    if (!confirm('Throw away the recorded text? It cannot be brought back.')) return;
    lines = []; failed = []; queue = [];
    save();
    status('Discarded.');
    render();
  });

  // Hand the text to the recap of this meeting. With the meeting finished the page may have
  // been reopened with no running meeting, so fall back to whichever recording is waiting here.
  if (!meetingId) {
    for (var i = 0; i < localStorage.length; i++) {
      var k = localStorage.key(i);
      if (k && k.indexOf(PREFIX) === 0) { meetingId = k.slice(PREFIX.length); break; }
    }
  }
  var form = $('rec-send');
  if (meetingId) {
    form.setAttribute('hx-post', '/meetings/' + meetingId + '/recap/recorded');
    form.setAttribute('hx-push-url', '/meetings/' + meetingId + '/recap');
    if (window.htmx) htmx.process(form);
    load();
  }
  // The text stays here after it is handed over, so backing out of the recap preview loses
  // nothing. Discard removes it, and so does a week going by.
  document.body.addEventListener('htmx:responseError', function (evt) {
    if (evt.detail.elt !== form) return;
    var message = 'The recap could not be opened.';
    try { message = JSON.parse(evt.detail.xhr.responseText).detail || message; } catch (e) {}
    status(message);
  });

  // A phone that switches away may suspend the page; take the screen lock again on return.
  document.addEventListener('visibilitychange', function () {
    if (active && document.visibilityState === 'visible') holdScreenOn();
  });
  window.addEventListener('beforeunload', function (e) {
    if (active || busy || queue.length) { e.preventDefault(); e.returnValue = ''; }
  });

  render();
  if (lines.length) status('Text from an earlier recording of this meeting is still here.');
})();
