import { Component, inject, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { Icp } from '../core/models';

@Component({
  selector: 'app-icp-list',
  imports: [RouterLink, DatePipe, DecimalPipe],
  template: `
    <div class="page-head">
      <h1>Profils de client idéal</h1>
      <a class="button primary" routerLink="/icps/new">+ Nouveau profil</a>
    </div>
    @if (stats().length) {
      <p class="muted">Sources :
        @for (s of stats(); track s.source) {
          <span class="chip">{{ s.source }} {{ s.release }} · {{ s.places | number }} lieux ·
            {{ s.with_phone }} tél. · {{ s.with_email }} emails</span>
        }
      </p>
    }
    @if (icps().length === 0) {
      <div class="card empty">Aucun profil. Créez-en un pour lancer une recherche de prospects.</div>
    }
    <div class="grid">
      @for (i of icps(); track i.id) {
        <div class="card">
          <h3><a [routerLink]="['/icps', i.id]">{{ i.name }}</a></h3>
          <p class="muted">{{ i.description || '—' }}</p>
          <p>
            @for (s of i.sectors; track s) { <span class="chip">{{ s }}</span> }
            @for (g of i.governorates; track g) { <span class="chip alt">{{ g }}</span> }
            @for (k of i.keywords; track k) { <span class="chip kw">« {{ k }} »</span> }
          </p>
          <div class="row">
            <small class="muted">Modifié le {{ i.updated_at | date: 'short' }}</small>
            <button class="primary" (click)="run(i)" [disabled]="busy() === i.id">Lancer une recherche</button>
          </div>
        </div>
      }
    </div>
  `,
})
export class IcpListPage {
  private api = inject(ApiService);
  private router = inject(Router);
  icps = signal<Icp[]>([]);
  stats = signal<any[]>([]);
  busy = signal('');

  constructor() {
    this.api.icps().subscribe((r) => this.icps.set(r));
    this.api.sourceStats().subscribe((r) => this.stats.set(r));
  }

  run(i: Icp) {
    this.busy.set(i.id);
    this.api.createList(i.id, 200).subscribe((l) => this.router.navigate(['/lists', l.id]));
  }
}
