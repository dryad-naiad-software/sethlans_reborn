// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// Who may see the page: the worker shows everything to this same computer and to somebody with the page
// password, else only how it is. The form that opens the page, and the question for the password before a
// change. What somebody typed elsewhere on the page stays while it is closed.
(function(S) {
  'use strict';
  var byId = S.byId, show = S.show, setText = S.setText;
  var WRONG = 'Wrong password. Try again.', EMPTY = 'Enter the page password.';
  var state = null;  // null until the worker answered, then 'closed' or 'open'
  var refusedKept = false;  // the password kept in this tab was refused

  // A browser cannot send other characters in the header, and no page password has them.
  function problem(pw) { return !pw ? EMPTY : /[^\x20-\x7e\xa0-\xff]/.test(pw) ? WRONG : ''; }

  S.isOpen = function() { return state === 'open'; };

  S.open = function() {
    if (state === 'open') return;
    var wasClosed = state === 'closed';
    state = 'open';
    refusedKept = false;
    show('sec-locked', false);
    byId('l-form').reset();
    setText('l-error', '');
    S.showSection(wasClosed);
    S.reloadCards();
    S.loadWhen();
  };

  // w: the worker's open fields; text: the sentence that says how it is.
  S.close = function(w, text) {
    var first = state !== 'closed', hasPassword = w.password_configured !== false;
    state = 'closed';
    if (byId('l-state').textContent !== text) setText('l-state', text);
    show('l-form', hasPassword);
    show('l-none', !hasPassword);
    if (!first) return;
    Array.prototype.forEach.call(document.querySelectorAll('dialog[open]'), function(d) { d.close(); });
    document.title = 'Sethlans: this machine';
    show('farm', false);
    show('pw-banner', false);
    show('sec-locked', true);
    S.showSection(false);
    if (refusedKept) setText('l-error', 'The page password was changed. Enter the new one.');
    if (hasPassword) byId('l-password').focus();
  };

  // The password kept in this tab was wrong: forget it, and see at once what is shown without it.
  S.passwordRefused = function() {
    refusedKept = true;
    S.forgetPassword();
    S.pollStatus();
  };

  byId('l-form').addEventListener('submit', function(event) {
    event.preventDefault();
    var field = byId('l-password'), button = byId('l-open'), pw = field.value;
    if (button.disabled) return;
    function failed(text) {
      button.disabled = false;
      setText('l-error', text);
      field.focus();
      field.select();
    }
    setText('l-error', '');
    if (problem(pw)) { failed(problem(pw)); return; }
    button.disabled = true;
    S.get('/api/status', pw).then(function(r) {
      return r.json().catch(function() { return {}; }).then(function(data) {
        if (!r.ok) { failed(r.status === 401 ? WRONG : data.error || 'The worker does not answer. Try again.'); return; }
        button.disabled = false;
        if (!data.locked) S.keepPassword(pw);
        S.applyStatus(data);
      });
    }).catch(function() { failed('The worker does not answer. Try again.'); });
  });

  // --- The question before a change ---
  var modal = byId('ask-modal'), run = null;

  // run(password) with the password kept in this tab, else after asking for it; not at all when that is cancelled.
  S.withPassword = function(action) {
    var pw = S.password();
    if (pw) { action(pw); return; }
    run = action;
    setText('ask-error', '');
    modal.showModal();
  };
  byId('ask-cancel').addEventListener('click', function() { modal.close(); });
  modal.addEventListener('close', function() {
    if (modal.open) return;  // the event comes late: asked again meanwhile
    byId('ask-form').reset();
    run = null;
  });
  byId('ask-form').addEventListener('submit', function(event) {
    event.preventDefault();
    var pw = byId('ask-password').value, action = run;
    if (problem(pw)) { setText('ask-error', problem(pw)); byId('ask-password').focus(); return; }
    S.keepPassword(pw);
    modal.close();
    if (action) action(pw);
  });
})(window.Sethlans);
