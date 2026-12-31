// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// The Unreal switch and the manager-changes switch of the graphics card form, each saved on its own.
window.Sethlans.cardSwitches = function(host) {
  'use strict';
  var S = window.Sethlans, byId = S.byId, show = S.show, setText = S.setText, localTime = S.cardText.localTime;

  function setMsg(id, text, cls) { var el = byId(id); el.textContent = text || ''; el.className = 'msg' + (cls ? ' ' + cls : ''); }
  function setLine(id, text) { setText(id, text); show(id, !!text); }
  function setUnrealResult(text, cls) { setMsg('gc-unreal-result', text, cls); }

  // --- The Unreal switch (O14): saved on its own; a refresh never overwrites a change not yet saved. ---
  var unrealSaved = null;  // the value the next worker start will use, from the last answer

  function applyUnreal(d) {
    if (typeof d.unreal_enabled !== 'boolean') return;
    var box = byId('gc-unreal-on'), env = d.unreal_enabled_env === true;
    if (env || unrealSaved === null || box.checked === unrealSaved) box.checked = d.unreal_enabled;
    unrealSaved = d.unreal_enabled;
    box.disabled = env;
    show('gc-unreal-env', env);
    show('gc-unreal-actions', !env);
    show('gc-unreal-restart', d.unreal_restart_needed === true);
    show('gc-unreal', true);
    refreshUnreal();
  }

  function refreshUnreal() {
    byId('gc-unreal-save').disabled = host.busy() || unrealSaved === null || byId('gc-unreal-on').checked === unrealSaved;
  }

  function saveUnreal() {
    if (host.busy() || unrealSaved === null || byId('gc-unreal-on').disabled) return;
    host.postCards('cards/unreal', { enabled: byId('gc-unreal-on').checked }, 'The Unreal switch could not be saved.',
      function(ok, data) { if (ok) applyUnreal(data); else host.loadCards(true); }, setUnrealResult);
  }

  // --- The manager-changes switch: saved on its own; a refresh never overwrites a change not yet saved. ---
  var mgrSaved = null;  // the saved value from the last answer; null while config.json cannot be read
  function setMgrResult(text, cls) { setMsg('gc-mgr-result', text, cls); }

  // "Last change from the manager: applied | refused: <reason>[, requested by user id=<pk>][ at <local time>]"
  function lastRequestText(q) {
    if (!q) return '';
    var reason = String(q.reason || '').replace(/\.$/, '');  // a sentence's full stop would read ".," below
    var text = 'Last change from the manager: ' + (q.result === 'refused' ? 'refused' + (reason ? ': ' + reason : '') : q.result);
    if (q.requested_by) text += ', requested by ' + q.requested_by;
    if (q.requested_at) text += ' at ' + localTime(q.requested_at);
    return text;
  }

  function applyMgr(d) {
    if (!('allow_manager_changes' in d)) return;
    var box = byId('gc-mgr-on'), env = d.allow_manager_changes_env === true, v = d.allow_manager_changes;
    if (typeof v === 'boolean') {
      if (env || mgrSaved === null || box.checked === mgrSaved) box.checked = v;
      mgrSaved = v;
    } else {
      mgrSaved = null;
    }
    box.disabled = env || mgrSaved === null;
    show('gc-mgr-env', env);
    show('gc-mgr-actions', !env && mgrSaved !== null);
    var last = lastRequestText(d.last_request);
    if (byId('gc-mgr-last').textContent !== last) setLine('gc-mgr-last', last);
    show('gc-mgr', true);
    refreshMgr();
  }

  function refreshMgr() {
    byId('gc-mgr-save').disabled = host.busy() || mgrSaved === null || byId('gc-mgr-on').checked === mgrSaved;
  }

  function saveMgr() {
    if (host.busy() || mgrSaved === null || byId('gc-mgr-on').disabled) return;
    host.postCards('cards/manager-changes', { allow: byId('gc-mgr-on').checked }, 'The switch could not be saved.',
      function(ok, data) { if (ok) applyMgr(data); else host.loadCards(true); }, setMgrResult);
  }

  byId('gc-unreal-save').addEventListener('click', saveUnreal);
  byId('gc-mgr-save').addEventListener('click', saveMgr);
  byId('gc-unreal-on').addEventListener('change', refreshUnreal);
  byId('gc-mgr-on').addEventListener('change', refreshMgr);
  return { applyUnreal: applyUnreal, applyMgr: applyMgr, refresh: function() { refreshUnreal(); refreshMgr(); } };
};
