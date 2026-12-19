// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ManagerVersionService } from './manager-version.service';

describe('ManagerVersionService', () => {
  let http: HttpTestingController;
  let service: ManagerVersionService;

  beforeEach(() => {
    TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    http = TestBed.inject(HttpTestingController);
    service = TestBed.inject(ManagerVersionService);
  });

  it('reads the version from /api/health/ once and shares it (FR-VC-5)', () => {
    const got: string[] = [];
    service.version().subscribe(v => got.push(v));
    service.version().subscribe(v => got.push(v));
    http.expectOne('/api/health/').flush({ status: 'ok', version: '0.2.0' });
    expect(got).toEqual(['0.2.0', '0.2.0']);
  });

  it('gives an empty version when the call fails (FR-VC-5)', () => {
    let got: string | undefined;
    service.version().subscribe(v => got = v);
    http.expectOne('/api/health/').flush('x', { status: 500, statusText: 'err' });
    expect(got).toBe('');
  });
});
