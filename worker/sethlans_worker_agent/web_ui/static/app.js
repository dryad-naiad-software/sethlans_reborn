// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// The sections, the menu and the controls of the worker page. The status is drawn by status.js.
(function(S) {
  'use strict';
  var byId = S.byId, show = S.show, setText = S.setText;
  var SECTIONS = ['machine', 'cards', 'when', 'details'];

  // --- Sections with their own address, so Back works ---
  function showSection(focus) {
    var open = S.isOpen();
    var name = window.location.hash.slice(1);
    if (SECTIONS.indexOf(name) < 0) name = 'machine';
    SECTIONS.forEach(function(s) { show('sec-' + s, open && s === name); });
    Array.prototype.forEach.call(document.querySelectorAll('[data-section]'), function(a) {
      var on = a.getAttribute('data-section') === name;
      a.hidden = !open;
      a.classList.toggle('on', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    closeMenus();
    if (focus && open) byId('sec-' + name).querySelector('h1').focus();
  }
  S.showSection = showSection;

  // --- The menu of a narrow screen and the "..." menu ---
  function setOpen(button, open, apply) {
    byId(button).setAttribute('aria-expanded', open ? 'true' : 'false');
    apply(open);
  }
  function setMenu(open) { setOpen('btn-menu', open, function(on) { byId('menu').classList.toggle('open', on); }); }
  function setMore(open) { setOpen('btn-more', open, function(on) { show('more-menu', on); }); }
  function isOpen(button) { return byId(button).getAttribute('aria-expanded') === 'true'; }
  function closeMenus() { setMenu(false); setMore(false); }

  byId('btn-menu').addEventListener('click', function() { setMenu(!isOpen('btn-menu')); });
  byId('btn-more').addEventListener('click', function() { setMore(!isOpen('btn-more')); });
  document.addEventListener('click', function(event) {
    if (!byId('btn-more').parentNode.contains(event.target)) setMore(false);
  });
  // The "..." menu closes when the focus leaves it, also out of the page. Not while the pointer presses on
  // it: where buttons take no focus by a click, the item would be gone before its click.
  var more = byId('btn-more').parentNode, pressing = false;
  more.addEventListener('pointerdown', function() { pressing = true; });
  document.addEventListener('pointerup', function() { pressing = false; });
  more.addEventListener('focusout', function(event) {
    if (!pressing && !more.contains(event.relatedTarget)) setMore(false);
  });
  document.addEventListener('keydown', function(event) {
    if (event.key !== 'Escape' || document.querySelector('dialog[open]')) return;  // the dialog closes itself
    if (!byId('rename-form').hidden) closeRename();
    if (isOpen('btn-more')) { setMore(false); byId('btn-more').focus(); }
    if (isOpen('btn-menu')) { setMenu(false); byId('btn-menu').focus(); }
  });
  window.addEventListener('hashchange', function() {
    showSection(true);
    if (window.location.hash === '#when') S.loadWhen();
  });
  Array.prototype.forEach.call(document.querySelectorAll('[data-section]'), function(a) {
    a.addEventListener('click', function() {
      setMenu(false);
      if (a.getAttribute('href') === window.location.hash) showSection(true);  // no change of address to wait for
    });
  });

  // Skip to the content of the section shown: a change of the address would leave the section.
  document.querySelector('.skip-link').addEventListener('click', function(event) {
    event.preventDefault();
    byId('content').focus();
  });

  // --- Light or dark ---
  Array.prototype.forEach.call(document.querySelectorAll('input[name="theme"]'), function(radio) {
    radio.checked = radio.value === window.SethlansTheme.stored();
    radio.addEventListener('change', function() { window.SethlansTheme.choose(radio.value); });
  });

  // --- Password-gated actions ---
  // onOk(answer) on 2xx, else the error text goes to errEl. A 401 forgets the password kept.
  function controlPost(path, body, errEl, failText, onOk, btn) {
    S.focusNext = null;
    S.withPassword(function(password) { send(password, path, body, errEl, failText, onOk, btn); });
  }
  function send(password, path, body, errEl, failText, onOk, btn) {
    errEl.textContent = '';
    if (btn) btn.disabled = true;
    // A disabled button has lost the focus: a refusal gives it back.
    function refused(text) {
      errEl.textContent = text;
      if (btn && document.activeElement === document.body) btn.focus();  // only when the disabled button lost it
    }
    S.control(path, password, body).then(function(r) {
      return r.json().catch(function() { return {}; }).then(function(d) {
        if (btn) btn.disabled = false;
        if (r.ok) { onOk(d); S.pollStatus(); return; }
        if (r.status === 401) { S.passwordRefused(); refused('Wrong password. Try again.'); return; }
        refused(d.error || failText);
      });
    }).catch(function(err) { if (btn) btn.disabled = false; refused(err.message); });
  }

  byId('btn-pause').addEventListener('click', function() {
    controlPost('pause', {}, byId('w-pause-error'), 'The pause could not be saved.',
      function() { S.focusNext = byId('btn-resume'); }, byId('btn-pause'));
  });
  byId('btn-resume').addEventListener('click', function() {
    controlPost('resume', {}, byId('w-pause-error'), 'The resume could not be saved.',
      function() { S.focusNext = byId('btn-pause'); }, byId('btn-resume'));
  });

  // --- Rename ---
  function closeRename() {
    show('rename-form', false);
    setText('rename-error', '');
    byId('btn-more').focus();
  }
  byId('btn-rename').addEventListener('click', function() {
    setMore(false);
    show('rename-form', true);
    byId('rename-input').value = byId('w-name').textContent;
    byId('rename-input').focus();
  });
  byId('rename-cancel').addEventListener('click', closeRename);
  byId('rename-form').addEventListener('submit', function(event) {
    event.preventDefault();
    controlPost('rename', { name: byId('rename-input').value }, byId('rename-error'), 'The name could not be saved.',
      closeRename, byId('rename-save'));
  });

  // --- Change password ---
  var modal = byId('pw-modal');
  byId('btn-password').addEventListener('click', function() {
    setMore(false);
    byId('pw-form').reset();
    setText('pw-error', '');
    modal.showModal();
  });
  byId('pw-cancel').addEventListener('click', function() { modal.close(); });
  modal.addEventListener('close', function() { byId('pw-form').reset(); byId('btn-more').focus(); });
  byId('pw-form').addEventListener('submit', function(event) {
    event.preventDefault();
    var current = byId('pw-current').value, pw = byId('pw-new').value, errEl = byId('pw-error');
    if (!current) { errEl.textContent = 'Enter current password'; return; }
    if (pw.length < 8) { errEl.textContent = 'At least 8 characters'; return; }
    if (pw !== byId('pw-confirm').value) { errEl.textContent = 'Passwords do not match'; return; }
    errEl.textContent = '';
    S.control('set_password', current, { password: pw }).then(function(r) {
      if (r.ok) {
        S.keepPassword(pw);
        modal.close();
        show('pw-banner', false);
      } else if (r.status === 401) { errEl.textContent = 'Wrong current password'; }
      else {
        r.json().then(function(d) { errEl.textContent = d.error || 'Failed to set password'; })
          .catch(function() { errEl.textContent = 'Failed to set password'; });
      }
    }).catch(function(err) { errEl.textContent = err.message; });
  });

  // --- The two intervals ---
  function updateConfig(el) {
    S.withPassword(function(password) { sendConfig(password, el); });
  }
  function sendConfig(password, el) {
    var statusEl = byId(el.id + '-status');
    function say(text, cls) { statusEl.textContent = text; statusEl.className = 'cfg-status ' + cls; }
    S.control('update', password, { key: el.getAttribute('data-key'), value: el.value }).then(function(r) {
      if (r.ok) {
        say('Saved', 'ok');
        setTimeout(function() { statusEl.textContent = ''; }, 2000);
        return;
      }
      if (r.status === 401) S.passwordRefused();
      r.json().then(function(d) { say(d.error || 'Error', 'err'); });
    }).catch(function(err) { say(err.message, 'err'); });
  }
  ['cfg-poll', 'cfg-hb'].forEach(function(id) {
    byId(id).addEventListener('change', function() { updateConfig(byId(id)); });
  });

  // --- Shut down ---
  var SHUT_DOWN_TEXT = 'Shut down the worker on this computer?\n\nThe computer keeps running, but Sethlans renders nothing ' +
    'on it until the worker is started again. A render that is running is stopped and handed back to the farm.';
  byId('btn-shutdown').addEventListener('click', function() {
    setMore(false);
    byId('btn-more').focus();  // the menu item is gone: the focus stays beside it after the question
    if (!window.confirm(SHUT_DOWN_TEXT)) return;
    S.withPassword(shutDown);
  });
  function shutDown(password) {
    var errEl = byId('w-shutdown-error');
    errEl.textContent = '';
    S.control('shutdown', password, {}).then(function(r) {
      if (r.ok) {
        S.shutDownAsked();
        byId('btn-shutdown').disabled = true;
      } else {
        if (r.status === 401) S.passwordRefused();
        errEl.textContent = 'Shutdown failed: ' + r.status + ' ' + r.statusText;
      }
    }).catch(function(err) { errEl.textContent = 'Shutdown failed: ' + err.message; });
  }

  showSection(false);
  S.startStatus();
  S.startWhen();
})(window.Sethlans);
