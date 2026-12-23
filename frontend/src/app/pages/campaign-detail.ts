import { DatePipe } from '@angular/common';
import { Component, DestroyRef, OnInit, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Observable } from 'rxjs';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { CAMPAIGN_STATUS, ENROLLMENT_STATUS, sendingReason } from '../core/labels';
import { CampaignDetail, Enrollment } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-campaign-detail',
  imports: [RouterLink, DatePipe, Icon, PageHead],
  template: `
    @if (campaign(); as c) {
      <app-page-head [trail]="[{ label: 'Campagnes', link: '/campaigns' }, { label: c.name }]" />
      <div class="section-head"><div><h2 dir="auto">{{ c.name }}</h2>
        <p class="muted">Liste <a [routerLink]="['/lists', c.list_id]" dir="auto">{{ c.list_name }}</a> · {{ c.steps.length }} relance(s)</p></div>
        <span class="pill" [class]="c.status">{{ status[c.status] }}</span>
        @if (c.status === 'active' || c.status === 'paused') {
          <button type="button" [disabled]="busy()" (click)="set(c.status === 'active' ? 'paused' : 'active')">{{ c.status === 'active' ? 'Mettre en pause' : 'Reprendre' }}</button>
          @if (confirming()) {
            <button type="button" class="danger" [disabled]="busy()" (click)="set('stopped')">Confirmer l'arrêt définitif</button>
            <button type="button" class="light" (click)="confirming.set(false)">Annuler</button>
          } @else { <button type="button" class="light" (click)="confirming.set(true)">Arrêter</button> }
        }</div>
      @if (c.kind === 'test') {
        <div class="note"><app-icon name="info" /><span><b>Campagne de test.</b> Tous les emails arrivent à votre adresse de test et un jour dure une minute.
          Répondez à l'un d'eux : ses relances s'arrêtent. Les réponses sont dans <a routerLink="/replies">Réponses</a>.</span></div>
      }
      <div class="card"><div class="table-wrap">
        <table class="table">
          <thead><tr><th class="start">Entreprise</th><th>Emails envoyés</th><th>Dernier envoi</th><th>Prochaine relance</th><th>Statut</th><th>Actions</th></tr></thead>
          <tbody>@for (e of c.enrollments; track e.id) {
            <tr><td class="start" dir="auto">{{ e.company_name }}</td>
              <td>{{ e.sent }} sur {{ c.steps.length + 1 }}</td>
              <td class="nowrap">{{ e.last_sent_at ? (e.last_sent_at | date: 'dd/MM HH:mm') : '---' }}</td>
              <td class="nowrap">{{ e.status !== 'active' ? '---' : c.status === 'paused' ? 'En pause' : e.next_at ? (e.next_at | date: 'dd/MM HH:mm') : 'Premier email en attente' }}</td>
              <td><span class="pill" [class]="pill(e)">{{ states[e.status] }}</span>@if (e.error) { <br /><small>{{ reason(e.error) }}</small> }</td>
              <td>@if (e.status === 'active') { <button type="button" class="act" title="Arrêter pour cette entreprise" [attr.aria-label]="'Arrêter pour ' + e.company_name" [disabled]="busy()" (click)="stop(e)"><app-icon name="close" /></button> }</td></tr>
          }</tbody>
        </table></div></div>
      <div class="section-head"><h2>Relances</h2></div>
      @for (s of c.steps; track $index) {
        <div class="card"><h4>Relance {{ $index + 1 }} · {{ s.delay_days }} jours après l'email précédent</h4><p class="message" dir="auto">{{ s.body }}</p></div>
      }
    }
  `,
})
export class CampaignDetailPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  private timer: ReturnType<typeof setTimeout> | undefined;
  private destroyed = false;
  campaign = signal<CampaignDetail | null>(null);
  busy = signal(false);
  confirming = signal(false);
  status = CAMPAIGN_STATUS; states = ENROLLMENT_STATUS; reason = sendingReason;

  constructor() { inject(DestroyRef).onDestroy(() => { this.destroyed = true; clearTimeout(this.timer); }); }
  ngOnInit() { this.load(); }

  pill(e: Enrollment) {
    return { active: 'running', finished: '', replied: 'sent', bounced: 'failed', unsubscribed: 'failed', stopped: '', failed: 'failed' }[e.status];
  }
  private load() {
    this.api.campaign(this.id()).subscribe({
      next: (c) => { if (!this.busy()) this.campaign.set(c); this.again(c); },
      error: (e) => { if (!this.campaign()) this.toasts.error(errorMessage(e)); else this.again(this.campaign()!); },
    });
  }
  private again(c: CampaignDetail) {
    clearTimeout(this.timer);
    if (!this.destroyed && c.status !== 'finished' && c.status !== 'stopped') this.timer = setTimeout(() => this.load(), c.kind === 'test' ? 5000 : 30000);
  }
  set(s: 'active' | 'paused' | 'stopped') { this.confirming.set(false); this.run(this.api.setCampaignStatus(this.id(), s)); }
  stop(e: Enrollment) { this.run(this.api.stopEnrollment(this.id(), e.id)); }
  private run(call: Observable<CampaignDetail>) {
    this.busy.set(true);
    call.subscribe({
      next: (c) => { this.busy.set(false); this.campaign.set(c); this.again(c); },
      error: (e) => { this.busy.set(false); this.toasts.error(errorMessage(e)); this.load(); },
    });
  }
}
