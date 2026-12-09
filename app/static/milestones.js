// Add / remove rows in a rock's milestone list (rocks/_milestone_fields.html).
// Delegated, so it also works on rows htmx swaps in. The server enforces the
// real limit; this just stops offering "+ Add" once the list is full.
(function () {
  function refresh(editor) {
    var max = parseInt(editor.dataset.max, 10);
    var count = editor.querySelectorAll('.milestone-items .milestone-item').length;
    var add = editor.querySelector('[data-milestone-add]');
    if (add) add.hidden = count >= max;
  }

  document.addEventListener('click', function (evt) {
    var add = evt.target.closest('[data-milestone-add]');
    if (add) {
      var editor = add.closest('.milestone-editor');
      var tpl = editor.querySelector('template');
      var items = editor.querySelector('.milestone-items');
      if (items.children.length >= parseInt(editor.dataset.max, 10)) return;
      items.appendChild(tpl.content.cloneNode(true));
      var inputs = items.querySelectorAll('input[type=text]');
      inputs[inputs.length - 1].focus();
      refresh(editor);
      return;
    }
    var remove = evt.target.closest('[data-milestone-remove]');
    if (remove) {
      var ed = remove.closest('.milestone-editor');
      remove.closest('.milestone-item').remove();
      refresh(ed);
    }
  });

  // Closing the "Add rock" dialog resets its form: drop the rows added meanwhile.
  document.addEventListener('reset', function (evt) {
    evt.target.querySelectorAll('.milestone-editor').forEach(function (ed) {
      ed.querySelector('.milestone-items').innerHTML = '';
      refresh(ed);
    });
  });

  function refreshAll(root) {
    root.querySelectorAll('.milestone-editor').forEach(refresh);
  }
  document.addEventListener('DOMContentLoaded', function () { refreshAll(document); });
  document.addEventListener('htmx:afterSwap', function (evt) { refreshAll(evt.target); });
})();
