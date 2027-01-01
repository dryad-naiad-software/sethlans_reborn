// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// Draws GET /api/status, asked every few seconds. Every text from the worker goes in with textContent.
// Nothing the person types in or has open is redrawn.
(function(S) {
  'use strict';
  var byId = S.byId, show = S.show, setText = S.setText, createEl = S.createEl, clearChildren = S.clearChildren,
    buildTable = S.buildTable;
  var POLL_MS = 5000;
  var NOTE_CLASS = { warn: 'status-warn', ok: 'status-ok' };  // an unknown level is plain text
  var NAME_RESULT_TEXT = {
    applied: 'The manager accepted the new name.',
    taken: 'The manager refused the name: another worker already has it.',
    invalid: 'The manager refused the name: it is not valid.',
    stale: 'The name request was out of date and was ignored.'
  };
  var RESULT_TEXT = { DONE: ['Done', 'status-ok'], ERROR: ['Failed', 'status-err'] };
  var bootId = null, lastState = '';
  var SHUT_DOWN_DONE = 'The worker was shut down. This page comes back when it is started again on this computer.';

  // The banner is an alert: written only when its words change, so it is not read out at every try.
  function banner(text) {
    if (byId('error-banner').textContent !== text) setText('error-banner', text);
    show('error-banner', !!text);
  }
  // After "Shut down the worker", until a worker with another boot id answers.
  S.shutDownAsked = function() {
    S.shutDown = true;
    banner(SHUT_DOWN_DONE);
  };

  // --- The one sentence that says how things are ---
  function stateText(w, rendering) {
    var paused = w.paused ? (rendering ? ' Not taking new work. The render that is running will finish.' : ' Not taking work.')
      : (rendering ? ' Rendering.' : '');
    if (w.manager_state_text) return w.manager_state_text.replace(/\.$/, '') + '.' + paused;
    if (w.manager_answers === false) {
      return 'The manager cannot be reached or does not accept this worker; the worker log says why.' + paused;
    }
    if (w.registration_status !== 'registered') return 'Connecting to the farm.' + paused;
    var outside = S.isOpen() ? S.whenOutside() : '';
    return 'Connected to the farm.' + (paused || (outside ? ' ' + outside : ' Rendering nothing right now.'));
  }

  function sayState(text) {
    if (byId('w-state').textContent !== text) setText('w-state', text);  // said again only when it changes
  }

  var shown = null;  // the worker and whether it renders, as last drawn: "When to render" changes the sentence too
  S.whenChanged = function() {
    if (!shown || byId('w-state').textContent !== lastState) return;  // not while the worker is lost
    lastState = stateText(shown.w, shown.rendering);
    sayState(lastState);
  };

  function updateHead(w, rendering) {
    shown = { w: w, rendering: rendering };
    var name = w.worker_name || w.hostname || '';
    setText('w-name', name);
    document.title = 'Sethlans: ' + (name || 'this machine');
    var text = stateText(w, rendering);
    lastState = text;
    sayState(text);
    setText('w-renaming', w.renaming_to ? 'Renaming to ' + w.renaming_to : '');
    show('w-renaming', !!w.renaming_to);
    var result = w.name_result && !w.renaming_to ? (NAME_RESULT_TEXT[w.name_result.result] || '') : '';
    setText('w-name-result', result);
    byId('w-name-result').className = 'msg ' + (w.name_result && w.name_result.result === 'applied' ? 'status-ok' : 'status-err');
    show('w-name-result', !!result);
    show('btn-pause', !w.paused);
    show('btn-resume', !!w.paused);
    if (S.focusNext && !S.focusNext.hidden) { S.focusNext.focus(); S.focusNext = null; }
    var pending = w.manager_state === 'pending' && !!w.verify_code;
    show('w-verify', pending);
    setText('w-verify-code', pending ? w.verify_code : '');
  }

  // --- The farm's address, offered only when it is one a browser can open ---
  function isLoopback(host) { return host === 'localhost' || host === '[::1]' || /^127(\.\d{1,3}){3}$/.test(host); }
  function farmAddress(managerUrl) {
    var url;
    try { url = new URL(managerUrl); } catch (error) { return null; }
    if ((url.protocol !== 'https:' && url.protocol !== 'http:') || url.username || url.password) return null;
    // A manager on the worker's own computer: the same computer, by the name this page was opened with.
    if (isLoopback(url.hostname) && !isLoopback(window.location.hostname)) {
      if (url.protocol !== 'https:') return null;
      url.hostname = window.location.hostname;
    }
    return url.origin + '/';
  }

  function updateDetails(data) {
    var w = data.worker || {}, hw = data.hardware || {};
    setText('w-hostname', w.hostname);
    setText('w-ip', w.ip_address);
    setText('w-os', w.os);
    setText('w-id', w.worker_id);
    setText('w-reg', w.registration_status);
    setText('w-manager', w.manager_url);
    var farm = farmAddress(w.manager_url);
    if (farm) byId('open-farm').setAttribute('href', farm); else byId('open-farm').removeAttribute('href');
    show('farm', !!farm);
    setText('hw-cpu', hw.cpu_threads);

    var gpus = hw.gpus || [];
    list('hw-gpus', gpus.map(function(g) { return S.cardText.cardName(g, gpus) + ' (' + g.type + ')'; }), hw.gpus_known ? 'No GPUs detected' : 'Not known yet');
    list('tools-list', data.tools || [], 'No Blender versions installed');

    var parked = Array.isArray(data.benchmark_parked) ? data.benchmark_parked : [];
    table('bm-parked-list', ['Device', 'Reason'], parked.map(function(p) { return [p.device_key, p.reason]; }), '');
    show('bm-parked', parked.length > 0);

    [['unreal-setting-note', data.unreal_setting_note], ['unreal-share-note', data.unreal_share_note]].forEach(function(n) {
      var note = typeof n[1] === 'string' ? n[1] : '';
      setText(n[0], note);
      show(n[0], !!note);
    });
    var notes = Array.isArray(data.unreal_notes) ? data.unreal_notes : [];
    var notesEl = byId('unreal-notes');
    clearChildren(notesEl);
    notes.forEach(function(n) {
      notesEl.appendChild(createEl('li', n.text, 'msg' + (NOTE_CLASS[n.level] ? ' ' + NOTE_CLASS[n.level] : '')));
    });
    show('unreal-notes', notes.length > 0);

    var cfg = data.config || {};
    if (document.activeElement !== byId('cfg-poll')) byId('cfg-poll').value = cfg.polling_interval;
    if (document.activeElement !== byId('cfg-hb')) byId('cfg-hb').value = cfg.heartbeat_interval;
  }

  function list(id, texts, empty) {
    var el = byId(id);
    clearChildren(el);
    if (!texts.length) el.appendChild(createEl('span', empty, 'dim'));
    texts.forEach(function(t) { el.appendChild(createEl('div', t)); });
  }

  S.table = table;
  function table(id, headers, rows, empty) {
    var el = byId(id);
    clearChildren(el);
    if (rows.length) el.appendChild(buildTable(headers, rows));
    else if (empty) el.appendChild(createEl('p', empty, 'dim'));
  }

  // Today only the time; the date too for an older render.
  function shortTime(iso) {
    var t = new Date(iso || '');
    if (isNaN(t.getTime())) return '';
    var time = t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    return t.toDateString() === new Date().toDateString() ? time : t.toLocaleDateString() + ' ' + time;
  }

  function updateRecent(recent) {
    table('recent-jobs', ['ID', 'Name', 'Result', 'Time', 'Finished'], recent.slice().reverse().map(function(j) {
      var known = RESULT_TEXT[j.status] || [j.status, ''];
      return [j.job_id, j.name, createEl('span', known[0], known[1]),
        j.render_time_seconds != null ? j.render_time_seconds + '\u00a0s' : '-',
        shortTime(j.completed_at)];
    }), 'Nothing finished since the worker started.');
  }

  // Without the page password the answer is only how the worker is, not what it works on (access.js).
  function update(data) {
    var w = data.worker || {};
    if (data.locked) {
      shown = null;
      S.close(w, stateText(w, data.rendering > 0));
    } else {
      draw(data, w, data.active_jobs || []);
      S.open();
    }
    if (bootId !== null && w.boot_id !== bootId) {  // a restarted worker
      byId('btn-shutdown').disabled = false;
      S.shutDown = false;
      S.reloadCards();
      S.loadWhen();
    }
    bootId = w.boot_id;
    banner(S.shutDown ? SHUT_DOWN_DONE : '');
  }
  S.applyStatus = update;

  function draw(data, w, jobs) {
    updateHead(w, jobs.length > 0);
    S.drawNow(jobs, data);
    updateDetails(data);
    updateRecent(data.recent_jobs || []);
    setText('status-line', 'Last updated: ' + new Date().toLocaleTimeString());
    show('pw-banner', w.password_configured === false);
  }

  // The worker answered, but not with its state: a wrong password, or it checks none just now.
  function refused(r, sent) {
    if (r.status === 401 && sent) { S.passwordRefused(); return; }
    return r.json().catch(function() { return {}; }).then(function(d) {
      if (r.status !== 429 || !d.error) throw new Error('HTTP ' + r.status);
      banner(d.error);
    });
  }

  S.pollStatus = function() {
    var changes = S.passwordChanges(), sent = !!S.password();
    function current() { return changes === S.passwordChanges(); }
    S.get('/api/status')
      .then(function(r) {
        if (!current()) return;
        return r.ok ? r.json().then(function(data) { if (current()) update(data); }) : refused(r, sent);
      })
      .catch(function(err) {
        S.focusNext = null;
        banner(S.shutDown ? SHUT_DOWN_DONE
          : 'Connection lost: this page cannot reach the worker (' + err.message + '). It keeps trying.');
        if (lastState) sayState('Last known: ' + lastState);
      });
  };
  S.startStatus = function() {
    S.pollStatus();
    setInterval(S.pollStatus, POLL_MS);
  };
})(window.Sethlans);
