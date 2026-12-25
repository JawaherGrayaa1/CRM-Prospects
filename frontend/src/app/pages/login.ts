import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ApiService } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { errorMessage } from '../core/errors';
import { Toasts } from '../core/toasts';

@Component({
  selector: 'app-login',
  imports: [FormsModule],
  template: `
    <div class="login"><div class="login-box">
        <img src="wind-erp-logo.svg" width="150" height="50" alt="Wind ERP" />
      <div class="card">
        <h1>Connexion</h1>
        <p class="muted">Mode développement. En production, la connexion vient du SSO de Wind ERP.
          Chaque identifiant de partenaire ouvre un espace isolé.</p>
        <form class="stack divided" (ngSubmit)="submit()">
          <label class="field"><span>Identifiant partenaire ERP</span><input name="erp" [(ngModel)]="erp" required /></label>
          <label class="field"><span>Nom de l'entreprise</span><input name="tn" [(ngModel)]="tenantName" required /></label>
          <label class="field"><span>Email</span><input name="email" type="email" [(ngModel)]="email" required /></label>
          <label class="field"><span>Rôle</span>
            <select name="role" [(ngModel)]="role">
              <option value="manager">Manager commercial</option>
              <option value="sdr">Commercial (SDR)</option>
              <option value="admin">Admin partenaire</option>
              <option value="viewer">Lecteur</option>
            </select>
          </label>
          <button class="primary" type="submit" [disabled]="busy()">Se connecter</button>
        </form>
      </div>
    </div></div>
  `,
})
export class LoginPage {
  private api = inject(ApiService);
  private auth = inject(AuthService);
  private router = inject(Router);
  private toasts = inject(Toasts);
  erp = 'demo-partner';
  tenantName = 'Demo SARL';
  email = 'commercial@demo.tn';
  role = 'manager';
  busy = signal(false);

  submit() {
    this.busy.set(true);
    this.api.devLogin({ erp_tenant_id: this.erp, tenant_name: this.tenantName, email: this.email,
                        roles: [this.role] }).subscribe({
      next: (r) => {
        this.auth.set({ token: r.access_token, tenantId: r.tenant_id, email: this.email,
                        tenantName: this.tenantName });
        this.router.navigate(['/dashboard']);
      },
      error: (e) => { this.toasts.error(errorMessage(e, { 404: "Cette connexion n'est pas disponible ici. Passez par Wind ERP." })); this.busy.set(false); },
    });
  }
}
