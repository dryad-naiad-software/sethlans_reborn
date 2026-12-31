// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// Applies the choice of light or dark kept in this browser before the first paint; the switch in the
// menu changes it later (app.js). Same key and values as the web app's.
(function() {
  'use strict';
  var KEY = 'sethlans-theme';

  function stored() {
    try {
      var value = window.localStorage.getItem(KEY);
      return value === 'light' || value === 'dark' ? value : 'system';
    } catch (error) {
      return 'system';  // no storage in this browser: the page follows the system
    }
  }

  function apply(choice) {
    document.documentElement.style.colorScheme = choice === 'light' || choice === 'dark' ? choice : '';
  }

  function choose(choice) {
    apply(choice);
    try {
      window.localStorage.setItem(KEY, choice);
    } catch (error) {
      // No storage in this browser: the choice holds until the page is closed.
    }
  }

  apply(stored());
  window.SethlansTheme = { stored: stored, choose: choose };
})();
