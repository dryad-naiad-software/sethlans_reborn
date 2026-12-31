// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// The "Now" rows of the worker page (running jobs, then the processor and ticked cards without one)
// and "Cards in use" of the details.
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

  // The name, with the PCI address when another card has the same name; the key of an unknown card.
  function cardName(key, cards) {
    var card = cards.filter(function(c) { return c.key === key; })[0];
    if (!card) return key;
    var twins = cards.filter(function(c) { return c.name === card.name; }).length > 1;
    return twins ? S.cardText.cardLabel(card) : card.name;
  }

  function jobRow(job, cards) {
    var keys = job.gpu_cards ? String(job.gpu_cards).split(', ') : [];
    var names = keys.map(function(key) { return cardName(key, cards); });
    var title = names.join(' + ') || (job.device_used === 'CPU' ? 'Processor' : String(job.device_used || 'Rendering'));
    var side = createEl('span', 'Rendering ' + since(job.start_time), 'status-run');
    var program = RENDERER_TEXT[job.renderer] || '';
    var what = [job.name, 'job ' + job.job_id, program, job.render_engine].filter(function(x) { return x; }).join(', ');
    return row(title, side, [[what, ''], [job.last_output_line, 'mono dim']]);
  }

  // The compute method in effect (the saved one until the worker has built it), and whether Unreal runs now.
  function methodOf(data) {
    var answer = S.cardsData();
    return (data.config || {}).compute_method || (answer ? answer.method : null);
  }
  function unrealRuns() {
    var answer = S.cardsData();
    return !!answer && !!answer.unreal_enabled !== !!answer.unreal_restart_needed;
  }

  function idleRow(title, text, cls) { return row(title, createEl('span', text, cls || 'dim'), []); }

  function drawRows(jobs, data) {
    var cards = cardsOf(), busy = {}, list = byId('now-rows'), alloc = data.gpu_allocation || {};
    var method = methodOf(data), cpuBusy = false;
    clearChildren(list);
    jobs.forEach(function(job) {
      String(job.gpu_cards || '').split(', ').forEach(function(key) { busy[key] = true; });
      if (job.device_used === 'CPU') cpuBusy = true;
      list.appendChild(jobRow(job, cards));
    });
    if ((method === 'cpu' || method === 'cpu_gpu') && !cpuBusy) list.appendChild(idleRow('Processor', 'No render'));
    cards.forEach(function(c) {
      var testing = alloc[c.key] === 'benchmark';
      if (busy[c.key] || (!c.ticked && !testing)) return;
      var unused = method === 'cpu' && !unrealRuns();
      list.appendChild(testing ? idleRow(cardName(c.key, cards), 'Speed test', 'status-run')
        : idleRow(cardName(c.key, cards), unused ? 'not used, the processor renders' : 'No render'));
    });
    if (!list.firstChild) list.appendChild(row('Nothing is being rendered.', null, []));
  }

  // "Cards in use" of the details: who holds each card.
  function drawInUse(data) {
    var cards = cardsOf(), alloc = data.gpu_allocation || {};
    S.table('gpu-alloc', ['Graphics card', 'Used by'], Object.keys(alloc).map(function(key) {
      var cell = createEl('div', cardName(key, cards));
      if (cell.textContent !== key) cell.appendChild(createEl('div', key, 'dim small'));
      return [cell, alloc[key] === 'benchmark' ? 'Speed test' : 'Job ' + alloc[key]];
    }), 'No card is in use.');
  }

  var last = null;  // what was drawn last, drawn again when the cards answer arrives
  S.redrawNow = function() {
    if (!last) return;
    drawRows(last.jobs, last.data);
    drawInUse(last.data);
  };
  S.drawNow = function(jobs, data) {
    last = { jobs: jobs, data: data };
    S.redrawNow();
  };
})(window.Sethlans);
