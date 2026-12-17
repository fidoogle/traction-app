// Hover/focus card for .avatar and .team-badge (see the avatar macro in _macros.html).
// One fixed-position card is reused, so table scroll containers can't clip it.
(function () {
  var card = null;

  function line(cls, text) {
    var el = document.createElement('div');
    el.className = cls;
    el.textContent = text;
    return el;
  }

  function show(av) {
    if (!card) {
      card = document.createElement('div');
      card.className = 'avatar-card';
      card.setAttribute('role', 'tooltip');
      document.body.appendChild(card);
    }
    card.textContent = '';
    card.appendChild(line('avatar-card-name', av.dataset.name));
    if (av.dataset.email) card.appendChild(line('avatar-card-line', av.dataset.email));
    if (av.dataset.role) card.appendChild(line('avatar-card-line', 'Role: ' + av.dataset.role));
    if (av.dataset.teams) card.appendChild(line('avatar-card-line', 'Teams: ' + av.dataset.teams));
    card.style.display = 'block';
    var r = av.getBoundingClientRect();
    var w = card.offsetWidth, h = card.offsetHeight;
    var left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, window.innerWidth - w - 8));
    var top = r.bottom + 6;
    if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 6);
    card.style.left = left + 'px';
    card.style.top = top + 'px';
  }

  function hide() { if (card) card.style.display = 'none'; }

  function target(evt) { return evt.target.closest && evt.target.closest('.avatar[data-name], .team-badge[data-name]'); }

  document.addEventListener('mouseover', function (evt) { var a = target(evt); if (a) show(a); });
  document.addEventListener('mouseout', function (evt) { if (target(evt)) hide(); });
  document.addEventListener('focusin', function (evt) { var a = target(evt); if (a) show(a); });
  document.addEventListener('focusout', function (evt) { if (target(evt)) hide(); });
  // Touch screens: a tap shows the card, a tap anywhere else dismisses it.
  document.addEventListener('click', function (evt) { var a = target(evt); if (a) show(a); else hide(); });
  // Topbar account menu: the signed-in user's avatar toggles it.
  function menu() { return document.getElementById('user-menu'); }
  function setMenu(open) {
    var m = menu(), btn = document.getElementById('user-menu-btn');
    if (!m || !btn) return;
    m.hidden = !open;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
  document.addEventListener('click', function (evt) {
    var m = menu();
    if (!m) return;
    if (evt.target.closest('#user-menu-btn')) { setMenu(m.hidden); return; }
    // Keep it open for the theme switch; close after any other choice or outside tap.
    if (evt.target.closest('#user-menu') && evt.target.closest('#theme-toggle')) return;
    setMenu(false);
  });
  document.addEventListener('keydown', function (evt) {
    if (evt.key === 'Escape' && menu() && !menu().hidden) {
      setMenu(false);
      document.getElementById('user-menu-btn').focus();
    }
  });
  document.addEventListener('scroll', hide, true);
  document.addEventListener('htmx:beforeSwap', hide);
})();
