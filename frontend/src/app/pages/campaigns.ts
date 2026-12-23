import { DatePipe } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { CAMPAIGN_STATUS } from '../core/labels';
import { Campaign } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-campaigns',
  imports: [RouterLink, DatePipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Campagnes' }]" />
    <div class="section-head"><div><h2>Campagnes</h2>
      <p class="muted">Un premier email, puis des relances qui s'arrêtent dès que le prospect répond.</p></div>
      <a class="button primary" routerLink="/campaigns/new"><app-icon name="plus" />Nouvelle campagne</a></div>
    <div class="card"><div class="table-wrap">
      <table class="table">
        <thead><tr><th class="start">Campagne</th><th class="start">Liste</th><th>Entreprises</th><th>En cours</th><th>Réponses</th><th>Lancée le</th><th>Statut</th></tr></thead>
        <tbody>
          @for (c of campaigns(); track c.id) {
            <tr>
              <td class="start"><a [routerLink]="['/campaigns', c.id]" dir="auto">{{ c.name }}</a>&ngsp;@if (c.kind === 'test') { <span class="tag">Test</span> }</td>
              <td class="start" dir="auto">{{ c.list_name }}</td>
              <td>{{ total(c) }}</td><td>{{ c.counts.active ?? 0 }}</td><td>{{ c.counts.replied ?? 0 }}</td>
              <td class="nowrap">{{ c.created_at | date: 'dd-MM-yyyy HH:mm' }}</td>
              <td><span class="pill" [class]="c.status">{{ status[c.status] }}</span></td>
            </tr>
          } @empty { <tr><td colspan="7" class="empty" [class.no-picture]="!loaded()">{{ loaded() ? 'Aucune campagne pour le moment.' : 'Chargement…' }}</td></tr> }
        </tbody>
      </table>
    </div></div>
  `,
})
export class CampaignsPage {
  campaigns = signal<Campaign[]>([]);
  loaded = signal(false);
  status = CAMPAIGN_STATUS;
  constructor() {
    const toasts = inject(Toasts);
    inject(ApiService).campaigns().subscribe({
      next: (r) => { this.campaigns.set(r); this.loaded.set(true); },
      error: (e) => toasts.error(errorMessage(e)),
    });
  }
  total(c: Campaign) { return Object.values(c.counts).reduce((a, b) => a + b, 0); }
}
