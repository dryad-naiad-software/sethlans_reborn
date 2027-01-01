// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { setupCard, setupForm } from '../setup.fixtures';
import { ComputeMethod, FieldErrors, SetupCard, SetupForm } from '../setup.types';
import { SetupCardsComponent } from './setup-cards.component';

const NVIDIA = setupCard();
const NVIDIA_2 = setupCard({ address: 'gpu1', key: 'pci:0000:02:00.0', pci: '02:00.0', name: 'GeForce RTX 3080' });
const AMD_SCREEN = setupCard({ address: 'gpu2', name: 'Radeon RX 7900 XTX', brand: 'AMD', screen: true });
const MAIN_SCREEN = setupCard({ address: 'gpu3', name: 'GeForce RTX 4070', screen: true, primary_screen: true });
const PROCESSOR = 'Processor (CPU)';

describe('SetupCardsComponent', () => {
  let fixture: ComponentFixture<SetupCardsComponent>;
  let form: SetupForm;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SetupCardsComponent, NoopAnimationsModule],
    }).compileComponents();
    fixture = TestBed.createComponent(SetupCardsComponent);
    form = setupForm();
  });

  function render(cards: SetupCard[], errors: FieldErrors = {}, details = false): void {
    form.cards = cards;
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('errors', errors);
    fixture.componentRef.setInput('details', details);
    fixture.detectChanges();
  }

  const texts = (selector: string): string[] => Array.from(fixture.nativeElement.querySelectorAll(selector))
    .map(node => (node as HTMLElement).textContent!.trim().replace(/\s+/g, ' '));
  const warnings = () => texts('.setup-warning');
  const hasWays = () => fixture.nativeElement.querySelector('.together') !== null;

  function toggle(name: string): HTMLButtonElement {
    const rows: HTMLElement[] = Array.from(fixture.nativeElement.querySelectorAll('mat-slide-toggle'));
    return rows.find(row => row.textContent!.includes(name))!.querySelector('button')!;
  }

  function flip(name: string): void {
    toggle(name).click();
    fixture.detectChanges();
  }

  const isOn = (name: string) => toggle(name).getAttribute('aria-checked') === 'true';

  /** Owner rule: no card renders until somebody chose it. */
  it('has only the processor on in a fresh form', () => {
    render([NVIDIA, NVIDIA_2]);
    expect([isOn(NVIDIA.name), isOn(NVIDIA_2.name), isOn(PROCESSOR)]).toEqual([false, false, true]);
    expect(hasWays()).toBeFalse();
  });

  /** #882: no card is switched on by itself, so the page says that one is there. */
  const hints: { why: string; cards: SetupCard[]; edit?: () => void; hint: string[] }[] = [
    { why: 'one card', cards: [NVIDIA], hint: ['GeForce RTX 4090 was found but is off. A graphics card usually renders much faster than the processor.'] },
    { why: 'two cards', cards: [NVIDIA, NVIDIA_2],
      hint: ['2 graphics cards were found but are off. A graphics card usually renders much faster than the processor.'] },
    { why: 'no card', cards: [], hint: [] },
    { why: 'a card of an unknown brand', cards: [setupCard({ brand: null })], hint: [] },
    { why: 'a card chosen earlier, processor only now', cards: [NVIDIA], edit: () => { form.worker.cards = ['gpu0']; }, hint: [] },
    { why: 'environment variables that choose', cards: [NVIDIA],
      edit: () => { form.worker.compute_env_override = true; }, hint: [] },
  ];
  for (const c of hints) {
    it(`#882 hints at cards that are off: ${c.why}`, () => {
      c.edit?.();
      render(c.cards);
      expect(texts('.unused-cards')).toEqual(c.hint);
    });
  }

  it('#882 drops the hint once a card is on', () => {
    render([NVIDIA, NVIDIA_2]);
    flip(NVIDIA.name);
    expect(texts('.unused-cards')).toEqual([]);
  });

  /** #882: the switches are the server's `compute` and ticked cards, in both directions. */
  it('sends compute and cards as the switches stand', () => {
    render([NVIDIA, NVIDIA_2]);
    const sent = () => [form.worker.compute, form.worker.cards] as [ComputeMethod, string[]];
    flip(NVIDIA_2.name);
    expect(sent()).toEqual(['cpu_gpu', ['gpu1']]);
    flip(PROCESSOR);
    expect(sent()).toEqual(['gpu', ['gpu1']]);
    flip(NVIDIA.name);
    expect(sent()).toEqual(['gpu', ['gpu0', 'gpu1']]);
    flip(NVIDIA.name);
    flip(NVIDIA_2.name);
    expect(sent()).toEqual(['gpu', []]);
    flip(PROCESSOR);
    expect(sent()).toEqual(['cpu', []]);
  });

  /** #882: cards ticked beside `cpu` do not render, so they are shown off and are not switched on unseen. */
  it('does not bring back cards that were ticked for the processor only', () => {
    form.worker.cards = ['gpu0'];
    render([NVIDIA, NVIDIA_2]);
    expect(isOn(NVIDIA.name)).toBeFalse();
    flip(NVIDIA_2.name);
    expect(form.worker.cards).toEqual(['gpu1']);
  });

  /** #882: with `cpu`, ticked cards still render Unreal work: a choice of its own, which no other switch may lose. */
  it('keeps cards that are for Unreal only through the other switches', () => {
    Object.assign(form.worker, { compute: 'cpu', cards: ['gpu0'], unreal_enabled: true });
    render([NVIDIA, NVIDIA_2]);
    const sent = () => [form.worker.compute, form.worker.cards] as [ComputeMethod, string[]];
    expect([isOn(NVIDIA.name), isOn(NVIDIA_2.name), isOn(PROCESSOR)]).toEqual([true, false, true]);
    flip(PROCESSOR);
    expect(sent()).toEqual(['gpu', ['gpu0']]);
    flip(PROCESSOR);
    expect(sent()).toEqual(['cpu', ['gpu0']]);
    flip(NVIDIA_2.name);
    expect(sent()).toEqual(['cpu', ['gpu0', 'gpu1']]);
    expect(hasWays()).toBeFalse(); // about Blender only
    flip(NVIDIA_2.name);
    flip(NVIDIA.name);
    flip(NVIDIA.name);
    expect(sent()).toEqual(['cpu', ['gpu0']]);
  });

  /** O1: how several cards work is asked with two or more on, and forgotten below two. */
  it('asks how the cards work only with two or more on', () => {
    render([NVIDIA, NVIDIA_2]);
    flip(NVIDIA.name);
    expect(hasWays()).toBeFalse();
    flip(NVIDIA_2.name);
    const ways: HTMLInputElement[] = Array.from(fixture.nativeElement.querySelectorAll('.together input'));
    expect(ways.map(way => way.checked)).toEqual([true, false]);
    ways[1].click();
    expect(form.worker.combine).toBeTrue();
    flip(NVIDIA.name);
    expect(form.worker.combine).toBeFalse();
    expect(hasWays()).toBeFalse();
  });

  /** O1, O10: a card in use that shows a screen is warned about, main screen first; brands are not mixed. */
  const cases: { why: string; compute: ComputeMethod; cards: SetupCard[]; ticked: string[];
    errors?: FieldErrors; expected: string[] }[] = [
    { why: 'the processor only', compute: 'cpu', cards: [MAIN_SCREEN], ticked: [], expected: [] },
    { why: 'a card that shows a screen', compute: 'gpu', cards: [NVIDIA, MAIN_SCREEN], ticked: ['gpu3'],
      expected: ['GeForce RTX 4070 shows your main screen; the desktop can be slow while it renders.'] },
    { why: 'two brands', compute: 'gpu', cards: [NVIDIA, AMD_SCREEN], ticked: ['gpu0', 'gpu2'],
      expected: ['Radeon RX 7900 XTX shows a screen; the desktop can be slow while it renders.',
        'Cards of different brands cannot render together on one computer.'] },
    { why: 'two brands, and the server said why', compute: 'gpu', cards: [NVIDIA, { ...AMD_SCREEN, screen: false }],
      ticked: ['gpu0', 'gpu2'], errors: { 'worker.cards': ['One brand only.'] }, expected: [] },
  ];
  for (const c of cases) {
    it(`warns about ${c.why}`, () => {
      form.worker.compute = c.compute;
      form.worker.cards = c.ticked;
      render(c.cards, c.errors);
      expect(warnings()).toEqual(c.expected);
    });
  }

  it('#882 tells two cards of the same name apart by their address, and names all in the advanced mode', () => {
    render([NVIDIA, setupCard({ address: 'gpu1', key: NVIDIA_2.key })]);
    expect(texts('.card span span, .card label span')).toContain('PCI 02:00.0');
    render([NVIDIA], {}, true);
    expect(texts('.card label span')).toContain('NVIDIA, PCI 01:00.0');
  });

  it('#893 the note about the screen says which of two equal cards it is', () => {
    form.worker.compute = 'gpu';
    form.worker.cards = ['gpu0', 'gpu1'];
    render([NVIDIA, setupCard({ address: 'gpu1', key: NVIDIA_2.key, screen: true })]);
    expect(warnings()[0]).toContain('GeForce RTX 4090 (PCI 02:00.0) shows a screen');
  });

  /** O1, FR-WZ-4: SETHLANS_COMPUTE_* env vars set the choice, so the page says so and locks it. */
  it('notes and disables the switches under an environment override', () => {
    form.worker.compute_env_override = true;
    form.worker.compute = 'gpu';
    form.worker.cards = ['gpu0', 'gpu1'];
    render([NVIDIA, NVIDIA_2]);
    expect(fixture.nativeElement.textContent).toContain('SETHLANS_COMPUTE_* environment variables');
    expect([NVIDIA.name, NVIDIA_2.name, PROCESSOR].map(name => toggle(name).disabled)).toEqual([true, true, true]);
    expect(fixture.nativeElement.querySelector('.together fieldset').disabled).toBeTrue();
  });

  /**
   * Review B1, owner rule "never trust a saved device list": a saved card this computer lacks
   * keeps its own switch until it is turned off, and does not count as a card in use.
   */
  it('shows a saved card that is not found until it is turned off', () => {
    form.worker.compute_env_override = true;
    form.worker.compute = 'gpu';
    form.worker.cards = ['gpu9', 'gpu0'];
    render([NVIDIA]);
    expect(warnings()).toEqual(['A card chosen earlier was not found on this computer; turn it off to go on.']);
    expect(isOn('gpu9')).toBeTrue();
    expect(toggle('gpu9').disabled).toBeFalse();
    expect(hasWays()).toBeFalse();

    flip('gpu9');
    expect(form.worker.cards).toEqual(['gpu0']);
    expect(fixture.nativeElement.querySelector('.missing-card')).toBeNull();
    expect(warnings()).toEqual([]);
  });
});
