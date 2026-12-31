// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ProjectService, Project } from './project.service';

const MOCK_VERSION = {
  id: 1, major: 4, minor: 2, series: '4.2',
  resolved_version: '4.2.1', is_default: true,
  added_at: '2025-01-01T00:00:00Z', last_patch_check: null,
};

const MOCK_PROJECT: Project = {
  id: 'abc-123-uuid', name: 'Test Project', blender_version: 1,
  blender_version_details: MOCK_VERSION,
  renderer: 'BLENDER', engine_build: '',
  created_at: '2025-06-01T00:00:00Z',
};

describe('ProjectService', () => {
  let service: ProjectService;
  let httpMock: HttpTestingController;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    service = TestBed.inject(ProjectService);
    httpMock = TestBed.inject(HttpTestingController);
  });

  afterEach(() => httpMock.verify());

  it('should be created', () => {
    expect(service).toBeTruthy();
  });

  it('should GET /api/projects/ on list()', () => {
    service.list().subscribe(projects => {
      expect(projects[0].id).toBe(MOCK_PROJECT.id);
    });
    const req = httpMock.expectOne('/api/projects/');
    expect(req.request.method).toBe('GET');
    req.flush([MOCK_PROJECT]);
  });

  it('#863: sends states, search, order and limit; leaves out what is empty', () => {
    service.list({ states: ['rendering', 'assembling'], search: 'a&b', ordering: '-last_activity', limit: 25 }).subscribe();
    service.list({ states: [], search: '' }).subscribe();
    expect(httpMock.match(() => true).map(asked => asked.request.urlWithParams)).toEqual([
      '/api/projects/?state=rendering&state=assembling&search=a%26b&ordering=-last_activity&limit=25', '/api/projects/',
    ]);
  });

  it('should GET /api/projects/{id}/ on get()', () => {
    service.get('abc-123-uuid').subscribe(project => {
      expect(project.id).toBe('abc-123-uuid');
    });
    const req = httpMock.expectOne('/api/projects/abc-123-uuid/');
    expect(req.request.method).toBe('GET');
    req.flush(MOCK_PROJECT);
  });

  it('should POST /api/projects/ on create()', () => {
    const payload = { name: 'New Project', blender_version: 1 };
    service.create(payload).subscribe(project => {
      expect(project.name).toBe('Test Project');
    });
    const req = httpMock.expectOne('/api/projects/');
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual(payload);
    req.flush(MOCK_PROJECT);
  });

  it('should DELETE /api/projects/{id}/ on delete()', () => {
    service.delete('abc-123-uuid').subscribe();
    const req = httpMock.expectOne('/api/projects/abc-123-uuid/');
    expect(req.request.method).toBe('DELETE');
    req.flush(null);
  });

  it('should POST /api/projects/{id}/cancel_all_jobs/ on cancelAllJobs()', () => {
    service.cancelAllJobs('abc-123-uuid').subscribe(res => {
      expect(res.canceled).toBe(3);
    });
    const req = httpMock.expectOne('/api/projects/abc-123-uuid/cancel_all_jobs/');
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({});
    req.flush({ canceled: 3 });
  });

  it('PP-6: pauseProject POSTs /api/projects/{id}/pause/ and returns the project', () => {
    service.pauseProject('abc-123-uuid').subscribe(p => expect(p.is_paused).toBeTrue());
    const req = httpMock.expectOne('/api/projects/abc-123-uuid/pause/');
    expect(req.request.method).toBe('POST');
    req.flush({ ...MOCK_PROJECT, is_paused: true });
  });

  it('PP-6: unpauseProject POSTs /api/projects/{id}/unpause/ and returns the project', () => {
    service.unpauseProject('abc-123-uuid').subscribe(p => expect(p.is_paused).toBeFalse());
    const req = httpMock.expectOne('/api/projects/abc-123-uuid/unpause/');
    expect(req.request.method).toBe('POST');
    req.flush({ ...MOCK_PROJECT, is_paused: false });
  });
});
