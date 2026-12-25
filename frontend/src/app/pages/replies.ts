import { DatePipe } from '@angular/common';
import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { READING_ERRORS, REPLY_CATEGORY } from '../core/labels';
import { Reply, ReplyCategory, ReplyPage } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';
import { Paginator } from '../shared/paginator';
import { ReplyAnswer } from './reply-answer';
import { ReplyNextStep } from './reply-next-step';

type Filter = 'all' | 'todo' | 'planned' | ReplyCategory;
const REFRESH_MS = 30_000;
const SORTING_MS = 3_000;

const BOUNCE: Record<string, string> = {
  hard: "Cette adresse n'existe pas ou n'est plus utilisée.",
  soft: "La boîte du destinataire est pleine ou n'a pas répondu.",
  blocked: "Le serveur du destinataire a refusé l'email. L'adresse peut être correcte.",
};

@Component({
  selector: 'app-replies',
  imports: [FormsModule, RouterLink, DatePipe, Icon, PageHead, Paginator, ReplyAnswer, ReplyNextStep],
  template: `
    <app-page-head [trail]="[{ label: 'Réponses' }]" />
    <div class="section-head"><div><h2>Réponses reçues</h2>
      @if (page(); as p) { @if (p.reading) {
        <p class="muted">Seules les réponses à vos emails de prospection sont relevées dans {{ p.mailbox }}.
          @if (p.synced_at) { Dernière lecture le {{ p.synced_at | date: "dd/MM/yyyy à HH:mm" }}. }</p>
      } }</div>
      @if (page()?.reading) {
        <button type="button" class="primary" [disabled]="checking()" (click)="check()">
          <app-icon name="mail" />{{ checking() ? 'Lecture…' : 'Relever maintenant' }}</button>
      }</div>

    @if (page(); as p) {
      @if (!p.reading) {
        <div class="note"><app-icon name="info" /><span>Les réponses ne sont pas encore relevées.
          {{ p.mailbox ? 'Indiquez le serveur de réception' : 'Connectez votre boîte email' }} dans
          <a routerLink="/settings/mailbox">Boîte d'envoi</a>.</span></div>
      } @else if (p.sync_error) {
        <div class="note error" role="alert"><app-icon name="info" /><span>{{ readingError(p.sync_error) }}
          <a routerLink="/settings/mailbox">Ouvrir la boîte d'envoi</a></span></div>
      }
      @if (info()) { <div class="note" role="status"><app-icon name="check" /><span>{{ info() }}</span></div> }

      <div class="chips" role="group" aria-label="Filtrer les réponses">
        @for (f of filters(); track f.key) {
          <button type="button" [class.active]="filter() === f.key" [attr.aria-pressed]="filter() === f.key" (click)="choose(f.key)">{{ f.label }} · {{ f.count }}</button>
        }
      </div>

      @if (p.items.length) {
        <div class="drafts">
          <div>
            <div class="card draft-list replies">
              @for (r of p.items; track r.id) {
                <button type="button" [class.open]="r.id === openId()" [class.unread]="!r.handled_at" [attr.aria-current]="r.id === openId()" (click)="openId.set(r.id)">
                  <span class="who"><b dir="auto">{{ r.company_name ?? r.from_email }}</b>
                    <small class="muted">{{ r.received_at | date: 'dd/MM HH:mm' }}</small></span>
                  <span class="excerpt muted" dir="auto">{{ r.category === 'bounce' ? 'Email non remis à ' + r.sent_to : r.body || '(message vide)' }}</span>
                  <span class="marks"><span class="pill" [class]="r.category ?? 'pending'">{{ label(r.category) }}</span>
                    @if (r.test) { <span class="tag">Test</span> }
                    @if (r.follow_up_at) { <span class="tag">Relance {{ r.follow_up_at | date: 'dd/MM' }}</span> }
                    @else if (r.decision?.status === 'due') { <span class="tag">À relancer</span> }</span>
                </button>
              }
            </div>
            @if (p.total > limit()) {
              <app-paginator [total]="p.total" [limit]="limit()" [offset]="offset()"
                (limitChange)="limit.set($event); offset.set(0); load()" (offsetChange)="offset.set($event); load()" />
            }
          </div>

          @if (open(); as r) {
            <div class="card">
              <div class="section-head"><div><h3 dir="auto">{{ r.company_name ?? r.from_email }}</h3>
                <p class="muted"><span dir="auto">{{ r.from_name }}</span> {{ r.from_name ? '<' + r.from_email + '>' : r.from_email }} · {{ r.received_at | date: 'dd/MM/yyyy HH:mm' }}</p></div>
                <span class="pill" [class]="r.category ?? 'pending'">{{ label(r.category) }}</span></div>

              @if (r.opportunity_id) {
                <p class="note"><app-icon name="deal" /><span>Une opportunité a été créée pour ce prospect.
                  <a [routerLink]="['/opportunities', r.opportunity_id]">Voir l'opportunité</a></span></p>
              }
              @if (r.test) {
                <p class="note"><app-icon name="info" /><span>Réponse à un email de test : aucune conséquence pour l'entreprise.</span></p>
              } @else if (r.category === 'unsubscribe') {
                <p class="note"><app-icon name="check" /><span>{{ r.sent_to }} est dans la liste d'exclusion et ne recevra plus d'email.</span></p>
              }
              @if (r.category === 'bounce') {
                <p>{{ bounce(r) }}</p>
              } @else {
                <p class="message" dir="auto">{{ r.body || '(message vide)' }}</p>
              }
              @if (r.attachments.length) {
                <p class="muted after">Pièces jointes, à ouvrir dans votre messagerie : {{ r.attachments.join(', ') }}</p>
              }

              @if (r.category && !settled.includes(r.category) && (p.agent || r.decision)) {
                <app-reply-next-step [reply]="r" [agent]="p.agent" (changed)="replace($event)" />
              }

              <div class="actions divided">
                @if (r.category !== 'bounce') {
                  <label class="field grow"><span>Classement</span>
                    <select [ngModel]="r.category" (ngModelChange)="edit(r, { category: $event })" [disabled]="busy()">
                      @if (!r.category) { <option [ngValue]="null">Tri en cours…</option> }
                      @for (c of choices; track c) { <option [ngValue]="c">{{ label(c) }}</option> }
                    </select>
                    <small>{{ r.category_source === 'ai' ? "Classé par l'IA. Corrigez si besoin." : r.category_source === 'person' ? 'Classé par une personne.' : 'Classé automatiquement. Corrigez si besoin.' }}</small></label>
                }
                <span class="spacer"></span>
                <button type="button" [class.light]="r.handled_at" [disabled]="busy()" (click)="edit(r, { handled: !r.handled_at })">
                  @if (!r.handled_at) { <app-icon name="check" /> }{{ r.handled_at ? 'Remettre à traiter' : 'Marquer comme traité' }}</button>
              </div>

              @if (r.category !== 'bounce' && r.category !== 'unsubscribe') { <app-reply-answer [reply]="r" [ai]="p.ai" (changed)="replace($event)" /> }

              <div class="divided"><h4>Votre email du {{ r.sent_at | date: 'dd/MM/yyyy' }}</h4>
                <p dir="auto"><b>{{ r.sent_subject }}</b></p>
                @if (r.sent_body) { <p class="message muted" dir="auto">{{ r.sent_body }}</p> }</div>
            </div>
          }
        </div>
      } @else {
        <div class="card empty muted">{{ filter() === 'all' ? 'Aucune réponse pour le moment.' : 'Aucune réponse dans cette catégorie.' }}</div>
      }
    }
  `,
})
export class RepliesPage {
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  private timer: ReturnType<typeof setTimeout> | undefined;
  private destroyed = false;
  private latest = 0;

  page = signal<ReplyPage | null>(null);
  filter = signal<Filter>('all');
  openId = signal<string | null>(null);
  open = computed(() => this.page()?.items.find((r) => r.id === this.openId()) ?? null);
  limit = signal(25);
  offset = signal(0);
  busy = signal(false);
  checking = signal(false);
  info = signal('');
  settled: ReplyCategory[] = ['bounce', 'unsubscribe', 'absent'];  // nothing left to choose
  choices = (Object.keys(REPLY_CATEGORY) as ReplyCategory[]).filter((c) => c !== 'bounce');
  filters = computed(() => {
    const p = this.page()!;
    const all = Object.values(p.counts).reduce((a, b) => a + b, 0);
    return [
      { key: 'all' as Filter, label: 'Toutes', count: all }, { key: 'todo' as Filter, label: 'À traiter', count: p.todo },
      ...(p.planned || this.filter() === 'planned' ? [{ key: 'planned' as Filter, label: 'Relances prévues', count: p.planned }] : []),
      ...(Object.keys(REPLY_CATEGORY) as ReplyCategory[]).filter((c) => p.counts[c] || c === this.filter())
        .map((c) => ({ key: c as Filter, label: REPLY_CATEGORY[c], count: p.counts[c] ?? 0 })),
    ];
  });

  constructor() {
    this.load();
    inject(DestroyRef).onDestroy(() => { this.destroyed = true; clearTimeout(this.timer); });
  }

  label(c: ReplyCategory | null) { return c ? REPLY_CATEGORY[c] : 'Tri en cours'; }
  readingError(code: string) { return (READING_ERRORS[code] ?? "La boîte email n'a pas pu être lue") + '.'; }
  bounce(r: Reply) {
    return `L'email à ${r.sent_to} n'a pas été remis. ${BOUNCE[r.bounce ?? 'soft']}`
      + (r.bounce === 'hard' && !r.test ? " Elle ne sera plus utilisée." : '');
  }

  choose(f: Filter) { this.filter.set(f); this.offset.set(0); this.load(); }

  load() {
    clearTimeout(this.timer);
    const f = this.filter(), asked = ++this.latest;
    this.api.replies({ todo: f === 'todo', planned: f === 'planned', category: f === 'all' || f === 'todo' || f === 'planned' ? undefined : f, limit: this.limit(), offset: this.offset() }).subscribe({
      next: (p) => {
        if (asked !== this.latest) return;  // a newer filter was chosen meanwhile
        this.page.set(p);
        if (!this.open()) this.openId.set(p.items[0]?.id ?? null);
        this.again(p.items.some((r) => !r.category || r.suggestion?.status === 'writing' || r.decision?.status === 'thinking') ? SORTING_MS : REFRESH_MS);
      },
      error: (e) => {
        if (!this.page()) this.toasts.error(errorMessage(e));
        this.again(REFRESH_MS);
      },
    });
  }
  private again(ms: number) { if (!this.destroyed) this.timer = setTimeout(() => this.load(), ms); }

  check() {
    this.checking.set(true); this.info.set('');
    this.api.checkReplies().subscribe({
      next: (r) => {
        this.checking.set(false);
        this.info.set(r.new === 0 ? 'Aucune nouvelle réponse.' : r.new === 1 ? '1 nouvelle réponse.' : `${r.new} nouvelles réponses.`);
        if (r.new) this.openId.set(null);  // show the newest
        this.load();
      },
      error: (e) => { this.checking.set(false); this.toasts.error(errorMessage(e)); this.load(); },
    });
  }
  replace(now: Reply) {
    this.page.update((p) => p && { ...p, items: p.items.map((x) => (x.id === now.id ? now : x)) });
    this.load();
  }
  edit(r: Reply, change: { category?: ReplyCategory; handled?: boolean }) {
    this.busy.set(true);
    this.api.editReply(r.id, change).subscribe({
      next: (now) => {
        this.busy.set(false);
        this.replace(now);
      },
      error: (e) => { this.busy.set(false); this.toasts.error(errorMessage(e)); this.load(); },
    });
  }
}
