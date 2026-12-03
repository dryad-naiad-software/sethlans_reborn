// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { By } from '@angular/platform-browser';
import { MatExpansionPanel } from '@angular/material/expansion';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subject, throwError } from 'rxjs';
import { ProjectSceneSectionComponent } from './project-scene-section.component';
import { ADMIN_ONLY_NOTE } from './scene-read-panel.component';
import { Asset, AssetService } from '../../core/services/asset.service';
import { AuthService } from '../../core/services/auth.service';
import { Project } from '../../core/services/project.service';
import { blenderAssetFixture } from '../../core/services/asset.fixtures';
import { s45SceneInfo } from '../../core/services/scene-info.fixtures';

const PROJECT = { id: 'p', name: 'P' } as Project;
const CHOOSE = blenderAssetFixture(PROJECT, { id: 4, scene_status: 'choose', blend_candidates: ['a.blend'] });
const FAILED = blenderAssetFixture(PROJECT, { id: 4, scene_status: 'failed', scene_error: 'Timed out.' });
const READY = blenderAssetFixture(PROJECT, { id: 4, scene_status: 'ready', scene_info: s45SceneInfo() });

/**
 * Blender scenes SC-FM-1 on the project page (owner decision 2026-12-03 (a)):
 * choose, read again and the summary at any time; buttons for admins only.
 */
describe('ProjectSceneSectionComponent', () => {
  let fixture: ComponentFixture<ProjectSceneSectionComponent>;
  let assetService: jasmine.SpyObj<AssetService>;
  let snackBar: MatSnackBar;
  let changed: jasmine.Spy;
  let stale: jasmine.Spy;

  async function setup(asset: Asset, user: { is_staff: boolean } | null = { is_staff: true }): Promise<void> {
    assetService = jasmine.createSpyObj<AssetService>('AssetService', ['chooseBlend', 'readScene']);
    await TestBed.configureTestingModule({
      imports: [ProjectSceneSectionComponent, NoopAnimationsModule],
      providers: [
        { provide: AssetService, useValue: assetService },
        { provide: AuthService, useValue: { user } },
      ],
    }).compileComponents();
    fixture = TestBed.createComponent(ProjectSceneSectionComponent);
    fixture.componentRef.setInput('asset', asset);
    snackBar = fixture.debugElement.injector.get(MatSnackBar);
    spyOn(snackBar, 'open');
    changed = jasmine.createSpy('assetChange');
    stale = jasmine.createSpy('stale');
    fixture.componentInstance.assetChange.subscribe(changed);
    fixture.componentInstance.stale.subscribe(stale);
    fixture.detectChanges();
  }

  function page(): string {
    return (fixture.nativeElement.textContent ?? '').replace(/\s+/g, ' ');
  }

  const openCases: [Asset, boolean, string][] = [
    [CHOOSE, true, 'choose the .blend'], [FAILED, true, 'read failed'], [READY, false, 'ready'],
  ];
  for (const [asset, expanded, status] of openCases) {
    it(`is ${expanded ? 'open' : 'collapsed'} for a ${asset.scene_status} scene with the status "${status}"`, async () => {
      await setup(asset);
      expect(fixture.debugElement.query(By.directive(MatExpansionPanel)).componentInstance.expanded).toBe(expanded);
      expect(page()).toContain(status);
    });
  }

  const users: [string, { is_staff: boolean } | null, boolean][] = [
    ['an admin', { is_staff: true }, true], ['a non-admin', { is_staff: false }, false], ['no user', null, false],
  ];
  for (const [label, user, canAct] of users) {
    it(`${canAct ? 'gives' : 'does not give'} ${label} the buttons`, async () => {
      await setup(FAILED, user);
      expect(page().includes('Read again')).toBe(canAct);
      expect(page().includes(ADMIN_ONLY_NOTE)).toBe(!canAct);
    });
  }

  it('sends choose-blend and passes the refreshed asset on', async () => {
    await setup(CHOOSE);
    const answer = new Subject<Asset>();
    assetService.chooseBlend.and.returnValue(answer);
    fixture.componentInstance.chooseBlend('a.blend');
    fixture.detectChanges();
    expect(assetService.chooseBlend).toHaveBeenCalledWith(4, 'a.blend');
    expect(page()).toContain('Reading the scene…');
    answer.next(READY);
    expect(changed).toHaveBeenCalledOnceWith(READY);
    expect(fixture.componentInstance.busy()).toBeFalse();
  });

  it('shows the refusal and asks for a fresh asset when read-scene fails', async () => {
    await setup(FAILED);
    assetService.readScene.and.returnValue(throwError(() => ({ error: { detail: 'Not allowed.' } })));
    fixture.componentInstance.readAgain();
    expect(assetService.readScene).toHaveBeenCalledWith(4);
    expect(snackBar.open).toHaveBeenCalledWith('Not allowed.', 'Dismiss', { duration: 5000 });
    expect(stale).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
    expect(fixture.componentInstance.busy()).toBeFalse();
  });
});
