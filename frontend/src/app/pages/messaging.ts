import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { Logo, SenderProfile, SenderProfileOut, SignatureFile } from '../core/models';
import { Toasts } from '../core/toasts';
import { EmailFrame } from '../shared/email-frame';
import { PageHead } from '../shared/page-head';

const WARNINGS: Record<string, string> = {
  image_missing: "Une image n'est pas dans le fichier, elle a été retirée. Exportez la signature avec ses images intégrées, ou utilisez le logo et le texte.",
  image_remote: "Une image est hébergée sur un site : beaucoup de messageries la cachent tant que le lecteur ne l'accepte pas.",
  image_unreadable: "Une image du fichier n'a pas pu être lue, elle a été retirée.",
};
const FILE_ERRORS: Record<string, string> = {
  not_html: "Ce fichier n'est pas une page HTML (.html).",
  empty: 'Aucun texte ni image utilisable dans ce fichier.',
  too_long: 'Cette signature est trop longue : 1 000 caractères au plus.',
  images_too_heavy: 'Les images de cette signature sont trop lourdes : 1 Mo au plus.',
};
const MANAGER_ONLY = 'Seul un manager ou un admin peut changer la signature.';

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
          <input #html type="file" accept=".html,.htm,text/html" hidden (change)="uploadFile(html); $event.stopPropagation()" />
          @if (file()?.active) {
            <div class="logo-field">
              <span><b>Signature tirée de votre fichier HTML.</b></span>
              <button type="button" class="light" (click)="html.click()">Changer le fichier</button>
              <button type="button" class="light" (click)="removeFile()">Revenir au logo et au texte</button>
              @for (w of file()!.warnings; track w) { <small class="warn">{{ warning(w) }}</small> }
            </div>
          } @else {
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
            <div class="logo-field">
              <button type="button" class="light" (click)="html.click()">Utiliser un fichier HTML à la place</button>
              <small class="muted">Votre signature déjà prête (.html), avec son logo. Elle remplace le logo et le texte ci-dessus. Enregistré tout de suite.</small>
            </div>
          }
          @if (signature()) {
            <div><h4>Aperçu de la signature</h4><app-email-frame [html]="signature()" title="Aperçu de la signature" [height]="file()?.active ? 260 : 190" /></div>
          }
          <label class="field"><span>Adresse postale *</span><input name="addr" maxlength="300" [(ngModel)]="f.postal_address" dir="auto" /></label>
          <label class="field"><span>Mention de la source des données</span>
            <input name="sn" maxlength="300" [(ngModel)]="f.source_notice" dir="auto" />
            <small>Laissez vide pour le texte standard. {{ '{sources}' }} est remplacé par les sources du prospect.</small></label>
        </div>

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
  private toasts = inject(Toasts);
  trail = [{ label: "Profil d'expéditeur" }];
  p = signal<SenderProfileOut | null>(null);
  error = signal('');
  saved = signal(false);
  logo = signal<Logo | null>(null);
  file = signal<SignatureFile | null>(null);
  signature = signal('');
  forbidden = '';

  constructor() {
    this.api.messaging().subscribe({
      next: (r) => this.load(r),
      error: () => this.error.set('Le profil n\'a pas pu être chargé. Rechargez la page.'),
    });
    this.api.signatureFile().subscribe({ next: (f) => this.file.set(f), error: () => this.toasts.error("La signature n'a pas pu être chargée. Rechargez la page.") });
    this.api.logo().subscribe({ next: (l) => this.logo.set(l), error: () => this.toasts.error("Le logo n'a pas pu être chargé. Rechargez la page.") });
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
    this.api.saveLogo(file).subscribe({
      next: (l) => { this.logo.set(l); this.preview(); },
      error: (e) => this.toasts.error(errorMessage(e, {
        403: 'Seul un manager ou un admin peut changer le logo.',
        413: 'Image trop lourde : 2 Mo au plus.',
        422: e.error?.detail?.code === 'too_large' ? 'Image trop lourde : 2 Mo au plus.'
          : "Ce fichier n'est pas une image PNG, JPEG, WebP ou GIF.",
      })),
    });
  }
  removeLogo() {
    this.api.deleteLogo().subscribe({
      next: () => { this.logo.set(null); this.preview(); },
      error: (e) => this.toasts.error(errorMessage(e, { 403: 'Seul un manager ou un admin peut changer le logo.' })),
    });
  }

  warning(code: string) { return WARNINGS[code] ?? code; }
  uploadFile(input: HTMLInputElement) {
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    this.api.saveSignatureFile(file).subscribe({
      next: (f) => { this.file.set(f); this.preview(); },
      error: (e) => this.toasts.error(errorMessage(e, {
        403: MANAGER_ONLY, 413: 'Fichier trop lourd : 3 Mo au plus.',
        422: FILE_ERRORS[e.error?.detail?.code] ?? "Ce fichier n'a pas pu être lu.",
      })),
    });
  }
  removeFile() {
    this.api.deleteSignatureFile().subscribe({
      next: () => { this.file.set({ active: false, warnings: [] }); this.preview(); },
      error: (e) => this.toasts.error(errorMessage(e, { 403: MANAGER_ONLY })),
    });
  }

  save() {
    const f = this.p()!;
    this.saved.set(false);
    const body: SenderProfile = { ...f, forbidden_words: this.forbidden.split(',').map((x) => x.trim()).filter(Boolean) };
    this.api.saveMessaging(body).subscribe({
      next: (r) => { this.load(r); this.saved.set(true); },
      error: (e) => this.toasts.error(errorMessage(e, { 403: 'Seul un manager ou un admin peut modifier ce profil.' })),
    });
  }
}
