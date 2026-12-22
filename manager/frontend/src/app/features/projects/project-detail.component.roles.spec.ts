// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, Router, convertToParamMap } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { BehaviorSubject, of } from 'rxjs';
import { ProjectDetailComponent } from './project-detail.component';
import { ProjectService, ProjectDetail } from '../../core/services/project.service';
import { AssetService } from '../../core/services/asset.service';
import { unrealAssetFixture } from '../../core/services/asset.fixtures';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { SequenceService } from '../../core/services/sequence.service';
import { AuthService, UserInfo } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';

const UNREAL: ProjectDetail = {
  id: 'u1', name: 'Series', renderer: 'UNREAL', blender_version: null, blender_version_details: null,
  engine_build: '5.8.4-58902052', created_at: '2025-06-01T00:00:00Z', unreal_measurement: null,
  owner_username: 'maya',
};
const BLENDER: ProjectDetail = {
  ...UNREAL, id: 'b1', renderer: 'BLENDER', engine_build: '',
  blender_version: 1, blender_version_details: {
    id: 1, major: 4, minor: 2, series: '4.2', resolved_version: '4.2.1',
    is_default: true, added_at: '2025-01-01T00:00:00Z', last_patch_check: null,
  },
};
const TICKED: UserInfo = { ...PERSON_USER, may_send_unreal: true };

/** What a person, with or without the Unreal tick, and an admin see on the project page (UR-WEB-6). */
describe('ProjectDetailComponent by role (UR-WEB-6)', () => {
  let fixture: ComponentFixture<ProjectDetailComponent>;
  let auth: AuthStub;
  let projects: jasmine.SpyObj<ProjectService>;

  beforeEach(async () => {
    auth = new AuthStub(PERSON_USER);
    projects = jasmine.createSpyObj<ProjectService>('ProjectService', ['get', 'delete']);
    const assets = jasmine.createSpyObj<AssetService>('AssetService', ['list']);
    assets.list.and.returnValue(of([unrealAssetFixture(UNREAL, { id: 5, name: 'snapshot' })]));
    const jobs = jasmine.createSpyObj<JobService>('JobService', ['pollList', 'list']);
    jobs.pollList.and.returnValue(of([]));
    jobs.list.and.returnValue(of([]));
    const tiled = jasmine.createSpyObj<TiledJobService>('TiledJobService', ['list']);
    tiled.list.and.returnValue(of([]));
    const anims = jasmine.createSpyObj<AnimationService>('AnimationService', ['list']);
    anims.list.and.returnValue(of([]));
    const sequences = jasmine.createSpyObj<SequenceService>('SequenceService', ['pollList', 'list']);
    sequences.pollList.and.returnValue(of([]));
    sequences.list.and.returnValue(of([]));
    await TestBed.configureTestingModule({
      imports: [ProjectDetailComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: auth },
        { provide: ProjectService, useValue: projects },
        { provide: AssetService, useValue: assets },
        { provide: Router, useValue: jasmine.createSpyObj<Router>('Router', ['navigate']) },
        { provide: ActivatedRoute, useValue: { paramMap: new BehaviorSubject(convertToParamMap({ id: 'u1' })) } },
        { provide: JobService, useValue: jobs },
        { provide: TiledJobService, useValue: tiled },
        { provide: AnimationService, useValue: anims },
        { provide: SequenceService, useValue: sequences },
      ],
    }).compileComponents();
  });

  function render(project: ProjectDetail, paused = false, user: UserInfo = PERSON_USER): HTMLElement {
    auth.user = user;
    projects.get.and.returnValue(of({ ...project, is_paused: paused }));
    fixture = TestBed.createComponent(ProjectDetailComponent);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  [false, true].forEach(tick => {
    it(`UR-WEB-6: a person ${tick ? 'with' : 'without'} the tick ${tick ? 'has' : 'has no'} Render sequence`, () => {
      const page = render(UNREAL, false, { ...PERSON_USER, may_send_unreal: tick });
      expect(!!page.querySelector('button.render-sequence')).toBe(tick);
    });
  });

  it('UR-WEB-6: Pause stays, Resume of an Unreal project needs the tick', () => {
    expect(render(UNREAL, false).querySelector('.pause-toggle')?.textContent).toContain('Pause');
    expect(render(UNREAL, true).querySelector('.pause-toggle')).toBeNull();
    expect(render(UNREAL, true, TICKED).querySelector('.pause-toggle')?.textContent).toContain('Resume');
    expect(render(UNREAL, true, ADMIN_USER).querySelector('.pause-toggle')).not.toBeNull();
  });

  it('UR-WEB-6: Resume of a Blender project needs no tick', () => {
    expect(render(BLENDER, true).querySelector('.pause-toggle')?.textContent).toContain('Resume');
  });

  it('UR-WEB-6: the confirm dialog of the delete names the owner for an admin only', () => {
    render(UNREAL, false, ADMIN_USER);
    const open = spyOn(fixture.debugElement.injector.get(MatDialog), 'open').and.returnValue({ afterClosed: () => of(false) } as never);
    fixture.componentInstance.confirmDelete();
    expect((open.calls.mostRecent().args[1]!.data as { message: string }).message).toContain('maya');
    auth.user = PERSON_USER;
    fixture.componentInstance.confirmDelete();
    expect((open.calls.mostRecent().args[1]!.data as { message: string }).message).not.toContain('maya');
  });

  it('UR-WEB-6: a confirmed delete deletes the project', () => {
    projects.delete.and.returnValue(of(void 0));
    render(BLENDER);
    spyOn(fixture.debugElement.injector.get(MatDialog), 'open').and.returnValue({ afterClosed: () => of(true) } as never);
    fixture.componentInstance.confirmDelete();
    expect(projects.delete).toHaveBeenCalledWith('b1');
  });
});
