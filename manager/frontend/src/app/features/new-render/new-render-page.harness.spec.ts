// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { of } from 'rxjs';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { AuthService, UserInfo } from '../../core/services/auth.service';
import { AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { FakeApi } from '../project-page/fake-api.fixtures';
import { leaveUploadGuard } from './leave-upload.guard';
import { NewRenderPageComponent } from './new-render-page.component';

@Component({ template: 'project page' })
class BlankComponent {}

export const VERSIONS = [
  { id: 1, series: '4.5', resolved_version: '4.5.3', is_default: true },
  { id: 2, series: '4.2', resolved_version: '4.2.9', is_default: false },
];

export const PROJECT = projectRow('Lighthouse', null, {
  id: 'p1', blender_version: 1, blender_version_details: VERSIONS[0] as never,
});

export const sceneAsset = (scene = s45SceneInfo()) =>
  blenderAssetFixture(PROJECT, { scene_status: 'ready', scene_info: scene, file_name: 'lighthouse.blend' });

/** The page of a new project or render against a `FakeApi`, with its real routes. */
export class NewRender {
  readonly api = new FakeApi({
    'assets/upload-check/': {}, 'projects/p1/renders/': { count: 0, results: [] },
    'supported-versions/': VERSIONS, 'projects/p1/': PROJECT, 'assets/': [sceneAsset()], 'projects/': PROJECT,
    'ffmpeg-status/': { video_assembly_ready: true }, 'animations/': { name: 'Lighthouse' }, 'jobs/': { name: 'Still' },
  });
  harness!: RouterTestingHarness;
  auth!: AuthStub;
  confirm = true;
  dialog!: jasmine.Spy;

  async open(url: string, user: UserInfo = PERSON_USER): Promise<this> {
    this.auth = new AuthStub(user);
    const page = { component: NewRenderPageComponent, canDeactivate: [leaveUploadGuard] };
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideRouter([
          { path: 'projects/new', ...page }, { path: 'projects/:id/new-render', ...page },
          { path: 'projects/:id', component: BlankComponent }, { path: 'projects', component: BlankComponent },
        ]),
        this.api.provide(), { provide: AuthService, useValue: this.auth },
        { provide: MatSnackBar, useValue: { open: () => undefined } },
      ],
    });
    this.dialog = spyOn(TestBed.inject(MatDialog), 'open').and.callFake(
      () => ({ afterClosed: () => of(this.confirm) }) as never);
    this.harness = await RouterTestingHarness.create(url);
    await this.settle();
    return this;
  }

  get element(): HTMLElement { return this.harness.fixture.nativeElement; }

  async settle(): Promise<void> {
    this.harness.detectChanges();
    await this.harness.fixture.whenStable();
    this.harness.detectChanges();
  }

  find<T extends HTMLElement = HTMLElement>(selector: string): T | null { return this.element.querySelector<T>(selector); }

  text(selector: string): string {
    return (this.find(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim();
  }

  async click(selector: string): Promise<void> {
    this.find(selector)!.click();
    await this.settle();
  }

  async type(selector: string, value: string): Promise<void> {
    const input = this.find<HTMLInputElement>(selector)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('change'));
    await this.settle();
  }

  async choose(name: string): Promise<void> {
    const input = this.find<HTMLInputElement>('input[type=file]')!;
    const files = new DataTransfer();
    files.items.add(new File(['BLENDER'], name));
    input.files = files.files;
    input.dispatchEvent(new Event('change'));
    await this.settle();
  }

  /** The requests that changed something, since the last call. */
  writes(): string[] { return this.api.since().filter(line => !line.startsWith('GET')); }
}
