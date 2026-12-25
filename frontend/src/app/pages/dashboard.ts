import { DatePipe, DecimalPipe } from '@angular/common';
import { Component, OnDestroy, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { REPLY_CATEGORY, sendingReason } from '../core/labels';
import { Dashboard, DashboardCampaign, DashboardEvent, DashboardFigures, ReplyCategory } from '../core/models';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

interface Kpi { label: string; value: number | null; unit?: string; none: string; note?: string; change: Change | null; }
interface Change { direction: 'up' | 'down' | 'same'; text: string; }

const nf = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 });
const signed = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1, signDisplay: 'exceptZero' });
const rate = (part: number, whole: number) => (whole ? (100 * part) / whole : null);
const plural = (n: number, one: string, many: string) => `${nf.format(n)} ${n > 1 ? many : one}`;

@Component({
  selector: 'app-dashboard',
  imports: [RouterLink, DatePipe, DecimalPipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Tableau de bord' }]" />
    <div class="section-head"><h2>Tableau de bord</h2>
      <label class="field period"><span>Période</span>
        <select #period (change)="load(+period.value)">
          @for (p of periods; track p.days) { <option [value]="p.days" [selected]="p.days === days()">{{ p.label }}</option> }
        </select></label></div>

    @if (error(); as message) {
      <div class="note error" role="alert"><app-icon name="info" /><span class="grow">{{ message }}</span>
        <button type="button" class="light" (click)="load(days())">Réessayer</button></div>
    }
    @if (data(); as d) {
      <div class="dashboard" [class.stale]="loading()" [attr.aria-busy]="loading()">
        @if (d.test) {
          <div class="note"><app-icon name="info" /><span><b>Chiffres de vos tests.</b> Aucun email n'est encore parti vers une entreprise. Dès le premier envoi réel, seuls les envois aux entreprises seront comptés.</span></div>
        }
        <section class="kpis" aria-label="Indicateurs de la période">
          @for (k of kpis(); track k.label) {
            <div class="card"><h3>{{ k.label }}</h3>
              @if (k.value !== null) { <span class="value">{{ k.value | number: '1.0-1' }}{{ k.unit }}</span> }
              @else { <span class="value none">{{ k.none }}</span> }
              @if (k.change; as c) {
                <small><b [class.ok]="c.direction === 'up'" [class.error]="c.direction === 'down'">
                  @if (c.direction !== 'same') { <span aria-hidden="true">{{ c.direction === 'up' ? '▲' : '▼' }}</span> }
                  {{ c.text }}</b> vs période préc.</small>
              }
              @if (k.note) { <small>{{ k.note }}</small> }
            </div>
          }
        </section>

        <div class="board">
          <section class="card" aria-labelledby="weeks-title"><h3 id="weeks-title">Réponses par semaine</h3>
            @if (highest()) {
              <ol class="bars">
                @for (w of d.weeks; track w.start; let last = $last) {
                  <li [class.now]="last">
                    <span class="sr-only">Semaine du {{ w.start | date: 'd MMMM' }}{{ last ? ' (en cours)' : '' }} : {{ replies(w.replies) }}</span>
                    <span class="tip" aria-hidden="true">Semaine du {{ w.start | date: 'd MMMM' }}{{ last ? ' (en cours)' : '' }}</span>
                    <span class="n" aria-hidden="true">{{ w.replies }}</span>
                    <span class="bar" [style.--v]="w.replies / highest()"></span>
                    <span class="week" aria-hidden="true">S{{ w.number }}</span>
                  </li>
                }
              </ol>
            } @else { <p class="empty no-picture">Aucune réponse ces 8 dernières semaines.</p> }
          </section>
          <section class="card" aria-labelledby="activity-title"><h3 id="activity-title">Activité récente</h3>
            @if (d.activity.length) {
              <ul class="activity">
                @for (e of d.activity; track $index) {
                  <li [class]="e.type"><span class="dot" aria-hidden="true"></span>
                    <time [attr.datetime]="e.at" [title]="e.at | date: 'd MMMM y à HH:mm'">{{ when(e.at) }}</time>
                    <span>@if (link(e); as to) { <a [routerLink]="to">{{ title(e) }}</a> } @else { {{ title(e) }} }
                      @if (about(e); as a) { <span class="muted" dir="auto">{{ a }}</span> }</span></li>
                }
              </ul>
            } @else { <p class="empty no-picture">Rien pour le moment. Vos envois et les réponses apparaîtront ici.</p> }
          </section>
        </div>

        <section class="card" aria-labelledby="campaigns-title">
          <div class="section-head"><h3 id="campaigns-title">Campagnes en cours</h3>
            <a class="button primary" routerLink="/campaigns/new"><app-icon name="plus" />Nouvelle campagne</a></div>
          <div class="table-wrap"><table class="table running">
            <thead><tr><th class="start">Campagne</th><th>Statut</th><th>Contactés</th><th>Réponses</th><th>RDV</th></tr></thead>
            <tbody>
              @for (c of d.campaigns; track c.id) {
                <tr><td class="start"><a class="open-row" [routerLink]="['/campaigns', c.id]" dir="auto">{{ c.name }}</a>&ngsp;@if (c.test) { <span class="tag">Test</span> }</td>
                  <td><span class="pill" [class]="c.status === 'active' ? 'approved' : 'paused'">{{ c.status === 'active' ? 'Active' : 'En pause' }}</span></td>
                  <td>{{ c.contacted | number }}</td>
                  <td class="nowrap">{{ campaignRate(c) }}</td>
                  <td class="nowrap">@if (c.meetings !== null) { {{ c.meetings }} } @else { <small>Non disponible</small> }</td></tr>
              } @empty { <tr><td colspan="5" class="empty">Aucune campagne en cours.</td></tr> }
            </tbody>
          </table></div>
        </section>
      </div>
    } @else if (loading()) {
      <div class="card"><p class="empty no-picture" role="status">Chargement…</p></div>
    }
  `,
})
export class DashboardPage implements OnDestroy {
  private api = inject(ApiService);
  private request?: Subscription;
  readonly periods = [
    { days: 7, label: '7 derniers jours' }, { days: 30, label: '30 derniers jours' },
    { days: 90, label: '90 derniers jours' }, { days: 365, label: '12 derniers mois' },
  ];
  days = signal(30);
  data = signal<Dashboard | null>(null);
  loading = signal(false);
  error = signal('');
  highest = computed(() => Math.max(0, ...(this.data()?.weeks ?? []).map((w) => w.replies)));
  kpis = computed<Kpi[]>(() => {
    const d = this.data();
    if (!d) return [];
    const { current: now, previous: before } = d;
    const share = (f: DashboardFigures) => rate(f.replied, f.contacted);
    return [
      { label: 'Emails envoyés', value: now.sent, none: '', change: this.percent(now.sent, before.sent) },
      {
        label: 'Taux de réponse', value: share(now), unit: ' %', none: 'Aucun envoi', change: this.points(share(now), share(before)),
        note: now.contacted ? `${nf.format(now.replied)} sur ${plural(now.contacted, 'entreprise contactée', 'entreprises contactées')}` : undefined,
      },
      {
        label: 'Rendez-vous', value: now.meetings, none: 'Non disponible', change: this.difference(now.meetings, before.meetings),
        note: now.meetings === null ? 'Les rendez-vous ne sont pas encore suivis.' : undefined,
      },
      { label: 'Opportunités CRM', value: now.opportunities, none: '', change: this.difference(now.opportunities, before.opportunities) },
    ];
  });

  constructor() { this.load(30); }
  ngOnDestroy() { this.request?.unsubscribe(); }

  load(days: number) {
    this.days.set(days);
    this.loading.set(true);
    this.error.set('');
    this.request?.unsubscribe(); // a slow answer must not replace a newer one
    this.request = this.api.dashboard(days).subscribe({
      next: (d) => { this.data.set(d); this.loading.set(false); },
      // Figures of another period under the new label would be wrong.
      error: (e) => { this.data.set(null); this.error.set(errorMessage(e)); this.loading.set(false); },
    });
  }

  private change(diff: number, text: string): Change {
    return { direction: diff > 0 ? 'up' : diff < 0 ? 'down' : 'same', text: diff ? text : 'Stable' };
  }
  private percent(now: number, before: number): Change | null {
    if (!before) return this.difference(now, before); // no percentage of nothing
    const diff = Math.round((100 * (now - before)) / before);
    return this.change(diff, `${signed.format(diff)} %`);
  }
  private points(now: number | null, before: number | null): Change | null {
    if (now === null || before === null) return null;
    const diff = Math.round(10 * (now - before)) / 10;
    return this.change(diff, `${signed.format(diff)} ${Math.abs(diff) >= 2 ? 'points' : 'point'}`);
  }
  private difference(now: number | null, before: number | null): Change | null {
    if (now === null || before === null || (!now && !before)) return null;
    return this.change(now - before, signed.format(now - before));
  }

  replies(n: number) { return plural(n, 'réponse', 'réponses'); }
  campaignRate(c: DashboardCampaign) {
    const r = rate(c.replied, c.contacted);
    return r === null ? '---' : `${nf.format(r)} %`;
  }

  when(iso: string): string {
    const at = new Date(iso);
    const midnight = new Date();
    midnight.setHours(0, 0, 0, 0);
    const time = at.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' });
    if (at >= midnight) return time;
    midnight.setDate(midnight.getDate() - 1);
    return at >= midnight ? `Hier ${time}` : at.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short' });
  }
  title(e: DashboardEvent): string {
    switch (e.type) {
      case 'sent': return plural(e.count, 'premier email envoyé', 'premiers emails envoyés');
      case 'follow_up': return plural(e.count, 'relance envoyée', 'relances envoyées');
      case 'to_validate': return plural(e.count, 'message à valider', 'messages à valider');
      case 'reply': return `Réponse : ${e.company ?? 'entreprise supprimée'}`;
      case 'blocked': return `Envoi bloqué : ${e.company ?? 'entreprise supprimée'}`;
      case 'paused': return 'Envois suspendus';
      case 'unsubscribed': return `Désinscription : ${e.company}`;
    }
  }
  about(e: DashboardEvent): string {
    switch (e.type) {
      case 'reply': return e.detail ? REPLY_CATEGORY[e.detail as ReplyCategory] : 'En cours de tri';
      case 'blocked': return sendingReason(e.detail ?? '');
      case 'paused': return e.detail === 'bounce_rate' ? "Trop d'adresses incorrectes" : '';
      case 'to_validate': return e.list_name ?? '';
      default: return '';
    }
  }
  link(e: DashboardEvent): string[] | null {
    if (e.type === 'reply') return ['/replies'];
    if (e.type === 'paused') return ['/settings/mailbox'];
    return e.list_id ? ['/lists', e.list_id, 'emails'] : null;
  }
}
