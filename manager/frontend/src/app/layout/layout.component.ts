// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Component, computed, inject } from '@angular/core';
import { AsyncPipe } from '@angular/common';
import { RouterOutlet, RouterLink, RouterLinkActive, Router } from '@angular/router';
import { MatToolbarModule } from '@angular/material/toolbar';
import { MatSidenavModule } from '@angular/material/sidenav';
import { MatListModule } from '@angular/material/list';
import { MatIconModule } from '@angular/material/icon';
import { MatButtonModule } from '@angular/material/button';
import { NotificationBellComponent } from './notification-bell.component';
import { AuthService } from '../core/services/auth.service';

@Component({
  selector: 'app-layout',
  standalone: true,
  imports: [
    AsyncPipe,
    RouterOutlet,
    RouterLink,
    RouterLinkActive,
    MatToolbarModule,
    MatSidenavModule,
    MatListModule,
    MatIconModule,
    MatButtonModule,
    NotificationBellComponent,
  ],
  template: `
    <mat-toolbar color="primary">
      <button mat-icon-button (click)="sidenav.toggle()">
        <mat-icon>menu</mat-icon>
      </button>
      <span>Sethlans Manager</span>
      <span class="toolbar-spacer"></span>
      @if (authService.isAuthenticated$ | async) {
        @if (!mustChange()) {
          <app-notification-bell />
        }
        <a mat-button routerLink="/account" class="account-link">{{ authService.user?.username }}</a>
        <button mat-icon-button (click)="onLogout()" aria-label="Logout">
          <mat-icon>logout</mat-icon>
        </button>
      }
    </mat-toolbar>

    <mat-sidenav-container class="sidenav-container">
      <mat-sidenav #sidenav mode="side" opened class="sidenav">
        <mat-nav-list>
          @if (!mustChange()) {
            <a mat-list-item routerLink="/" routerLinkActive="active"
               [routerLinkActiveOptions]="{exact: true}">
              <mat-icon matListItemIcon>dashboard</mat-icon>
              <span matListItemTitle>Dashboard</span>
            </a>
            <a mat-list-item routerLink="/projects" routerLinkActive="active">
              <mat-icon matListItemIcon>folder</mat-icon>
              <span matListItemTitle>Projects</span>
            </a>
            @if (isAdmin()) {
              <a mat-list-item routerLink="/workers" routerLinkActive="active">
                <mat-icon matListItemIcon>computer</mat-icon>
                <span matListItemTitle>Workers</span>
              </a>
              <a mat-list-item routerLink="/users" routerLinkActive="active">
                <mat-icon matListItemIcon>group</mat-icon>
                <span matListItemTitle>Users</span>
              </a>
            }
            <a mat-list-item routerLink="/plugins" routerLinkActive="active">
              <mat-icon matListItemIcon>extension</mat-icon>
              <span matListItemTitle>Plugins</span>
            </a>
            @if (isAdmin()) {
              <a mat-list-item routerLink="/settings" routerLinkActive="active">
                <mat-icon matListItemIcon>settings</mat-icon>
                <span matListItemTitle>Settings</span>
              </a>
            }
          }
        </mat-nav-list>
      </mat-sidenav>

      <mat-sidenav-content class="content">
        <router-outlet />
      </mat-sidenav-content>
    </mat-sidenav-container>
  `,
  styles: [`
    .sidenav-container {
      height: calc(100vh - 64px);
    }
    .sidenav {
      width: 220px;
    }
    .content {
      padding: 24px;
    }
    .active {
      background-color: rgba(0, 0, 0, 0.04);
    }
    .toolbar-spacer {
      flex: 1 1 auto;
    }
  `],
})
export class LayoutComponent {
  readonly authService = inject(AuthService);
  private readonly router = inject(Router);

  /** Both follow the user live (a reload of `auth/user/` after a refusal). */
  readonly isAdmin = computed(() => this.authService.user?.is_admin ?? false);
  readonly mustChange = computed(() => this.authService.user?.must_change_password ?? false);

  onLogout(): void {
    this.authService.logout().subscribe({
      next: () => this.router.navigate(['/login']),
      error: () => this.router.navigate(['/login']),
    });
  }
}
