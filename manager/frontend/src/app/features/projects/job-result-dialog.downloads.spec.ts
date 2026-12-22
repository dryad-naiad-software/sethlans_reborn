// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { of } from 'rxjs';
import { JobResultDialogComponent } from './job-result-dialog.component';
import { AnimationFramesSectionComponent } from './animation-frames-section.component';
import { JobService } from '../../core/services/job.service';
import { Animation, AnimationVideo } from '../../core/services/animation.service';
import { AuthService } from '../../core/services/auth.service';
import { AuthStub } from '../../core/services/auth.fixtures';

function makeAnimation(overrides: Partial<Animation> = {}): Animation {
  return {
    id: 10, name: 'Walk Cycle', status: 'DONE', priority: 1, progress: '0/0',
    total_frames: 0, completed_frames: 0,
    project: 'proj-uuid', project_details: null as any, asset: null as any,
    output_file_pattern: '//render/walk_####.png',
    start_frame: 1, end_frame: 1, frame_step: 1, blender_version: null,
    effective_blender_version: { series: '4.2', resolved_version: '4.2.1' },
    render_engine: 'CYCLES', render_device: 'ANY', cycles_feature_set: 'SUPPORTED',
    render_settings: {}, tiling_config: '2x2',
    submitted_at: '2025-06-01T00:00:00Z', completed_at: null,
    total_render_time_seconds: 0, thumbnail: null, frames: [],
    videos: [],
    ...overrides,
  };
}

function makeVideo(overrides: Partial<AnimationVideo> = {}): AnimationVideo {
  return {
    id: 3, animation: 10, status: 'DONE', error: '',
    settings: { preset: 'web_h264', container: 'mp4', codec: 'libx264', crf: 23, framerate: 24 },
    file: 'data:video/mp4;base64,', created_at: '2025-06-01T00:00:00Z', completed_at: null,
    download_url: '/api/animation-videos/3/download/',
    ...overrides,
  };
}

function link(root: HTMLElement, cls: string): HTMLAnchorElement | null {
  return root.querySelector(`a.${cls}`);
}

/** The frames zip and the video are plain links, never blob fetches (VO-ZIP-5). */
describe('Animation downloads as plain links', () => {
  let httpMock: HttpTestingController;

  function configure(anim: Animation): void {
    TestBed.configureTestingModule({
      imports: [NoopAnimationsModule],
      providers: [
        { provide: AuthService, useValue: new AuthStub() },
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MAT_DIALOG_DATA, useValue: { type: 'animation', animation: anim } },
        { provide: MatDialogRef, useValue: jasmine.createSpyObj('MatDialogRef', ['close']) },
        { provide: JobService, useValue: { list: () => of([]) } },
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
  }

  afterEach(() => httpMock.verify());

  /** Render the dialog; its videos list fetches once and stops (nothing builds). */
  function renderDialog(anim: Animation): HTMLElement {
    configure(anim);
    const fixture = TestBed.createComponent(JobResultDialogComponent);
    fixture.detectChanges();
    httpMock.expectOne('/api/animation-videos/?animation=10').flush(anim.videos);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('dialog: a DONE video and the frames are <a download> links to the API', () => {
    const el = renderDialog(makeAnimation({ videos: [makeVideo()] }));
    const video = link(el, 'download-video');
    const frames = link(el, 'download-frames');
    expect(video?.getAttribute('href')).toBe('/api/animation-videos/3/download/');
    expect(video?.hasAttribute('download')).toBeTrue();
    expect(frames?.getAttribute('href')).toBe('/api/animations/10/download/');
    expect(frames?.hasAttribute('download')).toBeTrue();
    frames!.addEventListener('click', e => e.preventDefault());
    frames!.click();
    httpMock.expectNone(() => true);
  });

  it('dialog: no video link until the video is DONE', () => {
    const el = renderDialog(makeAnimation({ videos: [makeVideo({ status: 'ERROR', download_url: null })] }));
    expect(link(el, 'download-video')).toBeNull();
    expect(link(el, 'download-frames')).not.toBeNull();
  });

  it('dialog: an NTSC video rate shows as text, 23.976 fps (VO-RATE-5)', () => {
    const settings = { preset: 'web_h264', container: 'mp4', codec: 'libx264', crf: 23, framerate: [24000, 1001] as const };
    const el = renderDialog(makeAnimation({ videos: [makeVideo({ settings })] }));
    expect(el.textContent).toContain('mp4 (libx264) 23.976 fps');
  });

  it('frames section: Download All (ZIP) is an <a download> link to the API', () => {
    const anim = makeAnimation({ id: 42 });
    configure(anim);
    const fixture = TestBed.createComponent(AnimationFramesSectionComponent);
    fixture.componentRef.setInput('animation', anim);
    fixture.detectChanges();
    const frames = link(fixture.nativeElement, 'download-frames');
    expect(frames?.getAttribute('href')).toBe('/api/animations/42/download/');
    expect(frames?.hasAttribute('download')).toBeTrue();
  });
});
