// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { HttpErrorResponse } from '@angular/common/http';
import { WritableSignal, signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { Subject, of, throwError } from 'rxjs';
import { AnimationVideosComponent } from './animation-videos.component';
import { Animation, AnimationService, AnimationVideo } from '../../core/services/animation.service';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';

const WEB = { preset: 'web_h264', container: 'mp4', codec: 'libx264', crf: 23, framerate: 24 };

function video(overrides: Partial<AnimationVideo> = {}): AnimationVideo {
  return {
    id: 1, animation: 7, settings: WEB, status: 'DONE', error: '',
    file: 'data:video/mp4;base64,', created_at: '2025-06-01T00:00:00Z',
    completed_at: null, download_url: '/api/animation-videos/1/download/', ...overrides,
  };
}

function animation(videos: AnimationVideo[], status = 'DONE', format = 'PNG'): Animation {
  return {
    id: 7, name: 'Walk', status, videos,
    render_settings: { 'render.image_settings.file_format': format },
  } as Partial<Animation> as Animation;
}

describe('AnimationVideosComponent (VO-VID-11)', () => {
  let service: jasmine.SpyObj<AnimationService>;
  let snackBar: jasmine.SpyObj<MatSnackBar>;
  let confirm: boolean;
  let ready: WritableSignal<boolean>;
  let fixture: ComponentFixture<AnimationVideosComponent>;

  function render(anim: Animation, polled: AnimationVideo[] | Subject<AnimationVideo[]> = anim.videos): HTMLElement {
    service.pollVideos.and.returnValue(polled instanceof Subject ? polled : of(polled));
    fixture = TestBed.createComponent(AnimationVideosComponent);
    fixture.componentRef.setInput('animation', anim);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  const lines = (el: HTMLElement) => Array.from(el.querySelectorAll<HTMLElement>('.video-line'));
  const button = (el: HTMLElement, cls: string) => el.querySelector<HTMLButtonElement>(`button.${cls}`);

  beforeEach(() => configure());

  function configure(): void {
    service = jasmine.createSpyObj<AnimationService>(
      'AnimationService', ['pollVideos', 'createVideo', 'retryVideo', 'deleteVideo']);
    snackBar = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
    confirm = true;
    ready = signal(true);
    TestBed.configureTestingModule({
      imports: [AnimationVideosComponent, NoopAnimationsModule],
      providers: [
        { provide: AnimationService, useValue: service },
        { provide: MatSnackBar, useValue: snackBar },
        { provide: MatDialog, useValue: { open: () => ({ afterClosed: () => of(confirm) }) } },
        { provide: FFmpegStatusService, useValue: {
          videoAssemblyReady: ready, loading: signal(false),
          untilReady: () => of({ video_assembly_ready: true }),
        } },
      ],
    });
  }

  it('shows one line per video with container, codec, rate text and status', () => {
    const el = render(animation([
      video(), video({ id: 2, status: 'ASSEMBLING', settings: { ...WEB, framerate: [24000, 1001] } }),
      video({ id: 3, status: 'ERROR', error: 'boom', download_url: null }),
    ]));
    const texts = lines(el).map(l => l.textContent ?? '');
    expect(texts.length).toBe(3);
    expect(texts[0]).toContain('mp4 (libx264) 24 fps');
    expect(texts[0]).toContain('ready');
    expect(texts[1]).toContain('23.976 fps');
    expect(texts[1]).toContain('being made');
    expect(service.pollVideos).toHaveBeenCalledWith(7);
  });

  it('DONE: Play shows the player on the media URL; Download is a plain link', () => {
    const el = render(animation([video()]));
    const download = el.querySelector<HTMLAnchorElement>('a.download-video');
    expect(download?.getAttribute('href')).toBe('/api/animation-videos/1/download/');
    expect(download?.hasAttribute('download')).toBeTrue();
    expect(el.querySelector('app-animation-video-player')).toBeNull();
    button(el, 'play-video')!.click();
    fixture.detectChanges();
    const source = el.querySelector('app-animation-video-player source');
    expect(source?.getAttribute('src')).toBe('data:video/mp4;base64,');
    expect(source?.getAttribute('type')).toBe('video/mp4');
  });

  it('ASSEMBLING: a spinner, no Play, Retry or Delete', () => {
    const line = lines(render(animation([video({ status: 'ASSEMBLING', download_url: null })])))[0];
    expect(line.querySelector('mat-spinner')).not.toBeNull();
    for (const cls of ['play-video', 'retry-video', 'delete-video']) expect(button(line, cls)).toBeNull();
  });

  it('ERROR: the first 200 characters of the error and Retry, which retries that video', () => {
    service.retryVideo.and.returnValue(of(video({ id: 3, status: 'ASSEMBLING' })));
    const el = render(animation([video({ id: 3, status: 'ERROR', error: 'e'.repeat(250), download_url: null })]));
    expect(el.querySelector('.video-error')?.textContent?.trim()).toBe(`${'e'.repeat(200)}...`);
    expect(el.querySelector('a.download-video')).toBeNull();
    button(el, 'retry-video')!.click();
    expect(service.retryVideo).toHaveBeenCalledWith(3);
    expect(service.pollVideos).toHaveBeenCalledTimes(2);
  });

  it('Delete asks first; only a confirmed delete is sent', () => {
    service.deleteVideo.and.returnValue(of(undefined));
    const el = render(animation([video({ id: 5 })]));
    confirm = false;
    button(el, 'delete-video')!.click();
    expect(service.deleteVideo).not.toHaveBeenCalled();
    confirm = true;
    button(el, 'delete-video')!.click();
    expect(service.deleteVideo).toHaveBeenCalledWith(5);
  });

  it('"Make another video" only when the animation is DONE', () => {
    expect(button(render(animation([], 'RENDERING')), 'make-video')).toBeNull();
  });

  it('"Make another video" shows on a DONE animation, also with no video yet', () => {
    expect(button(render(animation([])), 'make-video')).not.toBeNull();
  });

  it('"Make another video" posts the chosen settings', () => {
    service.createVideo.and.returnValue(of(video({ id: 2, status: 'ASSEMBLING' })));
    const el = render(animation([video()]));
    button(el, 'make-video')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-video-output-section')).not.toBeNull();
    fixture.componentInstance.form!.controls.videoFramerate.setValue([30000, 1001]);
    fixture.detectChanges();
    button(el, 'create-video')!.click();
    expect(service.createVideo).toHaveBeenCalledOnceWith(7, {
      preset: 'web_h264', container: 'mp4', codec: 'libx264', framerate: [30000, 1001], crf: 23,
    });
    fixture.detectChanges();
    expect(el.querySelector('app-video-output-section')).toBeNull();
  });

  it('a refused request shows the server\'s error text', () => {
    const busy = 'A video of this animation is still being built.';
    service.createVideo.and.returnValue(throwError(() => new HttpErrorResponse({ status: 409, error: { error: busy } })));
    const el = render(animation([video()]));
    button(el, 'make-video')!.click();
    fixture.detectChanges();
    button(el, 'create-video')!.click();
    expect(snackBar.open).toHaveBeenCalledWith(busy, 'Dismiss', jasmine.any(Object));
    expect(fixture.componentInstance.creating).toBeFalse();
  });

  it('prefills from the last video; a rate the list lacks becomes the nearest listed rate', async () => {
    const el = render(animation([video(), video({ id: 2, settings: { ...WEB, framerate: 37 } })]));
    button(el, 'make-video')!.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(fixture.componentInstance.form!.controls.videoFramerate.value).toBe(30);
    const shown = Array.from(el.querySelectorAll('.mat-mdc-select-value')).map(v => v.textContent?.trim());
    expect(shown).toContain('30');
  });

  function openForm(anim: Animation): HTMLElement {
    const el = render(anim);
    button(el, 'make-video')!.click();
    fixture.detectChanges();
    return el;
  }

  it('Create is disabled while FFmpeg is not ready, and enabled once it is (no NG0100)', () => {
    ready.set(false);
    const el = openForm(animation([video()]));
    expect(button(el, 'create-video')!.disabled).toBeTrue();
    ready.set(true);
    fixture.detectChanges();
    expect(button(el, 'create-video')!.disabled).toBeFalse();
  });

  it('Create is disabled for HDR output', () => {
    const el = openForm(animation([], 'DONE', 'OPEN_EXR'));
    expect(button(el, 'create-video')!.disabled).toBeTrue();
  });

  it('says when the last video rate is not in the list; no hint for a listed rate', () => {
    let el = openForm(animation([video({ settings: { ...WEB, framerate: 37 } })]));
    expect(el.querySelector('.rate-hint')?.textContent?.trim())
      .toBe("The last video's 37 fps is not in the list; 30 is chosen.");
    TestBed.resetTestingModule();
    configure();
    el = openForm(animation([video({ settings: { ...WEB, framerate: [24000, 1001] } })]));
    expect(el.querySelector('.rate-hint')).toBeNull();
  });

  it('polls while a video builds, stops when nothing builds, and unsubscribes on destroy', () => {
    const polled = new Subject<AnimationVideo[]>();
    render(animation([video({ status: 'ASSEMBLING' })]), polled);
    polled.next([video({ status: 'ASSEMBLING' })]);
    expect(polled.observed).toBeTrue();
    polled.next([video()]);
    expect(polled.observed).toBeFalse();

    const again = new Subject<AnimationVideo[]>();
    service.pollVideos.and.returnValue(again);
    fixture.componentInstance.refresh();
    again.next([video({ status: 'ASSEMBLING' })]);
    fixture.destroy();
    expect(again.observed).toBeFalse();
  });

  it('Retry shows that its request runs, and is sent once', () => {
    const answer = new Subject<AnimationVideo>();
    service.retryVideo.and.returnValue(answer);
    const el = render(animation([video({ id: 3, status: 'ERROR', error: 'x', download_url: null })]));
    button(el, 'retry-video')!.click();
    button(el, 'retry-video')!.click();
    fixture.detectChanges();
    expect(button(el, 'retry-video')!.getAttribute('aria-disabled')).toBe('true');
    expect(service.retryVideo).toHaveBeenCalledTimes(1);
    answer.error(new Error('fail'));
    fixture.detectChanges();
    expect(button(el, 'retry-video')!.getAttribute('aria-disabled')).toBe('false');
  });
});
