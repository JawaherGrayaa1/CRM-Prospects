import { DatePipe } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService } from '../core/api.service';
import { sendingError } from '../core/labels';
import { Exclusion, MailboxIn, Sending } from '../core/models';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

const PROVIDERS: Record<string, { label: string; host: string; port: number; security: MailboxIn['security']; help: string }> = {
  gmail: {
    label: 'Gmail / Google Workspace', host: 'smtp.gmail.com', port: 465, security: 'ssl',
    help: "Utilisez un mot de passe d'application, pas votre mot de passe habituel. Il se crée dans votre compte Google une fois la validation en deux étapes activée.",
  },
  microsoft: {
    label: 'Microsoft 365', host: 'smtp.office365.com', port: 587, security: 'starttls',
    help: "Microsoft désactive progressivement la connexion par mot de passe. Votre administrateur doit autoriser « SMTP AUTH » pour cette boîte ; sinon la connexion sera refusée.",
  },
  other: {
    label: 'Autre hébergeur', host: '', port: 465, security: 'ssl',
    help: "Votre hébergeur indique le serveur d'envoi (SMTP) dans son aide. Le mot de passe est celui de la boîte email.",
  },
};

@Component({
  selector: 'app-mailbox',
  imports: [FormsModule, DatePipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Boîte d\\'envoi' }]" />
    @if (sending(); as s) {
      @if (s.mode === 'test') {
        <div class="note"><app-icon name="info" /><span><b>Envoi aux entreprises désactivé.</b>
          Seuls des emails de test partent, uniquement vers votre adresse de test.</span></div>
      } @else if (s.mode === 'off') {
        <div class="note"><app-icon name="info" /><span>Tout envoi est désactivé sur cette installation.</span></div>
      } @else if (s.mailbox) {
        <div class="note" [class.error]="s.mailbox.paused"><app-icon name="info" />
          <span>@if (s.mailbox.paused) { <b>Envois arrêtés.</b> Rien ne part vers les entreprises. }
            @else { <b>Envoi aux entreprises activé.</b> {{ s.sent_today }} sur {{ s.mailbox.daily_limit }} aujourd'hui. }</span>
          <span class="spacer"></span>
          <button type="button" [class.danger]="!s.mailbox.paused" [disabled]="busy()" (click)="pause(!s.mailbox!.paused)">
            {{ s.mailbox.paused ? 'Reprendre les envois' : 'Arrêter tous les envois' }}</button></div>
      }

      <form (ngSubmit)="save()">
        <div class="section-head"><div><h2>Boîte email</h2>
          <p class="muted">Les emails partent de cette boîte, comme si vous les écriviez vous-même.
            @if (s.mailbox?.verified_at; as v) { Connexion vérifiée le {{ v | date: 'dd/MM/yyyy à HH:mm' }}. }</p></div></div>
        <div class="card stack">
          <div class="cols">
            <label class="field"><span>Fournisseur</span>
              <select name="provider" [(ngModel)]="provider" (ngModelChange)="applyProvider()">
                @for (p of providers; track p.key) { <option [value]="p.key">{{ p.label }}</option> }
              </select></label>
            <label class="field"><span>Adresse email *</span>
              <input name="email" type="email" required [(ngModel)]="m.email" autocomplete="off" /></label>
            <label class="field"><span>Nom affiché</span>
              <input name="from" maxlength="120" [(ngModel)]="m.from_name" dir="auto" placeholder="Ex. : Amine Ben Salah" /></label>
          </div>
          <div class="cols">
            <label class="field"><span>Mot de passe {{ s.mailbox ? '' : '*' }}</span>
              <input name="pw" type="password" [(ngModel)]="password" autocomplete="new-password"
                [placeholder]="s.mailbox ? 'Inchangé' : ''" />
              <small>{{ help() }}</small></label>
            @if (provider === 'other') {
              <label class="field"><span>Serveur d'envoi *</span>
                <input name="host" required [(ngModel)]="m.host" placeholder="mail.votre-domaine.tn" /></label>
              <label class="field"><span>Port et sécurité</span>
                <select name="port" [(ngModel)]="portChoice">
                  <option value="465">465 (SSL/TLS)</option><option value="587">587 (STARTTLS)</option>
                  @if (custom) { <option value="custom">{{ m.port }} (sans chiffrement)</option> }
                </select></label>
              <label class="field"><span>Identifiant</span>
                <input name="user" [(ngModel)]="m.username" autocomplete="off" [placeholder]="m.email" />
                <small>Laissez vide si c'est l'adresse email.</small></label>
            }
          </div>
        </div>

        <div class="section-head"><div><h2>Emails de test</h2>
          <p class="muted">Le bouton « M'envoyer un test » de chaque email écrit à cette adresse, jamais à l'entreprise.</p></div></div>
        <div class="card">
          <label class="field"><span>Votre adresse de test</span>
            <input name="test" type="email" [(ngModel)]="m.test_recipient" autocomplete="off" /></label>
        </div>

        <div class="section-head"><div><h2>Limites d'envoi</h2>
          <p class="muted">S'appliquent aux emails envoyés aux entreprises, du lundi au vendredi, un par un.</p></div></div>
        <div class="card cols">
          <label class="field"><span>Emails par jour (80 au plus)</span>
            <input name="limit" type="number" min="1" max="80" required [(ngModel)]="m.daily_limit" /></label>
          <label class="field"><span>À partir de (heure)</span>
            <input name="h1" type="number" min="0" max="23" required [(ngModel)]="m.hour_start" /></label>
          <label class="field"><span>Jusqu'à (heure)</span>
            <input name="h2" type="number" min="1" max="24" required [(ngModel)]="m.hour_end" /></label>
          <label class="field"><span>Fuseau horaire</span>
            <select name="tz" [(ngModel)]="m.timezone">
              @for (z of zones; track z) { <option [value]="z">{{ z }}</option> }
            </select></label>
        </div>

        @if (error()) { <p class="note error" role="alert">{{ error() }}</p> }
        <div class="actions">
          @if (saved()) { <p role="status" class="ok">Boîte d'envoi enregistrée.</p> }
          <span class="spacer"></span>
          <button class="primary" type="submit" [disabled]="busy()">{{ busy() ? 'Vérification…' : password ? 'Vérifier et enregistrer' : 'Enregistrer' }}</button>
        </div>
      </form>

      <div class="section-head after"><div><h2>Liste d'exclusion</h2>
        <p class="muted">Ces adresses et domaines ne reçoivent jamais d'email. Les désinscriptions s'ajoutent ici toutes seules.</p></div></div>
      <div class="card">
        <form class="actions" (ngSubmit)="exclude()">
          <label class="field grow"><span>Adresse ou domaine</span>
            <input name="ex" [(ngModel)]="excludeValue" placeholder="contact@exemple.tn ou exemple.tn" /></label>
          <button type="submit" class="tall" [disabled]="!excludeValue.trim()">Exclure</button>
        </form>
        @if (exclusionError()) { <p class="error after" role="alert">{{ exclusionError() }}</p> }
        @if (exclusions().length) {
          <div class="table-wrap after"><table class="table">
            <thead><tr><th class="start">Adresse ou domaine</th><th>Raison</th><th>Depuis</th><th>Actions</th></tr></thead>
            <tbody>@for (e of exclusions(); track e.id) {
              <tr><td class="start">{{ e.value }}</td>
                <td>{{ e.reason === 'unsubscribed' ? 'Désinscription' : 'Ajout manuel' }}</td>
                <td>{{ e.created_at | date: 'dd/MM/yyyy' }}</td>
                <td>@if (e.reason === 'manual') {
                  <button type="button" class="act" [attr.aria-label]="'Retirer ' + e.value" title="Retirer" (click)="include(e)"><app-icon name="trash" /></button>
                }</td></tr>
            }</tbody></table></div>
        } @else { <p class="muted after">Aucune exclusion.</p> }
      </div>
    } @else if (error()) { <div class="note error" role="alert">{{ error() }}</div> }
  `,
})
export class MailboxPage {
  private api = inject(ApiService);
  providers = Object.entries(PROVIDERS).map(([key, p]) => ({ key, ...p }));
  zones = ['Africa/Tunis', 'Africa/Algiers', 'Africa/Casablanca', 'Africa/Tripoli', 'Europe/Paris', 'Europe/Brussels', 'Europe/Zurich'];
  sending = signal<Sending | null>(null);
  exclusions = signal<Exclusion[]>([]);
  busy = signal(false);
  saved = signal(false);
  error = signal('');
  exclusionError = signal('');
  provider = 'gmail';
  portChoice = '465';
  custom = false;
  password = '';
  excludeValue = '';
  m: MailboxIn = {
    email: '', from_name: '', host: 'smtp.gmail.com', port: 465, security: 'ssl', username: '',
    test_recipient: null, daily_limit: 40, timezone: 'Africa/Tunis', hour_start: 8, hour_end: 18,
  };

  constructor() {
    this.api.sending().subscribe({ next: (s) => this.load(s), error: () => this.error.set("Impossible de charger la boîte d'envoi.") });
    this.api.exclusions().subscribe({ next: (e) => this.exclusions.set(e), error: () => this.exclusionError.set("Impossible de charger la liste d'exclusion.") });
  }

  help() { return PROVIDERS[this.provider].help; }

  private load(s: Sending) {
    this.sending.set(s);
    if (!s.mailbox) return;
    const { paused, verified_at, ...m } = s.mailbox;
    this.m = { ...m, username: m.username === m.email ? '' : m.username };
    this.provider = Object.keys(PROVIDERS).find((k) => PROVIDERS[k].host === m.host) ?? 'other';
    this.custom = m.security === 'none';
    this.portChoice = this.custom ? 'custom' : m.security === 'ssl' ? '465' : '587';
    if (!this.zones.includes(m.timezone)) this.zones = [m.timezone, ...this.zones];
  }
  applyProvider() {
    const p = PROVIDERS[this.provider];
    this.m = { ...this.m, host: p.host, port: p.port, security: p.security };
    this.portChoice = String(p.port);
    this.custom = false;
  }

  save() {
    if (this.provider === 'other' && this.portChoice !== 'custom') {
      this.m.port = +this.portChoice;
      this.m.security = this.portChoice === '465' ? 'ssl' : 'starttls';
    }
    const username = (this.provider === 'other' && this.m.username.trim()) || this.m.email;
    this.busy.set(true); this.error.set(''); this.saved.set(false);
    this.api.saveMailbox({ ...this.m, username, test_recipient: this.m.test_recipient?.trim() || null, password: this.password || undefined }).subscribe({
      next: (s) => { this.busy.set(false); this.password = ''; this.load(s); this.saved.set(true); },
      error: (e: HttpErrorResponse) => { this.busy.set(false); this.error.set(sendingError(e)); },
    });
  }
  pause(paused: boolean) {
    this.busy.set(true); this.error.set('');
    this.api.pauseSending(paused).subscribe({
      next: (s) => { this.busy.set(false); this.sending.set(s); },
      error: (e) => { this.busy.set(false); this.error.set(sendingError(e)); },
    });
  }
  exclude() {
    this.exclusionError.set('');
    this.api.addExclusion(this.excludeValue).subscribe({
      next: (e) => { this.exclusions.set(e); this.excludeValue = ''; },
      error: (e: HttpErrorResponse) => this.exclusionError.set(e.status === 422 ? "Ce n'est ni une adresse email ni un domaine." : sendingError(e)),
    });
  }
  include(e: Exclusion) {
    this.exclusionError.set('');
    this.api.removeExclusion(e.id).subscribe({
      next: () => this.exclusions.update((all) => all.filter((x) => x.id !== e.id)),
      error: (err) => this.exclusionError.set(sendingError(err)),
    });
  }
}
