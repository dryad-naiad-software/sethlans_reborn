// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { NEVER, of } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { JobService } from '../../core/services/job.service';
import { QueueSettingService } from '../../core/services/queue-setting.service';
import { JobListComponent } from './job-list.component';

describe('JobListComponent machine column (UR-WEB-6)', () => {
  let auth: AuthStub;

  beforeEach(() => {
    auth = new AuthStub(PERSON_USER);
    const jobs = jasmine.createSpyObj('JobService', ['pollList']);
    jobs.pollList.and.returnValue(of([]));
    const queue = jasmine.createSpyObj('QueueSettingService', ['pollStatus']);
    queue.pollStatus.and.returnValue(NEVER);
    TestBed.configureTestingModule({
      imports: [JobListComponent, NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: auth },
        { provide: JobService, useValue: jobs },
        { provide: QueueSettingService, useValue: queue },
      ],
    });
  });

  it('UR-WEB-6: a person gets no Worker column', () => {
    expect(TestBed.createComponent(JobListComponent).componentInstance.displayedColumns).not.toContain('worker');
  });

  it('UR-WEB-6: an admin gets the Worker column', () => {
    auth.user = ADMIN_USER;
    expect(TestBed.createComponent(JobListComponent).componentInstance.displayedColumns).toContain('worker');
  });
});
