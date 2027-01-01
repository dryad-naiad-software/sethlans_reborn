// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { of } from 'rxjs';
import { ClientKind, ClientToken } from '../../core/services/blender-client.service';
import { ConfirmDialogComponent } from '../../shared/confirm-dialog.component';
import { ConnectedComputersComponent } from './connected-computers.component';
import { TOKENS_URL, clientTokenFixture } from './client-token.fixtures';

/** BA-WEB-4, UP-WEB-2: the computers connected with one client kind, and Revoke. */
describe('ConnectedComputersComponent (BA-WEB-4)', () => {
  let fixture: ComponentFixture<ConnectedComputersComponent>;
  let http: HttpTestingController;
  let dialog: jasmine.SpyObj<MatDialog>;
  let snackBar: jasmine.SpyObj<MatSnackBar>;

  beforeEach(() => {
    dialog = jasmine.createSpyObj<MatDialog>('MatDialog', ['open']);
    snackBar = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [ConnectedComputersComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: MatDialog, useValue: dialog },
        { provide: MatSnackBar, useValue: snackBar },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  /** Renders the table for `kind` and answers its one list request with `rows`. */
  function render(rows: ClientToken[], kind: ClientKind = 'blender'): HTMLElement {
    fixture = TestBed.createComponent(ConnectedComputersComponent);
    fixture.componentRef.setInput('clientKind', kind);
    fixture.detectChanges();
    const req = http.expectOne(TOKENS_URL);
    expect(req.request.method).toBe('GET');
    req.flush(rows);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  const rowTexts = (el: HTMLElement) => Array.from(el.querySelectorAll('tr.computer'))
    .map(tr => ['name', 'user', 'used', 'address'].map(name => {
      const cell = tr.querySelector(`.${name}`)!.cloneNode(true) as HTMLElement;
      cell.querySelector('.label')?.remove();
      return cell.textContent?.trim();
    }));

  /** BA-WEB-4, UP-WEB-2, BA-MGR-7: rows of the table's own kind only; "Never" for a computer not used yet. */
  for (const [kind, other] of [['blender', 'unreal'], ['unreal', 'blender']] as [ClientKind, ClientKind][]) {
    it(`shows only the ${kind} rows, with "Never" for an empty last use`, () => {
      const el = render([
        clientTokenFixture({ id: 1, name: 'studio-pc', client_kind: kind }),
        clientTokenFixture({ id: 2, name: 'laptop', client_kind: kind, last_used_at: null, last_used_ip: null }),
        clientTokenFixture({ id: 3, name: 'other-box', client_kind: other }),
      ], kind);

      const rows = rowTexts(el);
      expect(rows.map(r => r[0])).toEqual(['studio-pc', 'laptop']);
      expect(rows[0][1]).toBe('ana');
      expect(rows[0][3]).toBe('192.0.2.10');
      expect(rows[1][2]).toBe('Never');
    });
  }

  /** BA-WEB-4: a list with no row of this kind is the empty state, not a table. */
  it('shows the empty text when no row is of its kind', () => {
    const el = render([clientTokenFixture({ client_kind: 'unreal' })]);

    expect(el.querySelector('table')).toBeNull();
    expect(el.querySelector('.empty')?.textContent).toContain('No computers are connected.');
  });

  /** BA-WEB-4: a failed load ends the spinner, says so and is not taken for an empty list. */
  it('#902: reports a failed load and reads the list again on request', () => {
    fixture = TestBed.createComponent(ConnectedComputersComponent);
    fixture.componentRef.setInput('clientKind', 'blender');
    fixture.detectChanges();
    http.expectOne(TOKENS_URL).flush('', { status: 500, statusText: 'Server Error' });
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('mat-spinner')).toBeNull();
    expect(fixture.nativeElement.querySelector('.empty')).toBeNull();
    expect(fixture.nativeElement.querySelector('.failed').textContent).toContain('could not be read');
    fixture.nativeElement.querySelector('.try-again').click();
    http.expectOne(TOKENS_URL).flush([clientTokenFixture({ name: 'studio-pc' })]);
    fixture.detectChanges();
    expect(rowTexts(fixture.nativeElement).map(row => row[0])).toEqual(['studio-pc']);
    expect(fixture.nativeElement.querySelector('.failed')).toBeNull();
  });

  interface RevokeCase {
    name: string;
    confirmed: boolean;
    answer?: [object | null, { status: number; statusText: string }];
    kept: boolean;
    snack?: string;
  }
  /** BA-WEB-4, BA-MGR-7: Revoke asks first with the kind's text, then DELETEs; a refusal shows the server's detail. */
  const revokeCases: RevokeCase[] = [
    { name: 'confirmed', confirmed: true, answer: [null, { status: 204, statusText: 'No Content' }],
      kept: false, snack: 'Revoked studio-pc' },
    { name: 'cancelled', confirmed: false, kept: true },
    { name: 'refused by the manager', confirmed: true,
      answer: [{ detail: 'No ClientToken matches the given query.' }, { status: 404, statusText: 'Not Found' }],
      kept: true, snack: 'No ClientToken matches the given query.' },
  ];
  const revokeText: Record<ClientKind, string> = {
    blender: 'Blender on studio-pc will need a new code to send scenes.',
    unreal: 'Unreal on studio-pc will need a new code to send work.',
  };
  for (const kind of ['blender', 'unreal'] as ClientKind[]) for (const c of revokeCases) {
    it(`${kind}: asks to confirm a revoke and handles it ${c.name}`, () => {
      dialog.open.and.returnValue({ afterClosed: () => of(c.confirmed) } as ReturnType<MatDialog['open']>);
      const el = render([clientTokenFixture({ id: 7, name: 'studio-pc', client_kind: kind })], kind);

      el.querySelector<HTMLButtonElement>('button.revoke')!.click();

      expect(dialog.open).toHaveBeenCalledWith(ConfirmDialogComponent, jasmine.objectContaining({
        data: jasmine.objectContaining({ message: revokeText[kind] }),
      }));
      if (c.answer) {
        const req = http.expectOne(`${TOKENS_URL}7/`);
        expect(req.request.method).toBe('DELETE');
        req.flush(...c.answer);
      } else {
        http.expectNone(`${TOKENS_URL}7/`);
      }
      fixture.detectChanges();
      expect(rowTexts(el).length).toBe(c.kept ? 1 : 0);
      if (c.snack) {
        expect(snackBar.open).toHaveBeenCalledWith(c.snack, 'Dismiss', jasmine.any(Object));
      } else {
        expect(snackBar.open).not.toHaveBeenCalled();
      }
    });
  }
});
