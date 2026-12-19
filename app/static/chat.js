// The chat assistant panel (template: _chat_panel.html; server: app/web/chat_routes.py).
// The open/closed state and the current thread live in sessionStorage so the panel comes
// back, with its conversation, on the next page the person opens.
(function () {
  var panel = document.getElementById('chat-panel');
  var openBtn = document.getElementById('chat-open');
  if (!panel || !openBtn || !window.ChatMarkdown) return;

  var $ = function (id) { return document.getElementById(id); };
  var messages = $('chat-messages'), empty = $('chat-empty'), form = $('chat-form');
  var input = $('chat-input'), sendBtn = $('chat-send');
  var historyBox = $('chat-history'), historyBtn = $('chat-history-btn'), historyList = $('chat-history-list');
  var wide = window.matchMedia('(min-width: 1100px)');

  var threadId = null, busy = false, controller = null, configured = true;
  var store = {
    get: function (k) { try { return sessionStorage.getItem('chat.' + k); } catch (e) { return null; } },
    set: function (k, v) { try { if (v == null) sessionStorage.removeItem('chat.' + k); else sessionStorage.setItem('chat.' + k, v); } catch (e) {} },
  };

  function csrf() {
    var m = document.cookie.match(/(?:^|;\s*)csrf_token=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }
  function signedOut() { window.location.href = '/login'; }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  // --- Open / close ----------------------------------------------------------------
  function setOpen(open) {
    panel.hidden = !open;
    document.body.classList.toggle('chat-open', open);
    openBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    store.set('open', open ? '1' : '0');
    if (open) { input.focus({ preventScroll: true }); scrollDown(true); }
  }
  openBtn.addEventListener('click', function () { setOpen(panel.hidden); });
  $('chat-close').addEventListener('click', function () { setOpen(false); openBtn.focus(); });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && !panel.hidden && panel.contains(document.activeElement)) {
      setOpen(false); openBtn.focus();
    }
  });

  // --- Rendering -------------------------------------------------------------------
  function nearBottom() { return messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80; }
  function scrollDown(force) { if (force || nearBottom()) messages.scrollTop = messages.scrollHeight; }

  function linkButtons(links) {
    var wrap = el('div', 'chat-links');
    links.forEach(function (l) {
      if (!ChatMarkdown.isSafeInternalUrl(l.url)) return;
      var a = el('a', 'chat-link-btn', l.label || 'Open');
      a.setAttribute('href', l.url);
      a.addEventListener('click', function () { if (!wide.matches) setOpen(false); });
      wrap.appendChild(a);
    });
    return wrap.childNodes.length ? wrap : null;
  }

  function addUser(text) {
    empty.hidden = true;
    var b = el('div', 'chat-msg chat-user', text);
    messages.appendChild(b);
    return b;
  }
  function addAssistant() {
    empty.hidden = true;
    var b = el('div', 'chat-msg chat-bot');
    var body = el('div', 'chat-md');
    b.appendChild(body);
    messages.appendChild(b);
    return { box: b, body: body, text: '', links: [], pending: false };
  }
  function paint(bubble) {
    bubble.body.textContent = '';
    bubble.body.appendChild(ChatMarkdown.render(document, bubble.text));
  }
  function setStatus(bubble, label) {
    var s = bubble.box.querySelector('.chat-status');
    if (!label) { if (s) s.remove(); return; }
    if (!s) { s = el('div', 'chat-status'); bubble.box.appendChild(s); }
    s.textContent = label;
  }
  function clearThread() {
    Array.prototype.slice.call(messages.querySelectorAll('.chat-msg, .chat-note')).forEach(function (n) { n.remove(); });
    empty.hidden = false;
  }
  function note(text, cls) {
    messages.appendChild(el('div', 'chat-note' + (cls ? ' ' + cls : ''), text));
    scrollDown(true);
  }

  function showThread(data) {
    clearThread();
    data.messages.forEach(function (m) {
      if (m.role === 'user') { addUser(m.text); return; }
      var b = addAssistant();
      b.text = m.text || '';
      paint(b);
      var lb = linkButtons(m.links || []);
      if (lb) b.box.appendChild(lb);
    });
    var last = data.messages[data.messages.length - 1];
    if (last && last.role === 'user') note('That question was not answered. Ask it again to retry.');
    scrollDown(true);
  }

  // --- Server calls ----------------------------------------------------------------
  function api(method, url) {
    return fetch(url, { method: method, credentials: 'same-origin',
      headers: { 'X-CSRF-Token': csrf(), 'Accept': 'application/json' }, redirect: 'manual' })
      .then(function (r) {
        if (r.type === 'opaqueredirect' || r.status === 401 || r.status === 303) { signedOut(); throw new Error('signed out'); }
        return r;
      });
  }
  function loadThread(id) {
    return api('GET', '/chat/threads/' + encodeURIComponent(id)).then(function (r) {
      if (r.status === 404) { newChat(); return; }
      return r.json().then(function (d) { threadId = d.id; store.set('thread', d.id); showThread(d); });
    }).catch(function () {});
  }
  function newChat() {
    if (busy && controller) controller.abort();
    threadId = null; store.set('thread', null);
    clearThread(); historyBox.hidden = true; historyBtn.setAttribute('aria-expanded', 'false');
    input.focus();
  }
  $('chat-new').addEventListener('click', newChat);

  function loadHistory() {
    api('GET', '/chat/threads').then(function (r) { return r.json(); }).then(function (list) {
      historyList.textContent = '';
      if (!list.length) historyList.appendChild(el('li', 'chat-history-empty', 'No past conversations yet.'));
      list.forEach(function (t) {
        var li = el('li', 'chat-history-item');
        var open = el('button', 'chat-history-open', t.title || 'Conversation');
        open.type = 'button';
        open.addEventListener('click', function () {
          if (busy && controller) controller.abort();
          historyBox.hidden = true; historyBtn.setAttribute('aria-expanded', 'false');
          loadThread(t.id);
        });
        var del = el('button', 'chat-history-del', '×');
        del.type = 'button'; del.setAttribute('aria-label', 'Delete conversation: ' + (t.title || ''));
        del.addEventListener('click', function () {
          api('DELETE', '/chat/threads/' + t.id).then(function () {
            li.remove();
            if (threadId === t.id) newChat();
          }).catch(function () {});
        });
        li.appendChild(open); li.appendChild(del); historyList.appendChild(li);
      });
    }).catch(function () {});
  }
  historyBtn.addEventListener('click', function () {
    var show = historyBox.hidden;
    historyBox.hidden = !show;
    historyBtn.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (show) loadHistory();
  });

  // --- Sending ---------------------------------------------------------------------
  function setBusy(on) {
    busy = on;
    form.classList.toggle('is-busy', on);
    sendBtn.setAttribute('aria-label', on ? 'Stop' : 'Send');
  }
  function grow() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 140) + 'px';
  }
  input.addEventListener('input', function () { grow(); store.set('draft', input.value || null); });
  input.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-chat-starter]'), function (b) {
    b.addEventListener('click', function () { send(b.textContent); });
  });
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (busy) { if (controller) controller.abort(); return; }
    send(input.value);
  });

  function send(text) {
    text = (text || '').trim();
    if (!text || busy) return;
    if (!configured) return;
    input.value = ''; store.set('draft', null); grow();
    addUser(text);
    var bubble = addAssistant();
    setStatus(bubble, 'Thinking…');
    scrollDown(true);
    setBusy(true);
    controller = new AbortController();
    var navigateTo = null, queued = false;
    function repaint() {
      if (queued) return;
      queued = true;
      requestAnimationFrame(function () { queued = false; var stick = nearBottom(); paint(bubble); if (stick) scrollDown(true); });
    }
    function handle(ev) {
      if (ev.type === 'thread') { threadId = ev.thread_id; store.set('thread', threadId); }
      else if (ev.type === 'text') { bubble.text += ev.text; setStatus(bubble, null); repaint(); }
      else if (ev.type === 'tool') setStatus(bubble, ev.label || 'Looking things up…');
      else if (ev.type === 'link') {
        bubble.links.push({ url: ev.url, label: ev.label });
        if (ev.navigate && ChatMarkdown.isSafeInternalUrl(ev.url)) navigateTo = ev.url;
      } else if (ev.type === 'notice') note(ev.text);
      else if (ev.type === 'error') { setStatus(bubble, null); note(ev.text, 'chat-error'); }
    }
    fetch('/chat/messages', {
      method: 'POST', credentials: 'same-origin', redirect: 'manual', signal: controller.signal,
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf(), 'Accept': 'text/event-stream' },
      body: JSON.stringify({ text: text, thread_id: threadId }),
    }).then(function (r) {
      var type = r.headers.get('Content-Type') || '';
      if (r.type === 'opaqueredirect' || r.status === 303 || r.status === 401 || (r.ok && type.indexOf('text/event-stream') === -1)) {
        signedOut(); return;
      }
      if (r.status === 404) { threadId = null; store.set('thread', null); throw new Error('That conversation is gone. Ask again to start a new one.'); }
      if (!r.ok) throw new Error('The assistant is unavailable right now. Please try again.');
      var reader = r.body.getReader(), dec = new TextDecoder(), buf = '';
      function pump() {
        return reader.read().then(function (chunk) {
          if (chunk.done) return;
          buf += dec.decode(chunk.value, { stream: true });
          var parts = buf.split('\n\n');
          buf = parts.pop();
          parts.forEach(function (p) {
            var line = p.split('\n').filter(function (l) { return l.indexOf('data:') === 0; }).join('');
            if (!line) return;
            try { handle(JSON.parse(line.slice(5))); } catch (err) { /* ignore a malformed event */ }
          });
          return pump();
        });
      }
      return pump();
    }).catch(function (err) {
      if (err && err.name === 'AbortError') note('Stopped.');
      else if (err && err.message !== 'signed out') note(err.message || 'The connection was lost. Please try again.', 'chat-error');
    }).then(function () {
      setStatus(bubble, null);
      paint(bubble);
      if (!bubble.text && !bubble.links.length) bubble.box.remove();
      var lb = linkButtons(bubble.links);
      if (lb) bubble.box.appendChild(lb);
      setBusy(false); controller = null;
      scrollDown(true);
      if (navigateTo) {
        if (!wide.matches) store.set('open', '0');
        window.location.href = navigateTo;
      }
    });
  }

  // --- Start -----------------------------------------------------------------------
  fetch('/chat/status', { credentials: 'same-origin', headers: { 'Accept': 'application/json' } })
    .then(function (r) { return r.ok ? r.json() : { configured: true }; })
    .then(function (s) {
      configured = !!s.configured;
      if (!configured) {
        input.disabled = true; sendBtn.disabled = true;
        input.placeholder = 'The assistant is not set up yet';
        note('The assistant needs an Anthropic API key. Ask an administrator to add one.');
      }
    }).catch(function () {});

  var draft = store.get('draft');
  if (draft) { input.value = draft; grow(); }
  var saved = store.get('thread');
  if (saved) loadThread(saved);
  if (store.get('open') === '1' && wide.matches) setOpen(true);
  else if (store.get('open') === '1') setOpen(true);
})();
