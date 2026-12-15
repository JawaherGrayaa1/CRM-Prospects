import { Component, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { LeadList } from '../core/models';

@Component({
  selector: 'app-lists',
  imports: [RouterLink, DatePipe],
  template: `
    <div class="page-head"><h1>Listes de prospects</h1></div>
    <table class="table">
      <thead><tr><th>Liste</th><th>Statut</th><th>Prospects</th><th>À valider</th><th>Validés</th><th>Créée</th></tr></thead>
      <tbody>
        @for (l of lists(); track l.id) {
          <tr>
            <td><a [routerLink]="['/lists', l.id]">{{ l.name }}</a></td>
            <td><span class="status" [class]="l.status">{{ l.status }}</span></td>
            <td>{{ l.stats['leads'] ?? '—' }}</td>
            <td>{{ l.counts['to_validate'] ?? 0 }}</td>
            <td>{{ l.counts['validated'] ?? 0 }}</td>
            <td>{{ l.created_at | date: 'short' }}</td>
          </tr>
        } @empty {
          <tr><td colspan="6" class="empty">Aucune liste. Lancez une recherche depuis un profil.</td></tr>
        }
      </tbody>
    </table>
  `,
})
export class ListsPage {
  lists = signal<LeadList[]>([]);
  constructor() { inject(ApiService).lists().subscribe((r) => this.lists.set(r)); }
}
