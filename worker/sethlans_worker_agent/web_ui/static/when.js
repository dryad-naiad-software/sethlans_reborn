// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// "When to render": GET /api/when/ (once a minute and after a save) and the form that changes it. Every text
// from the worker goes in with textContent. Only what the person changed is sent, and a refresh never
// overwrites it.
(function(S) {
  'use strict';
  var byId = S.byId, show = S.show, setText = S.setText;
  var WHEN_MS = 60000;
  // The values of one field each; the days and the two times are handled on their own.
  var SWITCHES = { idle_detection: 'when-idle', hours_enabled: 'when-hours', hours_override_idle: 'when-override' };
  var LABELS = { idle_minutes: 'Minutes', hours_days: 'Days', hours_from: 'From', hours_to: 'To',
    idle_detection: '"Only when nobody uses this computer"', hours_enabled: '"Only at certain hours"',
    hours_override_idle: '"Render even while somebody uses it"' };
  var days = Array.prototype.slice.call(document.querySelectorAll('input[name="when-day"]'));
  var saved = null, touched = {}, later = {}, busy = false, seq = 0;  // later: edited during a save

  function value(name) { return saved.settings[name].value; }
  function fixed(name) { return !saved.settings[name].can_change; }
  function savedAllDay() { return value('hours_from') !== null && value('hours_from') === value('hours_to'); }
  function chosenDays() {
    return days.filter(function(d) { return d.checked; }).map(function(d) { return d.value; });
  }

  // What a save would send: the values the person changed, of the fields that are shown.
  function changes() {
    var body = {}, idle = byId('when-idle').checked, hours = byId('when-hours').checked;
    if (!saved) return body;
    Object.keys(SWITCHES).forEach(function(name) {
      var box = byId(SWITCHES[name]);
      if (name === 'hours_override_idle' && !(idle && hours)) return;
      if (touched[name] && box.checked !== value(name)) body[name] = box.checked;
    });
    var minutes = byId('when-minutes').value;
    if (idle && touched.idle_minutes && minutes !== String(value('idle_minutes'))) {
      body.idle_minutes = minutes.trim() === '' ? null : Number(minutes);
    }
    if (!hours) return body;
    if (touched.hours_days && chosenDays().join() !== value('hours_days').join()) body.hours_days = chosenDays();
    var from = byId('when-from').value, to = byId('when-to').value, allDay = byId('when-all-day').checked;
    if (touched.hours_all_day && allDay !== savedAllDay()) {  // the two times together say "all day" or not
      body.hours_from = allDay ? '00:00' : from;
      body.hours_to = allDay ? '00:00' : to;
    } else if (!allDay) {
      if (touched.hours_from && from !== (value('hours_from') || '')) body.hours_from = from;
      if (touched.hours_to && to !== (value('hours_to') || '')) body.hours_to = to;
    }
    return body;
  }

  // Whether the field holds something else than what is saved: put back, it follows the worker again.
  function differs(name) {
    if (name === 'idle_minutes') return byId('when-minutes').value !== String(value(name));
    if (name === 'hours_days') return chosenDays().join() !== value(name).join();
    if (name === 'hours_all_day') return byId('when-all-day').checked !== savedAllDay();
    if (name === 'hours_from' || name === 'hours_to') {
      var shown = savedAllDay() ? '' : value(name) || '';
      return byId(name === 'hours_from' ? 'when-from' : 'when-to').value !== shown;
    }
    return byId(SWITCHES[name]).checked !== !!value(name);
  }

  // What hangs on the form as it stands: the parts shown, the lines about them, and Save.
  function draw() {
    var idle = byId('when-idle').checked, hours = byId('when-hours').checked, allDay = byId('when-all-day').checked;
    var from = byId('when-from').value, to = byId('when-to').value;
    show('when-idle-more', idle);
    show('when-hours-more', hours);
    show('when-times', !allDay);
    show('when-override-row', idle && hours);
    // Rendering through somebody: within the hours nothing stops for them, and outside the machine is closed.
    show('when-idle-back', !!saved && saved.input_time_known && !(hours && byId('when-override').checked));
    var both = !allDay && !!from && !!to, night = both && from >= to;
    setText('when-night', !night ? '' : from === to ? 'The same time twice means all day.'
      : to === '00:00' ? 'Until midnight.' : 'Until ' + to + (to < '12:00' ? ' the next morning.' : ' the next day.'));
    show('when-night', night);
    setText('when-hours-end', idle
      ? 'A Blender render still running when the hours end is stopped and handed back to the farm. '
        + 'The same happens after Save if it is now outside the new hours. An Unreal render finishes.'
      : 'A render still running when the hours end finishes.');
    byId('when-save').disabled = busy || Object.keys(changes()).length === 0;
  }

  // Shows the answer. A field the person changed keeps what is in it.
  function apply(answer) {
    saved = answer;
    Object.keys(answer.settings).forEach(function(name) { if (fixed(name)) touched[name] = false; });
    if (fixed('hours_from') || fixed('hours_to')) touched.hours_all_day = false;
    Object.keys(SWITCHES).forEach(function(name) {
      var box = byId(SWITCHES[name]);
      if (!touched[name]) box.checked = !!value(name);
      box.disabled = fixed(name);
    });
    if (!touched.idle_minutes) byId('when-minutes').value = String(value('idle_minutes'));
    if (!touched.hours_days) days.forEach(function(d) { d.checked = value('hours_days').indexOf(d.value) >= 0; });
    if (!touched.hours_all_day) byId('when-all-day').checked = savedAllDay();
    var allDay = savedAllDay();
    if (!touched.hours_from) byId('when-from').value = allDay ? '' : value('hours_from') || '';
    if (!touched.hours_to) byId('when-to').value = allDay ? '' : value('hours_to') || '';
    byId('when-minutes').disabled = fixed('idle_minutes');
    days.forEach(function(d) { d.disabled = fixed('hours_days'); });
    byId('when-all-day').disabled = fixed('hours_from') || fixed('hours_to');
    byId('when-from').disabled = fixed('hours_from');
    byId('when-to').disabled = fixed('hours_to');
    Object.keys(answer.settings).forEach(function(name) {
      var note = document.querySelector('[data-fixed="' + name + '"]');
      if (note) note.hidden = !fixed(name);
    });
    setText('when-rule', answer.rule + '.');
    var other = answer.state.code !== 'open';
    setText('when-state', other ? answer.state.text + '.' : '');
    show('when-state', other);
    setText('when-idle-note', answer.idle_note);
    show('when-idle-note', !!answer.idle_note);
    setText('when-hours-note', answer.hours_note);
    show('when-hours-note', !!answer.hours_note);
    setText('when-zone', answer.timezone ? 'The times are ' + answer.timezone + ' time.' : '');
    show('when-zone', !!answer.timezone);
    show('when-loading', false);
    show('when-form', true);
    var onSave = document.activeElement === byId('when-save');
    draw();
    if (onSave && byId('when-save').disabled) byId('when-title').focus();
    S.whenChanged();
  }

  function load() {
    if (busy || !S.isOpen()) return;
    var mine = ++seq;
    S.get('/api/when/')
      .then(function(r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json();
      })
      .then(function(answer) { if (mine === seq) apply(answer); })
      .catch(function() {
        if (!saved) setText('when-loading', 'These settings could not be loaded. The page tries again in a minute.');
      });
  }

  function clearErrors() { ['when-error', 'when-idle-error', 'when-hours-error'].forEach(function(id) { setText(id, ''); }); }

  // The worker's sentence, with the field's words for its key, at the part of the form it is about.
  function refused(text) {
    var name = String(text).split(' ')[0];
    if (LABELS.hasOwnProperty(name)) text = LABELS[name] + text.slice(name.length);
    var at = name.indexOf('idle_') === 0 ? 'when-idle-error'
      : name.indexOf('hours_') === 0 || name === 'Say' ? 'when-hours-error' : 'when-error';
    if (name === 'hours_days') text = 'Choose at least one day.';
    setText(at, text);
  }

  function save(event) {
    event.preventDefault();
    var body = changes();
    if (busy || Object.keys(body).length === 0) return;
    S.withPassword(function(password) { send(password, body); });
  }

  function send(password, body) {
    clearErrors();
    setText('when-result', '');
    busy = true;
    later = {};
    seq++;  // an answer asked for before the save is out of date
    draw();
    function failed(text) {
      busy = false;
      refused(text);
      draw();
      if (document.activeElement === document.body) byId('when-save').focus();  // only when the disabled button lost it
    }
    S.control('when', password, body).then(function(r) {
      return r.json().catch(function() { return {}; }).then(function(d) {
        if (r.ok) {
          busy = false;
          touched = later;
          // Read before apply(): not every browser takes the focus from a button that was disabled.
          var ours = document.activeElement === document.body || document.activeElement === byId('when-save');
          apply(d);
          setText('when-result', 'Saved.');
          if (ours) byId('when-result').focus();  // Save is off again
          return;
        }
        if (r.status === 401) { S.passwordRefused(); failed('Wrong password. Try again.'); return; }
        failed(d.error || 'The settings could not be saved.');
        if (r.status === 409) load();  // a value became fixed: show the worker's
      });
    }).catch(function() { failed('The worker does not answer. Nothing is known to be saved; try again.'); });
  }

  var FIELDS = { 'when-idle': 'idle_detection', 'when-minutes': 'idle_minutes', 'when-hours': 'hours_enabled',
    'when-all-day': 'hours_all_day', 'when-from': 'hours_from', 'when-to': 'hours_to', 'when-override': 'hours_override_idle' };
  function edited(name) {
    touched[name] = differs(name);
    if (busy) later[name] = true;
    setText('when-result', '');
    if (!busy) clearErrors();
    draw();
  }
  Object.keys(FIELDS).forEach(function(id) {
    byId(id).addEventListener('input', function() { edited(FIELDS[id]); });
    byId(id).addEventListener('change', function() { edited(FIELDS[id]); });
  });
  days.forEach(function(d) { d.addEventListener('change', function() { edited('hours_days'); }); });
  byId('when-form').addEventListener('submit', save);

  // "Outside its hours until 20:00." for the state sentence of "This machine", else nothing.
  S.whenOutside = function() {
    return saved && saved.state.code === 'outside_hours' ? saved.state.text + '.' : '';
  };
  S.loadWhen = load;
  S.startWhen = function() { setInterval(load, WHEN_MS); };  // the first time when the page opens
})(window.Sethlans);
