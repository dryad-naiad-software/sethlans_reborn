// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

type Rgb = readonly number[];

/** The colour a token really gives an element, from the style sheet the app ships. */
function tokenColour(host: HTMLElement, token: string): Rgb {
  host.style.color = `var(${token})`;
  return (getComputedStyle(host).color.match(/[\d.]+/g) ?? []).map(Number);
}

/** Relative luminance and contrast ratio as WCAG 2 defines them. */
function luminance(colour: Rgb): number {
  const [r, g, b] = colour.slice(0, 3).map(part => {
    const c = part / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(one: Rgb, other: Rgb): number {
  const [low, high] = [luminance(one), luminance(other)].sort((a, b) => a - b);
  return (high + 0.05) / (low + 0.05);
}

describe('colour tokens (#856)', () => {
  let host: HTMLElement;

  beforeEach(() => { host = document.body.appendChild(document.createElement('div')); });
  afterEach(() => host.remove());

  (['light', 'dark'] as const).forEach(mode => {
    it(`text and status colours are readable on every surface in ${mode} mode`, () => {
      host.style.colorScheme = mode;
      for (const surface of ['--page', '--card', '--track']) {
        const behind = tokenColour(host, surface);
        for (const token of ['--ink', '--dim', '--go', '--run', '--hold', '--bad']) {
          expect(contrast(tokenColour(host, token), behind)).withContext(`${token} on ${surface}`)
            .toBeGreaterThanOrEqual(4.5);
        }
      }
    });
  });

  it('light and dark mode differ, and the menu is dark enough for its text in both', () => {
    const page = (['light', 'dark'] as const).map(mode => {
      host.style.colorScheme = mode;
      const bar = tokenColour(host, '--bar');
      host.style.colorScheme = 'dark';
      for (const token of ['--ink', '--dim']) {
        expect(contrast(tokenColour(host, token), bar)).withContext(`${token} in ${mode}`).toBeGreaterThanOrEqual(4.5);
      }
      host.style.colorScheme = mode;
      return luminance(tokenColour(host, '--page'));
    });
    expect(page[0]).toBeGreaterThan(page[1]);
    expect(contrast(tokenColour(host, '--alert-ink'), tokenColour(host, '--alert'))).toBeGreaterThanOrEqual(4.5);
  });
});
