import { Component, DestroyRef, computed, effect, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { Observable } from 'rxjs';
import { ApiService } from '../core/api.service';
import { Labels, sendingError, sendingReason } from '../core/labels';
import { Draft, DraftBatch, DraftIssue, DraftPage, DraftStatus, Language, LeadList, SenderProfileOut, Sending } from '../core/models';
import { EmailFrame } from '../shared/email-frame';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

const STATUS: Record<DraftStatus, string> = {
  pending: 'Rédaction…', draft: 'À relire', approved: 'Approuvé', rejected: 'Rejeté', failed: 'Échec',
  sending: 'Envoi prévu', sent: 'Envoyé',
};
const ISSUES: Record<string, string> = {
  empty_subject: "L'objet est vide", empty_body: 'Le message est vide',
  subject_too_long: "L'objet est trop long", body_too_long: 'Le message est trop long (mots)',
  placeholder: 'Texte à compléter', forbidden_word: 'Mot interdit',
  unverified_number: 'Chiffre absent des informations connues, à vérifier',
  unverified_link: 'Lien ou adresse absent des informations connues, à vérifier',
  wrong_language: 'La langue du message semble différente',
  profile_incomplete: "Le profil d'expéditeur est incomplet",
  no_recipient: 'Aucun destinataire', excluded: "Destinataire dans la liste d'exclusion", personal_mailbox: 'Adresse de messagerie personnelle',
};

@Component({
  selector: 'app-drafts',
  imports: [FormsModule, RouterLink, EmailFrame, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Listes de prospects', link: '/lists' },
      { label: list()?.name ?? 'Liste', link: ['/lists', id()] }, { label: 'Emails' }]" />

    <div class="section-head"><div><h2>Rédiger les emails</h2>
      <p class="muted">@if (live()) { Un email approuvé part quand vous cliquez sur « Envoyer ». }
        @else { L'envoi aux entreprises est désactivé : vous pouvez approuver les emails et vous envoyer des tests. }</p></div></div>
    @if (profile(); as p) {
      @if (p.missing_fields.length) {
        <div class="note"><app-icon name="info" /><span>Avant de rédiger, complétez votre
          <a routerLink="/settings/messaging">profil d'expéditeur</a> (offre, signature, adresse postale).</span></div>
      } @else {
        <div class="card">
          <div class="cols">
            <label class="field"><span>Langue</span>
              <select [(ngModel)]="language">
                <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
              </select></label>
            @if (p.ai_provider !== 'none') {
              <label class="field"><span>Consigne pour l'IA (facultatif)</span>
                <input [(ngModel)]="instructions" maxlength="500" dir="auto" placeholder="Ex. : proposer une visite sur place" /></label>
            }
            <button type="button" class="primary tall" [disabled]="busy() || !validated()" (click)="create()">
              Rédiger pour les prospects validés ({{ validated() }})</button>
          </div>
          @if (p.ai_provider === 'none') {
            <p class="muted after">IA non configurée : les emails suivent un modèle standard rempli avec votre profil.</p>
          }
          @if (batch(); as b) { <p class="after" role="status">{{ batchText(b) }}</p> }
        </div>
      }
    }
    @if (error()) { <div class="note error" role="alert">{{ error() }}</div> }
    @if (info()) { <div class="note" role="status"><app-icon name="check" /><span>{{ info() }}</span></div> }

    @if (page()?.items?.length) {
      <div class="section-head"><h2>Emails rédigés</h2>
        @if (live() && page()!.counts['approved']) {
          <button type="button" class="primary" [disabled]="busy()" (click)="confirmAll.showModal()"><app-icon name="send" />Envoyer les emails approuvés ({{ page()!.counts['approved'] }})</button>
        }</div>
      <div class="drafts">
        <div>
          <label class="field"><span>Afficher</span>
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
                <span class="pill" [class]="d.status">{{ label(d.status) }}</span>
              </button>
            } @empty { <p class="muted">Aucun email dans cet état.</p> }
          </div>
        </div>

        @if (open(); as d) {
          <div class="card">
            <div class="section-head"><h3 dir="auto">{{ d.company_name }}</h3>
              <span class="pill" [class]="d.status">{{ label(d.status) }}</span></div>

            @if (d.lead_status !== 'validated') {
              <p class="note error">Ce prospect n'est plus validé : l'email ne peut pas être approuvé.</p>
            }
            @if (d.status === 'pending') {
              <p class="note" role="status"><span class="spinner"></span>Rédaction en cours</p>
            } @else if (d.status === 'sending' || d.status === 'sent') {
              <p class="note" [class.error]="d.error" role="status"><app-icon name="send" />
                <span>@if (d.error) { {{ reason(d.error) }}. Il ne sera pas renvoyé. }
                  @else if (d.status === 'sent') { Envoyé à {{ d.to_email }}. }
                  @else { En attente d'envoi à {{ d.to_email }}, selon vos limites et vos heures d'envoi. }</span>
                @if (d.status === 'sending') { <span class="spacer"></span><button type="button" [disabled]="busy()" (click)="cancel(d)">Annuler l'envoi</button> }</p>
              <h4 dir="auto">{{ d.subject }}</h4>
              <app-email-frame [html]="preview()" title="Email envoyé" />
            } @else {
              @if (d.status === 'approved' && d.error) { <p class="note error">L'email n'est pas parti : {{ reason(d.error) }}.</p> }
              @if (d.status === 'failed' && d.error !== 'lead_not_validated') {
                <p class="note error">La rédaction a échoué : {{ d.error }}</p>
              }
              @if (d.issues.length) {
                <ul class="form-section">
                  @for (i of d.issues; track i.code) {
                    <li [class]="i.severity === 'block' ? 'error' : 'warn'">{{ issue(i) }}</li>
                  }
                </ul>
              }
              <div class="stack">
                <label class="field"><span>À</span>
                  <select [(ngModel)]="to">
                    @for (e of d.email_options; track e.value) { <option [value]="e.value">{{ e.value }}</option> }
                  </select></label>
                <label class="field"><span>Objet</span><input [(ngModel)]="subject" maxlength="300" dir="auto" /></label>
                <label class="field"><span>Message</span><textarea class="body" [(ngModel)]="body" maxlength="8000" dir="auto"></textarea></label>
                @if (d.status !== 'failed') {
                  <div><h4>Aperçu de l'email reçu</h4>
                    @if (dirty(d)) { <p class="muted form-section">Enregistrez pour mettre l'aperçu à jour.</p> }
                    <app-email-frame [html]="preview()" title="Aperçu de l'email reçu" /></div>
                }
                <div class="actions">
                  <button type="button" class="light" (click)="copy(d)"><app-icon name="copy" />{{ copied() ? 'Copié' : 'Copier' }}</button>
                  <button type="button" class="light" [disabled]="busy() || dirty(d) || d.status === 'failed'" (click)="test(d)"><app-icon name="send" />M'envoyer un test</button>
                  <span class="spacer"></span>
                  @if (dirty(d)) {
                    <button type="button" (click)="select(d)">Annuler les modifications</button>
                    <button type="button" class="primary" [disabled]="busy()" (click)="save(d)">Enregistrer</button>
                  } @else {
                    <button type="button" [disabled]="busy() || d.status === 'rejected'" (click)="review(d, 'rejected')">Rejeter</button>
                    <button type="button" class="primary" [disabled]="busy() || !canApprove(d)" (click)="review(d, 'approved')">Approuver</button>
                    @if (live() && d.status === 'approved') {
                      <button type="button" class="primary" [disabled]="busy() || blocked(d)" (click)="send(d)"><app-icon name="send" />Envoyer</button>
                    }
                  }
                </div>
              </div>
            }

            @if (d.status !== 'sending' && d.status !== 'sent') {
            <div class="divided">
              <h4>Réécrire</h4>
              <p class="muted form-section">Remplace le texte ci-dessus.</p>
              <div class="cols">
                <label class="field"><span>Langue</span>
                  <select [(ngModel)]="redoLanguage">
                    <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
                  </select></label>
                @if (profile()?.ai_provider !== 'none') {
                  <label class="field"><span>Consigne</span><input [(ngModel)]="redoInstructions" maxlength="500" dir="auto" placeholder="Ex. : plus court" /></label>
                }
                <button type="button" class="tall" [disabled]="busy() || d.lead_status !== 'validated'" (click)="redo(d)">Réécrire</button>
              </div>
            </div>
            }

            <div class="cols divided">
              <div><h4>Pourquoi ce prospect</h4>
                <ul>@for (r of d.selection_reasons; track $index) { <li dir="auto">{{ labels.reason(r) }}</li> }</ul></div>
              @if (d.facts_used.length) {
                <div><h4>Faits cités par l'IA</h4>
                  <ul>@for (r of d.facts_used; track $index) { <li dir="auto">{{ r }}</li> }</ul></div>
              }
            </div>
            <p class="muted after"><small>{{ d.origin === 'ai' ? 'Rédigé par ' + d.model : d.origin === 'template' ? 'Modèle standard' : '' }}
              @if (d.edited_by) { · modifié par {{ d.edited_by }} }
              @if (d.reviewed_by) { · relu par {{ d.reviewed_by }} }</small></p>
          </div>
        }
      </div>
    } @else if (page() && !profile()?.missing_fields?.length) {
      <div class="card empty muted">Aucun email rédigé pour cette liste.</div>
    }

    <dialog #confirmAll class="card" aria-labelledby="send-title">
      <h3 id="send-title">Envoyer {{ page()?.counts?.['approved'] }} email(s) aux entreprises ?</h3>
      <p>Ils partiront un par un, dans la limite de {{ sending()?.mailbox?.daily_limit }} par jour et pendant vos heures d'envoi. Un email parti ne peut pas être rappelé.</p>
      <div class="actions"><span class="spacer"></span>
        <button type="button" class="light" (click)="confirmAll.close()">Annuler</button>
        <button type="button" class="primary" (click)="confirmAll.close(); sendAll()">Envoyer</button></div>
    </dialog>
  `,
})
export class DraftsPage implements OnInit {
  id = input.required<string>();
  private api = inject(ApiService);
  labels = inject(Labels);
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
  info = signal('');
  sending = signal<Sending | null>(null);
  live = computed(() => this.sending()?.mode === 'live');
  preview = signal('');
  private previewKey = computed(() => { const d = this.open(); return d && d.body ? `${d.id}:${d.version}:${d.to_email}` : ''; });

  statuses: DraftStatus[] = ['draft', 'approved', 'rejected', 'pending', 'failed', 'sending', 'sent'];
  filter: DraftStatus | '' = '';
  language: Language = 'fr'; instructions = '';
  to = ''; subject = ''; body = '';
  redoLanguage: Language = 'fr'; redoInstructions = '';

  constructor() {
    effect((onCleanup) => {
      const id = this.previewKey().split(':')[0];
      this.preview.set('');
      if (!id) return;
      const sub = this.api.previewDraft(id).subscribe({ next: (r) => this.preview.set(r.html), error: () => {} });
      onCleanup(() => sub.unsubscribe());
    });
    inject(DestroyRef).onDestroy(() => { this.destroyed = true; clearTimeout(this.timer); });
  }

  ngOnInit() {
    const fail = (e: HttpErrorResponse) => this.fail(e);
    this.api.list(this.id()).subscribe({ next: (l) => this.list.set(l), error: fail });
    this.api.messaging().subscribe({
      next: (p) => { this.profile.set(p); this.language = p.default_language; }, error: fail,
    });
    this.api.sending().subscribe({ next: (s) => this.sending.set(s), error: fail });
    this.refresh();
  }

  reason = sendingReason;
  label(s: DraftStatus) { return STATUS[s]; }
  issue(i: DraftIssue) { return (ISSUES[i.code] ?? i.code) + (i.detail && i.code !== 'profile_incomplete' ? ` : ${i.detail}` : ''); }
  blocked(d: Draft) { return d.issues.some((i) => i.severity === 'block'); }
  validated() { return this.list()?.counts['validated'] ?? 0; }
  visible() { return (this.page()?.items ?? []).filter((d) => !this.filter || d.status === this.filter); }
  canApprove(d: Draft) { return d.status !== 'approved' && d.status !== 'failed' && d.lead_status === 'validated' && !this.blocked(d); }
  dirty(d: Draft) { return this.subject !== d.subject || this.body !== d.body || this.to !== (d.to_email ?? ''); }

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
        const wait = p.counts.pending ? 2000 : p.counts.sending ? 15000 : 0;
        if (wait && !this.destroyed) this.timer = setTimeout(() => this.refresh(), wait);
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
  test(d: Draft) {
    this.run(this.api.testDraft(d.id, d.version), (r) => this.info.set(`Test envoyé à ${r.to_email}. L'entreprise n'a rien reçu.`));
  }
  send(d: Draft) { this.run(this.api.sendDraft(d.id, d.version), (r) => { this.replace(r); this.refresh(); }); }
  cancel(d: Draft) { this.run(this.api.cancelSend(d.id), (r) => this.replace(r)); }
  sendAll() {
    this.run(this.api.sendApproved(this.id()), (r) => {
      this.info.set(`${r.queued} email(s) en attente d'envoi` + (r.refused ? `, ${r.refused} refusé(s) par les contrôles.` : '.'));
      this.refresh();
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
    this.busy.set(true); this.error.set(''); this.info.set('');
    call.subscribe({
      next: (r) => { this.busy.set(false); done(r); },
      error: (e) => { this.busy.set(false); this.fail(e); },
    });
  }
  private fail(e: HttpErrorResponse) {
    this.error.set(
      e.error?.detail?.code && e.error.detail.code !== 'guardrails' ? sendingError(e)
        : e.status === 403 ? 'Votre rôle ne permet que la lecture.'
        : e.status === 409 ? "L'email ou son prospect a changé entre-temps. Rechargez la page avant de continuer."
          : "L'opération a échoué. Réessayez dans un instant.");
  }
}
