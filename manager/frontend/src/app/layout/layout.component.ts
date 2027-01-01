// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, ElementRef, computed, effect, inject, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed, toSignal } from '@angular/core/rxjs-interop';
import { NavigationEnd, NavigationSkipped, NavigationStart, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { MatIconModule } from '@angular/material/icon';
import { MatSidenavModule } from '@angular/material/sidenav';
import { filter, map } from 'rxjs';
import { AuthService } from '../core/services/auth.service';
import { ViewportService } from '../core/services/viewport.service';
import { NotificationBellComponent } from './notification-bell.component';
import { ThemeSwitchComponent } from './theme-switch.component';

/**
 * The frame around every page of a signed-in person: a dark menu beside the page, or, on a
 * narrow window, a bar on top with a button that slides the menu over the page.
 */
@Component({
  selector: 'app-layout',
  standalone: true,
  imports: [
    RouterOutlet, RouterLink, RouterLinkActive, MatIconModule, MatSidenavModule,
    NotificationBellComponent, ThemeSwitchComponent,
  ],
  templateUrl: './layout.component.html',
  styleUrl: './layout.component.scss',
  host: { '[class.narrow]': '!wide()' },
})
export class LayoutComponent {
  private readonly authService = inject(AuthService);
  private readonly router = inject(Router);
  private readonly viewport = inject(ViewportService);
  private readonly content = viewChild.required<ElementRef<HTMLElement>>('content');

  protected readonly wide = this.viewport.wide;
  protected readonly phone = this.viewport.phone;
  /** The menu slid over the page; without meaning on a wide window, where it always shows. */
  protected readonly menuOpen = signal(false);
  /** Out of reach for the keyboard and screen readers at once; Material hides it only after it has slid out. */
  protected readonly menuGone = computed(() => !this.wide() && !this.menuOpen());

  /** All follow the user live (a reload of `auth/user/` after a refusal). */
  protected readonly username = computed(() => this.authService.user?.username ?? '');
  protected readonly isAdmin = computed(() => this.authService.user?.is_admin ?? false);
  protected readonly mustChange = computed(() => this.authService.user?.must_change_password ?? false);

  /** Entries whose pages do not all begin with the same address. */
  protected readonly pluginPages = ['/plugins', '/connect-blender', '/connect-unreal'];
  protected readonly settingsPages = ['/settings', '/admin/system-status'];
  private readonly url = toSignal(this.router.events.pipe(
    filter(event => event instanceof NavigationEnd), map(event => event.urlAfterRedirects),
  ), { initialValue: this.router.url });

  constructor() {
    // At the start of a navigation, not its end: a page may open a dialog, which must keep the focus.
    this.router.events.pipe(
      filter(event => event instanceof NavigationStart || event instanceof NavigationSkipped),
      takeUntilDestroyed(),
    ).subscribe(() => this.menuOpen.set(false));
    effect(() => { if (this.wide()) this.menuOpen.set(false); });
  }

  protected at(pages: readonly string[]): boolean { return pages.includes(this.url().split(/[?#]/)[0]); }

  /** Not a plain `#content` link: `<base href>` would make it a navigation to Home. */
  protected skipToContent(event: Event): void {
    event.preventDefault();
    this.content().nativeElement.focus();
  }

  protected signOut(): void {
    const toLogin = (): void => { this.router.navigate(['/login']); };
    this.authService.logout().subscribe({ next: toLogin, error: toLogin });
  }
}
