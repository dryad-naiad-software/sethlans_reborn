// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// What the graphics card form and the "Now" rows say about a card; no page state.
(function(S) {
  'use strict';

  var STATE_TEXT = { lost: 'missing', changed: 'a different card is in this slot', held: 'held until its alert is dismissed',
    blender_lost: 'Blender no longer offers it (Unreal may still use it)', unknown: 'cannot be checked right now' };
  var STATE_CLASS = { lost: 'gc-bad', changed: 'gc-bad', held: 'gc-bad', blender_lost: 'gc-amber' };
  var NOTICE_TEXT = { card_new: 'New card found: ', card_gone: 'Card no longer present: ' };
  function hasGpu(method) { return method === 'gpu' || method === 'cpu_gpu'; }
  // The name; with the PCI address when another of the machine's cards has the same name (#893).
  function cardName(c, cards) {
    return cards.some(function(o) { return o.key !== c.key && o.name === c.name; }) ? cardLabel(c) : c.name;
  }
  function cardLabel(c) {
    var address = /^pci:[0-9a-f]+:([0-9a-f]{2}:[0-9a-f]{2}\.[0-7])$/.exec(c.key);
    return address ? c.name + ' (PCI ' + address[1] + ')' : c.name;
  }
  // The render holding a card (FR-PC-MGR-4); null when the card is free or the pair is not valid.
  var RENDERER_TEXT = { BLENDER: 'Blender', UNREAL: 'Unreal' };
  function jobText(c) {
    var ok = typeof c.job_id === 'number' && c.job_id > 0 && Math.floor(c.job_id) === c.job_id;
    return ok && Object.prototype.hasOwnProperty.call(RENDERER_TEXT, c.renderer) ? 'Rendering job ' + c.job_id + ' (' + RENDERER_TEXT[c.renderer] + ')' : null;
  }
  // Screen marks (FR-CS-4): shown only; they never change a tick or an enabled state.
  function screenMarks(c) {
    if (c.screen === null) return ['screen: unknown'];
    if (c.screen !== true) return [];
    return c.primary_screen === true ? ['drives a screen', 'main screen'] : ['drives a screen'];
  }
  function localTime(iso) { var t = new Date(iso); return isNaN(t.getTime()) ? String(iso || '') : t.toLocaleString(); }
  // Brand rule: the PCI vendor id, else the Blender backend family; null when neither is known.
  var VENDOR_BRAND = { 0x10de: 'NVIDIA', 0x1002: 'AMD', 0x8086: 'Intel' };
  var BACKEND_BRAND = { CUDA: 'NVIDIA', OPTIX: 'NVIDIA', HIP: 'AMD', ONEAPI: 'Intel', METAL: 'Apple' };
  function brandOf(c) {
    if (typeof c.vendor_id === 'number') return VENDOR_BRAND[c.vendor_id] || 'PCI ' + ('000' + c.vendor_id.toString(16)).slice(-4);
    return BACKEND_BRAND[c.backend] || null;
  }
  // One-family rule: two or more ticked cards with a Blender family, all the same family.
  function oneFamily(list) {
    var fams = list.map(function(c) { return c.family; }).filter(function(f) { return f; });
    return fams.length >= 2 && fams.every(function(f) { return f === fams[0]; });
  }

  // Why an unticked card cannot be ticked now, or null. A ticked card is never blocked, so it can always be
  // unticked; a card of unknown brand may be ticked only on its own (FR-PC-BR-4).
  function brandBlock(c, ticked) {
    if (ticked.length === 0 || ticked.some(function(t) { return t.address === c.address; })) return null;
    var own = brandOf(c);
    var unknown = own === null || ticked.some(function(t) { return brandOf(t) === null; });
    if (unknown) return 'Not supported together with other cards.';
    for (var i = 0; i < ticked.length; i++) {
      var b = brandOf(ticked[i]);
      if (b !== own) return 'Not supported together with ' + b + ' cards.';
    }
    return null;
  }

  S.cardText = {
    STATE_TEXT: STATE_TEXT, STATE_CLASS: STATE_CLASS, NOTICE_TEXT: NOTICE_TEXT, hasGpu: hasGpu,
    cardLabel: cardLabel, cardName: cardName, jobText: jobText, screenMarks: screenMarks, localTime: localTime, brandOf: brandOf, brandBlock: brandBlock, oneFamily: oneFamily
  };
})(window.Sethlans);
