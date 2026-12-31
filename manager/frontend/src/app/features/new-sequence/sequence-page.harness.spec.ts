// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { ActivatedRoute, Router, convertToParamMap, provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { Asset } from '../../core/services/asset.service';
import { unrealAssetFixture } from '../../core/services/asset.fixtures';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';
import { Project } from '../../core/services/project.service';
import { SequenceService } from '../../core/services/sequence.service';
import { discovery, text, version } from '../projects/sequence.fixtures';
import { SequencePageComponent } from './sequence-page.component';

const PROJECT: Project = {
  id: 'unreal-uuid', name: 'U', renderer: 'UNREAL', blender_version: null, blender_version_details: null,
  engine_build: '5.8.4', unreal_sound: true, created_at: '2026-11-01T00:00:00Z',
};
const ASSET: Asset = unrealAssetFixture(PROJECT, { id: 5, name: 'snap', created_at: '2026-11-01T00:00:00Z' });
export const PATHS = { map: '/Game/Maps/Main.Main', sequence: '/Game/Seq/Ep1.Ep1', preset: '/Game/Presets/Final.Final' };

/** The page of a new sequence render with a stubbed `SequenceService`. */
export class Page {
  fixture!: ComponentFixture<SequencePageComponent>;
  readonly sequences = jasmine.createSpyObj<SequenceService>('SequenceService',
    ['list', 'listDiscoveries', 'discover', 'pollDiscovery', 'create', 'get']);
  navigate!: jasmine.Spy;
  auth = new AuthStub();

  constructor() {
    this.sequences.list.and.returnValue(of([version()]));
    this.sequences.listDiscoveries.and.returnValue(of([]));
    this.sequences.discover.and.returnValue(of(discovery({ status: 'QUEUED' })));
    this.sequences.pollDiscovery.and.returnValue(of(discovery()));
    this.sequences.create.and.returnValue(of(version({ name: 'Ep1 v3' })));
    this.sequences.get.and.returnValue(of(version()));
  }

  get el(): HTMLElement { return this.fixture.nativeElement as HTMLElement; }
  find<T extends HTMLElement = HTMLElement>(selector: string): T { return this.el.querySelector<T>(selector)!; }
  get words(): string { return this.el.textContent!.replace(/\s+/g, ' '); }

  async settle(): Promise<void> {
    this.fixture.detectChanges();
    await this.fixture.whenStable();
    this.fixture.detectChanges();
  }

  async click(selector: string): Promise<void> {
    this.find(selector).click();
    await this.settle();
  }

  async open(query: Record<string, string> = {}, assets = [ASSET]): Promise<void> {
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        provideRouter([]),
        { provide: AuthService, useValue: this.auth },
        { provide: SequenceService, useValue: this.sequences },
        { provide: MatSnackBar, useValue: { open: () => undefined } },
        { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap(query) } } },
      ],
    });
    this.navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    this.fixture = TestBed.createComponent(SequencePageComponent);
    this.fixture.componentRef.setInput('project', PROJECT);
    this.fixture.componentRef.setInput('assets', assets);
    await this.settle();
  }

  async type(control: string, value: string): Promise<void> {
    const input = this.find<HTMLInputElement>(`input[formControlName=${control}], input[name=${control}]`);
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await this.settle();
  }

  async change(group: string): Promise<void> { await this.click(`.group-${group} .open-group`); }

  /** Presses a tick box or a radio choice by its words. */
  async choose(label: string): Promise<void> {
    const found = Array.from(this.el.querySelectorAll('mat-checkbox, mat-radio-button'))
      .find(box => text(box) === label)!;
    found.querySelector('input')!.click();
    await this.settle();
  }

  async video(label: string): Promise<void> {
    await this.click('mat-select[formControlName=videoPreset] .mat-mdc-select-trigger');
    Array.from(document.querySelectorAll<HTMLElement>('mat-option')).find(o => text(o) === label)!.click();
    await this.settle();
  }

  get sent() { return this.sequences.create.calls.mostRecent().args[0]; }
}
