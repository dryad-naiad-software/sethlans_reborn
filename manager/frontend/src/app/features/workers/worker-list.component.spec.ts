// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { Worker } from '../../core/services/worker.service';
import { HOSTILE_URL, WORKER_UUID, makeAlert, makeRequest, makeStatus, makeWorker } from './worker-cards.fixtures';
import { MachinesPage } from './worker-list.harness.spec';

const named = (name: string, patch: Partial<Worker> = {}): Worker => makeWorker({ uuid: name, name, ...patch });
const benchmark = { device_key: 'cpu', device_name: 'CPU', settings_reported: true, status: null, seconds: null,
  relative: null, backend: null, threads: null, blender_version: null, measured_at: null, error: null };

describe('The Machines page (#878)', () => {
  function confirm(answer: boolean): void {
    spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => of(answer) } as never);
  }

  it('#878: waiting machines on top, then those with an alert, then the server\'s order', () => {
    const page = new MachinesPage();
    page.poll(named('a'), named('b', { card_status: makeStatus({ alerts: [makeAlert()] }) }), named('c', { approval: 'pending' }));
    expect(page.texts('h2')).toEqual(['New machine wants to join: c', 'b', 'a']);
  });

  it('#878: the closed card opens the details from a line that needs a look', () => {
    const page = new MachinesPage();
    page.poll(named('a', { card_choice_request: makeRequest() }));
    expect(page.texts('.note.choice span')).toEqual(['A change of its graphics cards is waiting for the machine']);
    page.click('.note.choice');
    expect(page.find('app-machine-details .pending')).not.toBeNull();
    expect(page.find('.note')).toBeNull();
    page.click('.details-button');
    expect(page.find('app-machine-details')).toBeNull();
    expect(page.find('.note.choice')).not.toBeNull();
  });

  it('#878: the details show what the card does not', () => {
    const page = new MachinesPage();
    page.poll(named('studio', {
      hostname: 'render-01', os: 'Linux 6.8.0', set_up_with_manager: true, benchmark_display: [benchmark],
      unreal_capabilities: { enabled: true, system: 'linux' },
    }));
    expect(page.texts('.facts')).toEqual(['Linux']);
    page.click('.details-button');
    const facts = ['hostname', 'address', 'system', 'processor', 'unreal-system', 'set-up-note', 'own-page', 'version-text'];
    expect(facts.map(name => page.texts(`.${name}`)[0])).toEqual([
      'render-01', '10.0.0.5', 'Linux 6.8.0', 'AMD Ryzen 9', 'renders on Linux', 'with the manager', 'https://10.0.0.5:7443/',
      'Version 0.2.0',
    ]);
    expect(page.texts('.last-seen')[0]).toContain('Nov 19, 2026');
    expect(page.texts('.benchmark-lines li')).toEqual(['CPU: not run yet; takes no Blender renders']);
    expect(page.find('table.cards')).not.toBeNull();
  });

  it('#878: the menu has the actions a machine can take', () => {
    const page = new MachinesPage();
    page.poll(named('a', { benchmark_display: [benchmark] }));
    const menu = page.openMenu();
    expect([...menu.keys()]).toEqual(
      ['Open its page', 'Show its log', 'Rename', 'Turn off for Sethlans', 'Speed test', 'Revoke its key', 'Make it join again', 'Remove']);
    expect(menu.get('Open its page')!.getAttribute('href')).toBe('https://10.0.0.5:7443/');
    expect(menu.get('Open its page')!.getAttribute('rel')).toBe('noopener noreferrer');
    expect(menu.get('Show its log')!.getAttribute('href')).toBe(`/logs?machine=${named('a').uuid}`); // #895
  });

  it('#878: and leaves out the ones it cannot; an address that is no web address is no link', () => {
    const page = new MachinesPage();
    page.poll(named('a', { disabled: true, has_token: false, ui_url: HOSTILE_URL }));
    page.click('.details-button');
    expect(page.texts('.own-page')).toEqual(['not known']);
    expect(page.find('a[href^=javascript]')).toBeNull();
    expect([...page.openMenu().keys()]).toEqual(['Show its log', 'Rename', 'Turn on for Sethlans', 'Remove']);
  });

  it('#878: a waiting machine keeps its other actions and its details', () => {
    const page = new MachinesPage();
    page.poll(named('a', { approval: 'pending', status: 'PENDING', enroll_ip: '10.0.0.77' }));
    expect(page.texts('.verify-code')).toEqual(['ABCD1234']);
    expect(page.texts('.enroll-ip')).toEqual(['10.0.0.77']);
    page.click('.details-button');
    expect(page.texts('.hostname')).toEqual(['render-01']);
    expect([...page.openMenu().keys()]).toEqual(['Open its page', 'Rename', 'Turn off for Sethlans', 'Revoke its key', 'Make it join again']);
  });

  it('WM-ID-5, #878: without a code it says so, and Accept does nothing', () => {
    const page = new MachinesPage();
    page.poll(named('a', { approval: 'pending', verify_code: null }));
    const open = spyOn(TestBed.inject(MatDialog), 'open');
    expect(page.texts('.hint')).toEqual(['It has no code yet. Wait until it asks again.']);
    expect(page.find('.accept')!.getAttribute('aria-disabled')).toBe('true');
    page.click('.accept');
    expect(open).not.toHaveBeenCalled();
  });

  it('BM-16, #863: an action\'s answer keeps what only the list has', () => {
    const page = new MachinesPage();
    const worker = makeWorker({
      status: 'RENDERING', benchmark_display: [benchmark], card_status: makeStatus({ cards: [] }),
      running_jobs: [{ id: 7, project_id: 'p', project_name: 'Kitchen', estimated_percent: null, is_render: true }],
    });
    page.poll(worker);
    page.click('.details-button');
    const { disable } = page.service;
    disable.and.returnValue(of({ ...worker, disabled: true, status: 'DISABLED', benchmark_display: null, running_jobs: null }));
    confirm(true);
    page.openMenu().get('Turn off for Sethlans')!.click();
    page.fixture.detectChanges();
    expect(disable).toHaveBeenCalledOnceWith(WORKER_UUID);
    expect(page.texts('.state')).toEqual(['Off for Sethlans']);
    expect(page.texts('.benchmark-lines li').length).toBe(1);
    expect(page.texts('app-device-row a')).toEqual([]); // its renders went back to the queue
  });

  it('WM-ID-3: a revoked key loads the list again', () => {
    const page = new MachinesPage();
    page.poll(named('a'));
    page.service.revokeToken.and.returnValue(of({ detail: 'ok' }));
    page.service.list.and.returnValue(of([named('a', { has_token: false })]));
    confirm(true);
    page.openMenu().get('Revoke its key')!.click();
    page.fixture.detectChanges();
    expect(page.service.list).toHaveBeenCalledTimes(1);
  });

  it('#878: "Add a machine" opens and closes its panel in place, and Close gives the focus back', () => {
    const page = new MachinesPage();
    page.poll(named('a'));
    expect(page.find('#add-worker')).toBeNull();
    page.click('.add-machine');
    expect(page.find('.add-machine')!.getAttribute('aria-expanded')).toBe('true');
    page.click('#add-worker .close-btn');
    expect(page.find('#add-worker')).toBeNull();
    expect(document.activeElement).toBe(page.find('.add-machine'));
  });

  it('#878: without any machine the panel is open, unless it was closed by hand', () => {
    const page = new MachinesPage();
    page.poll();
    expect(page.texts('.sentence')).toEqual(['No machines yet.']);
    expect(page.find('#add-worker')).not.toBeNull();
    page.click('#add-worker .close-btn');
    page.poll();
    expect(page.find('#add-worker')).toBeNull();
  });

  it('WM-KEY-3: the link on Home opens the panel', () => {
    expect(new MachinesPage('add-worker').find('#add-worker')).not.toBeNull();
  });

  it('#878: shows the newest picture of a render, and none when it cannot be loaded', () => {
    const thumbnail = 'data:image/gif;base64,R0lGODlhAQABAAAAACw=';
    const page = new MachinesPage();
    page.poll(makeWorker({ status: 'RENDERING', running_jobs: [
      { id: 7, project_id: 'p', project_name: 'Kitchen', estimated_percent: 57, is_render: true, piece: 'Frame 3', thumbnail },
    ] }));
    expect(page.find<HTMLImageElement>('app-device-row img')!.src).toBe(thumbnail);
    expect(page.find('[role=progressbar]')!.getAttribute('aria-valuetext')).toBe('estimated 57%');
    expect(page.find('.progress')!.title).toBe('estimated 57%');
    page.find('app-device-row img')!.dispatchEvent(new Event('error'));
    page.fixture.detectChanges();
    expect(page.find('app-device-row img')).toBeNull();
  });
});
