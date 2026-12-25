import { Component, DestroyRef, inject, input, OnInit, signal } from '@angular/core';
import { DecimalPipe, PercentPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { CONTACT_KIND, CONTACT_LABEL, LEAD_STATUS, Labels, SCORE_PARTS, leadSources, sourceInfo } from '../core/labels';
import { Contact, Lead, LeadList, LeadStatus } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';
import { Paginator } from '../shared/paginator';

const STAGES: Record<string, string> = {
  erp_clients: "Lecture des clients de l'ERP", search: 'Recherche dans les sources', web_read: 'Lecture des sites trouvés sur le web', pre_score: 'Fusion et pré-score',
  enrich: 'Lecture des sites web', ai_score: 'Score IA',
};

@Component({
  selector: 'app-list-detail',
  imports: [FormsModule, RouterLink, DecimalPipe, PercentPipe, Icon, PageHead, Paginator],
  template: `
    @if (list(); as l) {
      <app-page-head [trail]="[{ label: 'Listes de prospects', link: '/lists' }, { label: l.name }]" />

      @if (running()) {
        <div class="note" role="status">
          <span class="spinner"></span>
          <span>{{ stageLabel(l.job?.progress?.['stage']) }}
            @if (l.job?.progress?.['web_total']) { · {{ l.job?.progress?.['web_queries'] }}/{{ l.job?.progress?.['web_total'] }} requêtes web }
            @if (l.job?.progress?.['to_enrich']) { · {{ l.job?.progress?.['enriched'] }}/{{ l.job?.progress?.['to_enrich'] }} sites }
            @if (l.job?.progress?.['ai_total']) { · IA {{ l.job?.progress?.['ai_total'] }} prospects }</span>
          <span class="spacer"></span>
          <button type="button" (click)="cancel()">Annuler la recherche</button>
        </div>
      }
      @if (l.status === 'failed' && l.error?.startsWith('ErpError')) { <div class="note error" role="alert">La liste des clients n'a pas pu être lue dans l'ERP. La recherche s'est arrêtée pour ne pas proposer vos clients comme prospects. Réessayez plus tard ; si le problème continue, demandez à votre administrateur de vérifier l'accès à l'ERP.</div> }
      @else if (l.status === 'failed') { <div class="note error" role="alert">La recherche a échoué. Relancez-la depuis le profil cible ; si le problème continue, contactez votre administrateur.</div> }
      @if (l.status === 'cancelled') { <div class="note">Cette recherche a été annulée.</div> }

      @if (l.status === 'completed') {
        <div class="tabs">
          @for (t of tabs; track t.status) {
            <button type="button" [class.active]="status === t.status" [attr.aria-pressed]="status === t.status" (click)="setTab(t.status)">
              {{ t.label }} ({{ t.status ? (l.counts[t.status] ?? 0) : total(l) }})</button>
          }
        </div>

        @if (l.stats['sources_not_loaded']?.length) {
          <div class="note error"><span>
            Aucune donnée de référence chargée pour : {{ sourceNames(l.stats['sources_not_loaded']) }}.
            La recherche n'a donc rien pu y trouver. Demandez à votre administrateur de charger ces données,
            puis relancez la recherche.</span></div>
        }

        @if (l.stats['erp_clients_not_matched']; as n) {
          <div class="note" role="status"><span>{{ n | number }} clients de Wind ERP ne sont pas dans cette liste :
            ni leur nom ni les autres sources n'indiquent qu'ils correspondent aux secteurs ou mots-clés du profil.
            Pour les voir, créez un profil sans secteur, catégorie ni mot-clé, avec la seule source Wind ERP.</span></div>
        }

        @if (webNotice(l); as w) { <div class="note" [class.error]="w.error" role="status"><span>{{ w.text }}</span></div> }

        <form class="card filters" (ngSubmit)="reload(true)">
          <label class="field"><span>Entreprise</span><input name="q" [(ngModel)]="q" placeholder="Nom de l'entreprise" /></label>
          <label class="slider"><span>Score minimum <b>{{ minScore }}</b></span>
            <input type="range" name="min" min="0" max="100" [style.--v]="minScore" [(ngModel)]="minScore" /></label>
          <button class="primary" type="submit">Rechercher</button>
          <button type="button" (click)="resetFilters()">Réinitialiser</button>
        </form>

        <div class="card stats">
          <div><b>{{ l.stats['candidates'] ?? 0 | number }}</b><span>candidats</span></div>
          <div><b>{{ l.stats['merged_companies'] ?? 0 | number }}</b><span>entreprises uniques</span></div>
          @if (l.stats['excluded_existing_customers']; as n) {
            <div><b>{{ n | number }}</b><span>déjà clients dans l'ERP, écartés</span></div>
          }
          @if (l.stats['web_search']; as w) {
            <div><b>{{ w.companies ?? 0 | number }}</b><span>entreprises trouvées par la recherche web</span></div>
          }
          @if (l.websites; as w) {
            <div><b>{{ w.read | number }}</b><span>sites web lus, sur {{ w.found | number }} trouvés</span></div>
            <div><b>{{ w.emails | number }}</b><span>emails trouvés sur ces sites</span></div>
          }
          <div><b>{{ l.stats['ai_scored'] ?? 0 }}</b><span>évalués par l'IA</span></div>
          <div><b>{{ l.stats['leads'] ?? 0 | number }}</b><span>prospects classés</span></div>
        </div>

        <div class="section-head">
          <div><h2>Liste des prospects</h2>
            @if (l.stats['ai_status'] === 'not_configured') {
              <p class="muted">Score IA non configuré : le classement utilise les règles seules.</p>
            }</div>
          <div class="actions">
            <button type="button" (click)="export()"><app-icon name="download" />Exporter CSV</button>
            <button type="button" [disabled]="!l.counts['validated']" (click)="export('validated')"><app-icon name="download" />Exporter les validés</button>
            <a class="button primary" [routerLink]="['/lists', l.id, 'emails']"><app-icon name="mail" />Emails ({{ l.counts['validated'] ?? 0 }} validés)</a>
          </div>
        </div>

        <div class="card">
          <form class="actions bulk" (ngSubmit)="bulk()">
            <label for="bulk">Valider tous les prospects à valider dont le score atteint</label>
            <input id="bulk" name="bulk" type="number" min="0" max="100" required [(ngModel)]="bulkMin" />
            <button type="submit"><app-icon name="check" />Valider</button>
          </form>
          <div class="table-wrap">
            <table class="table leads">
              <thead><tr><th>#</th><th>Score</th><th class="start prospect">Prospect</th><th>Lieu</th><th>Email</th><th>Téléphone</th>
                <th class="start">Source</th><th>Statut</th><th>Actions</th></tr></thead>
              <tbody>
                @for (lead of leads(); track lead.id) {
                  <tr [class.open]="open() === lead.id">
                    <td>{{ lead.rank }}</td>
                    <td><span class="score" [style.--v]="lead.score">{{ lead.score }}</span>
                      @if (lead.ai_score !== null) { <br /><small>IA {{ lead.ai_score }}</small> }</td>
                    <td class="start"><b dir="auto">{{ lead.company.name }}</b><br /><small>{{ labels.category(lead.company.category) }}</small></td>
                    <td dir="auto">{{ lead.company.locality || (lead.company.governorate_code ? labels.governorate(lead.company.governorate_code) : '---') }}</td>
                    <td class="email">{{ best(lead.contacts, 'email')?.value ?? '---' }}</td>
                    <td class="nowrap">{{ best(lead.contacts, 'phone')?.value ?? '---' }}</td>
                    <td class="start"><span class="sources">
                      @for (s of leadSources(lead); track s.key) {
                        <span class="source" [class]="s.key"><app-icon [name]="s.icon" />{{ s.label }}</span>
                      } @empty { --- }</span></td>
                    <td><span class="pill" [class]="lead.status">{{ leadStatus[lead.status] }}</span></td>
                    <td><div class="actions">
                      <button type="button" class="act ok" [class.on]="lead.status === 'validated'" [attr.aria-pressed]="lead.status === 'validated'"
                        title="Valider" [attr.aria-label]="'Valider ' + lead.company.name" (click)="setStatus(lead, 'validated')"><app-icon name="check" /></button>
                      <button type="button" class="act ko" [class.on]="lead.status === 'rejected'" [attr.aria-pressed]="lead.status === 'rejected'"
                        title="Rejeter" [attr.aria-label]="'Rejeter ' + lead.company.name" (click)="setStatus(lead, 'rejected')"><app-icon name="close" /></button>
                      <button type="button" class="act" title="Détails" [attr.aria-label]="'Détails de ' + lead.company.name"
                        [attr.aria-expanded]="open() === lead.id" (click)="toggle(lead.id)"><app-icon [name]="open() === lead.id ? 'down' : 'right'" /></button>
                    </div></td>
                  </tr>
                  @if (open() === lead.id) {
                    <tr class="detail"><td colspan="9">
                      <div class="cols">
                        <div>
                          <h4>Pourquoi ce score</h4>
                          <ul>@for (r of lead.breakdown.reasons ?? []; track r) { <li>{{ labels.reason(r) }}</li> }</ul>
                          @if (lead.ai_reason) { <p class="after"><b>Avis de l'IA :</b> {{ lead.ai_reason }}</p> }
                          <table class="contacts after">
                            @for (c of comps(lead); track c.label) { <tr><td>{{ c.label }}</td><td>{{ c.value | percent }}</td></tr> }
                            <tr><td>Score des règles</td><td>{{ lead.rule_score }}/100</td></tr>
                          </table>
                        </div>
                        <div>
                          <h4>Coordonnées et provenance</h4>
                          <table class="contacts">
                            @for (c of lead.contacts; track c.kind + c.value) {
                              <tr><td>{{ kinds[c.kind] ?? c.kind }}</td>
                                <td>{{ c.value }} @if (c.label) { <small>({{ contactLabels[c.label] ?? c.label }})</small> }</td>
                                <td class="nowrap">{{ c.confidence }} %</td><td><small>{{ sources(c) }}</small></td></tr>
                            } @empty { <tr><td>Aucune coordonnée trouvée</td></tr> }
                          </table>
                          @if (lead.company.address) { <p class="after" dir="auto">{{ lead.company.address }}</p> }
                          <p class="muted after">Fiche issue de : {{ refSources(lead) }}</p>
                        </div>
                      </div>
                    </td></tr>
                  }
                } @empty {
                  <tr><td colspan="9" class="empty" [class.no-picture]="!loaded()">{{ loaded() ? 'Aucune donnée disponible dans le tableau' : 'Chargement…' }}</td></tr>
                }
              </tbody>
            </table>
          </div>
          <app-paginator [total]="pageTotal()" [limit]="limit()" [offset]="offset()"
            (limitChange)="limit.set($event); reload(true)" (offsetChange)="offset.set($event); reload()" />
        </div>
      }
    }
  `,
})
export class ListDetailPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  private destroyRef = inject(DestroyRef);
  list = signal<LeadList | null>(null);
  leads = signal<Lead[]>([]);
  pageTotal = signal(0);
  open = signal<string | null>(null);
  loaded = signal(false);
  limit = signal(25);
  offset = signal(0);
  status: LeadStatus | '' = ''; q = ''; minScore = 0; bulkMin = 70;

  labels = inject(Labels);
  leadStatus = LEAD_STATUS; kinds = CONTACT_KIND; contactLabels = CONTACT_LABEL;
  leadSources = leadSources;
  tabs: { status: LeadStatus | ''; label: string }[] = [
    { status: '', label: 'Tous' }, { status: 'to_validate', label: 'À valider' },
    { status: 'validated', label: 'Validés' }, { status: 'rejected', label: 'Rejetés' },
  ];
  private timer: ReturnType<typeof setTimeout> | undefined;

  ngOnInit() {
    this.poll();
    this.destroyRef.onDestroy(() => clearTimeout(this.timer));
  }

  running() { const s = this.list()?.status; return s === 'queued' || s === 'running'; }
  stageLabel(s?: string) { return (s && STAGES[s]) || "En file d'attente"; }
  total(l: LeadList) { return Object.values(l.counts).reduce((a, b) => a + b, 0); }
  comps(l: Lead) { return Object.entries(l.breakdown.components ?? {}).map(([k, value]) => ({ label: SCORE_PARTS[k] ?? k, value })); }
  sourceNames(keys: string[]) { return keys.map((k) => sourceInfo(k).label).join(', '); }
  /** What to tell the user when the live web search was incomplete or found nothing. */
  webNotice(l: LeadList): { text: string; error: boolean } | null {
    const w = l.stats['web_search'];
    switch (w?.status) {
      case undefined: return null;
      case 'not_configured': return { error: true, text: "La recherche web n'est pas configurée : la liste vient des autres sources. Votre administrateur peut l'activer." };
      case 'no_criteria': return { error: false, text: 'Recherche web ignorée : ajoutez au profil un secteur, une catégorie ou un mot-clé.' };
      case 'failed': return { error: true, text: `La recherche web n'a pas abouti. Le moteur a pu bloquer temporairement les requêtes : relancez plus tard. La liste vient des autres sources.` };
      case 'partial': return { error: false, text: `La recherche web est incomplète : le moteur a refusé une partie des requêtes.` };
      default: return w.companies ? null : { error: false, text: "La recherche web n'a trouvé aucun site d'entreprise correspondant au profil." };
    }
  }
  sources(c: Contact) { return [...new Set(c.provenance.map((p) => p['url'] ?? sourceInfo(p['source']).label))].join(', '); }
  best(cs: Contact[], kind: string) {
    // Prefer a named business email, then generic, then free-mailbox; then confidence.
    const rank: Record<string, number> = { nominative: 0, mobile: 0, generic: 1, fixed: 1, personal: 2 };
    return cs.filter((c) => c.kind === kind && c.verification !== 'invalid')
      .sort((a, b) => (rank[a.label ?? ''] ?? 3) - (rank[b.label ?? ''] ?? 3) || b.confidence - a.confidence)[0];
  }
  refSources(l: Lead) {
    const n: Record<string, number> = {};
    for (const r of l.company.source_refs) n[r.source] = (n[r.source] ?? 0) + 1;
    return Object.entries(n).map(([s, c]) => sourceInfo(s).label + (c > 1 ? ` ×${c}` : '')).join(', ');
  }
  toggle(id: string) { this.open.set(this.open() === id ? null : id); }

  private poll() {
    this.api.list(this.id()).subscribe({ next: (l) => {
      const wasRunning = this.running();
      this.list.set(l);
      if (this.running()) this.timer = setTimeout(() => this.poll(), 1500);
      else if (wasRunning || this.leads().length === 0) this.reload(true);
    }, error: (e) => {
      this.toasts.error(errorMessage(e));
      // A short network cut must not freeze the progress of a running search.
      if (this.running() && (e.status === 0 || e.status >= 500)) this.timer = setTimeout(() => this.poll(), 10000);
    } });
  }

  setTab(s: LeadStatus | '') { this.status = s; this.reload(true); }
  resetFilters() { this.q = ''; this.minScore = 0; this.reload(true); }

  reload(reset = false) {
    if (reset) this.offset.set(0);
    this.api.leads(this.id(), { status: this.status || undefined, q: this.q || undefined,
                                min_score: this.minScore || undefined, limit: this.limit(), offset: this.offset() })
      .subscribe((p) => {
        // Validating the last rows of a filtered page empties it: go back to the first page.
        if (!p.items.length && p.total && this.offset()) return this.reload(true);
        this.leads.set(p.items); this.pageTotal.set(p.total); this.loaded.set(true);
      });
  }

  setStatus(lead: Lead, s: LeadStatus) {
    this.api.setLeadStatus(lead.id, s).subscribe(() => { this.refreshCounts(); this.reload(); });
  }

  bulk() {
    this.api.bulkStatus(this.id(), 'validated', this.bulkMin).subscribe(() => { this.refreshCounts(); this.reload(); });
  }

  cancel() { this.api.cancelList(this.id()).subscribe((l) => this.list.set(l)); }

  private refreshCounts() { this.api.list(this.id()).subscribe((l) => this.list.set(l)); }

  export(status?: string) {
    this.api.exportCsv(this.id(), status).subscribe((blob) => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `prospects-${this.id().slice(0, 8)}${status ? '-' + status : ''}.csv`;
      a.click();
      URL.revokeObjectURL(a.href);
    });
  }
}
