// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// What the worker page's scripts share. Every text from the worker goes in with textContent.
window.Sethlans = (function() {
  'use strict';
  var PASSWORD_KEY = 'workerUIPassword';

  function byId(id) { return document.getElementById(id); }
  function show(id, on) { byId(id).hidden = !on; }

  function setText(id, val) {
    var el = byId(id);
    if (el) el.textContent = val != null ? String(val) : '';
  }

  function clearChildren(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function createEl(tag, text, cls) {
    var el = document.createElement(tag);
    if (text != null) el.textContent = String(text);
    if (cls) el.className = cls;
    return el;
  }

  function buildTable(headers, rows) {
    var tbl = document.createElement('table');
    var thead = document.createElement('thead');
    var tr = document.createElement('tr');
    headers.forEach(function(h) { tr.appendChild(createEl('th', h)); });
    thead.appendChild(tr);
    tbl.appendChild(thead);
    var tbody = document.createElement('tbody');
    rows.forEach(function(row) {
      var rtr = document.createElement('tr');
      row.forEach(function(cell) {
        var td = document.createElement('td');
        if (cell != null && typeof cell === 'object' && cell.nodeType) {
          td.appendChild(cell);
        } else {
          td.textContent = cell != null ? String(cell) : '';
        }
        rtr.appendChild(td);
      });
      tbody.appendChild(rtr);
    });
    tbl.appendChild(tbody);
    return tbl;
  }

  // The page password, kept in this tab until it is closed. An answer to a request from before the last
  // change of it says nothing about the one kept now.
  var changes = 0;
  function password() { return sessionStorage.getItem(PASSWORD_KEY); }
  function keepPassword(pw) { changes++; sessionStorage.setItem(PASSWORD_KEY, pw); }
  function forgetPassword() { changes++; sessionStorage.removeItem(PASSWORD_KEY); }

  // GET with the page password when there is one: pw, else the one kept.
  function get(path, pw) {
    pw = pw || password();
    return fetch(path, pw ? { headers: { 'Authorization': 'Bearer ' + pw } } : {});
  }

  // POST a password-gated control action.
  function control(path, password, body) {
    return fetch('/api/control/' + path, {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + password, 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
  }

  return {
    byId: byId, show: show, setText: setText, clearChildren: clearChildren, createEl: createEl,
    buildTable: buildTable, get: get, control: control,
    password: password, keepPassword: keepPassword, forgetPassword: forgetPassword,
    passwordChanges: function() { return changes; }
  };
})();
