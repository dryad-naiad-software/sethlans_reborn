// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import {
  generateOutputFilePattern,
  buildOutputSettings,
  parseTilingConfig,
  parseRenderSettings,
  RENDER_ENGINES,
  RENDER_DEVICES,
  TILING_OPTIONS,
  ANIMATION_TILING_OPTIONS,
  OUTPUT_FORMATS,
  VIDEO_FRAMERATES,
  framerateText,
  sameFramerate,
} from './render-payload.util';

describe('video frame rates (VO-RATE-5)', () => {
  it('offers the original list, NTSC rates as their exact pairs, in order', () => {
    expect(VIDEO_FRAMERATES.map(r => r.label)).toEqual(
      ['15', '23.976', '24', '25', '29.97', '30', '48', '50', '59.94', '60', '120']);
    expect(VIDEO_FRAMERATES.filter(r => Array.isArray(r.value)).map(r => r.value))
      .toEqual([[24000, 1001], [30000, 1001], [60000, 1001]]);
  });

  it('shows a rate as text and compares pairs by value', () => {
    expect([24, [24000, 1001], [30000, 1001], [60000, 1001]].map(
      r => framerateText(r as number | [number, number]))).toEqual(['24', '23.976', '29.97', '59.94']);
    expect(sameFramerate([30000, 1001], [30000, 1001])).toBeTrue();
    expect(sameFramerate([30000, 1001], 30)).toBeFalse();
  });
});

describe('render-payload.util', () => {

  describe('generateOutputFilePattern', () => {
    it('should convert a simple name to a slug pattern', () => {
      expect(generateOutputFilePattern('My Render'))
        .toBe('//render/my_render_####.png');
    });

    it('should handle names with multiple spaces', () => {
      expect(generateOutputFilePattern('A  Long   Name'))
        .toBe('//render/a_long_name_####.png');
    });

    it('should handle names with special characters', () => {
      expect(generateOutputFilePattern('Test @#$ Render!'))
        .toBe('//render/test_render_####.png');
    });

    it('should handle names with leading/trailing special chars', () => {
      expect(generateOutputFilePattern('---hello---'))
        .toBe('//render/hello_####.png');
    });

    it('should handle single word names', () => {
      expect(generateOutputFilePattern('render'))
        .toBe('//render/render_####.png');
    });

    it('should handle names with numbers', () => {
      expect(generateOutputFilePattern('Scene 42 Final'))
        .toBe('//render/scene_42_final_####.png');
    });

    it('should return pattern with empty slug for empty string', () => {
      expect(generateOutputFilePattern('')).toBe('//render/_####.png');
    });

    it('should handle uppercase conversion', () => {
      expect(generateOutputFilePattern('MY RENDER'))
        .toBe('//render/my_render_####.png');
    });
  });

  describe('buildOutputSettings', () => {
    it('should give only the file format for PNG', () => {
      expect(buildOutputSettings()).toEqual({ 'render.image_settings.file_format': 'PNG' });
    });

    it('should include jpeg quality when format is JPEG', () => {
      expect(buildOutputSettings('JPEG', 85)).toEqual({
        'render.image_settings.file_format': 'JPEG',
        'render.image_settings.quality': 85,
      });
    });

    it('should include color_depth for OPEN_EXR format', () => {
      const result = buildOutputSettings('OPEN_EXR', 90, '32');
      expect(result['render.image_settings.color_depth']).toBe('32');
      expect(result['render.image_settings.file_format']).toBe('OPEN_EXR');
      expect(result['render.image_settings.quality']).toBeUndefined();
    });

    it('should not include samples or resolution keys', () => {
      const keys = Object.keys(buildOutputSettings('PNG'));
      expect(keys.some(k => k.includes('samples') || k.includes('resolution'))).toBeFalse();
    });
  });

  /** Blender scenes SC-FM-3: a re-render reads back only the keys the job sent. */
  describe('parseRenderSettings', () => {
    it('reads Eevee samples and the percentage, and leaves unsent keys undefined', () => {
      expect(parseRenderSettings({ 'eevee.taa_render_samples': 32, 'render.resolution_percentage': 50 })).toEqual({
        samples: 32, resolutionX: undefined, resolutionY: undefined, resolutionPercentage: 50,
      });
    });
  });

  describe('parseTilingConfig', () => {
    it('should parse 2x2', () => {
      expect(parseTilingConfig('2x2'))
        .toEqual({ tile_count_x: 2, tile_count_y: 2 });
    });

    it('should parse 3x3', () => {
      expect(parseTilingConfig('3x3'))
        .toEqual({ tile_count_x: 3, tile_count_y: 3 });
    });

    it('should parse 4x4', () => {
      expect(parseTilingConfig('4x4'))
        .toEqual({ tile_count_x: 4, tile_count_y: 4 });
    });

    it('should parse 5x5', () => {
      expect(parseTilingConfig('5x5'))
        .toEqual({ tile_count_x: 5, tile_count_y: 5 });
    });

    it('should default to 2x2 for invalid input', () => {
      expect(parseTilingConfig('invalid'))
        .toEqual({ tile_count_x: 2, tile_count_y: 2 });
    });

    it('should default to 2x2 for empty string', () => {
      expect(parseTilingConfig(''))
        .toEqual({ tile_count_x: 2, tile_count_y: 2 });
    });
  });

  describe('constant arrays', () => {
    it('should have three render engines', () => {
      expect(RENDER_ENGINES.length).toBe(3);
      expect(RENDER_ENGINES.map(e => e.value))
        .toEqual(['CYCLES', 'BLENDER_EEVEE_NEXT', 'WORKBENCH']);
    });

    it('should have three render devices', () => {
      expect(RENDER_DEVICES.length).toBe(3);
      expect(RENDER_DEVICES.map(d => d.value))
        .toEqual(['CPU', 'GPU', 'ANY']);
    });

    it('should have tiling options without NONE', () => {
      expect(TILING_OPTIONS.map(t => t.value))
        .toEqual(['2x2', '3x3', '4x4', '5x5']);
    });

    it('should have animation tiling options with NONE first', () => {
      expect(ANIMATION_TILING_OPTIONS[0].value).toBe('NONE');
      expect(ANIMATION_TILING_OPTIONS.length).toBe(5);
    });

    it('should have 8 output formats', () => {
      expect(OUTPUT_FORMATS.length).toBe(8);
      expect(OUTPUT_FORMATS.map(f => f.value)).toEqual([
        'PNG', 'JPEG', 'OPEN_EXR', 'OPEN_EXR_MULTILAYER',
        'TIFF', 'BMP', 'HDR', 'TARGA',
      ]);
    });
  });
});
