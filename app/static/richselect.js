// Badge dropdowns: a native <select> can't draw pictures in its options, so any
// select whose options carry data-badge="user|team" (see user_badge / team_badge_attrs
// in _macros.html) gets a custom dropdown with the avatar circle / team square next
// to each name. The real <select> stays in the page (visually hidden), so forms,
// validation, htmx triggers and the data-member-filter narrowing keep working.
(function () {
  var uid = 0;

  function badge(opt) {
    var kind = opt.getAttribute('data-badge');
    if (!kind) return null;
    var el = document.createElement('span');
    el.className = kind === 'team' ? 'team-badge team-badge-sm' : 'avatar avatar-sm';
    el.setAttribute('aria-hidden', 'true');
    el.style.background = opt.getAttribute('data-color') || '#4A5568';
    el.style.color = opt.getAttribute('data-color-text') || '#FFFFFF';
    el.textContent = opt.getAttribute('data-initials') || '';
    return el;
  }

  function content(opt) {
    var frag = document.createDocumentFragment();
    var b = badge(opt);
    if (b) frag.appendChild(b);
    var t = document.createElement('span');
    t.className = 'rich-select-text';
    t.textContent = opt.textContent.trim();
    frag.appendChild(t);
    return frag;
  }

  function enhance(sel) {
    if (sel._rich || sel.multiple || sel.size > 1) return;
    if (!sel.querySelector('option[data-badge]')) return;
    sel._rich = true;
    var id = 'rich-' + (++uid);

    var wrap = document.createElement('div');
    wrap.className = 'rich-select' + (sel.classList.contains('status-select') ? ' rich-select-compact' : '');
    sel.parentNode.insertBefore(wrap, sel);
    wrap.appendChild(sel);
    sel.classList.add('rich-select-native');
    sel.tabIndex = -1;

    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'rich-select-btn';
    btn.setAttribute('aria-haspopup', 'listbox');
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-controls', id);
    if (sel.getAttribute('aria-label')) btn.setAttribute('aria-label', sel.getAttribute('aria-label'));
    else if (sel.id) btn.setAttribute('aria-labelledby', 'lbl-' + id);
    wrap.appendChild(btn);

    // Name the button after the field's <label> (read at refresh, labels may not exist yet).
    var menu = document.createElement('ul');
    menu.className = 'rich-select-menu';
    menu.id = id;
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    wrap.appendChild(menu);

    var active = -1;

    function refresh() {
      var o = sel.selectedOptions[0];
      btn.textContent = '';
      var inner = document.createElement('span');
      inner.className = 'rich-select-value';
      if (o) inner.appendChild(content(o));
      btn.appendChild(inner);
      btn.disabled = sel.disabled;
      var lab = sel.id && document.querySelector('label[for="' + sel.id + '"]');
      if (lab && !sel.getAttribute('aria-label')) {
        if (!lab.id) lab.id = 'lbl-' + id;
        btn.setAttribute('aria-labelledby', lab.id);
      }
    }

    function items() { return Array.prototype.slice.call(menu.children); }

    function setActive(i) {
      var list = items();
      if (!list.length) return;
      active = Math.max(0, Math.min(i, list.length - 1));
      list.forEach(function (li, n) { li.classList.toggle('active', n === active); });
      list[active].scrollIntoView({ block: 'nearest' });
    }

    function open() {
      if (sel.disabled) return;
      menu.textContent = '';
      Array.prototype.forEach.call(sel.options, function (o) {
        if (o.hidden || o.disabled) return;
        var li = document.createElement('li');
        li.setAttribute('role', 'option');
        li.className = 'rich-select-item' + (o.value === '' ? ' rich-select-empty' : '');
        li.dataset.value = o.value;
        li.setAttribute('aria-selected', o.selected ? 'true' : 'false');
        li.appendChild(content(o));
        menu.appendChild(li);
      });
      menu.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      var list = items();
      var cur = list.findIndex(function (li) { return li.dataset.value === sel.value; });
      setActive(cur < 0 ? 0 : cur);
    }

    function close(refocus) {
      if (menu.hidden) return;
      menu.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
      if (refocus) btn.focus();
    }

    function choose(li) {
      if (!li) return;
      var changed = sel.value !== li.dataset.value;
      sel.value = li.dataset.value;
      refresh();
      close(true);
      if (changed) sel.dispatchEvent(new Event('change', { bubbles: true }));
    }

    btn.addEventListener('click', function () { if (menu.hidden) open(); else close(false); });
    btn.addEventListener('keydown', function (evt) {
      if (menu.hidden) {
        if (evt.key === 'ArrowDown' || evt.key === 'ArrowUp') { evt.preventDefault(); open(); }
        return;
      }
      if (evt.key === 'ArrowDown') { evt.preventDefault(); setActive(active + 1); }
      else if (evt.key === 'ArrowUp') { evt.preventDefault(); setActive(active - 1); }
      else if (evt.key === 'Home') { evt.preventDefault(); setActive(0); }
      else if (evt.key === 'End') { evt.preventDefault(); setActive(items().length - 1); }
      else if (evt.key === 'Enter' || evt.key === ' ') { evt.preventDefault(); choose(items()[active]); }
      else if (evt.key === 'Escape') { evt.preventDefault(); evt.stopPropagation(); close(true); }
      else if (evt.key === 'Tab') { close(false); }
      else if (evt.key.length === 1) {
        // Type-ahead: jump to the next entry starting with the typed letter.
        var ch = evt.key.toLowerCase(), list = items();
        for (var k = 1; k <= list.length; k++) {
          var n = (active + k) % list.length;
          if (list[n].textContent.trim().toLowerCase().charAt(0) === ch) { setActive(n); break; }
        }
      }
    });
    menu.addEventListener('mousedown', function (evt) { evt.preventDefault(); }); // keep focus on the button
    menu.addEventListener('click', function (evt) { choose(evt.target.closest('li')); });
    menu.addEventListener('mousemove', function (evt) {
      var li = evt.target.closest('li');
      if (li) setActive(items().indexOf(li));
    });
    document.addEventListener('click', function (evt) { if (!wrap.contains(evt.target)) close(false); });
    // A <label for> click (or autofocus) lands on the hidden select: hand it to the button.
    sel.addEventListener('focus', function () { btn.focus(); });
    // A required select left empty: the browser's validation bubble points at the hidden
    // select, so surface it on the button instead.
    sel.addEventListener('invalid', function () { btn.classList.add('invalid'); });
    sel.addEventListener('change', function () { btn.classList.remove('invalid'); refresh(); });

    // Filters (data-member-filter) and form resets change the select without a change
    // event; watch for it.
    new MutationObserver(function () { refresh(); if (!menu.hidden) close(false); })
      .observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'hidden', 'selected'] });
    sel.form && sel.form.addEventListener('reset', function () { setTimeout(refresh, 0); });
    refresh();
  }

  function init(root) {
    (root.querySelectorAll ? root : document).querySelectorAll('select').forEach(enhance);
    if (root.matches && root.matches('select')) enhance(root);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { init(document); });
  else init(document);
  document.addEventListener('htmx:load', function (evt) { init(evt.target); });
})();
