import { DatePipe } from '@angular/common';
import { Component, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { SENDING_ERRORS, draftIssue } from '../core/labels';
import { Reply } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';

/** Answering a reply: a suggested text that a person reads, changes and sends. */
@Component({
  selector: 'app-reply-answer',
  imports: [FormsModule, DatePipe, Icon],
  template: `
    <div class="divided">
      <h4>{{ reply().decision?.status === 'due' ? 'Relancer' : 'Répondre' }}</h4>
      @for (a of reply().answers; track a.sent_at) {
        <p class="muted after">{{ a.uncertain ? 'Peut-être envoyée' : 'Envoyée' }} le {{ a.sent_at | date: "dd/MM/yyyy à HH:mm" }} à {{ a.to_email }}</p>
        <p class="message sent-answer" dir="auto">{{ a.body }}</p>
      }
      @if (reply().suggestion?.status === 'writing') {
        <p class="actions after muted" role="status"><span class="spinner"></span>Une réponse est en cours de rédaction…</p>
      } @else if (answered() && !writing()) {
        <button type="button" class="light after" (click)="write('')">Écrire un autre message</button>
      } @else {
        <label class="field after"><span>Votre réponse</span>
          <textarea class="answer" name="answer" rows="8" dir="auto" maxlength="8000" [ngModel]="text()" (ngModelChange)="write($event)" [disabled]="busy()"></textarea>
          <small>{{ hint() }}</small></label>
        @if (suggested() && reply().suggestion?.issues?.length) {
          <ul class="after">@for (i of reply().suggestion!.issues; track i.code) {
            <li [class]="i.severity === 'block' ? 'error' : 'warn'">{{ issue(i) }}</li> }</ul>
        }
        <div class="actions after">
          @if (ai() || !reply().suggestion) { <button type="button" class="light" [disabled]="busy()" (click)="suggest()">{{ reply().suggestion ? 'Proposer un autre texte' : 'Proposer une réponse' }}</button> }
          <span class="spacer"></span>
          <button type="button" class="primary" [disabled]="busy() || !text().trim() || !!blocked()" (click)="send()">
            <app-icon name="send" />{{ busy() ? 'Envoi…' : reply().test ? 'Envoyer à mon adresse de test' : 'Envoyer la réponse' }}</button>
        </div>
        @if (blocked(); as b) { <p class="muted after">{{ b }}.</p> }
        @else { <p class="muted after">Destinataire : {{ reply().answer_to }}</p> }
      }
    </div>
  `,
})
export class ReplyAnswer {
  reply = input.required<Reply>();
  ai = input.required<boolean>();  // without AI, another text would be the same one
  changed = output<Reply>();
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  /** What was typed, by reply: kept while the list refreshes or another reply is opened. */
  private typed = signal<Record<string, string | undefined>>({});
  busy = signal(false);
  issue = draftIssue;
  writing = computed(() => this.typed()[this.reply().id] !== undefined);
  suggested = computed(() => !this.writing());
  /** On the day of a planned follow-up, there is a new text to send even after an answer. */
  answered = computed(() => this.reply().answers.length > 0 && this.reply().decision?.status !== 'due');
  text = computed(() => this.typed()[this.reply().id] ?? (this.answered() ? '' : this.reply().suggestion?.body ?? ''));
  hint = computed(() => {
    const s = this.reply().suggestion;
    if (!s || this.writing()) return 'Votre signature est ajoutée. Rien ne part sans votre clic.';
    return (s.origin === 'ai' ? "Texte proposé par l'IA" : 'Texte type') + ', à relire et à modifier. Rien ne part sans votre clic.';
  });
  blocked = computed(() => {
    const r = this.reply();
    if (r.answer_blocked) return SENDING_ERRORS[r.answer_blocked] ?? "L'envoi n'est pas possible pour le moment";
    return r.answer_to ? null : SENDING_ERRORS['no_test_recipient'];
  });

  write(text: string | undefined) { this.typed.update((t) => ({ ...t, [this.reply().id]: text })); }
  suggest() { this.run(this.api.suggestAnswer(this.reply().id)); }
  send() { this.run(this.api.sendAnswer(this.reply().id, this.text().trim())); }

  private run(call: ReturnType<ApiService['sendAnswer']>) {
    this.busy.set(true);
    call.subscribe({
      next: (r) => {
        this.busy.set(false);
        this.typed.update((t) => ({ ...t, [r.id]: undefined }));
        this.changed.emit(r);
      },
      error: (e) => { this.busy.set(false); this.toasts.error(errorMessage(e)); },
    });
  }
}
