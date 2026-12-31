// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

// Applies the choice of light or dark kept in this browser before the first paint; the menu
// changes it later (src/app/core/services/theme.service.ts, same key and values).
(function () {
  try {
    var choice = window.localStorage.getItem('sethlans-theme');
    if (choice === 'light' || choice === 'dark') {
      document.documentElement.style.colorScheme = choice;
    }
  } catch (error) {
    // No storage in this browser: the pages follow the system.
  }
})();
