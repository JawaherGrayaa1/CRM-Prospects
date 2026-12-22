import { Component, DestroyRef, inject, input, OnInit, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { Contact, Lead, LeadList, LeadStatus } from '../core/models';

const STAGES: Record<string, string> = {
  search: 'Recherche dans les sources', pre_score: 'Fusion et pré-score',
  enrich: 'Lecture des sites web', ai_score: 'Score IA',
};

@Component({
  selector: 'app-list-detail',
  imports: [FormsModule, RouterLink, DatePipe],
  template: `
    @if (list(); as l) {
      <div class="page-head">
        <div>
          <a routerLink="/lists">← Listes</a>
          <h1>{{ l.name }}</h1>
          <span class="status" [class]="l.status">{{ l.status }}</span>
          <small class="muted"> créée le {{ l.created_at | date: 'short' }}</small>
        </div>
        <div class="row">
          @if (running()) { <button (click)="cancel()">Annuler</button> }
          @if (l.status === 'completed') {
            <button (click)="export()">Exporter CSV</button>
            <button (click)="export('validated')">Exporter validés</button>
            <a class="button primary" [routerLink]="['/lists', l.id, 'emails']">Emails ({{ l.counts['validated'] ?? 0 }} validés)</a>
          }
        </div>
      </div>

      @if (running()) {
        <div class="card info">
          <div class="spinner"></div>
          {{ stageLabel(l.job?.progress?.['stage']) }}
          @if (l.job?.progress?.['to_enrich']) { · {{ l.job?.progress?.['enriched'] }}/{{ l.job?.progress?.['to_enrich'] }} sites }
          @if (l.job?.progress?.['ai_total']) { · IA {{ l.job?.progress?.['ai_total'] }} prospects }
        </div>
      }
      @if (l.status === 'failed') { <div class="card error">Échec : {{ l.error }}</div> }

      @if (l.status === 'completed') {
        <div class="stats">
          <div><b>{{ l.stats['candidates'] }}</b><span>candidats</span></div>
          <div><b>{{ l.stats['merged_companies'] }}</b><span>entreprises uniques</span></div>
          <div><b>{{ l.stats['websites_read_ok'] ?? 0 }}/{{ l.stats['websites_to_read'] ?? 0 }}</b><span>sites lus</span></div>
          <div><b>{{ l.stats['emails_found_on_websites'] ?? 0 }}</b><span>emails trouvés sur sites</span></div>
          <div><b>{{ l.stats['ai_scored'] ?? 0 }}</b><span>scorés par l'IA</span></div>
          <div><b>{{ l.stats['leads'] }}</b><span>prospects classés</span></div>
        </div>
        @if (l.stats['sources_not_loaded']?.length) {
          <div class="card error">
            Aucune donnée de référence chargée pour : {{ l.stats['sources_not_loaded'].join(', ') }}.
            La recherche n'a donc rien pu trouver. Lancez une fois l'import des lieux
            (<code>docker compose --profile tools run --rm places-loader</code>, voir le README),
            puis relancez la recherche.
          </div>
        }
        @if (l.stats['ai_status'] === 'not_configured') {
          <p class="muted">Score IA non configuré : le classement utilise les règles seules.</p>
        }

        <div class="toolbar">
          <select [(ngModel)]="status" (change)="reload(true)">
            <option value="">Tous ({{ total(l) }})</option>
            <option value="to_validate">À valider ({{ l.counts['to_validate'] ?? 0 }})</option>
            <option value="validated">Validés ({{ l.counts['validated'] ?? 0 }})</option>
            <option value="rejected">Rejetés ({{ l.counts['rejected'] ?? 0 }})</option>
          </select>
          <input placeholder="Rechercher une entreprise" [(ngModel)]="q" (keyup.enter)="reload(true)" />
          <span class="spacer"></span>
          <label>Valider tout ≥ <input type="number" min="0" max="100" [(ngModel)]="bulkMin" class="small" /></label>
          <button class="primary" (click)="bulk()">Valider</button>
        </div>

        <table class="table leads">
          <thead><tr><th>#</th><th>Score</th><th>Entreprise</th><th>Lieu</th><th>Email</th><th>Téléphone</th><th>Statut</th></tr></thead>
          <tbody>
            @for (lead of leads(); track lead.id) {
              <tr (click)="toggle(lead.id)" class="clickable" [class.open]="open() === lead.id">
                <td>{{ lead.rank }}</td>
                <td><div class="score" [style.--v]="lead.score">{{ lead.score }}</div>
                  @if (lead.ai_score !== null) { <small class="muted">IA {{ lead.ai_score }}</small> }</td>
                <td><b dir="auto">{{ lead.company.name }}</b><br /><small class="muted">{{ lead.company.category }}</small></td>
                <td dir="auto">{{ lead.company.locality || lead.company.governorate_code }}</td>
                <td>{{ best(lead.contacts, 'email')?.value ?? '—' }}</td>
                <td>{{ best(lead.contacts, 'phone')?.value ?? '—' }}</td>
                <td (click)="$event.stopPropagation()">
                  <button class="icon ok" [class.on]="lead.status === 'validated'" title="Valider"
                    (click)="setStatus(lead, 'validated')">✓</button>
                  <button class="icon ko" [class.on]="lead.status === 'rejected'" title="Rejeter"
                    (click)="setStatus(lead, 'rejected')">✕</button>
                </td>
              </tr>
              @if (open() === lead.id) {
                <tr class="detail"><td colspan="7">
                  <div class="cols">
                    <div>
                      <h4>Pourquoi ce score</h4>
                      <ul>@for (r of lead.breakdown.reasons ?? []; track r) { <li>{{ r }}</li> }</ul>
                      <p class="muted">
                        @for (c of comps(lead); track c[0]) { {{ c[0] }} {{ c[1] }} · }
                        règles {{ lead.rule_score }}
                      </p>
                      @if (lead.ai_reason) { <p><b>IA :</b> {{ lead.ai_reason }}</p> }
                      @if (lead.company.address) { <p dir="auto">{{ lead.company.address }}</p> }
                    </div>
                    <div>
                      <h4>Coordonnées et provenance</h4>
                      <table class="table compact">
                        @for (c of lead.contacts; track c.kind + c.value) {
                          <tr><td>{{ c.kind }}</td><td>{{ c.value }}</td><td>{{ c.label }}</td>
                            <td>{{ c.confidence }}%</td>
                            <td><small class="muted">{{ sources(c) }}</small></td></tr>
                        }
                      </table>
                      <small class="muted">Sources de la fiche : {{ refSources(lead) }}</small>
                    </div>
                  </div>
                </td></tr>
              }
            }
          </tbody>
        </table>
        <div class="row">
          <button [disabled]="offset === 0" (click)="page(-1)">← Précédent</button>
          <span class="muted">{{ offset + 1 }}–{{ offset + leads().length }} sur {{ pageTotal() }}</span>
          <button [disabled]="offset + limit >= pageTotal()" (click)="page(1)">Suivant →</button>
        </div>
      }
    }
  `,
})
export class ListDetailPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  private destroyRef = inject(DestroyRef);
  list = signal<LeadList | null>(null);
  leads = signal<Lead[]>([]);
  pageTotal = signal(0);
  open = signal<string | null>(null);
  status = ''; q = ''; bulkMin = 70; limit = 50; offset = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  ngOnInit() {
    this.poll();
    this.destroyRef.onDestroy(() => clearTimeout(this.timer));
  }

  running() { const s = this.list()?.status; return s === 'queued' || s === 'running'; }
  stageLabel(s?: string) { return (s && STAGES[s]) || "En file d'attente"; }
  total(l: LeadList) { return Object.values(l.counts).reduce((a, b) => a + b, 0); }
  comps(l: Lead) { return Object.entries(l.breakdown.components ?? {}); }
  sources(c: Contact) { return [...new Set(c.provenance.map((p) => p['url'] ?? p['source']))].join(', '); }
  best(cs: Contact[], kind: string) {
    // Prefer a named business email, then generic, then free-mailbox; then confidence.
    const rank: Record<string, number> = { nominative: 0, mobile: 0, generic: 1, fixed: 1, personal: 2 };
    return cs.filter((c) => c.kind === kind && c.verification !== 'invalid')
      .sort((a, b) => (rank[a.label ?? ''] ?? 3) - (rank[b.label ?? ''] ?? 3) || b.confidence - a.confidence)[0];
  }
  refSources(l: Lead) {
    const n: Record<string, number> = {};
    for (const r of l.company.source_refs) n[r.source] = (n[r.source] ?? 0) + 1;
    return Object.entries(n).map(([s, c]) => (c > 1 ? `${s} ×${c}` : s)).join(', ');
  }
  toggle(id: string) { this.open.set(this.open() === id ? null : id); }

  private poll() {
    this.api.list(this.id()).subscribe((l) => {
      const wasRunning = this.running();
      this.list.set(l);
      if (this.running()) this.timer = setTimeout(() => this.poll(), 1500);
      else if (wasRunning || this.leads().length === 0) this.reload(true);
    });
  }

  reload(reset = false) {
    if (reset) this.offset = 0;
    this.api.leads(this.id(), { status: this.status || undefined, q: this.q || undefined,
                                limit: this.limit, offset: this.offset })
      .subscribe((p) => { this.leads.set(p.items); this.pageTotal.set(p.total); });
  }

  page(d: number) { this.offset = Math.max(0, this.offset + d * this.limit); this.reload(); }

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
