// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { By } from '@angular/platform-browser';
import { Subject, of } from 'rxjs';
import { Worker } from '../../core/services/worker.service';
import { DismissCardAlertResponse } from '../../core/services/worker-cards.model';
import { STALE_TEXT, WorkerCardChoiceFormComponent } from './worker-card-choice-form.component';
import { WorkerCardsComponent } from './worker-cards.component';
import { makeAlert, makeCard, makeRequest, makeStatus, makeWorker } from './worker-cards.fixtures';
import { MachinesPage } from './worker-list.harness.spec';

const named = (name: string, patch: Partial<Worker> = {}): Worker => makeWorker({ uuid: name, name, ...patch });

/** R1, #878: open details survive a refresh, which brings new objects. */
describe('The Machines page at a refresh', () => {
  let page: MachinesPage;

  beforeEach(() => { page = new MachinesPage(); });

  function panels(): WorkerCardsComponent[] {
    return page.fixture.debugElement.queryAll(By.directive(WorkerCardsComponent)).map(found => found.componentInstance);
  }
  const note = (): string => page.texts('.update-failed')[0];

  it('keeps the same open details, also when another machine leaves', () => {
    page.poll(named('a'), named('b'));
    page.click('.details-button', 1);
    const [before] = panels();
    page.poll(named('a'), named('b', { status: 'RENDERING' }));
    expect(panels()).toEqual([before]);
    expect(before.worker.status).toBe('RENDERING');
    page.poll(named('b'));
    expect(panels()).toEqual([before]);
  });

  it('keeps a dismissal under way and applies its answer at once', () => {
    const alert = makeAlert();
    const answer = new Subject<DismissCardAlertResponse>();
    page.service.dismissCardAlert.and.returnValue(answer);
    const worker = () => makeWorker({ card_status: makeStatus({ alerts: [alert] }) });
    page.poll(worker());
    page.click('.details-button');
    page.click('button.dismiss');
    page.poll(worker());
    expect(page.find<HTMLButtonElement>('button.dismiss')!.disabled).toBeTrue();
    answer.next({ card_status: makeStatus({ alerts: [alert] }), card_alert_dismissals: [alert.id] });
    page.fixture.detectChanges();
    expect(page.find('.dismissal-sent')).not.toBeNull();
  });

  it('#261: a failed refresh keeps everything and says so until the next good one', () => {
    page.poll(named('a'), named('b'));
    page.click('.details-button', 1);
    const [before] = panels();
    page.failPoll();
    expect(page.texts('h2')).toEqual(['a', 'b']);
    expect(panels()).toEqual([before]);
    expect(note()).toBe('Last update failed. Retrying.');
    page.poll(named('a'), named('b'));
    expect(note()).toBe('');
  });

  it('#261: does not say "Retrying" when a refusal ended the refreshes', () => {
    page.poll(named('a'));
    page.failPoll();
    page.list$.error(new Error('403'));
    page.fixture.detectChanges();
    expect(note()).toBe('');
    expect(page.texts('h2')).toEqual(['a']);
  });

  it('#261: stops waiting when the first answer fails', () => {
    expect(page.find('mat-spinner')).not.toBeNull();
    page.failPoll();
    expect(page.find('mat-spinner')).toBeNull();
  });

  describe('the card choice form (R1)', () => {
    const twoCards = (revision: number): Worker => makeWorker({ card_status: makeStatus({
      revision, cards: [makeCard(), makeCard({ key: 'pci:0000:02:00.0', ticked: false, state: 'unticked' })],
    }) });
    const form = (): WorkerCardChoiceFormComponent =>
      page.fixture.debugElement.query(By.directive(WorkerCardChoiceFormComponent)).componentInstance;

    beforeEach(() => {
      page.poll(twoCards(3));
      page.click('.details-button');
      page.click('button.change');
    });

    it('keeps the form and its edits, and notices a choice made elsewhere', () => {
      const before = form();
      page.click('.card-tick input[type="checkbox"]', 1);
      page.poll(twoCards(3));
      expect(form()).toBe(before);
      expect([...form().ticked]).toEqual(['pci:0000:01:00.0', 'pci:0000:02:00.0']);
      expect(page.find<HTMLButtonElement>('button.send')!.disabled).toBeFalse();
      page.poll(twoCards(4));
      expect(form()).toBe(before);
      expect(page.texts('.stale')[0]).toContain(STALE_TEXT);
      expect(page.find<HTMLButtonElement>('button.send')!.disabled).toBeTrue();
    });

    it('shows a sent change at once, also on the closed card', () => {
      page.service.sendCardChoice.and.returnValue(of({ card_choice_request: makeRequest(), replaced: null }));
      page.click('button.send');
      expect(page.find('.pending')).not.toBeNull();
      page.click('.details-button');
      expect(page.find('.note.choice')).not.toBeNull();
    });
  });
});
