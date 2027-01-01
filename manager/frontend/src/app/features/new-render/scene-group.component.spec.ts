// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpEventType } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { NewRenderStore } from './new-render.store';
import { PROJECT, VERSIONS, sceneAsset } from './new-render-page.harness.spec';
import { PACKING_RULES, SceneGroupComponent } from './scene-group.component';
import { SceneUpload } from './scene-upload.service';

describe('The scene of a new project (#871)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<SceneGroupComponent>;
  let store: NewRenderStore;
  let upload: SceneUpload;

  const page = () => fixture.nativeElement.textContent.replace(/\s+/g, ' ') as string;
  const click = (selector: string) => {
    fixture.nativeElement.querySelector(selector).click();
    fixture.detectChanges();
  };

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]), NewRenderStore, SceneUpload,
        { provide: AuthService, useValue: new AuthStub() }, { provide: MatSnackBar, useValue: { open: () => undefined } },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    store = TestBed.inject(NewRenderStore);
    upload = TestBed.inject(SceneUpload);
  });

  function open(versionsFail = false): void {
    fixture = TestBed.createComponent(SceneGroupComponent);
    store.load(null, true, '');
    const versions = http.expectOne('/api/supported-versions/');
    if (versionsFail) versions.flush('no', { status: 500, statusText: 'No' });
    else versions.flush(VERSIONS);
    fixture.detectChanges();
  }

  function send(asset: object = sceneAsset()): void {
    upload.chooseFile(new File(['zip'], 'shots.zip'));
    upload.start(() => undefined);
    http.expectOne('/api/assets/upload-check/?size=3').flush(null);
    http.expectOne('/api/projects/').flush(PROJECT);
    http.expectOne('/api/assets/').flush(asset);
    http.match(request => request.method === 'PATCH').forEach(request => request.flush(PROJECT));
    fixture.detectChanges();
  }

  it('takes the default version and shows the packing rules, with what Pack Resources leaves out (#438)', () => {
    open();
    expect(store.sceneForm.controls.version.value).toBe(1);
    expect(page()).toContain(PACKING_RULES);
    expect(PACKING_RULES).toContain('image and VDB sequences');
    expect(PACKING_RULES).not.toContain('Pack Linked Libraries');
  });

  it('says so when the versions cannot be loaded', () => {
    open(true);
    expect(page()).toContain('could not be');
  });

  it('shows the upload, then "Reading the scene…" once it reaches 100 %', () => {
    open();
    upload.chooseFile(new File(['zip'], 'shots.zip'));
    upload.start(() => undefined);
    http.expectOne('/api/assets/upload-check/?size=3').flush(null);
    http.expectOne('/api/projects/').flush(PROJECT);
    const request = http.expectOne('/api/assets/');
    request.event({ type: HttpEventType.UploadProgress, loaded: 50, total: 100 });
    fixture.detectChanges();
    expect(page()).toContain('Uploading… 50%');
    request.event({ type: HttpEventType.UploadProgress, loaded: 100, total: 100 });
    fixture.detectChanges();
    expect(page()).toContain('Reading the scene…');
  });

  it('asks which .blend of a zip to render and sends the picked one', () => {
    open();
    send({ ...sceneAsset(), scene_status: 'choose', scene_info: null, blend_candidates: ['a.blend', 'b.blend'] });
    fixture.nativeElement.querySelectorAll('input[type=radio]')[1].click();
    fixture.detectChanges();
    click('.use-blend');
    const call = http.expectOne('/api/assets/1/choose-blend/');
    expect(call.request.body).toEqual({ blend_path: 'b.blend' });
    call.flush(sceneAsset());
    fixture.detectChanges();
    expect(page()).toContain('CamMain');
    expect(store.model()).not.toBeNull();
  });

  it('shows a failed read, and the refusal of "Read again" with the asset fetched again', () => {
    open();
    send({ ...sceneAsset(), scene_status: 'failed', scene_info: null, scene_error: 'Timed out.' });
    expect(page()).toContain('Timed out.');
    click('.read-again');
    http.expectOne('/api/assets/1/read-scene/').flush({ scene_status: ['Already read.'] }, { status: 409, statusText: 'No' });
    http.expectOne(request => request.url.startsWith('/api/assets/')).flush([sceneAsset()]);
    fixture.detectChanges();
    expect(page()).toContain('Already read.');
    expect(page()).toContain('CamMain');
  });
});
