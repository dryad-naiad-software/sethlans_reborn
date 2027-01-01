// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { setupCard, setupForm } from './setup.fixtures';
import { summaryLines, unusualSettings } from './setup-summary';
import { SetupForm } from './setup.types';

const PROPOSED = { workerName: 'render-01', dataPath: '/srv/sethlans' };

describe('setup-summary (#882)', () => {
  let form: SetupForm;
  beforeEach(() => { form = setupForm(); });
  const line = (step: string, same = true) =>
    summaryLines(form, { admin: '', worker: '', same }).find(entry => entry.step === step)!.text;

  it('says the choices in words', () => {
    form.cards = [setupCard({ name: 'Card A' }), setupCard({ address: 'gpu1', name: 'Card B' })];
    Object.assign(form.worker, { compute: 'gpu', cards: ['gpu0', 'gpu1'] });
    form.admin.username = 'ada';
    expect(line('computer')).toBe('Manage and render. Sethlans starts when you log in.');
    expect(line('cards')).toBe('Card A, Card B, each its own render.');
    expect(line('account')).toBe("ada. This computer's page has the same password.");

    Object.assign(form.worker, { compute: 'cpu_gpu', combine: true, unreal_enabled: true });
    expect(line('cards')).toBe('Card A, Card B, all on one picture, and the processor. Renders Unreal Engine work too.');
    form.worker.compute = 'cpu';
    expect(line('cards')).toBe('Blender: only the processor. Unreal Engine: Card A, Card B.');
    form.worker.cards = [];
    expect(line('cards')).toContain('Only the processor.');
    expect(line('cards')).toContain('Unreal Engine work cannot run: no graphics card is on.');
    form.worker.ui_password_set = true;
    form.admin.keep_existing = true;
    expect(line('account')).toBe("The admin accounts stay as they are. This computer's page keeps its password.");
  });

  it('#893: names two equal cards with their addresses', () => {
    form.cards = [setupCard(), setupCard({ address: 'gpu1', key: 'pci:0000:02:00.0' })];
    Object.assign(form.worker, { compute: 'gpu', cards: ['gpu0', 'gpu1'] });
    expect(line('cards')).toContain('GeForce RTX 4090 (PCI 01:00.0), GeForce RTX 4090 (PCI 02:00.0), each');
  });

  it('mentions cards that were found but are off, not for a computer that only manages', () => {
    form.cards = [setupCard()];
    expect(line('cards')).toBe('Only the processor. A graphics card was found but is off.');
    form.cards.push(setupCard({ address: 'gpu1' }));
    expect(line('cards')).toBe('Only the processor. 2 graphics cards were found but are off.');
    form.mode = 'manager';
    expect(JSON.stringify(summaryLines(form, { admin: '', worker: '', same: true }))).not.toContain('found but');
    form.mode = 'manager_worker';
    Object.assign(form.worker, { compute: 'gpu', cards: ['gpu0'] });
    expect(line('cards')).not.toContain('found but');
  });

  it('never shows a password or a key', () => {
    form.mode = 'worker';
    form.manager = { url: ' https://m:8080 ', name: 'Farm', enrollment_key: 'KEY-1', keep_enrollment: false };
    form.worker.ui_password = 'secret-1';
    form.database.password = 'secret-2';
    form.database.engine = 'mysql';
    const all = JSON.stringify([summaryLines(form, { admin: '', worker: '', same: false }), unusualSettings(form, PROPOSED)]);
    expect(all).toContain('Farm, https://m:8080');
    expect(all).not.toMatch(/KEY-1|secret/);
  });

  it('names nothing as unusual in a fresh form', () => {
    expect(unusualSettings(form, PROPOSED)).toEqual([]);
  });

  it('#936 names every setting under "More settings" that is not as usual', () => {
    form.server = { host: '127.0.0.1', port: 9000 };
    form.worker.name = 'attic';
    form.data_folder.path = '/mnt/renders';
    Object.assign(form.database, { engine: 'postgresql', name: 'farm', host: 'db.local', port: 5433, tls: true });
    expect(unusualSettings(form, PROPOSED)).toEqual([
      'Files go to /mnt/renders', 'Name of this computer in Sethlans: attic',
      'Network: only this computer can reach the manager', 'Port: 9000',
      'Database: PostgreSQL, "farm" on db.local:5433, encrypted',
    ]);
    form.mode = 'worker';
    expect(unusualSettings(form, PROPOSED)).toEqual(['Files go to /mnt/renders', 'Name of this computer in Sethlans: attic']);
    form.mode = 'manager';
    expect(unusualSettings(form, PROPOSED)).not.toContain('Name of this computer in Sethlans: attic');
  });
});
