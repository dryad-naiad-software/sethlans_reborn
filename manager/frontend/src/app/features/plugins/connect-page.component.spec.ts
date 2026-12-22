// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ActivatedRoute } from '@angular/router';
import { MatDialog } from '@angular/material/dialog';
import { MatSnackBar } from '@angular/material/snack-bar';
import { AuthService } from '../../core/services/auth.service';
import { ADMIN_USER, AuthStub, PERSON_USER } from '../../core/services/auth.fixtures';
import { ClientKind, ClientToken } from '../../core/services/blender-client.service';
import { ConnectPageComponent } from './connect-page.component';
import { PAIRING_URL, TOKENS_URL, clientTokenFixture } from './client-token.fixtures';

const FINGERPRINT = '0123456789abcdef'.repeat(4);
const LIFETIME_MS = 10 * 60 * 1000;
/** The manager's clock runs an hour ahead of the browser's. */
const SERVER_SKEW_MS = 60 * 60 * 1000;

/** BA-WEB-3 (with BA-WEB-4 inside it) and UP-WEB-2: the Connect page of each client kind. */
describe('ConnectPageComponent (BA-WEB-3)', () => {
  let fixture: ComponentFixture<ConnectPageComponent>;
  let http: HttpTestingController;
  let snackBar: jasmine.SpyObj<MatSnackBar>;

  function configure(clientKind: unknown): void {
    snackBar = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
    TestBed.configureTestingModule({
      imports: [ConnectPageComponent],
      providers: [
        provideHttpClient(), provideHttpClientTesting(),
        { provide: ActivatedRoute, useValue: { snapshot: { data: { clientKind } } } },
        { provide: AuthService, useValue: new AuthStub({ ...ADMIN_USER, username: 'ana' }) },
        { provide: MatSnackBar, useValue: snackBar },
        { provide: MatDialog, useValue: jasmine.createSpyObj<MatDialog>('MatDialog', ['open']) },
      ],
    });
    http = TestBed.inject(HttpTestingController);
  }

  beforeEach(() => {
    // The 5 s reload runs only while the tab is visible (poll util); headless Chrome may say hidden.
    spyOnProperty(document, 'visibilityState', 'get').and.returnValue('visible');
  });

  afterEach(() => http?.verify());

  /** Renders the page and answers the table's first, one-off list request. */
  function render(kind: ClientKind = 'blender'): HTMLElement {
    configure(kind);
    fixture = TestBed.createComponent(ConnectPageComponent);
    fixture.detectChanges();
    http.expectOne(TOKENS_URL).flush([]);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  const text = (sel: string) => (fixture.nativeElement as HTMLElement).querySelector(sel)?.textContent?.trim();
  const button = () => (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button.get-code')!;

  /** Clicks the code button and answers its POST with `code`, made now on the (skewed) server clock. */
  function getCode(code: string, kind: ClientKind = 'blender'): void {
    button().click();
    const req = http.expectOne(PAIRING_URL);
    expect(req.request.method).toBe('POST');
    expect(req.request.body).toEqual({ client_kind: kind });
    req.flush({
      code, cert_fingerprint: FINGERPRINT,
      expires_at: new Date(Date.now() + SERVER_SKEW_MS + LIFETIME_MS).toISOString(),
    });
    fixture.detectChanges();
  }

  function answerReload(rows: ClientToken[] = []): void {
    http.expectOne(TOKENS_URL).flush(rows);
    fixture.detectChanges();
  }

  /**
   * BA-WEB-3, UP-WEB-2, BA-NET-3: the code, a countdown on the browser's own clock, the
   * address and the grouped fingerprint; "Connected" names only the logged-in
   * user's computers paired after the code; Get a new code replaces the code.
   */
  for (const kind of ['blender', 'unreal'] as ClientKind[]) {
    it(`${kind}: shows the title, code request body, code, countdown, address and fingerprint, and names my newly paired computer`, fakeAsync(() => {
      render(kind);
      expect(text('h1')).toBe(`Connect ${kind === 'blender' ? 'Blender' : 'Unreal'}`);
      expect(button().textContent).toContain('Get a code');

      getCode('ABCD-EFGH', kind);
      const serverNow = Date.now() + SERVER_SKEW_MS;
      answerReload([
        clientTokenFixture({ id: 1, client_kind: kind, name: 'old-pc', created_at: new Date(serverNow - 60_000).toISOString() }),
        clientTokenFixture({ id: 2, client_kind: kind, name: 'my-new-pc', created_at: new Date(serverNow + 1000).toISOString() }),
        clientTokenFixture({ id: 3, client_kind: kind, name: 'bob-pc', username: 'bob', created_at: new Date(serverNow + 1000).toISOString() }),
      ]);

      expect(text('.code')).toBe('ABCD-EFGH');
      expect(text('.countdown')).toBe('Expires in 10:00');
      expect(text('.origin')).toBe(window.location.origin);
      const lines = Array.from(fixture.nativeElement.querySelectorAll('.fingerprint div'), (d: Element) => d.textContent);
      expect(lines).toEqual(Array(4).fill('0123 4567 89AB CDEF'));
      const connected = Array.from(fixture.nativeElement.querySelectorAll('.connected'), (p: Element) => p.textContent?.trim());
      expect(connected).toEqual(['Connected: my-new-pc']);
      expect(fixture.nativeElement.textContent).toContain(
        `${kind === 'blender' ? 'Blender' : 'Unreal'} shows this fingerprint too. Connect only if they match.`);

      tick(1000);
      fixture.detectChanges();
      expect(text('.countdown')).toBe('Expires in 9:59');
      expect(button().textContent).toContain('Get a new code');

      getCode('WXYZ-2345', kind);
      expect(text('.code')).toBe('WXYZ-2345');
      expect(text('.countdown')).toBe('Expires in 10:00');
      expect(fixture.nativeElement.querySelector('.connected')).toBeNull();

      fixture.destroy();
    }));
  }

  /**
   * BA-WEB-3: no reload without a code; every 5 s while one is shown; at
   * expiry the code is hidden and both the reload and the countdown stop
   * (fakeAsync fails on a periodic timer left running, so no destroy here).
   */
  it('reloads every 5 s only while a code is shown, and expiry hides the code', fakeAsync(() => {
    render();
    tick(10_000);
    http.expectNone(TOKENS_URL);

    getCode('ABCD-EFGH');
    answerReload();
    for (let elapsed = 5000; elapsed < LIFETIME_MS; elapsed += 5000) {
      tick(5000);
      answerReload();
    }
    tick(4999);
    fixture.detectChanges();
    expect(text('.countdown')).toBe('Expires in 0:01');

    // The deadline and the last 5 s reload fall on the same instant.
    tick(1);
    answerReload();

    expect(fixture.nativeElement.querySelector('.code')).toBeNull();
    expect(fixture.nativeElement.querySelector('.fingerprint')).toBeNull();
    expect(text('.expired')).toBe('The code expired.');
    expect(button().textContent).toContain('Get a new code');
    tick(15_000);
    http.expectNone(TOKENS_URL);
  }));

  /** BA-WEB-3, BA-MGR-3: a refused code shows the server's detail, else a fallback; no code shows. */
  const refusals: [number, object | string, string][] = [
    [503, { detail: "The manager's certificate is not ready." }, "The manager's certificate is not ready."],
    [429, { detail: 'Too many codes; wait a few minutes.' }, 'Too many codes; wait a few minutes.'],
    [500, 'Server Error', 'Failed to make a code'],
  ];
  for (const [status, body, shown] of refusals) {
    it(`shows "${shown}" when Get a code answers ${status}`, () => {
      render();
      button().click();
      http.expectOne(PAIRING_URL).flush(body, { status, statusText: 'Refused' });
      fixture.detectChanges();

      expect(snackBar.open).toHaveBeenCalledWith(shown, 'Dismiss', jasmine.any(Object));
      expect(fixture.nativeElement.querySelector('.code')).toBeNull();
      expect(button().disabled).toBeFalse();
    });
  }

  /** BA-WEB-3: an unknown client kind in the route data fails loudly, never a silent default. */
  it('throws for an unknown client kind in the route data', () => {
    configure('maya');
    expect(() => TestBed.createComponent(ConnectPageComponent)).toThrowError(/unknown client kind "maya"/);
  });

  it('UR-WEB-6: Connect Unreal without the Unreal tick asks for no code and lists nothing', () => {
    configure('unreal');
    (TestBed.inject(AuthService) as unknown as AuthStub).user = PERSON_USER;
    fixture = TestBed.createComponent(ConnectPageComponent);
    fixture.detectChanges();
    http.expectNone(TOKENS_URL);
    http.expectNone(PAIRING_URL);
    expect(text('.unreal-off')).toBe('Unreal is not turned on for your account; ask an administrator.');
    expect(button()).toBeNull();
  });

  it('UR-WEB-6: Connect Blender needs no Unreal tick', () => {
    configure('blender');
    (TestBed.inject(AuthService) as unknown as AuthStub).user = PERSON_USER;
    fixture = TestBed.createComponent(ConnectPageComponent);
    fixture.detectChanges();
    http.expectOne(TOKENS_URL).flush([]);
    expect(button()).not.toBeNull();
  });
});
