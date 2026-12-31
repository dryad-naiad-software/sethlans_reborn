// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, Params, Router, convertToParamMap, provideRouter } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { BehaviorSubject, Subject, map } from 'rxjs';
import { AuthService, UserInfo } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub } from '../../core/services/auth.fixtures';
import { ProjectRender } from '../../core/services/project-renders.service';
import { ProjectDetail } from '../../core/services/project.service';
import { projectRow } from '../../shared/project-card/project-card.fixtures';
import { FakeApi } from '../project-page/fake-api.fixtures';
import { ProjectDetailComponent } from './project-detail.component';

export const BLENDER_45 = {
  id: 1, major: 4, minor: 5, series: '4.5', resolved_version: '4.5.3', is_default: true, added_at: '', last_patch_check: null,
};
export const UNREAL: Partial<ProjectDetail> = { renderer: 'UNREAL', blender_version: null, blender_version_details: null, engine_build: '5.8.4-58902052' };

/** The project page over a made-up server; its answers can be changed between two refreshes. */
export class ProjectPage {
  readonly api = new FakeApi({ 'animation-videos/': [] });
  readonly query = new BehaviorSubject<Params>({});
  fixture!: ComponentFixture<ProjectDetailComponent>;
  dialog!: jasmine.Spy;
  /** What the open dialog is closed with. */
  readonly closed = new Subject<unknown>();
  navigate!: jasmine.Spy;

  constructor(renders: ProjectRender[], assets: unknown[], project: Partial<ProjectDetail> = {}, user: UserInfo = ADMIN_USER, query: Params = {}) {
    this.query.next(query);
    this.api.answers['projects/p1/'] = projectRow('Lighthouse', null, { id: 'p1', blender_version_details: BLENDER_45, ...project });
    this.api.answers['assets/'] = assets;
    this.renders(renders);
    TestBed.configureTestingModule({
      imports: [ProjectDetailComponent],
      providers: [
        provideRouter([]), this.api.provide(), { provide: AuthService, useValue: new AuthStub(user) },
        { provide: ActivatedRoute, useValue: {
          paramMap: new BehaviorSubject(convertToParamMap({ id: 'p1' })), queryParamMap: this.query.pipe(map(convertToParamMap)),
        } },
      ],
    });
    this.dialog = spyOn(TestBed.inject(MatDialog), 'open').and.returnValue({ afterClosed: () => this.closed } as never);
    this.navigate = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    this.fixture = TestBed.createComponent(ProjectDetailComponent);
    document.body.append(this.element);
    this.settle();
  }

  get element(): HTMLElement { return this.fixture.nativeElement; }

  renders(results: ProjectRender[]): void {
    this.api.answers['projects/p1/renders/'] = { count: results.length, results };
    for (const { kind, id, done, total } of results) {
      this.api.answers[`projects/p1/renders/${kind}/${id}/pictures/`] = { total, done, pictures: [] };
    }
  }

  /** Lets answers that change signals reach the page. */
  settle(): void {
    for (let i = 0; i < 3; i++) {
      this.fixture.detectChanges();
      TestBed.tick();
    }
  }

  refresh(): void {
    (this.fixture.componentInstance as unknown as { store: { refresh(): void } }).store.refresh();
    this.settle();
  }

  find<T extends HTMLElement = HTMLElement>(selector: string): T | null { return this.element.querySelector<T>(selector); }
  text(selector: string): string { return (this.find(selector)?.textContent ?? '').replace(/\s+/g, ' ').trim(); }

  click(selector: string): void {
    (this.find(selector) ?? document.querySelector<HTMLElement>(`.mat-mdc-menu-panel ${selector}`))!.click();
    this.settle();
  }

  /** The entries of the menu that opens with this button. */
  menu(selector: string): string[] {
    this.click(selector);
    return Array.from(document.querySelectorAll('.mat-mdc-menu-item')).map(item => item.textContent!.trim());
  }
}
