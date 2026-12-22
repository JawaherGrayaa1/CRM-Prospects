import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { SenderProfile, SenderProfileOut } from '../core/models';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-messaging',
  imports: [FormsModule, PageHead],
  template: `
    <app-page-head [trail]="trail" />
    @if (p(); as f) {
      <form (ngSubmit)="save()">
        <div class="section-head"><div><h2>Votre entreprise</h2>
          <p class="muted">Ces informations servent à rédiger les emails. Les champs marqués * sont nécessaires avant la première rédaction.</p></div></div>
        <div class="card stack">
          <div class="cols">
            <label class="field"><span>Nom de votre entreprise *</span><input name="cn" maxlength="120" [(ngModel)]="f.company_name" dir="auto" /></label>
            <label class="field"><span>Ton</span>
              <select name="tone" [(ngModel)]="f.tone">
                <option value="professional">Professionnel</option>
                <option value="friendly">Chaleureux</option>
                <option value="direct">Direct</option>
              </select></label>
            <label class="field"><span>Langue par défaut</span>
              <select name="lang" [(ngModel)]="f.default_language">
                <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
              </select></label>
            <label class="field"><span>Longueur maximale (mots)</span>
              <input name="mw" type="number" min="50" max="400" [(ngModel)]="f.max_words" /></label>
          </div>
          <label class="field"><span>Votre offre *</span>
            <textarea name="offer" rows="3" maxlength="600" [(ngModel)]="f.offer" dir="auto"
              placeholder="Ex. : un logiciel de réservation et de facturation pour les hôtels indépendants"></textarea></label>
          <label class="field"><span>Ce que le client y gagne</span>
            <textarea name="vp" rows="2" maxlength="600" [(ngModel)]="f.value_proposition" dir="auto"></textarea>
            <small>N'indiquez que des chiffres exacts : l'IA peut les reprendre.</small></label>
          <div class="cols">
            <label class="field"><span>Action proposée</span>
              <input name="cta" maxlength="200" [(ngModel)]="f.call_to_action" dir="auto"
                placeholder="Ex. : une démonstration de 15 minutes" /></label>
            <label class="field"><span>Mots interdits</span>
              <input name="fw" [(ngModel)]="forbidden" placeholder="gratuit, garanti" />
              <small>Séparés par des virgules.</small></label>
          </div>
        </div>

        <div class="section-head"><div><h2>Fin de chaque email</h2><p class="muted">Toujours ajoutée sous le message.</p></div></div>
        <div class="card stack">
          <label class="field"><span>Signature *</span>
            <textarea name="sig" rows="3" maxlength="400" [(ngModel)]="f.signature" dir="auto"></textarea></label>
          <label class="field"><span>Adresse postale *</span><input name="addr" maxlength="300" [(ngModel)]="f.postal_address" dir="auto" /></label>
          <label class="field"><span>Mention de la source des données</span>
            <input name="sn" maxlength="300" [(ngModel)]="f.source_notice" dir="auto" />
            <small>Laissez vide pour le texte standard. {{ '{sources}' }} est remplacé par les sources du prospect.</small></label>
        </div>

        @if (error()) { <p class="note error" role="alert">{{ error() }}</p> }
        <div class="actions">
          @if (saved()) {
            <p role="status" [class]="f.missing_fields.length ? 'warn' : 'ok'">Profil enregistré.
              @if (f.missing_fields.length) { Il manque encore des champs obligatoires. }</p>
          }
          <span class="spacer"></span><button class="primary" type="submit">Enregistrer</button>
        </div>
      </form>
    } @else if (error()) { <div class="note error" role="alert">{{ error() }}</div> }
  `,
})
export class MessagingPage {
  private api = inject(ApiService);
  trail = [{ label: "Profil d'expéditeur" }];
  p = signal<SenderProfileOut | null>(null);
  error = signal('');
  saved = signal(false);
  forbidden = '';

  constructor() {
    this.api.messaging().subscribe({
      next: (r) => this.load(r),
      error: () => this.error.set('Impossible de charger le profil.'),
    });
  }

  private load(r: SenderProfileOut) { this.p.set(r); this.forbidden = r.forbidden_words.join(', '); }

  save() {
    const f = this.p()!;
    this.error.set(''); this.saved.set(false);
    const body: SenderProfile = { ...f, forbidden_words: this.forbidden.split(',').map((x) => x.trim()).filter(Boolean) };
    this.api.saveMessaging(body).subscribe({
      next: (r) => { this.load(r); this.saved.set(true); },
      error: (e) => this.error.set(e.status === 403
        ? 'Seul un manager ou un admin peut modifier ce profil.'
        : "Le profil n'a pas été enregistré. Vérifiez les champs (longueur entre 50 et 400 mots)."),
    });
  }
}
