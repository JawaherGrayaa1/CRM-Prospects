import { Injectable, computed, signal } from '@angular/core';

const KEY = 'wp.session';

export interface Session { token: string; tenantId: string; email: string; tenantName: string; }

@Injectable({ providedIn: 'root' })
export class AuthService {
  // sessionStorage: the token dies with the tab. In production the ERP shell provides
  // the OIDC token and this service only reads it.
  readonly session = signal<Session | null>(this.load());
  readonly loggedIn = computed(() => this.session() !== null);

  private load(): Session | null {
    try { return JSON.parse(sessionStorage.getItem(KEY) ?? 'null'); } catch { return null; }
  }

  set(s: Session): void {
    sessionStorage.setItem(KEY, JSON.stringify(s));
    this.session.set(s);
  }

  logout(): void {
    sessionStorage.removeItem(KEY);
    this.session.set(null);
  }
}
