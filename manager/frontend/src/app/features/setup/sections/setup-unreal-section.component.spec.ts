// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { cardsOn, switchCard, switchProcessor } from '../card-choice';
import { setupCard, setupForm } from '../setup.fixtures';
import { SetupForm, SetupWorker } from '../setup.types';
import { SetupUnrealSectionComponent } from './setup-unreal-section.component';

describe('SetupUnrealSectionComponent (#882)', () => {
  let fixture: ComponentFixture<SetupUnrealSectionComponent>;
  let form: SetupForm;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SetupUnrealSectionComponent, NoopAnimationsModule],
    }).compileComponents();
    fixture = TestBed.createComponent(SetupUnrealSectionComponent);
    form = setupForm();
    form.cards = [setupCard()];
  });

  function render(worker: Partial<SetupWorker>, details = false): void {
    Object.assign(form.worker, worker);
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('details', details);
    fixture.detectChanges();
  }

  const row = (name: string): HTMLButtonElement | null => fixture.nativeElement.querySelector(`.${name} button`);
  const note = (): string => fixture.nativeElement.querySelector('.unreal-needs-card')?.textContent ?? '';
  function flip(name: string): void {
    row(name)!.click();
    fixture.detectChanges();
  }

  const both = { compute: 'cpu_gpu', cards: ['gpu0'], unreal_enabled: true } as const;
  const unrealOnly = { compute: 'cpu', cards: ['gpu0'], unreal_enabled: true } as const;

  it('offers the choice about Blender in the steps only when it is not the usual one', () => {
    render({ ...both, cards: ['gpu0'] });
    expect(row('blender-cards')).toBeNull();
    render({}, true);
    expect(row('blender-cards')!.getAttribute('aria-checked')).toBe('true');
    form.worker.unreal_enabled = false;
    fixture.detectChanges();
    expect(row('blender-cards')).toBeNull();
  });

  it('switches Blender off the cards and on again, and stays in sight', () => {
    render({ ...unrealOnly, cards: ['gpu0'] });
    expect(row('blender-cards')!.getAttribute('aria-checked')).toBe('false');
    flip('blender-cards');
    expect(form.worker).toEqual(jasmine.objectContaining({ compute: 'cpu_gpu', cards: ['gpu0'] }));
    switchProcessor(form, false);
    switchProcessor(form, true);
    expect(form.worker.compute).toBe('cpu_gpu');
    flip('blender-cards');
    expect(form.worker).toEqual(jasmine.objectContaining({ compute: 'cpu', cards: ['gpu0'] }));
  });

  it('cannot leave Blender with nothing: the choice is fixed while the processor is off', () => {
    render({ ...both, compute: 'gpu', cards: ['gpu0'] }, true);
    expect(row('blender-cards')!.disabled).toBeTrue();
    expect(row('blender-cards')!.getAttribute('aria-checked')).toBe('true');
  });

  it('switches cards that were for Unreal only off with it, and starts again as usual', () => {
    render({ ...unrealOnly, cards: ['gpu0'] });
    flip('unreal');
    expect(form.worker).toEqual(jasmine.objectContaining({ compute: 'cpu', cards: [], unreal_enabled: false }));
    flip('unreal');
    switchCard(form, 'gpu0', true);
    expect(form.worker.compute).toBe('cpu_gpu');
    flip('unreal');
    expect(form.worker).toEqual(jasmine.objectContaining({ compute: 'cpu_gpu', cards: ['gpu0'] }));
  });

  it('does not switch on a card that was shown off', () => {
    render({ compute: 'cpu', cards: ['gpu0'], unreal_enabled: false });
    flip('unreal');
    expect(cardsOn(form)).toEqual([]);
  });

  it('leaves cards alone that environment variables choose', () => {
    render({ ...unrealOnly, cards: ['gpu0'], compute_env_override: true });
    flip('unreal');
    expect(form.worker.cards).toEqual(['gpu0']);
  });

  it('says that Unreal work needs a card, unless environment variables choose', () => {
    render({});
    expect(note()).toBe('');
    flip('unreal');
    expect(note()).toBe('Unreal Engine work needs a graphics card. Switch one on above.');
    form.cards = [];
    fixture.detectChanges();
    expect(note()).toBe('Unreal Engine work needs a graphics card, and none was found.');
    form.worker.compute_env_override = true;
    fixture.detectChanges();
    expect(note()).toBe('');
  });
});
