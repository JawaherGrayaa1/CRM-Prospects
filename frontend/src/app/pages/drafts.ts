import { Component, DestroyRef, computed, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';
import { ApiService } from '../core/api.service';
import { Draft, DraftBatch, DraftIssue, DraftPage, DraftStatus, Language, LeadList, SenderProfileOut } from '../core/models';

const STATUS: Record<DraftStatus, string> = {
  pending: 'Rédaction…', draft: 'À relire', approved: 'Approuvé', rejected: 'Rejeté', failed: 'Échec',
};
const ISSUES: Record<string, string> = {
  empty_subject: "L'objet est vide", empty_body: 'Le message est vide',
  subject_too_long: "L'objet est trop long", body_too_long: 'Le message est trop long (mots)',
  placeholder: 'Texte à compléter', forbidden_word: 'Mot interdit',
  unverified_number: 'Chiffre absent des informations connues, à vérifier',
  unverified_link: 'Lien ou adresse absent des informations connues, à vérifier',
  wrong_language: 'La langue du message semble différente',
  profile_incomplete: "Le profil d'expéditeur est incomplet",
  no_recipient: 'Aucun destinataire', personal_mailbox: 'Adresse de messagerie personnelle',
};

@Component({
  selector: 'app-drafts',
  imports: [FormsModule, RouterLink],
  template: `
    <div class="page-head">
      <div>
        <a [routerLink]="['/lists', id()]">← {{ list()?.name ?? 'Liste' }}</a>
        <h1>Emails</h1>
        <small class="muted">Aucun email n'est envoyé d'ici : approuver un message le marque prêt pour l'envoi.</small>
      </div>
    </div>

    @if (profile(); as p) {
      @if (p.missing_fields.length) {
        <div class="card info">Avant de rédiger, complétez votre
          <a routerLink="/settings/messaging">profil d'expéditeur</a> (offre, signature, adresse postale).</div>
      } @else {
        <div class="card">
          <div class="cols">
            <label>Langue
              <select [(ngModel)]="language">
                <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
              </select></label>
            @if (p.ai_provider !== 'none') {
              <label>Consigne pour l'IA (facultatif)
                <input [(ngModel)]="instructions" maxlength="500" dir="auto" placeholder="Ex. : proposer une visite sur place" /></label>
            }
          </div>
          @if (p.ai_provider === 'none') {
            <p class="muted">IA non configurée : les emails suivent un modèle standard rempli avec votre profil.</p>
          }
          <button class="primary" [disabled]="busy() || !validated()" (click)="create()">
            Rédiger pour les prospects validés ({{ validated() }})</button>
          @if (batch(); as b) { <p role="status">{{ batchText(b) }}</p> }
        </div>
      }
    }
    @if (error()) { <div class="card error" role="alert">{{ error() }}</div> }

    @if (page()?.items?.length) {
      <div class="drafts">
        <div>
          <label>Afficher
            <select [(ngModel)]="filter" (ngModelChange)="filterChanged()">
              <option value="">Tous ({{ page()!.total }})</option>
              @for (s of statuses; track s) { <option [value]="s">{{ label(s) }} ({{ page()!.counts[s] ?? 0 }})</option> }
            </select></label>
          <div class="card draft-list">
            @for (d of visible(); track d.id) {
              <button type="button" [class.open]="d.id === openId()" [attr.aria-current]="d.id === openId()" (click)="select(d)">
                <span><b dir="auto">{{ d.company_name }}</b><br />
                  <small class="muted">Score {{ d.lead_score }}
                    @if (blocked(d)) { <span class="error">· à corriger</span> }
                    @else if (d.issues.length) { <span class="warn">· à vérifier</span> }</small></span>
                <span class="status" [class]="d.status">{{ label(d.status) }}</span>
              </button>
            } @empty { <p class="muted">Aucun email dans cet état.</p> }
          </div>
        </div>

        @if (open(); as d) {
          <div class="card">
            <div class="row"><h3 dir="auto">{{ d.company_name }}</h3>
              <span class="status" [class]="d.status">{{ label(d.status) }}</span></div>

            @if (d.lead_status !== 'validated') {
              <p class="error">Ce prospect n'est plus validé : l'email ne peut pas être approuvé.</p>
            }
            @if (d.status === 'pending') {
              <p><span class="spinner"></span>Rédaction en cours</p>
            } @else {
              @if (d.status === 'failed' && d.error !== 'lead_not_validated') {
                <p class="error">La rédaction a échoué : {{ d.error }}</p>
              }
              @if (d.issues.length) {
                <ul class="issues">
                  @for (i of d.issues; track i.code) {
                    <li [class]="i.severity === 'block' ? 'error' : 'warn'">{{ issue(i) }}</li>
                  }
                </ul>
              }
              <label>À
                <select [(ngModel)]="to">
                  @for (e of d.email_options; track e.value) { <option [value]="e.value">{{ e.value }}</option> }
                </select></label>
              <label>Objet<input [(ngModel)]="subject" maxlength="300" dir="auto" /></label>
              <label>Message<textarea class="body" [(ngModel)]="body" maxlength="8000" dir="auto"></textarea></label>
              <div class="footer-preview muted" dir="auto">{{ footer(d) }}</div>
              <div class="row">
                <button (click)="copy(d)">{{ copied() ? 'Copié' : 'Copier' }}</button>
                <span class="spacer"></span>
                @if (dirty(d)) {
                  <button (click)="select(d)">Annuler les modifications</button>
                  <button class="primary" [disabled]="busy()" (click)="save(d)">Enregistrer</button>
                } @else {
                  <button [disabled]="busy() || d.status === 'rejected'" (click)="review(d, 'rejected')">Rejeter</button>
                  <button class="primary" [disabled]="busy() || !canApprove(d)" (click)="review(d, 'approved')">Approuver</button>
                }
              </div>
            }

            <fieldset>
              <legend>Réécrire</legend>
              <div class="cols">
                <label>Langue
                  <select [(ngModel)]="redoLanguage">
                    <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
                  </select></label>
                @if (profile()?.ai_provider !== 'none') {
                  <label>Consigne<input [(ngModel)]="redoInstructions" maxlength="500" dir="auto" placeholder="Ex. : plus court" /></label>
                }
              </div>
              <button [disabled]="busy() || d.lead_status !== 'validated'" (click)="redo(d)">Réécrire</button>
              <small class="muted"> Remplace le texte ci-dessus.</small>
            </fieldset>

            <div class="cols">
              <div><h4>Pourquoi ce prospect</h4>
                <ul>@for (r of d.selection_reasons; track $index) { <li dir="auto">{{ r }}</li> }</ul></div>
              @if (d.facts_used.length) {
                <div><h4>Faits cités par l'IA</h4>
                  <ul>@for (r of d.facts_used; track $index) { <li dir="auto">{{ r }}</li> }</ul></div>
              }
            </div>
            <small class="muted">{{ d.origin === 'ai' ? 'Rédigé par ' + d.model : d.origin === 'template' ? 'Modèle standard' : '' }}
              @if (d.edited_by) { · modifié par {{ d.edited_by }} }
              @if (d.reviewed_by) { · relu par {{ d.reviewed_by }} }</small>
          </div>
        }
      </div>
    } @else if (page() && !profile()?.missing_fields?.length) {
      <div class="card empty">Aucun email rédigé pour cette liste.</div>
    }
  `,
})
export class DraftsPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  private timer: ReturnType<typeof setTimeout> | undefined;
  private destroyed = false;

  list = signal<LeadList | null>(null);
  profile = signal<SenderProfileOut | null>(null);
  page = signal<DraftPage | null>(null);
  batch = signal<DraftBatch | null>(null);
  openId = signal<string | null>(null);
  open = computed(() => this.page()?.items.find((d) => d.id === this.openId()) ?? null);
  busy = signal(false);
  copied = signal(false);
  error = signal('');

  statuses: DraftStatus[] = ['draft', 'approved', 'rejected', 'pending', 'failed'];
  filter: DraftStatus | '' = '';
  language: Language = 'fr'; instructions = '';
  to = ''; subject = ''; body = '';
  redoLanguage: Language = 'fr'; redoInstructions = '';

  constructor() {
    inject(DestroyRef).onDestroy(() => { this.destroyed = true; clearTimeout(this.timer); });
  }

  ngOnInit() {
    const fail = (e: HttpErrorResponse) => this.fail(e);
    this.api.list(this.id()).subscribe({ next: (l) => this.list.set(l), error: fail });
    this.api.messaging().subscribe({
      next: (p) => { this.profile.set(p); this.language = p.default_language; }, error: fail,
    });
    this.refresh();
  }

  label(s: DraftStatus) { return STATUS[s]; }
  issue(i: DraftIssue) { return (ISSUES[i.code] ?? i.code) + (i.detail && i.code !== 'profile_incomplete' ? ` : ${i.detail}` : ''); }
  blocked(d: Draft) { return d.issues.some((i) => i.severity === 'block'); }
  validated() { return this.list()?.counts['validated'] ?? 0; }
  visible() { return (this.page()?.items ?? []).filter((d) => !this.filter || d.status === this.filter); }
  canApprove(d: Draft) { return d.status !== 'approved' && d.status !== 'failed' && d.lead_status === 'validated' && !this.blocked(d); }
  dirty(d: Draft) { return this.subject !== d.subject || this.body !== d.body || this.to !== (d.to_email ?? ''); }

  footer(d: Draft) {
    const f = d.footer;
    return [f.signature, [f.company, f.postal_address].filter(Boolean).join(', '), f.source_notice,
            `${f.unsubscribe_label} (lien ajouté à l'envoi)`].filter(Boolean).join('\n');
  }

  batchText(b: DraftBatch) {
    return [
      `${b.queued} email(s) en rédaction`,
      b.already_drafted && `${b.already_drafted} déjà rédigé(s)`,
      b.drafted_in_other_list && `${b.drafted_in_other_list} déjà rédigé(s) dans une autre liste`,
      b.without_email && `${b.without_email} prospect(s) sans adresse email`,
      b.over_limit && `${b.over_limit} au-delà de la limite par lot, relancez ensuite`,
    ].filter(Boolean).join(' · ');
  }

  select(d: Draft) {
    this.openId.set(d.id);
    this.to = d.to_email ?? ''; this.subject = d.subject; this.body = d.body;
    this.redoLanguage = d.language; this.redoInstructions = d.instructions;
    this.copied.set(false);
  }
  filterChanged() {
    const v = this.visible();
    if (v.length && !v.some((d) => d.id === this.openId())) this.select(v[0]);
  }

  private refresh() {
    clearTimeout(this.timer);
    this.api.drafts(this.id()).subscribe({
      next: (p) => {
        const before = this.open();
        const editing = before !== null && this.dirty(before);
        this.page.set(p);
        const now = this.open();
        // Load a newly written text into the editor, but never over someone's typing.
        if (!now) { if (p.items.length) this.select(p.items[0]); }
        else if (!editing && now.version + now.status !== (before?.version ?? '') + (before?.status ?? '')) this.select(now);
        if (p.counts.pending && !this.destroyed) this.timer = setTimeout(() => this.refresh(), 2000);
      },
      error: (e) => this.fail(e),
    });
  }

  create() {
    this.run(this.api.createDrafts(this.id(), this.language, this.instructions), (b) => {
      this.batch.set(b); this.refresh();
    });
  }
  save(d: Draft) {
    this.run(this.api.editDraft(d.id, { version: d.version, subject: this.subject, body: this.body, to_email: this.to || undefined }),
      (r) => this.replace(r));
  }
  redo(d: Draft) {
    this.run(this.api.regenerateDraft(d.id, this.redoLanguage, this.redoInstructions), (r) => { this.replace(r); this.refresh(); });
  }
  review(d: Draft, decision: 'approved' | 'rejected') {
    this.run(this.api.reviewDraft(d.id, d.version, decision), (r) => {
      this.replace(r);
      const next = this.page()!.items.find((x) => x.status === 'draft');
      if (next && (!this.filter || this.filter === 'draft')) this.select(next);
    });
  }
  copy(d: Draft) {
    navigator.clipboard.writeText(`${this.subject}\n\n${this.body}\n\n${d.footer.signature}`)
      .then(() => this.copied.set(true), () => this.error.set('La copie a échoué.'));
  }

  private replace(r: Draft) {
    const p = this.page()!;
    const items = p.items.map((x) => (x.id === r.id ? r : x));
    const counts: DraftPage['counts'] = {};
    for (const x of items) counts[x.status] = (counts[x.status] ?? 0) + 1;
    this.page.set({ ...p, items, counts });
    this.select(r);
  }
  private run<T>(call: Observable<T>, done: (r: T) => void) {
    this.busy.set(true); this.error.set('');
    call.subscribe({
      next: (r) => { this.busy.set(false); done(r); },
      error: (e) => { this.busy.set(false); this.fail(e); },
    });
  }
  private fail(e: HttpErrorResponse) {
    this.error.set(
      e.status === 403 ? 'Votre rôle ne permet que la lecture.'
        : e.status === 409 ? "L'email ou son prospect a changé entre-temps. Rechargez la page avant de continuer."
          : "L'opération a échoué. Réessayez dans un instant.");
  }
}
