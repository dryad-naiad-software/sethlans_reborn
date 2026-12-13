// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { DOCUMENT } from '@angular/common';
import { fakeAsync, TestBed, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { NotificationService, UNREAD_POLL_MS } from './notification.service';

describe('NotificationService', () => {
  let service: NotificationService;
  let http: HttpTestingController;
  let doc: Document;
  let hidden: boolean;

  beforeEach(() => {
    hidden = false;
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    doc = TestBed.inject(DOCUMENT);
    spyOnProperty(doc, 'hidden', 'get').and.callFake(() => hidden);
    service = TestBed.inject(NotificationService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  const answer = (count: number): void =>
    http.expectOne('/api/notifications/unread-count/').flush({ count });

  it('WM-AL-5: reads the unread count at once and every 30 s', fakeAsync(() => {
    service.start();
    tick(0);
    answer(3);
    expect(service.unread()).toBe(3);
    tick(UNREAD_POLL_MS);
    answer(4);
    expect(service.unread()).toBe(4);
    service.stop();
  }));

  it('WM-AL-5: asks nothing while the tab is hidden and again when it shows', fakeAsync(() => {
    service.start();
    tick(0);
    answer(1);
    hidden = true;
    doc.dispatchEvent(new Event('visibilitychange'));
    tick(UNREAD_POLL_MS * 3);
    http.expectNone('/api/notifications/unread-count/');
    hidden = false;
    doc.dispatchEvent(new Event('visibilitychange'));
    tick(0);
    answer(2);
    expect(service.unread()).toBe(2);
    service.stop();
  }));

  it('WM-AL-5: stop() ends the polling', fakeAsync(() => {
    service.start();
    tick(0);
    answer(1);
    service.stop();
    tick(UNREAD_POLL_MS * 2);
    http.expectNone('/api/notifications/unread-count/');
    expect(service.unread()).toBe(1);
  }));

  it('WM-AL-5: a failed poll keeps the last count', fakeAsync(() => {
    service.start();
    tick(0);
    answer(5);
    tick(UNREAD_POLL_MS);
    http.expectOne('/api/notifications/unread-count/').flush('x', { status: 500, statusText: 'Server Error' });
    expect(service.unread()).toBe(5);
    service.stop();
  }));

  it('WM-AL-4: mark all read and clear all POST their routes; the list is the first page', () => {
    service.acknowledgeAll().subscribe();
    expect(http.expectOne('/api/notifications/acknowledge-all/').request.method).toBe('POST');
    service.clearAll().subscribe();
    http.expectOne('/api/notifications/clear-all/').flush({ deleted: 0 });
    let got = 0;
    service.latest().subscribe(items => { got = items.length; });
    http.expectOne('/api/notifications/').flush({ count: 1, results: [{}] });
    expect(got).toBe(1);
  });
});
