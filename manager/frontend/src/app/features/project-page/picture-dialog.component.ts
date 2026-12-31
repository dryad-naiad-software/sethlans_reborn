// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule } from '@angular/material/dialog';
import { ImagePreviewComponent } from '../projects/image-preview.component';

export interface PictureDialogData {
  /** "Final animation, frame 154". */
  title: string;
  image: string;
  thumbnail: string | null;
}

const FORMATS: Record<string, string> = {
  exr: 'OPEN_EXR', tif: 'TIFF', tiff: 'TIFF', hdr: 'HDR', tga: 'TARGA', jpg: 'JPEG', jpeg: 'JPEG', bmp: 'BMP', png: 'PNG',
};

/** Blender's name of the format of an image file, by its extension. */
export function formatOf(url: string): string {
  const extension = /\.([a-z]+)$/i.exec(url.split(/[?#]/)[0])?.[1].toLowerCase() ?? '';
  return FORMATS[extension] ?? (extension.toUpperCase() || 'PNG');
}

/** One picture of a render in full size. */
@Component({
  selector: 'app-picture-dialog',
  standalone: true,
  imports: [MatButtonModule, MatDialogModule, ImagePreviewComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.title }}</h2>
    <mat-dialog-content>
      <app-image-preview [src]="data.image" [alt]="data.title" [format]="format" [thumbnailSrc]="data.thumbnail" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button mat-dialog-close type="button">Close</button>
      <a mat-stroked-button class="download" [href]="data.image" download>Download picture</a>
    </mat-dialog-actions>
  `,
  styles: [`app-image-preview { min-width: min(60vw, 480px); text-align: center; }`],
})
export class PictureDialogComponent {
  protected readonly data = inject<PictureDialogData>(MAT_DIALOG_DATA);
  protected readonly format = formatOf(this.data.image);
}
