import { DatePipe } from '@angular/common';
import { Component, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { NEXT_STEP } from '../core/labels';
import { NextStep, Reply } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';

interface Choice { action: NextStep; date: string; }

/** The step the agent proposes for a reply: a person approves it, picks another or ignores it. */
@Component({
  selector: 'app-reply-next-step',
  imports: [FormsModule, DatePipe, Icon],
  template: `
    <section class="next-step" aria-label="Prochaine étape">
      @switch (state()) {
        @case ('thinking') {
          <p class="actions muted" role="status"><span class="spinner"></span>L'agent IA lit la réponse et choisit la prochaine étape…</p>
        }
        @case ('proposed') {
          <small class="muted">L'agent IA propose</small>
          <p class="step">{{ label(d()!.action!) }}@if (d()!.date) { le {{ d()!.date | date: 'dd/MM/yyyy' }} }</p>
          <p>{{ d()!.reason || "La réponse demande l'avis d'une personne." }}</p>
        }
        @case ('approved') {
          <small class="muted">{{ d()!.by === 'agent' ? "Proposé par l'agent IA et approuvé" : 'Choisi par une personne' }}</small>
          <p class="step">{{ settled() }}</p>
          @if (d()!.reason) { <p>{{ d()!.reason }}</p> }
        }
        @case ('due') {
          <p class="step">C'est le jour de la relance</p>
          <p>Relisez le texte préparé ci-dessous, puis envoyez-le.</p>
        }
        @case ('failed') { <p>L'agent IA n'a pas pu choisir. Réessayez, ou choisissez vous-même.</p> }
        @default { <p class="muted">Aucune étape n'est prévue pour cette réponse.</p> }
      }

      @if (choice(); as c) {
        <div class="actions after">
          <label class="field"><span>Étape</span>
            <select name="action" [ngModel]="c.action" (ngModelChange)="set({ action: $event })" [disabled]="busy()">
              @for (a of steps; track a) { <option [ngValue]="a">{{ label(a) }}</option> }
            </select></label>
          @if (c.action === 'follow_up') {
            <label class="field"><span>Date</span>
              <input type="date" name="date" [min]="soonest" [ngModel]="c.date" (ngModelChange)="set({ date: $event })" [disabled]="busy()" /></label>
          }
        </div>
        <div class="actions after">
          <button type="button" class="primary" [disabled]="busy() || (c.action === 'follow_up' && !c.date)" (click)="take(c.action, c.date)">Valider</button>
          <button type="button" class="light" [disabled]="busy()" (click)="close()">Annuler</button>
        </div>
      } @else if (state() !== 'thinking' && state() !== 'due') {
        <div class="actions after">
          @if (state() === 'proposed' && d()!.action === 'answer') {
            <span>Relisez le texte ci-dessous, puis envoyez-le.</span>
          } @else if (state() === 'proposed') {
            <button type="button" class="primary" [disabled]="busy()" (click)="take(d()!.action!, d()!.date)"><app-icon name="check" />Approuver</button>
          } @else if (state() !== 'approved' && agent()) {
            <button type="button" [disabled]="busy()" (click)="ask()">{{ state() === 'failed' ? 'Réessayer' : "Demander à l'agent IA" }}</button>
          }
          <button type="button" class="light" [disabled]="busy()" (click)="open()">{{ state() === 'approved' ? 'Changer' : 'Choisir moi-même' }}</button>
          @if (state() === 'proposed') { <button type="button" class="light" [disabled]="busy()" (click)="take('dismiss', null)">Ignorer</button> }
          @if (reply().follow_up_at) { <button type="button" class="light" [disabled]="busy()" (click)="take('dismiss', null)">Annuler la relance</button> }
        </div>
      }
      @if (reply().test && (reply().follow_up_at || choice()?.action === 'follow_up' || (state() === 'proposed' && d()!.action === 'follow_up'))) {
        <p class="muted after">Test : un jour compte pour une minute.@if (reply().follow_up_at) { La relance sera prête à {{ reply().follow_up_at | date: 'HH:mm' }}, le {{ reply().follow_up_at | date: 'dd/MM/yyyy' }}. }</p>
      }
    </section>
  `,
  styles: `
    .next-step { margin-top: 24px; padding: 18px 22px; border-radius: 4px; background: #f8fafc; border-inline-start: 4px solid var(--yellow); }
    .step { margin: 4px 0 6px; font-size: 17px; font-weight: 600; }
  `,
})
export class ReplyNextStep {
  reply = input.required<Reply>();
  agent = input.required<boolean>();
  changed = output<Reply>();
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  /** What is being picked, by reply: kept while the list refreshes. */
  private picking = signal<Record<string, Choice | undefined>>({});
  busy = signal(false);
  steps: NextStep[] = ['follow_up', 'opportunity', 'hand_over', 'stop'];  // an answer is written below
  soonest = isoDay(2);
  d = computed(() => this.reply().decision);
  state = computed(() => this.d()?.status ?? 'none');
  choice = computed(() => this.picking()[this.reply().id]);
  settled = computed(() => {
    const d = this.d()!, day = d.date?.split('-').reverse().join('/');
    switch (d.action) {
      case 'follow_up': return `Relance prévue le ${day}`;
      case 'opportunity': return 'Opportunité créée';
      case 'hand_over': return d.owner ? `Confiée à ${d.owner}` : 'Confiée à un commercial';
      default: return 'Échange terminé';
    }
  });

  label(a: NextStep) { return NEXT_STEP[a]; }
  open() {
    const d = this.d(), action = d?.action && d.action !== 'answer' ? d.action : 'follow_up';
    this.pick({ action, date: d?.date ?? isoDay(30) });
  }
  close() { this.pick(undefined); }
  set(change: Partial<Choice>) { this.pick({ ...this.choice()!, ...change }); }
  private pick(c: Choice | undefined) { this.picking.update((p) => ({ ...p, [this.reply().id]: c })); }

  ask() { this.run(this.api.askAgent(this.reply().id)); }
  take(action: NextStep | 'dismiss', date: string | null) {
    this.run(this.api.takeStep(this.reply().id, action, action === 'follow_up' ? date || null : null));
  }
  private run(call: ReturnType<ApiService['askAgent']>) {
    this.busy.set(true);
    call.subscribe({
      next: (r) => {
        this.busy.set(false);
        this.picking.update((p) => ({ ...p, [r.id]: undefined }));
        this.changed.emit(r);
      },
      error: (e) => { this.busy.set(false); this.toasts.error(errorMessage(e)); },
    });
  }
}

/** Today plus some days, as YYYY-MM-DD in local time. */
function isoDay(days: number): string {
  const x = new Date();
  x.setDate(x.getDate() + days);
  return [x.getFullYear(), String(x.getMonth() + 1).padStart(2, '0'), String(x.getDate()).padStart(2, '0')].join('-');
}
