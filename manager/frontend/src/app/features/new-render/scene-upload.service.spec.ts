// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { NewRenderPageComponent } from './new-render-page.component';
import { NewRenderStore } from './new-render.store';
import { PROJECT, VERSIONS } from './new-render-page.harness.spec';
import { SceneUpload } from './scene-upload.service';

describe('Leaving while the scene is uploaded (#871)', () => {
  let http: HttpTestingController;
  let answer = true;

  function uploading() {
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideHttpClient(), provideHttpClientTesting(), provideRouter([]),
        { provide: AuthService, useValue: new AuthStub() },
      ],
    });
    spyOn(TestBed.inject(MatDialog), 'open').and.callFake(() => ({ afterClosed: () => of(answer) }) as never);
    const fixture = TestBed.createComponent(NewRenderPageComponent);
    const page = fixture.componentInstance;
    const upload = fixture.debugElement.injector.get(SceneUpload);
    const store = fixture.debugElement.injector.get(NewRenderStore);
    http = TestBed.inject(HttpTestingController);
    fixture.detectChanges();
    http.expectOne('/api/supported-versions/').flush(VERSIONS);
    upload.chooseFile(new File(['BLENDER'], 'lighthouse.blend'));
    upload.start(() => undefined);
    http.expectOne('/api/assets/upload-check/?size=7').flush(null);
    http.expectOne('/api/projects/').flush(PROJECT);
    return { page, upload, store, scene: http.expectOne('/api/assets/') };
  }

  it('asks first; staying keeps the upload running', () => {
    answer = false;
    const { page, upload, scene } = uploading();
    let left: unknown;
    (page.mayLeave() as ReturnType<typeof of>).subscribe(value => left = value);
    expect(left).toBeFalse();
    expect(scene.cancelled).toBeFalse();
    expect(upload.uploading()).toBeTrue();
    const unload = new Event('beforeunload', { cancelable: true });
    page.warn(unload as BeforeUnloadEvent); // a dispatched one would be taken by Karma as a reload
    expect(unload.defaultPrevented).toBeTrue();
  });

  it('leaving stops the upload and takes the project made for it away', () => {
    answer = true;
    const { page, upload, scene } = uploading();
    (page.mayLeave() as ReturnType<typeof of>).subscribe();
    expect(scene.cancelled).toBeTrue();
    expect(http.expectOne('/api/projects/p1/').request.method).toBe('DELETE');
    expect(upload.uploading()).toBeFalse();
    expect(page.mayLeave()).toBeTrue();
  });
});
