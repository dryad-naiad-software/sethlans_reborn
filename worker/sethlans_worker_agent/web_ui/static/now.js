// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// The "Now" rows of the worker page: one per running job, then one per ticked card that has none.
(function(S) {
  'use strict';
  var createEl = S.createEl, clearChildren = S.clearChildren, byId = S.byId;
  var RENDERER_TEXT = { BLENDER: 'Blender', UNREAL: 'Unreal' };

  function since(iso) {
    var t = new Date(iso);
    if (isNaN(t.getTime())) return '';
    var time = t.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    return 'since ' + (t.toDateString() === new Date().toDateString() ? time : t.toLocaleDateString() + ' ' + time);
  }

  function row(title, side, lines) {
    var li = createEl('li', null, 'now-row');
    var head = createEl('div', null, 'now-head');
    head.appendChild(createEl('span', title, 'row-name'));
    if (side) head.appendChild(side);
    li.appendChild(head);
    lines.forEach(function(line) { if (line[0]) li.appendChild(createEl('div', line[0], line[1])); });
    return li;
  }

  function cardsOf() {
    var answer = S.cardsData();
    return answer ? answer.cards : [];
  }

  function jobRow(job, cards) {
    var keys = job.gpu_cards ? String(job.gpu_cards).split(', ') : [];
    var names = keys.map(function(key) {
      var card = cards.filter(function(c) { return c.key === key; })[0];
      return card ? card.name : key;
    });
    var title = names.join(' + ') || (job.device_used === 'CPU' ? 'Processor' : String(job.device_used || 'Rendering'));
    var side = createEl('span', 'Rendering ' + since(job.start_time), 'status-run');
    var program = RENDERER_TEXT[job.renderer] || '';
    var what = [job.name, 'job ' + job.job_id, program, job.render_engine].filter(function(x) { return x; }).join(', ');
    return row(title, side, [[what, ''], [job.last_output_line, 'mono dim']]);
  }

  S.drawNow = function(jobs) {
    var cards = cardsOf(), busy = {}, list = byId('now-rows');
    clearChildren(list);
    jobs.forEach(function(job) {
      String(job.gpu_cards || '').split(', ').forEach(function(key) { busy[key] = true; });
      list.appendChild(jobRow(job, cards));
    });
    cards.forEach(function(c) {
      if (c.ticked && !busy[c.key]) list.appendChild(row(c.name, createEl('span', 'No render', 'dim'), []));
    });
    if (!list.firstChild) list.appendChild(row('Nothing is being rendered.', null, []));
  };
})(window.Sethlans);
