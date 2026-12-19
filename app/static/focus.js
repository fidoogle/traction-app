// Deep links: /rocks?focus=<id> (also to-dos, issues, meetings, seats, users, teams)
// and /scorecards/<id>?measurable=<id>&week=<n>. The server has already made sure the
// item's team is showing (app/web/deeplinks.py); this scrolls to it and highlights it.
// An id that isn't on the page (not yours, or gone) is silently ignored.
(function () {
  var UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var PREFIXES = ['rock-row-', 'todo-row-', 'issue-row-', 'meeting-row-', 'user-row-', 'team-row-', 'seat-', 'scorecard-row-'];

  function target(params) {
    var focus = params.get('focus');
    var measurable = params.get('measurable');
    var week = params.get('week');
    var el = null;
    if (focus && UUID.test(focus)) {
      for (var i = 0; i < PREFIXES.length && !el; i++) el = document.getElementById(PREFIXES[i] + focus);
    } else if (measurable && UUID.test(measurable)) {
      if (week && /^\d{1,3}$/.test(week)) el = document.getElementById('cell-' + measurable + '-' + week);
      if (!el) el = document.getElementById('mrow-' + measurable);
    }
    return el;
  }

  function run() {
    var el = target(new URLSearchParams(window.location.search));
    if (!el) return;
    el.classList.add('deep-focus');
    // A rock's milestone list opens so the progress is visible.
    el.querySelectorAll('details.milestones').forEach(function (d) { d.open = true; });
    var reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', run);
  else run();
})();
