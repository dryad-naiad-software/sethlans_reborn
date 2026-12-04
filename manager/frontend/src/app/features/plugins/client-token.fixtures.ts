// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

/** Test fixtures: rows of `GET /api/client-tokens/` and the HTTP URLs of the plug-in pages. */
import { ClientToken } from '../../core/services/blender-client.service';

export const TOKENS_URL = '/api/client-tokens/';
export const PAIRING_URL = '/api/client-pairing/';
export const ADDON_URL = '/api/blender-addon/';

/** A Blender computer that has been used; `client_kind` may be overridden with another kind. */
export function clientTokenFixture(overrides: Partial<Omit<ClientToken, 'client_kind'>> & {
  client_kind?: string;
} = {}): ClientToken {
  return {
    id: 1, name: 'studio-pc', client_kind: 'blender', username: 'ana', key_prefix: 'sct_ab12',
    client_version: '1.0.0', host_version: '4.5.3', created_at: '2025-06-01T10:00:00Z',
    last_used_at: '2025-06-02T10:00:00Z', last_used_ip: '192.0.2.10',
    ...overrides,
  } as ClientToken;
}
