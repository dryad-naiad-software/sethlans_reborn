// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { HttpErrorResponse } from '@angular/common/http';
import { ActivatedRoute, Router, convertToParamMap } from '@angular/router';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of, throwError, BehaviorSubject, NEVER, Subscription } from 'rxjs';
import { ProjectDetailComponent } from './project-detail.component';
import { ProjectService, Project, ProjectDetail } from '../../core/services/project.service';
import { AssetService, Asset } from '../../core/services/asset.service';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { JobService } from '../../core/services/job.service';
import { TiledJobService } from '../../core/services/tiled-job.service';
import { AnimationService } from '../../core/services/animation.service';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';

const MOCK_VERSION = {
  id: 1, major: 4, minor: 2, series: '4.2',
  resolved_version: '4.2.1', is_default: true,
  added_at: '2025-01-01T00:00:00Z', last_patch_check: null,
};

const MOCK_PROJECT: Project = {
  id: 'abc-uuid-123', name: 'Detail Project', blender_version: 1,
  blender_version_details: MOCK_VERSION,
  renderer: 'BLENDER', engine_build: '',
  created_at: '2025-06-01T00:00:00Z',
};

const MOCK_DETAIL: ProjectDetail = { ...MOCK_PROJECT, unreal_measurement: null };

const MOCK_ASSET: Asset = blenderAssetFixture(MOCK_PROJECT);

describe('ProjectDetailComponent', () => {
  let component: ProjectDetailComponent;
  let fixture: ComponentFixture<ProjectDetailComponent>;
  let mockProjectService: jasmine.SpyObj<ProjectService>;
  let mockAssetService: jasmine.SpyObj<AssetService>;
  let mockRouter: jasmine.SpyObj<Router>;
  let snackBar: MatSnackBar;
  let paramMapSubject: BehaviorSubject<any>;

  beforeEach(async () => {
    mockProjectService = jasmine.createSpyObj('ProjectService',
      ['get', 'delete']);
    mockAssetService = jasmine.createSpyObj('AssetService', ['list']);
    mockRouter = jasmine.createSpyObj('Router', ['navigate']);

    mockProjectService.get.and.returnValue(of(MOCK_DETAIL));
    mockAssetService.list.and.returnValue(of([MOCK_ASSET]));

    paramMapSubject = new BehaviorSubject(convertToParamMap({ id: 'abc-uuid-123' }));

    const mockJobService = jasmine.createSpyObj('JobService', ['list']);
    const mockTiledJobService = jasmine.createSpyObj('TiledJobService', ['list']);
    const mockAnimationService = jasmine.createSpyObj('AnimationService', ['list']);
    mockJobService.list.and.returnValue(of([]));
    mockTiledJobService.list.and.returnValue(of([]));
    mockAnimationService.list.and.returnValue(of([]));

    await TestBed.configureTestingModule({
      imports: [ProjectDetailComponent, NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        { provide: ProjectService, useValue: mockProjectService },
        { provide: AssetService, useValue: mockAssetService },
        { provide: Router, useValue: mockRouter },
        { provide: ActivatedRoute, useValue: { paramMap: paramMapSubject } },
        { provide: JobService, useValue: mockJobService },
        { provide: TiledJobService, useValue: mockTiledJobService },
        { provide: AnimationService, useValue: mockAnimationService },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(ProjectDetailComponent);
    component = fixture.componentInstance;
    snackBar = fixture.debugElement.injector.get(MatSnackBar);
    spyOn(snackBar, 'open');
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('should start with loading true', () => {
    expect(component.loading).toBeTrue();
  });

  it('should read route param as string (not number)', () => {
    fixture.detectChanges();
    expect(mockProjectService.get).toHaveBeenCalledWith('abc-uuid-123');
  });

  it('should load project and asset on init', () => {
    fixture.detectChanges();
    expect(component.project).toEqual(MOCK_DETAIL);
    expect(component.asset).toEqual(MOCK_ASSET);
    expect(component.loading).toBeFalse();
  });

  it('should set asset to null when no assets exist', () => {
    mockAssetService.list.and.returnValue(of([]));
    fixture.detectChanges();
    expect(component.asset).toBeNull();
  });

  describe('deleteProject', () => {
    beforeEach(() => fixture.detectChanges());

    it('should navigate to /projects on success', () => {
      mockProjectService.delete.and.returnValue(of(undefined as any));
      component.deleteProject();
      expect(mockRouter.navigate).toHaveBeenCalledWith(['/projects']);
    });

    it('should show success snackbar', () => {
      mockProjectService.delete.and.returnValue(of(undefined as any));
      component.deleteProject();
      expect(snackBar.open).toHaveBeenCalledWith(
        'Project deleted', 'Dismiss', { duration: 3000 });
    });

    it('should show the generic message and reset deleting when the body has no error', () => {
      mockProjectService.delete.and.returnValue(throwError(() =>
        new HttpErrorResponse({ status: 404, error: { detail: 'Not found.' } })));
      component.deleteProject();
      expect(component.deleting).toBeFalse();
      expect(snackBar.open).toHaveBeenCalledWith(
        'Failed to delete project', 'Dismiss', { duration: 5000 });
    });

    it('should show the server error text on a refused delete (409)', () => {
      const busy = 'A file of this project is still being built; try again when it is done.';
      mockProjectService.delete.and.returnValue(throwError(() =>
        new HttpErrorResponse({ status: 409, error: { error: busy } })));
      component.deleteProject();
      expect(component.deleting).toBeFalse();
      expect(snackBar.open).toHaveBeenCalledWith(busy, 'Dismiss', { duration: 5000 });
      expect(mockRouter.navigate).not.toHaveBeenCalled();
    });
  });

  it('should unsubscribe on destroy', () => {
    mockAssetService.list.and.returnValue(NEVER);
    fixture.detectChanges();
    const subs = component as unknown as { projectSub?: Subscription; assetSub?: Subscription };
    const project = subs.projectSub!;
    const asset = subs.assetSub!;
    expect(project).toBeDefined();
    expect(project.closed).toBeFalse();
    expect(asset.closed).toBeFalse();
    component.ngOnDestroy();
    expect(project.closed).toBeTrue();
    expect(asset.closed).toBeTrue();
  });
});
