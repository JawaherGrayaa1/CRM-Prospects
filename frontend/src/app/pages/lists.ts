import { Component, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { LIST_STATUS } from '../core/labels';
import { LeadList } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-lists',
  imports: [RouterLink, DatePipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Listes de prospects' }]" />
    <div class="section-head">
      <h2>Listes de prospects</h2>
      <a class="button primary" routerLink="/icps"><app-icon name="prospecting" />Lancer une recherche</a>
    </div>
    <div class="card"><div class="table-wrap">
      <table class="table">
        <thead><tr><th class="start">Liste</th><th>Prospects</th><th>À valider</th><th>Validés</th><th>Date de création</th><th>Statut</th></tr></thead>
        <tbody>
          @for (l of lists(); track l.id) {
            <tr>
              <td class="start"><a [routerLink]="['/lists', l.id]" dir="auto">{{ l.name }}</a></td>
              <td>{{ l.stats['leads'] ?? '---' }}</td>
              <td>{{ l.counts['to_validate'] ?? 0 }}</td>
              <td>{{ l.counts['validated'] ?? 0 }}</td>
              <td class="nowrap">{{ l.created_at | date: 'dd-MM-yyyy HH:mm' }}</td>
              <td><span class="pill" [class]="l.status">{{ statusLabel[l.status] }}</span></td>
            </tr>
          } @empty {
            <tr><td colspan="6" class="empty" [class.no-picture]="!loaded()">{{ loaded() ? 'Aucune liste. Lancez une recherche depuis un profil cible.' : failed() ? "Les listes n'ont pas pu être chargées. Rechargez la page." : 'Chargement…' }}</td></tr>
          }
        </tbody>
      </table>
    </div></div>
  `,
})
export class ListsPage {
  lists = signal<LeadList[]>([]);
  loaded = signal(false);
  failed = signal(false);
  statusLabel = LIST_STATUS;
  constructor() {
    const toasts = inject(Toasts);
    inject(ApiService).lists().subscribe({
      next: (r) => { this.lists.set(r); this.loaded.set(true); },
      error: (e) => { this.failed.set(true); toasts.error(errorMessage(e)); },
    });
  }
}
