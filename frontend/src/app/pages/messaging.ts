import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { Logo, SenderProfile, SenderProfileOut } from '../core/models';
import { EmailFrame } from '../shared/email-frame';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-messaging',
  imports: [FormsModule, EmailFrame, PageHead],
  template: `
    <app-page-head [trail]="trail" />
    @if (p(); as f) {
      <form (ngSubmit)="save()" (change)="preview()">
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
            <textarea name="sig" rows="5" maxlength="400" [(ngModel)]="f.signature" dir="auto"
              placeholder="Prénom Nom&#10;Fonction&#10;Tel : +216 …&#10;prenom.nom@entreprise.tn"></textarea>
            <small>La première ligne est mise en avant. Les adresses email et les sites deviennent des liens.</small></label>
          <div class="cols">
            <div class="logo-field">
              @if (logo()?.data_url; as src) { <img [src]="src" [width]="logo()!.width" [height]="logo()!.height" alt="Votre logo" /> }
              <input #file type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden (change)="upload(file); $event.stopPropagation()" />
              <button type="button" class="light" (click)="file.click()">{{ logo()?.data_url ? 'Changer le logo' : 'Ajouter votre logo' }}</button>
              @if (logo()?.data_url) { <button type="button" class="light" (click)="removeLogo()">Retirer</button> }
              <small class="muted">PNG ou JPEG, 2 Mo au plus. Enregistré tout de suite.</small>
            </div>
            <label class="field"><span>Site web (lien du logo)</span>
              <input name="site" maxlength="200" [(ngModel)]="f.website" placeholder="www.entreprise.tn" /></label>
            <label class="field"><span>Couleur du nom et des liens</span>
              <input name="color" type="color" [(ngModel)]="f.accent_color" /></label>
          </div>
          @if (logoError()) { <p class="error" role="alert">{{ logoError() }}</p> }
          @if (signature()) {
            <div><h4>Aperçu de la signature</h4><app-email-frame [html]="signature()" title="Aperçu de la signature" [height]="190" /></div>
          }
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
  logo = signal<Logo | null>(null);
  logoError = signal('');
  signature = signal('');
  forbidden = '';

  constructor() {
    this.api.messaging().subscribe({
      next: (r) => this.load(r),
      error: () => this.error.set('Impossible de charger le profil.'),
    });
    this.api.logo().subscribe({ next: (l) => this.logo.set(l), error: () => this.logoError.set('Impossible de charger le logo.') });
  }

  private load(r: SenderProfileOut) { this.p.set(r); this.forbidden = r.forbidden_words.join(', '); this.preview(); }

  /** An unfinished field (a half-typed web address) just leaves the last preview in place. */
  preview() {
    const f = this.p();
    if (f) this.api.previewSignature(f).subscribe({ next: (r) => this.signature.set(r.html), error: () => {} });
  }
  upload(input: HTMLInputElement) {
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.logoError.set('');
    this.api.saveLogo(file).subscribe({
      next: (l) => { this.logo.set(l); this.preview(); },
      error: (e) => this.logoError.set(
        e.status === 403 ? 'Seul un manager ou un admin peut changer le logo.'
          : e.status === 413 || e.error?.detail?.code === 'too_large' ? 'Image trop lourde : 2 Mo au plus.'
            : e.status === 422 ? "Ce fichier n'est pas une image PNG, JPEG, WebP ou GIF."
              : "Le logo n'a pas été enregistré. Réessayez dans un instant."),
    });
  }
  removeLogo() {
    this.logoError.set('');
    this.api.deleteLogo().subscribe({
      next: () => { this.logo.set(null); this.preview(); },
      error: () => this.logoError.set("Le logo n'a pas été retiré."),
    });
  }

  save() {
    const f = this.p()!;
    this.error.set(''); this.saved.set(false);
    const body: SenderProfile = { ...f, forbidden_words: this.forbidden.split(',').map((x) => x.trim()).filter(Boolean) };
    this.api.saveMessaging(body).subscribe({
      next: (r) => { this.load(r); this.saved.set(true); },
      error: (e) => this.error.set(e.status === 403
        ? 'Seul un manager ou un admin peut modifier ce profil.'
        : "Le profil n'a pas été enregistré. Vérifiez les champs (longueur entre 50 et 400 mots, adresse du site web)."),
    });
  }
}
