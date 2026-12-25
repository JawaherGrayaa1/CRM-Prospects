import { inject } from '@angular/core';
import { CanActivateFn, Router, Routes } from '@angular/router';
import { AuthService } from './core/auth.service';

const authGuard: CanActivateFn = () =>
  inject(AuthService).loggedIn() ? true : inject(Router).parseUrl('/login');

export const routes: Routes = [
  { path: 'login', loadComponent: () => import('./pages/login').then((m) => m.LoginPage) },
  {
    path: '',
    canActivate: [authGuard],
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'dashboard' },
      { path: 'dashboard', loadComponent: () => import('./pages/dashboard').then((m) => m.DashboardPage) },
      { path: 'icps', loadComponent: () => import('./pages/icp-list').then((m) => m.IcpListPage) },
      { path: 'icps/new', loadComponent: () => import('./pages/icp-form').then((m) => m.IcpFormPage) },
      { path: 'icps/:id', loadComponent: () => import('./pages/icp-form').then((m) => m.IcpFormPage) },
      { path: 'lists', loadComponent: () => import('./pages/lists').then((m) => m.ListsPage) },
      { path: 'lists/:id', loadComponent: () => import('./pages/list-detail').then((m) => m.ListDetailPage) },
      { path: 'lists/:id/emails', loadComponent: () => import('./pages/drafts').then((m) => m.DraftsPage) },
      { path: 'campaigns', loadComponent: () => import('./pages/campaigns').then((m) => m.CampaignsPage) },
      { path: 'campaigns/new', loadComponent: () => import('./pages/campaign-form').then((m) => m.CampaignFormPage) },
      { path: 'campaigns/:id', loadComponent: () => import('./pages/campaign-detail').then((m) => m.CampaignDetailPage) },
      { path: 'replies', loadComponent: () => import('./pages/replies').then((m) => m.RepliesPage) },
      { path: 'opportunities', loadComponent: () => import('./pages/opportunities').then((m) => m.OpportunitiesPage) },
      { path: 'opportunities/:id', loadComponent: () => import('./pages/opportunity-detail').then((m) => m.OpportunityDetailPage) },
      { path: 'settings/mailbox', loadComponent: () => import('./pages/mailbox').then((m) => m.MailboxPage) },
      { path: 'settings/messaging', loadComponent: () => import('./pages/messaging').then((m) => m.MessagingPage) },
    ],
  },
  { path: '**', redirectTo: '' },
];
