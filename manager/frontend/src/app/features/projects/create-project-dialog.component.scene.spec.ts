// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { By } from '@angular/platform-browser';
import { MatDialogRef } from '@angular/material/dialog';
import { MatExpansionPanel } from '@angular/material/expansion';
import { MatSnackBar } from '@angular/material/snack-bar';
import { HttpEvent, HttpEventType, HttpResponse } from '@angular/common/http';
import { Subject, of, throwError } from 'rxjs';
import { CreateProjectDialogComponent, PACKING_RULES } from './create-project-dialog.component';
import { ProjectService, Project } from '../../core/services/project.service';
import { Asset, AssetService } from '../../core/services/asset.service';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { SupportedVersion, SupportedVersionService } from '../../core/services/supported-version.service';

const VERSION: SupportedVersion = {
  id: 2, major: 4, minor: 2, series: '4.2', resolved_version: '4.2.1',
  is_default: true, added_at: '2025-01-01T00:00:00Z', last_patch_check: null,
};

const PROJECT: Project = {
  id: 'new-proj-uuid', name: 'New Project', blender_version: 2, blender_version_details: VERSION,
  renderer: 'BLENDER', engine_build: '', created_at: '2025-06-01T00:00:00Z',
};

function zipAsset(overrides: Partial<Asset>): Asset {
  return blenderAssetFixture(PROJECT, { id: 9, file_name: 'shots.zip', scene_kind: 'zip', ...overrides });
}

const READY = zipAsset({ scene_status: 'ready', blend_path: 'b/two.blend', scene_info: s45SceneInfo() });

/** Blender scenes SC-FM-1, test 26: the upload dialog's scene read. */
describe('CreateProjectDialogComponent scene read (SC-FM-1)', () => {
  let fixture: ComponentFixture<CreateProjectDialogComponent>;
  let component: CreateProjectDialogComponent;
  let assetService: jasmine.SpyObj<AssetService>;
  let snackBar: MatSnackBar;
  let upload: Subject<HttpEvent<Asset>>;

  beforeEach(async () => {
    const projectService = jasmine.createSpyObj<ProjectService>('ProjectService', ['create', 'delete']);
    projectService.create.and.returnValue(of(PROJECT));
    assetService = jasmine.createSpyObj<AssetService>('AssetService', ['upload', 'chooseBlend', 'readScene', 'list']);
    upload = new Subject<HttpEvent<Asset>>();
    assetService.upload.and.returnValue(upload);
    const versions = jasmine.createSpyObj<SupportedVersionService>('SupportedVersionService', ['list']);
    versions.list.and.returnValue(of([VERSION]));
    await TestBed.configureTestingModule({
      imports: [CreateProjectDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: ProjectService, useValue: projectService },
        { provide: AssetService, useValue: assetService },
        { provide: SupportedVersionService, useValue: versions },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(CreateProjectDialogComponent);
    component = fixture.componentInstance;
    snackBar = fixture.debugElement.injector.get(MatSnackBar);
    spyOn(snackBar, 'open');
    fixture.detectChanges();
  });

  function page(): string {
    return (fixture.nativeElement.textContent ?? '').replace(/\s+/g, ' ');
  }

  function step(change: () => void): void {
    change();
    fixture.detectChanges();
  }

  function button(label: string): HTMLButtonElement | undefined {
    return Array.from<HTMLButtonElement>(fixture.nativeElement.querySelectorAll('button'))
      .find(b => (b.textContent ?? '').includes(label));
  }

  /** Submit the form and answer the upload with `asset`. */
  function uploaded(asset: Asset): void {
    component.form.controls.name.setValue('New Project');
    component.selectedFile = new File(['zip'], 'shots.zip');
    step(() => component.onSubmit());
    step(() => upload.next(new HttpResponse({ body: asset })));
  }

  it('accepts .blend and .zip and shows the packing rules', () => {
    expect(fixture.nativeElement.querySelector('input[type=file]').accept).toBe('.blend,.zip');
    expect(page()).toContain(PACKING_RULES);
  });

  it('says what Pack Resources leaves out (#438)', () => {
    expect(page()).toContain('File > External Data > Pack Resources');
    expect(page()).toContain('Linked libraries, movies, image and VDB sequences,');
    expect(page()).toContain('cannot be packed: upload a .zip with the .blend and those files');
    expect(page()).not.toContain('Pack Linked Libraries');
    expect(page()).toContain('File > External Data > Make Paths Relative');
    expect(page()).toContain('Letter case in file names must match.');
  });

  it('shows "Reading the scene…" once the upload reaches 100 %', () => {
    component.form.controls.name.setValue('New Project');
    component.selectedFile = new File(['zip'], 'shots.zip');
    step(() => component.onSubmit());
    step(() => upload.next({ type: HttpEventType.UploadProgress, loaded: 50, total: 100 }));
    expect(page()).toContain('Uploading...');
    expect(page()).not.toContain('Reading the scene…');
    step(() => upload.next({ type: HttpEventType.UploadProgress, loaded: 100, total: 100 }));
    expect(page()).toContain('Reading the scene…');
  });

  it('lists the candidates of a choose scene and sends the picked one to choose-blend', () => {
    const answer = new Subject<Asset>();
    assetService.chooseBlend.and.returnValue(answer);
    uploaded(zipAsset({ scene_status: 'choose', blend_candidates: ['a/one.blend', 'b/two.blend'] }));
    const radios: HTMLInputElement[] = Array.from(fixture.nativeElement.querySelectorAll('input[type=radio]'));
    expect(radios.length).toBe(2);
    expect(button('Use this .blend')?.disabled).toBeTrue();
    step(() => radios[1].click());
    step(() => button('Use this .blend')!.click());
    expect(assetService.chooseBlend).toHaveBeenCalledWith(9, 'b/two.blend');
    expect(page()).toContain('Reading the scene…');
    step(() => answer.next(READY));
    expect(component.asset).toBe(READY);
    expect(page()).toContain('CamMain');
    expect(page()).not.toContain('Reading the scene…');
  });

  it('shows the reason of a failed read and reads again on "Read again"', () => {
    assetService.readScene.and.returnValue(of(READY));
    uploaded(zipAsset({ scene_status: 'failed', scene_error: 'The scene could not be opened.' }));
    expect(page()).toContain('The scene could not be opened.');
    step(() => button('Read again')!.click());
    expect(assetService.readScene).toHaveBeenCalledWith(9);
    expect(component.asset).toBe(READY);
  });

  /** SC-FM-1: a refused call fetches the asset again, matched by id. */
  it('shows the refusal of a scene call and shows the asset fetched again', () => {
    const failed = zipAsset({ scene_status: 'failed', scene_error: 'Timed out.' });
    assetService.readScene.and.returnValue(throwError(() => ({ error: { scene_status: ['Already read.'] } })));
    assetService.list.and.returnValue(of([zipAsset({ id: 3 }), READY]));
    uploaded(failed);
    step(() => button('Read again')!.click());
    expect(snackBar.open).toHaveBeenCalledWith('Already read.', 'Dismiss', { duration: 5000 });
    expect(assetService.list).toHaveBeenCalledWith({ project: PROJECT.id });
    expect(component.asset).toBe(READY);
    expect(component.busy).toBeFalse();
  });

  const keeps: [string, () => void][] = [
    ['fails', () => assetService.list.and.returnValue(throwError(() => new Error('offline')))],
    ['no longer lists the asset', () => assetService.list.and.returnValue(of([zipAsset({ id: 3 })]))],
  ];
  for (const [label, arrange] of keeps) {
    it(`keeps the shown asset when fetching it again ${label}`, () => {
      const failed = zipAsset({ scene_status: 'failed', scene_error: 'Timed out.' });
      assetService.readScene.and.returnValue(throwError(() => ({ error: { detail: 'Busy.' } })));
      arrange();
      uploaded(failed);
      step(() => button('Read again')!.click());
      expect(component.asset).toBe(failed);
    });
  }

  it("shows the warnings, the missing files and the version error against the project's series", () => {
    uploaded(zipAsset({
      scene_status: 'ready',
      scene_info: s45SceneInfo({
        min_blender: '4.5', warnings: ['The compositor is used.'], missing_more: 1,
        missing_files: [{ path: '//textures/red.png', kind: 'image', reason: 'not in the upload' }],
      }),
    }));
    expect(page()).toContain('This scene needs Blender 4.5 or newer; the job uses 4.2.');
    expect(page()).toContain('The compositor is used.');
    expect(page()).toContain('Missing files (2)');
    expect(fixture.debugElement.query(By.directive(MatExpansionPanel)).componentInstance.expanded).toBeFalse();
  });
});
