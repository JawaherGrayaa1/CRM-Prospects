import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { HAND_OVER } from '../core/labels';
import { Opportunity } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-opportunities',
  imports: [RouterLink, DatePipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Opportunités' }]" />
    <div class="section-head"><div><h2>Opportunités</h2>
      <p class="muted">Créées dès qu'un prospect se dit intéressé, avec l'entreprise, le contact et tous les échanges.</p></div></div>
    @if (simulated()) {
      <div class="note"><app-icon name="info" /><span>Le CRM de Wind ERP n'est pas encore connecté : le transfert est simulé.</span></div>
    }
    <div class="card"><div class="table-wrap">
      <table class="table">
        <thead><tr><th class="start">Entreprise</th><th class="start">Contact</th><th class="start">Commercial</th><th>Référence CRM</th><th>Créée le</th><th>Statut</th></tr></thead>
        <tbody>
          @for (o of items(); track o.id) {
            <tr>
              <td class="start"><a [routerLink]="['/opportunities', o.id]" dir="auto">{{ o.company_name }}</a>&ngsp;@if (o.test) { <span class="tag">Test</span> }</td>
              <td class="start"><span dir="auto">{{ o.contact_name || o.contact_email }}</span>@if (o.contact_name) { <br /><small class="muted">{{ o.contact_email }}</small> }</td>
              <td class="start">{{ o.owner }}</td>
              <td class="nowrap">{{ o.reference ?? '---' }}</td>
              <td class="nowrap">{{ o.created_at | date: 'dd-MM-yyyy HH:mm' }}</td>
              <td><span class="pill" [class]="o.open && !o.test ? o.status : ''">{{ !o.open ? 'Fermée' : o.test ? 'Simulée' : label[o.status] }}</span></td>
            </tr>
          } @empty { <tr><td colspan="6" class="empty" [class.no-picture]="!loaded()">{{ loaded() ? 'Aucune opportunité pour le moment.' : 'Chargement…' }}</td></tr> }
        </tbody>
      </table>
    </div></div>
  `,
})
export class OpportunitiesPage {
  items = signal<Opportunity[]>([]);
  loaded = signal(false);
  simulated = signal(false);
  label = HAND_OVER;
  constructor() {
    const toasts = inject(Toasts);
    inject(ApiService).opportunities().subscribe({
      next: (r) => { this.items.set(r); this.loaded.set(true); this.simulated.set(r.some((o) => o.simulated && !o.test) || r.every((o) => o.simulated)); },
      error: (e) => toasts.error(errorMessage(e)),
    });
  }
}
