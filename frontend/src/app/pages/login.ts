import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ApiService } from '../core/api.service';
import { AuthService } from '../core/auth.service';

@Component({
  selector: 'app-login',
  imports: [FormsModule],
  template: `
    <div class="card narrow">
      <h1>Connexion (développement)</h1>
      <p class="muted">En production, la connexion vient du SSO de WIND ERP. Ici, chaque
        identifiant de partenaire crée un espace isolé.</p>
      <form (ngSubmit)="submit()">
        <label>Identifiant partenaire ERP<input name="erp" [(ngModel)]="erp" required /></label>
        <label>Nom de l'entreprise<input name="tn" [(ngModel)]="tenantName" required /></label>
        <label>Email<input name="email" type="email" [(ngModel)]="email" required /></label>
        <label>Rôle
          <select name="role" [(ngModel)]="role">
            <option value="manager">Manager commercial</option>
            <option value="sdr">Commercial (SDR)</option>
            <option value="admin">Admin partenaire</option>
            <option value="viewer">Lecteur</option>
          </select>
        </label>
        @if (error()) { <p class="error">{{ error() }}</p> }
        <button class="primary" type="submit" [disabled]="busy()">Entrer</button>
      </form>
    </div>
  `,
})
export class LoginPage {
  private api = inject(ApiService);
  private auth = inject(AuthService);
  private router = inject(Router);
  erp = 'demo-partner';
  tenantName = 'Demo SARL';
  email = 'commercial@demo.tn';
  role = 'manager';
  busy = signal(false);
  error = signal('');

  submit() {
    this.busy.set(true);
    this.api.devLogin({ erp_tenant_id: this.erp, tenant_name: this.tenantName, email: this.email,
                        roles: [this.role] }).subscribe({
      next: (r) => {
        this.auth.set({ token: r.access_token, tenantId: r.tenant_id, email: this.email,
                        tenantName: this.tenantName });
        this.router.navigate(['/icps']);
      },
      error: (e) => { this.error.set(e.error?.detail ?? 'Connexion impossible'); this.busy.set(false); },
    });
  }
}
