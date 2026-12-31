// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { Animation, AnimationService, AnimationVideo } from '../../core/services/animation.service';
import { FFmpegStatusService } from '../../core/services/ffmpeg-status.service';
import { AnimationVideosComponent } from './animation-videos.component';

function video(id: number, status: string): AnimationVideo {
  const settings = { preset: 'web_h264', container: 'mp4', codec: 'libx264', crf: 23, framerate: 24 };
  return { id, status, settings, error: '', download_url: null } as Partial<AnimationVideo> as AnimationVideo;
}

describe('The focus in the list of videos (#869)', () => {
  let fixture: ComponentFixture<AnimationVideosComponent>;
  let page: HTMLElement;
  let videos: AnimationVideo[];

  function open(...list: AnimationVideo[]): void {
    videos = list;
    const service = {
      pollVideos: () => of(videos),
      retryVideo: (id: number) => { videos = videos.map(v => v.id === id ? video(id, 'ASSEMBLING') : v); return of(null); },
      deleteVideo: (id: number) => { videos = videos.filter(v => v.id !== id); return of(undefined); },
    };
    TestBed.configureTestingModule({
      providers: [
        { provide: AnimationService, useValue: service },
        { provide: MatDialog, useValue: { open: () => ({ afterClosed: () => of(true) }) } },
        { provide: FFmpegStatusService, useValue: { videoAssemblyReady: () => true, loading: () => false, load: () => of(null) } },
      ],
    });
    fixture = TestBed.createComponent(AnimationVideosComponent);
    page = fixture.nativeElement;
    document.body.append(page);
    fixture.componentRef.setInput('animation', { id: 7, status: 'DONE', videos } as Partial<Animation> as Animation);
    fixture.detectChanges();
  }
  function press(selector: string, index = 0): void {
    const button = page.querySelectorAll<HTMLButtonElement>(selector)[index];
    button.focus();
    button.click();
    fixture.detectChanges();
    TestBed.tick();
  }
  const line = (index: number): Element => page.querySelectorAll('.video-line')[index];

  it('Retry: it goes to the line of the video that is built again', () => {
    open(video(1, 'DONE'), video(2, 'ERROR'));
    press('.retry-video');
    expect(document.activeElement).toBe(line(1));
  });

  it('Delete: to the video that takes its place, after the last one to the one before, then to the heading', () => {
    open(video(1, 'DONE'), video(2, 'DONE'), video(3, 'DONE'));
    press('.delete-video', 1);
    expect(document.activeElement).toBe(line(1));
    press('.delete-video', 1);
    expect(document.activeElement).toBe(line(0));
    press('.delete-video');
    expect(document.activeElement).toBe(page.querySelector('h3'));
  });

  it('the form takes the focus when it opens and gives it back', () => {
    open(video(1, 'DONE'));
    press('.make-video');
    expect(page.querySelector('.make-form')!.contains(document.activeElement)).toBeTrue();
    press('.cancel-video');
    expect(document.activeElement).toBe(page.querySelector('.make-video'));
  });
});
