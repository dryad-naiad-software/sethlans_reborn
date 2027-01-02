// SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
//
// SPDX-License-Identifier: GPL-2.0-or-later

import { Routes } from '@angular/router';
import { adminGuard } from './core/guards/admin.guard';
import { authChildGuard, authGuard } from './core/guards/auth.guard';
import { leaveUploadGuard } from './features/new-render/leave-upload.guard';

export const routes: Routes = [
  {
    // Served by setup mode at /setup/ (FR-WZ-10): no guard, no layout.
    path: 'setup',
    loadComponent: () =>
      import('./features/setup/setup-page.component')
        .then(m => m.SetupPageComponent),
  },
  {
    path: '',
    loadComponent: () =>
      import('./layout/layout.component').then(m => m.LayoutComponent),
    canActivate: [authGuard],
    canActivateChild: [authChildGuard],
    children: [
      {
        path: '',
        loadComponent: () =>
          import('./features/dashboard/dashboard.component')
            .then(m => m.DashboardComponent),
      },
      {
        path: 'projects',
        loadComponent: () =>
          import('./features/projects/project-list.component')
            .then(m => m.ProjectListComponent),
      },
      {
        // A new project: the scene first, then its first render.
        path: 'projects/new',
        canDeactivate: [leaveUploadGuard],
        loadComponent: () =>
          import('./features/new-render/new-render-page.component')
            .then(m => m.NewRenderPageComponent),
      },
      {
        path: 'projects/:id/new-render',
        canDeactivate: [leaveUploadGuard],
        loadComponent: () =>
          import('./features/new-render/new-render-page.component')
            .then(m => m.NewRenderPageComponent),
      },
      {
        path: 'projects/:id',
        loadComponent: () =>
          import('./features/projects/project-detail.component')
            .then(m => m.ProjectDetailComponent),
      },
      {
        path: 'workers',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/workers/worker-list.component')
            .then(m => m.WorkerListComponent),
      },
      {
        // An alert's link names the worker; the page lists all workers.
        path: 'workers/:uuid',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/workers/worker-list.component')
            .then(m => m.WorkerListComponent),
      },
      {
        // Own password and own connected computers (UR-WEB-4).
        path: 'account',
        canDeactivate: [(page: { mayLeave(): boolean }) => page.mayLeave()],
        loadComponent: () =>
          import('./features/account/account-page.component')
            .then(m => m.AccountPageComponent),
      },
      {
        path: 'plugins',
        loadComponent: () =>
          import('./features/plugins/plugins-page.component')
            .then(m => m.PluginsPageComponent),
      },
      {
        // The Blender add-on's "Get a code" button opens this URL (BA-WEB-1).
        path: 'connect-blender',
        data: { clientKind: 'blender' },
        loadComponent: () =>
          import('./features/plugins/connect-page.component')
            .then(m => m.ConnectPageComponent),
      },
      {
        // The Unreal plugin's "Open Connect Unreal page" menu entry opens this URL (UP-WEB-2).
        path: 'connect-unreal',
        data: { clientKind: 'unreal' },
        loadComponent: () =>
          import('./features/plugins/connect-page.component')
            .then(m => m.ConnectPageComponent),
      },
      {
        // Accounts (UR-WEB-5).
        path: 'users',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/users/users-page.component')
            .then(m => m.UsersPageComponent),
      },
      {
        path: 'history',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/history/history-page.component')
            .then(m => m.HistoryPageComponent),
      },
      {
        path: 'logs',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/logs/logs-page.component')
            .then(m => m.LogsPageComponent),
      },
      {
        path: 'settings',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/settings/settings.component')
            .then(m => m.SettingsComponent),
      },
      {
        path: 'settings/blender',
        canActivate: [adminGuard],
        loadComponent: () =>
          import('./features/settings/blender-versions.component')
            .then(m => m.BlenderVersionsComponent),
      },
      {
        path: 'admin/system-status',
        canActivate: [adminGuard],
        loadChildren: () =>
          import('./features/admin/system-status/system-status.routes')
            .then(m => m.SYSTEM_STATUS_ROUTES),
      },
    ],
  },
  {
    path: 'login',
    loadComponent: () =>
      import('./features/login/login.component')
        .then(m => m.LoginComponent),
  },
  {
    // Open to anyone; the page answers when sign-up is off (UR-WEB-3).
    path: 'signup',
    loadComponent: () =>
      import('./features/signup/signup.component')
        .then(m => m.SignupComponent),
  },
  { path: '**', redirectTo: '' },
];
