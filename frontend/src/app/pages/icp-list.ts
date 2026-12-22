import { Component, inject, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { Labels, sourceInfo } from '../core/labels';
import { Icp } from '../core/models';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-icp-list',
  imports: [RouterLink, DatePipe, DecimalPipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Profils cibles' }]" />

    @if (stats().length) {
      <div class="section-head"><h2>Données disponibles</h2></div>
      <div class="card"><div class="table-wrap">
        <table class="table">
          <thead><tr><th class="start">Source</th><th>Version</th><th>Lieux</th><th>Avec téléphone</th><th>Avec email</th></tr></thead>
          <tbody>
            @for (s of stats(); track s.source) {
              @let src = sourceInfo(s.source);
              <tr>
                <td class="start"><span class="source" [class]="src.key"><app-icon [name]="src.icon" />{{ src.label }}</span></td>
                <td>{{ s.release ?? '---' }}</td><td>{{ s.places | number }}</td>
                <td>{{ s.with_phone | number }}</td><td>{{ s.with_email | number }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div></div>
    }

    <div class="section-head">
      <h2>Profils de client idéal</h2>
      <a class="button primary" routerLink="/icps/new"><app-icon name="plus" />Nouveau profil</a>
    </div>
    <div class="card"><div class="table-wrap">
      <table class="table">
        <thead><tr><th class="start profile">Profil</th><th>Secteurs</th><th>Gouvernorats</th><th>Mots-clés</th><th>Modifié le</th><th>Actions</th></tr></thead>
        <tbody>
          @for (i of icps(); track i.id) {
            <tr>
              <td class="start"><a [routerLink]="['/icps', i.id]" dir="auto">{{ i.name }}</a>
                @if (i.description) { <br /><small dir="auto">{{ i.description }}</small> }</td>
              <td>@for (s of i.sectors; track s) { <span class="tag">{{ labels.sector(s) }}</span> } @empty { Tous }</td>
              <td>@for (g of i.governorates; track g) { <span class="tag">{{ labels.governorate(g) }}</span> } @empty { Toute la Tunisie }</td>
              <td>@for (k of i.keywords; track k) { <span class="tag" dir="auto">{{ k }}</span> } @empty { --- }</td>
              <td class="nowrap">{{ i.updated_at | date: 'dd-MM-yyyy' }}</td>
              <td><div class="actions">
                <button type="button" class="primary run" (click)="run(i)" [disabled]="busy() === i.id"><app-icon name="play" />Lancer</button>
                <a class="button act" [routerLink]="['/icps', i.id]" title="Modifier" [attr.aria-label]="'Modifier ' + i.name"><app-icon name="edit" /></a>
              </div></td>
            </tr>
          } @empty {
            <tr><td colspan="6" class="empty">{{ loaded() ? 'Aucun profil. Créez-en un pour lancer une recherche de prospects.' : 'Chargement…' }}</td></tr>
          }
        </tbody>
      </table>
    </div></div>
  `,
})
export class IcpListPage {
  private api = inject(ApiService);
  private router = inject(Router);
  labels = inject(Labels);
  sourceInfo = sourceInfo;
  loaded = signal(false);
  icps = signal<Icp[]>([]);
  stats = signal<any[]>([]);
  busy = signal('');

  constructor() {
    this.api.icps().subscribe((r) => { this.icps.set(r); this.loaded.set(true); });
    this.api.sourceStats().subscribe((r) => this.stats.set(r));
  }

  run(i: Icp) {
    this.busy.set(i.id);
    this.api.createList(i.id, 200).subscribe((l) => this.router.navigate(['/lists', l.id]));
  }
}
