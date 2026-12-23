import { Component, ElementRef, inject, signal, viewChild } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { Labels, sourceInfo } from '../core/labels';
import { Icp } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

@Component({
  selector: 'app-icp-list',
  imports: [RouterLink, DatePipe, DecimalPipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Profils cibles' }]" />

    @if (stats()?.length) {
      <div class="section-head"><h2>Données disponibles</h2></div>
      <div class="card"><div class="table-wrap">
        <table class="table">
          <thead><tr><th class="start">Source</th><th>Version</th><th>Lieux</th><th>Avec téléphone</th><th>Avec email</th></tr></thead>
          <tbody>
            @for (s of stats() ?? []; track s.source) {
              @let src = sourceInfo(s.source);
              <tr>
                <td class="start"><span class="source" [class]="src.key"><app-icon [name]="src.icon" />{{ src.label }}</span></td>
                <td>{{ s.release ?? '---' }}</td><td>{{ s.places | number }}</td>
                <td>{{ s.with_phone | number }}</td><td>{{ s.with_email | number }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div></div>
    } @else if (stats()) {
      <div class="note error" role="alert"><app-icon name="info" /><span>
        Aucun lieu n'est encore chargé, donc les recherches ne trouvent rien. Au démarrage,
        l'import des lieux Overture se lance tout seul (quelques minutes, avec Internet).
        Rechargez cette page dans un moment ; si ce message reste, contactez votre administrateur.
      </span></div>
    }

    <div class="section-head">
      <h2>Profils de client idéal</h2>
      <a class="button primary" routerLink="/icps/new"><app-icon name="plus" />Nouveau profil</a>
    </div>
    @if (deleted(); as name) { <div class="note" role="status"><app-icon name="info" /><span>Le profil « <bdi>{{ name }}</bdi> » a été supprimé.</span></div> }
    <div class="card"><div class="table-wrap">
      <table class="table">
        <thead><tr><th class="start profile">Profil</th><th>Secteurs</th><th>Gouvernorats</th><th>Mots-clés</th><th>Modifié le</th><th>Actions</th></tr></thead>
        <tbody>
          @for (i of icps(); track i.id) {
            <tr>
              <td class="start"><a [routerLink]="['/icps', i.id]" dir="auto">{{ i.name }}</a>
                @if (i.description) { <br /><small dir="auto">{{ i.description }}</small> }</td>
              <td>@for (s of i.sectors; track s) { <span class="tag">{{ labels.sector(s) }}</span> } @empty { Tous }</td>
              <td>@for (g of i.governorates; track g) { <span class="tag">{{ labels.governorate(g) }}</span> } @empty { Toute la Tunisie }</td>
              <td>@for (k of i.keywords; track k) { <span class="tag" dir="auto">{{ k }}</span> } @empty { --- }</td>
              <td class="nowrap">{{ i.updated_at | date: 'dd-MM-yyyy' }}</td>
              <td><div class="actions">
                <button type="button" class="primary run" (click)="run(i)" [disabled]="busy() === i.id"><app-icon name="play" />Lancer</button>
                <a class="button act" [routerLink]="['/icps', i.id]" title="Modifier" [attr.aria-label]="'Modifier ' + i.name"><app-icon name="edit" /></a>
                <button type="button" class="act" (click)="askDelete(i)" title="Supprimer" [attr.aria-label]="'Supprimer ' + i.name"><app-icon name="trash" /></button>
              </div></td>
            </tr>
          } @empty {
            <tr><td colspan="6" class="empty">{{ loaded() ? 'Aucun profil. Créez-en un pour lancer une recherche de prospects.' : failed() ? 'Les profils n\'ont pas pu être chargés. Rechargez la page.' : 'Chargement…' }}</td></tr>
          }
        </tbody>
      </table>
    </div></div>

    <dialog #confirm class="card" aria-labelledby="delete-title" (cancel)="keepOpenWhileDeleting($event)">
      <h3 id="delete-title">Supprimer ce profil ?</h3>
      <p>Le profil « <bdi>{{ target()?.name }}</bdi> » ne sera plus disponible pour lancer une recherche.
        Les listes de prospects et les emails déjà créés avec ce profil sont conservés.</p>
      <div class="actions">
        <span class="spacer"></span>
        <button type="button" class="light" [disabled]="deleting()" (click)="confirm.close()">Annuler</button>
        <button type="button" class="danger" [disabled]="deleting()" (click)="remove(target()!)"><app-icon name="trash" />Supprimer</button>
      </div>
    </dialog>
  `,
})
export class IcpListPage {
  private api = inject(ApiService);
  private router = inject(Router);
  private toasts = inject(Toasts);
  labels = inject(Labels);
  sourceInfo = sourceInfo;
  loaded = signal(false);
  failed = signal(false);
  icps = signal<Icp[]>([]);
  stats = signal<any[] | null>(null);
  busy = signal('');
  dialog = viewChild.required<ElementRef<HTMLDialogElement>>('confirm');
  target = signal<Icp | null>(null);
  deleting = signal(false);
  deleted = signal('');

  constructor() {
    this.api.icps().subscribe({
      next: (r) => { this.icps.set(r); this.loaded.set(true); },
      error: (e) => { this.failed.set(true); this.toasts.error(errorMessage(e)); },
    });
    this.api.sourceStats().subscribe((r) => this.stats.set(r));
  }

  run(i: Icp) {
    this.busy.set(i.id);
    this.api.createList(i.id, 200).subscribe({
      next: (l) => this.router.navigate(['/lists', l.id]),
      error: (e) => { this.busy.set(''); this.toasts.error(errorMessage(e)); },
    });
  }

  askDelete(i: Icp) {
    this.deleted.set('');
    this.target.set(i);
    this.dialog().nativeElement.showModal();
  }

  keepOpenWhileDeleting(e: Event) {
    if (this.deleting()) e.preventDefault();
  }

  remove(i: Icp) {
    this.deleting.set(true);
    this.api.archiveIcp(i.id).subscribe({
      next: () => {
        this.deleting.set(false);
        this.icps.update((all) => all.filter((x) => x.id !== i.id));
        this.deleted.set(i.name);
        this.dialog().nativeElement.close();
      },
      error: (e) => {
        this.deleting.set(false);
        this.dialog().nativeElement.close(); // an open dialog would cover the message
        this.toasts.error(errorMessage(e, { 403: "Vous n'avez pas le droit de supprimer un profil." }));
      },
    });
  }
}
