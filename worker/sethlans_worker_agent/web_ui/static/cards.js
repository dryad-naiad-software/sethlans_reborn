// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// The graphics card form of the worker page. Every text from the worker goes in with textContent.
(function(S) {
  'use strict';
  var setText = S.setText, createEl = S.createEl, clearChildren = S.clearChildren, byId = S.byId, show = S.show;
  var T = S.cardText, STATE_TEXT = T.STATE_TEXT, STATE_CLASS = T.STATE_CLASS, NOTICE_TEXT = T.NOTICE_TEXT, cardName = T.cardName,
    hasGpu = T.hasGpu, cardLabel = T.cardLabel, jobText = T.jobText, screenMarks = T.screenMarks, localTime = T.localTime,
    brandBlock = T.brandBlock, oneFamily = T.oneFamily;

  // --- Graphics cards (every server text goes in with textContent) ---
  var CARDS_POLL_MS = 2000, CARDS_SLOW_MS = 15000;
  // dirty: the person changed the form since the saved choice was loaded; busy: a save or dismissal is in
  // flight; full: a full load is in flight; seq: only the newest GET is applied; sig: what is drawn now.
  var cards = { data: null, shown: [], ticked: {}, timer: null, dirty: false, busy: false, full: false, seq: 0, sig: {}, rows: [] };

  function setLine(id, text) { setText(id, text); show(id, !!text); }
  function tickedCards() { return cards.data.cards.filter(function(c) { return cards.ticked[c.address]; }); }
  function setMsg(id, text, cls) { var el = byId(id); el.textContent = text || ''; el.className = 'msg' + (cls ? ' ' + cls : ''); }
  function setResult(text, cls) { setMsg('gc-result', text, cls); }
  function changed() { cards.dirty = true; refreshCards(); }

  // keep: a refresh (Blender still checking, the slow poll, after a dismissal); the person's form stays as it is.
  function loadCards(keep) {
    clearTimeout(cards.timer);
    if (!S.isOpen()) return;  // asked again when the page opens
    if (keep && (cards.busy || cards.full)) { cards.timer = setTimeout(function() { loadCards(true); }, CARDS_POLL_MS); return; }
    show('gc-retry', false);
    var seq = ++cards.seq;
    if (!keep) cards.full = true;
    S.get('/api/cards/')
      .then(function(r) { return r.json().catch(function() { return null; }).then(function(d) { return { ok: r.ok, data: d }; }); })
      .then(function(r) {
        if (seq !== cards.seq) return;
        cards.full = false;
        if (!r.ok || !r.data || !r.data.cards) throw new Error((r.data && r.data.error) || 'The graphics cards could not be loaded.');
        applyCards(r.data, keep);
        if (r.data.blender_check === 'running') cards.timer = setTimeout(function() { loadCards(true); }, CARDS_POLL_MS);
      })
      .catch(function(err) {
        if (seq !== cards.seq) return;
        cards.full = false;
        if (keep) {
          if (cards.data && cards.data.blender_check === 'running') cards.timer = setTimeout(function() { loadCards(true); }, CARDS_POLL_MS);
          return;
        }
        show('gc-loading', false);
        setResult(err.message, 'status-err');
        show('gc-retry', true);
      });
  }

  function applyCards(d, keep) {
    var old = cards.data;
    if (keep && old && d.config_read_failed) return;  // keep the last good answer on the page
    // A refresh replaces only the read-only parts; the form and the revision it is based on stay,
    // unless the person changed nothing and the saved choice moved on (then the new one is shown).
    if (keep && old && !old.config_read_failed && (cards.dirty || d.revision === old.revision)) {
      d = Object.assign({}, d, { method: old.method, gpu_mode: old.gpu_mode, revision: old.revision, env_override: old.env_override });
    } else {
      cards.ticked = {}; cards.dirty = false;
      d.cards.forEach(function(c) { if (c.ticked) cards.ticked[c.address] = true; });
      byId('gc-method').value = d.method || '';
      byId('gc-combine').checked = d.gpu_mode === 'combined';
    }
    cards.data = d;
    cards.shown = d.cards.map(function(c) { return c.address; });
    Object.keys(cards.ticked).forEach(function(a) { if (cards.shown.indexOf(a) < 0) delete cards.ticked[a]; });
    renderCards();
    switches.applyUnreal(d);
    switches.applyMgr(d);
    show('gc-loading', false); show('gc-form', true);
    if (S.redrawNow) S.redrawNow();  // "Now" names the cards
  }

  function renderCards() {
    var d = cards.data, failed = d.config_read_failed, locked = d.env_override || failed, gpuOk = d.cards.length > 0;
    var sel = byId('gc-method');
    Array.prototype.forEach.call(sel.options, function(o) { o.disabled = o.value !== 'cpu' && !gpuOk; });
    if (!gpuOk && !failed) sel.value = 'cpu';
    sel.disabled = locked;
    byId('gc-combine').disabled = locked;
    show('gc-env', d.env_override);
    setLine('gc-read-failed', failed ? d.error || 'The saved card choice could not be read.' : '');
    show('gc-actions', !locked);
    show('gc-probe-failed', d.os_probe_failed);
    show('gc-none', !gpuOk);
    show('gc-checking', d.blender_check === 'running');
    setLine('gc-problem', d.problem);
    show('gc-rebuild', !!d.rebuild_waiting);
    renderRows(d, locked);
    renderMissing(d.missing || []);
    renderAlerts(d.alerts || [], d.cards.concat(d.missing || []));
    renderList('gc-warnings', (d.warnings || []).map(function(w) { return w.text; }), 'msg status-warn');
    renderList('gc-notice-list', (d.notices || []).map(function(n) { return (NOTICE_TEXT[n.kind] || '') + cardName(n, d.cards); }), 'msg');
    show('gc-notices', (d.notices || []).length > 0);
    refreshCards();
  }

  function renderList(id, texts, cls) {
    var el = byId(id);
    clearChildren(el);
    texts.forEach(function(t) { el.appendChild(createEl('li', t, cls)); });
  }

  // Redrawn only when something in it changed, so the slow poll does not take the keyboard focus away.
  function renderRows(d, locked) {
    var sig = JSON.stringify([locked, Object.keys(cards.ticked).sort(), d.cards.map(function(c) {
      return [c.address, c.name, c.pci, c.note, c.family, c.state, c.screen, c.primary_screen, c.vendor_id, c.backend, c.job_id, c.renderer];
    })]);
    if (sig === cards.sig.rows) return;
    cards.sig.rows = sig;
    var items = byId('gc-items'), focused = document.activeElement;
    var focusAt = focused && items.contains(focused) ? focused.getAttribute('data-address') : null;
    clearChildren(items);
    cards.rows = [];
    d.cards.forEach(function(c) {
      var row = createEl('label', null, 'gc-opt' + (STATE_CLASS[c.state] ? ' ' + STATE_CLASS[c.state] : ''));
      var box = document.createElement('input');
      box.type = 'checkbox'; box.checked = !!cards.ticked[c.address]; box.disabled = locked;
      box.setAttribute('data-address', c.address);
      box.addEventListener('change', function() {
        if (box.checked) cards.ticked[c.address] = true; else delete cards.ticked[c.address];
        changed();
      });
      row.appendChild(box);
      row.appendChild(createEl('span', cardLabel(c)));
      if (STATE_TEXT[c.state]) row.appendChild(createEl('span', STATE_TEXT[c.state], 'gc-state'));
      if (jobText(c)) row.appendChild(createEl('span', jobText(c), 'gc-job'));
      screenMarks(c).forEach(function(t) { row.appendChild(createEl('span', t, 'gc-screen')); });
      if (c.note) row.appendChild(createEl('span', c.note, 'gc-note'));
      var clash = createEl('span', null, 'gc-note gc-brand');
      clash.hidden = true;
      row.appendChild(clash);
      cards.rows.push({ card: c, box: box, clash: clash, locked: locked });
      items.appendChild(row);
      if (focusAt === c.address) box.focus();
    });
  }

  // Ticked cards that are not on the machine now: shown, never sent (a save keeps only cards it can see).
  function renderMissing(list) {
    var box = byId('gc-missing');
    clearChildren(box);
    list.forEach(function(m) {
      var row = createEl('div', null, 'gc-opt gc-fixed' + (STATE_CLASS[m.state] ? ' ' + STATE_CLASS[m.state] : ''));
      row.appendChild(createEl('span', 'Ticked', 'gc-tag'));
      row.appendChild(createEl('span', cardLabel(m)));
      row.appendChild(createEl('span', STATE_TEXT[m.state] || STATE_TEXT.lost, 'gc-state'));
      row.appendChild(createEl('span', 'Not on this machine now; saving removes it from the ticked cards.', 'gc-note'));
      box.appendChild(row);
    });
  }

  function renderAlerts(list, known) {
    show('gc-alerts', list.length > 0);
    var sig = JSON.stringify(list.map(function(a) { return [a.id, cardName(a, known)]; }));
    if (sig === cards.sig.alerts) return;
    cards.sig.alerts = sig;
    var ul = byId('gc-alert-list');
    clearChildren(ul);
    list.forEach(function(a) {
      var li = createEl('li'), name = cardName(a, known);
      li.appendChild(createEl('strong', name));
      li.appendChild(createEl('span', a.detail));
      li.appendChild(createEl('span', 'raised ' + localTime(a.raised_at), 'gc-time'));
      var btn = createEl('button', 'Dismiss', 'btn');
      btn.type = 'button'; btn.disabled = cards.busy;
      btn.setAttribute('aria-label', 'Dismiss the alert for ' + name);
      btn.addEventListener('click', function() { dismissAlert(a.id); });
      li.appendChild(btn);
      ul.appendChild(li);
    });
  }

  function refreshCards() {
    var d = cards.data, gpu = hasGpu(byId('gc-method').value), ticked = tickedCards();
    show('gc-list', d.cards.length > 0 || (d.missing || []).length > 0);
    cards.rows.forEach(function(r) {
      var why = brandBlock(r.card, ticked);
      r.box.disabled = r.locked || why !== null;
      r.clash.textContent = why || '';
      r.clash.hidden = why === null;
    });
    var family = gpu && oneFamily(ticked);
    if (!family) byId('gc-combine').checked = false;
    show('gc-combine-row', family);
    byId('gc-save').disabled = cards.busy || d.env_override || d.config_read_failed || (gpu && ticked.length === 0);
  }

  function setBusy(on) {
    cards.busy = on;
    Array.prototype.forEach.call(byId('gc-alert-list').querySelectorAll('button'), function(b) { b.disabled = on; });
    refreshCards();
    switches.refresh();
  }

  // POST to /api/control/<path>; done(ok, answer) after the result line (out, default gc-result) is set.
  function postCards(path, body, failText, done, out) {
    S.withPassword(function(password) { sendCards(password, path, body, failText, done, out || setResult); });
  }
  function sendCards(password, path, body, failText, done, out) {
    out('');
    setBusy(true);
    S.control(path, password, body).then(function(r) {
      return r.json().catch(function() { return {}; }).then(function(data) {
        setBusy(false);
        if (r.ok) { out(data.message || 'Done.', 'status-ok'); done(true, data); return; }
        if (r.status === 401) { S.passwordRefused(); out('Wrong password. Try again.', 'status-err'); return; }
        out(data.error || failText, 'status-err');
        done(false, data);
      });
    }).catch(function(err) { setBusy(false); out(err.message, 'status-err'); });
  }

  function dismissAlert(id) {
    if (cards.busy) return;
    postCards('cards/dismiss', { alert_id: id }, 'The alert could not be dismissed.', function() { loadCards(true); });
  }

  function saveCards() {
    var d = cards.data;
    if (!d || d.env_override || d.config_read_failed || cards.busy) return;
    var method = byId('gc-method').value;
    var ticked = tickedCards().map(function(c) { return c.address; });
    var body = {
      method: method, gpu_mode: hasGpu(method) && ticked.length >= 2 && byId('gc-combine').checked ? 'combined' : 'split',
      cards: ticked, shown: cards.shown, revision: d.revision
    };
    postCards('cards', body, 'The graphics card choice could not be saved.', function(ok) { if (ok) loadCards(false); });
  }

  var switches = S.cardSwitches({ busy: function() { return cards.busy; }, postCards: postCards, loadCards: loadCards });
  byId('gc-save').addEventListener('click', saveCards);
  byId('gc-retry').addEventListener('click', function() { loadCards(false); });
  byId('gc-method').addEventListener('change', changed);
  byId('gc-combine').addEventListener('change', function() { cards.dirty = true; });
  setInterval(function() { if (cards.data) loadCards(true); }, CARDS_SLOW_MS);

  // What the "Now" rows of this machine's page take from the cards answer.
  S.cardsData = function() { return cards.data; };
  // The page was opened, or the worker restarted: ask again at once, keeping what the person has not saved.
  S.reloadCards = function() { loadCards(!!cards.data); };
})(window.Sethlans);
