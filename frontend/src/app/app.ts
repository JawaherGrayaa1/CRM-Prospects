import { Component, inject } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { AuthService } from './core/auth.service';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    @if (auth.session(); as s) {
      <header class="topbar">
        <div class="brand">WIND ERP <span>· Prospection</span></div>
        <nav>
          <a routerLink="/icps" routerLinkActive="active">Profils cibles (ICP)</a>
          <a routerLink="/lists" routerLinkActive="active">Listes de prospects</a>
          <a routerLink="/settings/messaging" routerLinkActive="active">Profil d'expéditeur</a>
        </nav>
        <div class="who">{{ s.tenantName }} · {{ s.email }}
          <button class="link" (click)="logout()">Déconnexion</button></div>
      </header>
    }
    <main><router-outlet /></main>
  `,
})
export class App {
  auth = inject(AuthService);
  private router = inject(Router);
  logout() { this.auth.logout(); this.router.navigate(['/login']); }
}
