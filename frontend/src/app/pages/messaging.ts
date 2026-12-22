import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { SenderProfile, SenderProfileOut } from '../core/models';

@Component({
  selector: 'app-messaging',
  imports: [FormsModule],
  template: `
    <div class="page-head"><h1>Profil d'expéditeur</h1></div>
    @if (p(); as f) {
      <form class="card" (ngSubmit)="save()">
        <p class="muted">Ces informations servent à rédiger les emails. Les champs marqués * sont nécessaires
          avant la première rédaction.</p>
        <div class="cols">
          <label>Nom de votre entreprise *<input name="cn" maxlength="120" [(ngModel)]="f.company_name" /></label>
          <label>Ton
            <select name="tone" [(ngModel)]="f.tone">
              <option value="professional">Professionnel</option>
              <option value="friendly">Chaleureux</option>
              <option value="direct">Direct</option>
            </select></label>
          <label>Langue par défaut
            <select name="lang" [(ngModel)]="f.default_language">
              <option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option>
            </select></label>
          <label>Longueur maximale (mots)
            <input name="mw" type="number" min="50" max="400" [(ngModel)]="f.max_words" /></label>
        </div>
        <label>Votre offre *
          <textarea name="offer" rows="3" maxlength="600" [(ngModel)]="f.offer" dir="auto"
            placeholder="Ex. : un logiciel de réservation et de facturation pour les hôtels indépendants"></textarea></label>
        <label>Ce que le client y gagne
          <textarea name="vp" rows="2" maxlength="600" [(ngModel)]="f.value_proposition" dir="auto"
            placeholder="N'indiquez que des chiffres exacts : l'IA peut les reprendre."></textarea></label>
        <label>Action proposée
          <input name="cta" maxlength="200" [(ngModel)]="f.call_to_action" dir="auto"
            placeholder="Ex. : une démonstration de 15 minutes" /></label>
        <label>Mots interdits (séparés par des virgules)
          <input name="fw" [(ngModel)]="forbidden" placeholder="gratuit, garanti" /></label>
        <fieldset>
          <legend>Fin de chaque email (toujours ajoutée)</legend>
          <label>Signature *
            <textarea name="sig" rows="3" maxlength="400" [(ngModel)]="f.signature" dir="auto"></textarea></label>
          <label>Adresse postale *<input name="addr" maxlength="300" [(ngModel)]="f.postal_address" dir="auto" /></label>
          <label>Mention de la source des données (vide = texte standard ; {{ '{sources}' }} est remplacé)
            <input name="sn" maxlength="300" [(ngModel)]="f.source_notice" dir="auto" /></label>
        </fieldset>
        @if (error()) { <p class="error" role="alert">{{ error() }}</p> }
        @if (saved()) {
          <p role="status" [class]="f.missing_fields.length ? 'warn' : 'ok'">Profil enregistré.
            @if (f.missing_fields.length) { Il manque encore des champs obligatoires. }</p>
        }
        <div class="row"><span class="spacer"></span><button class="primary" type="submit">Enregistrer</button></div>
      </form>
    } @else if (error()) { <div class="card error" role="alert">{{ error() }}</div> }
  `,
})
export class MessagingPage {
  private api = inject(ApiService);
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
