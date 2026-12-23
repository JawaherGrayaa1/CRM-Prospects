import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { CampaignStep, Language, LeadList, Sending } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

const TEXTS: Record<Language, string[]> = {
  fr: [
    'Bonjour,\n\nJe me permets de revenir vers vous au sujet de mon précédent message. Est-ce un sujet pour {{societe}} en ce moment ?\n\nUn court échange suffirait pour en juger.',
    "Bonjour,\n\nC'est mon dernier message à ce sujet. Si le moment n'est pas le bon, je le comprends très bien.\n\nSi cela devient utile pour {{societe}}, il vous suffit de répondre à cet email.",
  ],
  en: [
    'Hello,\n\nI am following up on my previous message. Is this a topic for {{societe}} at the moment?\n\nA short call would be enough to find out.',
    'Hello,\n\nThis is my last message on the subject. If now is not the right time, I fully understand.\n\nIf it becomes useful for {{societe}}, simply reply to this email.',
  ],
  ar: [
    'تحية طيبة،\n\nأعود إليكم بخصوص رسالتي السابقة. هل يهم هذا الموضوع {{societe}} حاليا؟\n\nتكفي مكالمة قصيرة لمعرفة ذلك.',
    'تحية طيبة،\n\nهذه رسالتي الأخيرة حول هذا الموضوع. إذا لم يكن الوقت مناسبا فأنا أتفهم ذلك تماما.\n\nإذا أصبح الأمر مفيدا لـ {{societe}} يكفي الرد على هذه الرسالة.',
  ],
};
const DELAYS = [3, 7];

@Component({
  selector: 'app-campaign-form',
  imports: [FormsModule, RouterLink, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Campagnes', link: '/campaigns' }, { label: 'Nouvelle campagne' }]" />
    <form (ngSubmit)="launch()">
      <div class="section-head"><div><h2>Destinataires</h2>
        <p class="muted">Seuls les emails approuvés de la liste, dans la langue choisie, participent.</p></div></div>
      <div class="card stack">
        <div class="cols">
          <label class="field"><span>Nom de la campagne *</span><input name="name" required maxlength="120" [(ngModel)]="name" dir="auto" /></label>
          <label class="field"><span>Liste de prospects *</span>
            <select name="list" required [(ngModel)]="listId">
              @for (l of lists(); track l.id) { <option [value]="l.id">{{ l.name }}</option> }
            </select></label>
          <label class="field"><span>Langue</span>
            <select name="lang" [(ngModel)]="language" (ngModelChange)="languageChanged($event)">
              <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
            </select></label>
        </div>
        <label class="check"><input type="radio" name="kind" value="test" [(ngModel)]="kind" />
          <span><b>Campagne de test</b> : tout arrive à {{ sending()?.mailbox?.test_recipient ?? 'votre adresse de test' }}, pour 3 entreprises au plus. Un jour dure une minute.</span></label>
        <label class="check"><input type="radio" name="kind" value="real" [(ngModel)]="kind" [disabled]="!live()" />
          <span><b>Campagne réelle</b> : les emails partent aux entreprises.
            @if (!live()) { <span class="muted">Désactivée : l'envoi aux entreprises n'est pas autorisé.</span> }</span></label>
      </div>

      <div class="section-head"><div><h2>Relances</h2>
        <p class="muted">Elles s'arrêtent toutes seules dès une réponse, un email non remis ou une désinscription.
          Écrivez <code>{{ variables[0] }}</code> pour le nom du prospect et <code>{{ variables[1] }}</code> pour le vôtre. Votre signature est ajoutée.</p></div></div>
      <div class="card stack">
        <p><b>Premier email</b>&ngsp;<span class="muted">· celui que vous avez approuvé pour chaque prospect</span></p>
        @for (s of steps; track s; let i = $index) {
          <div class="divided step">
            <div class="actions form-section"><h4>Relance {{ i + 1 }}</h4><span class="spacer"></span>
              @if (steps.length > 1) { <button type="button" class="act" title="Supprimer" [attr.aria-label]="'Supprimer la relance ' + (i + 1)" (click)="steps.splice(i, 1)"><app-icon name="trash" /></button> }</div>
            <div class="stack">
              <label class="field days"><span>Jours après l'email précédent</span>
                <input type="number" min="2" max="60" required [name]="'d' + i" [(ngModel)]="s.delay_days" /></label>
              <label class="field"><span>Message</span>
                <textarea required maxlength="4000" rows="7" [name]="'b' + i" [(ngModel)]="s.body" dir="auto"></textarea></label>
            </div>
          </div>
        }
        @if (steps.length < 5) { <div><button type="button" class="light" (click)="add()"><app-icon name="plus" />Ajouter une relance</button></div> }
      </div>
      <div class="actions"><span class="spacer"></span>
        <a class="button light" routerLink="/campaigns">Annuler</a>
        <button type="submit" class="primary" [disabled]="busy() || !name.trim() || !listId"><app-icon name="play" />{{ kind === 'test' ? 'Lancer le test' : 'Lancer la campagne' }}</button></div>
    </form>
  `,
})
export class CampaignFormPage {
  private api = inject(ApiService);
  private toasts = inject(Toasts);
  private router = inject(Router);
  lists = signal<LeadList[]>([]);
  sending = signal<Sending | null>(null);
  live = computed(() => { const s = this.sending(); return s?.mode === 'live' && s.live_blockers.every((b) => b === 'paused'); });
  busy = signal(false);
  variables = ['{{societe}}', '{{mon_entreprise}}'];
  name = ''; listId = ''; language: Language = 'fr'; kind: 'test' | 'real' = 'test';
  steps: CampaignStep[] = this.standard('fr');
  private shown: Language = 'fr';

  constructor() {
    const fail = (e: unknown) => this.toasts.error(errorMessage(e));
    this.api.lists().subscribe({
      next: (all) => {
        const usable = all.filter((l) => l.counts['validated']);
        this.lists.set(usable); this.listId ||= usable[0]?.id ?? '';
      }, error: fail,
    });
    this.api.sending().subscribe({ next: (s) => this.sending.set(s), error: fail });
  }

  private standard(l: Language): CampaignStep[] { return TEXTS[l].map((body, i) => ({ delay_days: DELAYS[i], body })); }
  /** Standard texts follow the language; anything the user wrote is kept. */
  languageChanged(l: Language) {
    for (const s of this.steps) {
      const i = TEXTS[this.shown].indexOf(s.body);
      if (i >= 0) s.body = TEXTS[l][i];
    }
    this.shown = l;
  }
  add() { this.steps.push({ delay_days: 7, body: '' }); }

  launch() {
    this.busy.set(true);
    this.api.launchCampaign({ list_id: this.listId, name: this.name, kind: this.kind, language: this.language, steps: this.steps }).subscribe({
      next: (c) => this.router.navigate(['/campaigns', c.id]),
      error: (e: HttpErrorResponse) => {
        this.busy.set(false);
        const issue = e.error?.detail?.issues?.[0];
        this.toasts.error(issue ? `Relance ${issue.step} : ${this.problem(issue.code)}${issue.detail ? ' (' + issue.detail + ')' : ''}.` : errorMessage(e));
      },
    });
  }
  private problem(code: string) {
    return ({ placeholder: 'texte à compléter ou variable inconnue', forbidden_word: 'mot interdit', body_too_long: 'le message est trop long' } as Record<string, string>)[code] ?? 'le message est à corriger';
  }
}
