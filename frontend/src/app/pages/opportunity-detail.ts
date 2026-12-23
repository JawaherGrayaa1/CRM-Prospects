import { DatePipe } from '@angular/common';
import { Component, DestroyRef, OnInit, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { HAND_OVER, REPLY_CATEGORY } from '../core/labels';
import { OpportunityDetail } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-opportunity-detail',
  imports: [RouterLink, DatePipe, Icon, PageHead],
  template: `
    @if (item(); as o) {
      <app-page-head [trail]="[{ label: 'Opportunités', link: '/opportunities' }, { label: o.company_name }]" />
      <div class="section-head"><div><h2 dir="auto">{{ o.company_name }}</h2>
        <p class="muted">Créée le {{ o.created_at | date: "dd/MM/yyyy à HH:mm" }}{{ o.reference ? ' · ' + o.reference : '' }}</p></div>
        <span class="pill" [class]="o.open && !o.test ? o.status : ''">{{ !o.open ? 'Fermée' : o.test ? 'Simulée' : label[o.status] }}</span>
        @if (o.status === 'failed') { <button type="button" [disabled]="busy()" (click)="retry()">Réessayer</button> }</div>
      @if (o.test) {
        <div class="note"><app-icon name="info" /><span>Opportunité de test, créée par la réponse à un email de test. Elle ne sera jamais transmise au CRM.</span></div>
      } @else if (o.simulated) {
        <div class="note"><app-icon name="info" /><span>Le CRM de Wind ERP n'est pas encore connecté : le transfert est simulé.</span></div>
      }
      <div class="card cols">
        <div><h4>Contact</h4><p dir="auto">{{ o.contact_name || '---' }}</p><p>{{ o.contact_email }}</p></div>
        <div><h4>Entreprise</h4>
          @if (o.known_company) { <p>Déjà connue dans le CRM : sa fiche est réutilisée.</p> }
          @if (o.address) { <p dir="auto">{{ o.address }}</p> }
          @for (p of o.phones; track p) { <p dir="ltr">{{ p }}</p> }
          @if (o.website) { <p>{{ o.website }}</p> }</div>
        <div><h4>Commercial</h4><p>{{ o.owner }}</p></div>
      </div>
      <div class="section-head"><h2>Échanges</h2><a class="button light" routerLink="/replies">Répondre dans Réponses</a></div>
      @for (x of o.history; track $index) {
        <div class="card exchange" [class.in]="x.direction === 'in'">
          <div class="section-head"><div><h4 dir="auto">{{ x.subject || '(sans objet)' }}</h4>
            <p class="muted">{{ x.direction === 'in' ? 'Reçu de' : 'Envoyé à' }} {{ x.address }} · {{ x.at | date: 'dd/MM/yyyy HH:mm' }}</p></div>
            @if (x.category) { <span class="pill" [class]="x.category">{{ categories[x.category] }}</span> }</div>
          <p class="message" dir="auto">{{ x.text || '(message vide)' }}</p></div>
      }
    }
  `,
})
export class OpportunityDetailPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  private timer: ReturnType<typeof setTimeout> | undefined;
  private destroyed = false;
  item = signal<OpportunityDetail | null>(null);
  busy = signal(false);
  label = HAND_OVER; categories = REPLY_CATEGORY;

  constructor() { inject(DestroyRef).onDestroy(() => { this.destroyed = true; clearTimeout(this.timer); }); }
  ngOnInit() { this.load(); }

  private show(o: OpportunityDetail) {
    this.item.set(o);
    clearTimeout(this.timer);
    if (o.status === 'pending' && !this.destroyed) this.timer = setTimeout(() => this.load(), 3000);
  }
  private load() {
    this.api.opportunity(this.id()).subscribe({
      next: (o) => this.show(o),
      error: (e) => { if (!this.item()) this.toasts.error(errorMessage(e)); },
    });
  }
  retry() {
    this.busy.set(true);
    this.api.retryOpportunity(this.id()).subscribe({
      next: (o) => { this.busy.set(false); this.show(o); },
      error: (e) => { this.busy.set(false); this.toasts.error(errorMessage(e)); },
    });
  }
}
