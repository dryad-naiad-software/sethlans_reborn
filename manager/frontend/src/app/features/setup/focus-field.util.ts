// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

const FIELDS = 'input:not([disabled]), textarea, [role="combobox"], [role="switch"], button';
let ids = 0;

/**
 * Moves the focus to the first field under `host` with a message of the server, ties the message
 * to the field for a screen reader, and answers whether there was one. A message stands right
 * after its field; one that belongs to no single field takes the focus itself.
 */
export function focusFirstRefused(host: HTMLElement): boolean {
  const message = host.querySelector<HTMLElement>('app-setup-field-errors .setup-error');
  if (!message) return false;
  let before = message.closest('app-setup-field-errors')!.previousElementSibling;
  while (before && before.tagName === 'APP-SETUP-FIELD-ERRORS') before = before.previousElementSibling;
  // Of a group of choices the chosen one.
  const field = before?.querySelector<HTMLElement>('input[type="radio"]:checked') ?? before?.querySelector<HTMLElement>(FIELDS);
  if (field) {
    message.id ||= `setup-refused-${++ids}`;
    const known = field.getAttribute('aria-describedby') ?? '';
    if (!known.split(' ').includes(message.id)) field.setAttribute('aria-describedby', `${known} ${message.id}`.trim());
    field.focus();
  } else {
    message.tabIndex = -1;
    message.focus();
  }
  message.scrollIntoView({ block: 'nearest' });
  return true;
}
