import { DOCUMENT } from '@angular/common';
import { Component, computed, inject, signal } from '@angular/core';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { filter } from 'rxjs';
import { AuthService } from './core/auth.service';
import { Icon } from './shared/icon';
import { Toaster } from './shared/toaster';

const NARROW = '(max-width: 960px)';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, Icon, Toaster],
  template: `
    @if (auth.session(); as s) {
      <div class="shell" [class.nav-closed]="!navOpen()">
        <aside class="sidebar" id="sidebar" [attr.inert]="navOpen() ? null : ''">
          <a class="logo" routerLink="/"><img src="wind-erp-logo.svg" width="150" height="50" alt="Wind ERP" /></a>
          <div class="account">
            <span class="avatar big" aria-hidden="true">{{ initials() }}</span>
            <b dir="auto">{{ s.tenantName }}</b>
            <span>{{ s.email }}</span>
          </div>
          <nav aria-label="Menu">
            <button type="button" class="group" [attr.aria-expanded]="groupOpen()" (click)="groupOpen.set(!groupOpen())">
              <app-icon name="prospecting" /><span>Prospection</span>
              <app-icon class="chevron" [name]="groupOpen() ? 'down' : 'right'" />
            </button>
            @if (groupOpen()) {
              <a routerLink="/dashboard" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="chart" />Tableau de bord</a>
              <a routerLink="/icps" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="target" />Profils cibles</a>
              <a routerLink="/lists" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="list" />Listes de prospects</a>
              <a routerLink="/campaigns" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="play" />Campagnes</a>
              <a routerLink="/replies" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="mail" />Réponses</a>
              <a routerLink="/opportunities" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="deal" />Opportunités</a>
              <a routerLink="/settings/messaging" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="sender" />Profil d'expéditeur</a>
              <a routerLink="/settings/mailbox" routerLinkActive="active" ariaCurrentWhenActive="page"><app-icon name="send" />Boîte d'envoi</a>
            }
          </nav>
        </aside>
        <div class="scrim" (click)="navOpen.set(false)"></div>
        <div class="content">
          <header class="topbar">
            <button type="button" class="plain" aria-label="Afficher ou masquer le menu" aria-controls="sidebar"
              [attr.aria-expanded]="navOpen()" (click)="navOpen.set(!navOpen())"><app-icon name="menu" /></button>
            <span class="spacer"></span>
            <button type="button" class="plain" aria-label="Plein écran" title="Plein écran" (click)="fullscreen()"><app-icon name="expand" /></button>
            <span class="tenant" dir="auto">{{ s.tenantName }}</span>
            <span class="avatar" aria-hidden="true">{{ initials() }}</span>
            <button type="button" class="plain" aria-label="Déconnexion" title="Déconnexion" (click)="logout()"><app-icon name="logout" /></button>
          </header>
          <main><router-outlet /></main>
        </div>
      </div>
    } @else {
      <router-outlet />
    }
    <app-toaster />
  `,
})
export class App {
  auth = inject(AuthService);
  private router = inject(Router);
  private document = inject(DOCUMENT);
  private narrow = matchMedia(NARROW);
  navOpen = signal(!this.narrow.matches);
  groupOpen = signal(true);
  initials = computed(() => (this.auth.session()?.tenantName ?? '').split(/\s+/).filter(Boolean)
    .slice(0, 2).map((w) => [...w][0].toUpperCase()).join(''));

  constructor() {
    this.narrow.addEventListener('change', (e) => this.navOpen.set(!e.matches));
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd))
      .subscribe(() => { if (this.narrow.matches) this.navOpen.set(false); });
  }

  fullscreen() {
    if (this.document.fullscreenElement) this.document.exitFullscreen();
    else this.document.documentElement.requestFullscreen();
  }
  logout() { this.auth.logout(); this.router.navigate(['/login']); }
}
