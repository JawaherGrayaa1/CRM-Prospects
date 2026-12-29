import { Component, inject, input, OnInit, signal } from '@angular/core';
import { DecimalPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ApiService } from '../core/api.service';
import { errorMessage } from '../core/errors';
import { SCORE_PARTS, sourceInfo } from '../core/labels';
import { Governorate, IcpIn, Sector } from '../core/models';
import { Toasts } from '../core/toasts';
import { Icon } from '../shared/icon';
import { PageHead } from '../shared/page-head';

const toList = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean);

@Component({
  selector: 'app-icp-form',
  imports: [FormsModule, DecimalPipe, Icon, PageHead],
  template: `
    <app-page-head [trail]="[{ label: 'Profils cibles', link: '/icps' }, { label: id() ? 'Modifier le profil' : 'Nouveau profil' }]" />
    <form (ngSubmit)="save(false)">
      <div class="section-head"><h2>{{ id() ? 'Modifier le profil' : 'Nouveau profil de client idéal' }}</h2></div>
      <div class="card stack">
        <label class="field"><span>Nom du profil *</span><input name="name" [(ngModel)]="icp.name" required /></label>
        <label class="field"><span>Description</span>
          <textarea name="desc" rows="3" [(ngModel)]="icp.description" dir="auto"
            placeholder="Ex. : hôtels 3 à 5 étoiles qui pourraient utiliser notre logiciel de réservation"></textarea>
          <small>L'IA s'en sert pour juger la pertinence de chaque entreprise.</small></label>
      </div>

      <div class="section-head"><h2 id="sectors">Secteurs</h2></div>
      <div class="card checks" role="group" aria-labelledby="sectors">
        @for (s of sectors(); track s.key) {
          <label class="check"><input type="checkbox" [checked]="icp.sectors.includes(s.key)"
            (change)="toggle(icp.sectors, s.key)" />{{ s.label_fr }}</label>
        }
      </div>

      <div class="section-head"><div><h2 id="govs">Gouvernorats</h2><p class="muted">Sans sélection, la recherche couvre toute la Tunisie.</p></div></div>
      <div class="card checks" role="group" aria-labelledby="govs">
        @for (g of governorates(); track g.code) {
          <label class="check"><input type="checkbox" [checked]="icp.governorates.includes(g.code)"
            (change)="toggle(icp.governorates, g.code)" /><span>{{ g.name_fr }} <span class="ar" lang="ar">{{ g.name_ar }}</span></span></label>
        }
      </div>

      <div class="section-head"><div><h2>Critères précis</h2><p class="muted">Séparez les valeurs par des virgules.</p></div></div>
      <div class="card cols">
        <label class="field"><span>Villes ou localités</span>
          <input name="loc" [(ngModel)]="localities" placeholder="Sousse, Hammam Sousse, حمام سوسة" />
          <small>Augmente le score des entreprises situées là.</small></label>
        <label class="field"><span>Mots-clés dans le nom</span>
          <input name="kw" [(ngModel)]="keywords" placeholder="clinique, hôtel" /></label>
        <label class="field"><span>Mots exclus</span>
          <input name="xkw" [(ngModel)]="excludes" placeholder="ministère, école primaire" /></label>
        <label class="field"><span>Catégories exactes (avancé)</span>
          <input name="cat" [(ngModel)]="categories" placeholder="manufacturer, wholesaler" /></label>
      </div>

      <div class="section-head"><div><h2>Score</h2><p class="muted">Poids de chaque critère dans le classement.</p></div></div>
      <div class="card">
        <div class="cols">
          @for (w of weightKeys; track w.key) {
            <label class="slider"><span>{{ w.label }} <b>{{ weights[w.key] }}</b></span>
              <input type="range" min="0" max="100" [style.--v]="weights[w.key]" [name]="'w' + w.key" [(ngModel)]="weights[w.key]" /></label>
          }
        </div>
        <div class="cols divided">
          <label class="slider"><span>Score minimum pour figurer dans la liste <b>{{ icp.min_score }}</b></span>
            <input type="range" min="0" max="100" name="min" [style.--v]="icp.min_score" [(ngModel)]="icp.min_score" /></label>
          <div role="group" aria-labelledby="srcs"><h4 id="srcs">Sources</h4>
            @for (s of allSources; track s.key) {
              <label class="check"><input type="checkbox" [checked]="icp.sources.includes(s.key)"
                (change)="toggle(icp.sources, s.key)" />
                <span class="source" [class]="s.key"><app-icon [name]="s.icon" />{{ s.key === 'web' ? 'Recherche web en direct' : s.key === 'erp' ? 'Clients de Wind ERP' : s.label }}</span></label>
            }
            <small class="muted">La recherche web visite les sites des entreprises trouvées et y relève emails et téléphones. Elle peut rallonger la recherche de plusieurs minutes.</small>
          </div>
          <div><h4>Coordonnées</h4>
            <label class="check"><input type="checkbox" name="rc" [(ngModel)]="icp.require_contact" />
              Exiger un email, un téléphone ou un site</label></div>
        </div>
      </div>

      @if (preview(); as p) {
        <p class="note" role="status"><app-icon name="info" /><span><b>{{ p.total_candidates | number }}</b> candidats avant dédoublonnage
          (@for (e of entries(p.candidates_by_source); track e[0]; let last = $last) {{{ sourceInfo(e[0]).label }} : {{ e[1] | number }}{{ last ? '' : ', ' }}}).
          @if (icp.sources.includes('web')) { La recherche web en direct s'y ajoutera ; son volume n'est connu qu'une fois lancée. }
          @if (icp.sources.includes('erp')) { Vos clients de Wind ERP seront lus au lancement. }</span></p>
      }
      <div class="actions">
        <button type="button" (click)="doPreview()">Estimer le volume</button>
        <span class="spacer"></span>
        <button type="submit">Enregistrer</button>
        <button type="button" class="primary" (click)="save(true)"><app-icon name="play" />Enregistrer et lancer la recherche</button>
      </div>
    </form>
  `,
})
export class IcpFormPage implements OnInit {
  id = input<string>();
  private api = inject(ApiService);
  private router = inject(Router);
  private toasts = inject(Toasts);
  sectors = signal<Sector[]>([]);
  governorates = signal<Governorate[]>([]);
  preview = signal<{ candidates_by_source: Record<string, number>; total_candidates: number } | null>(null);
  allSources = ['overture', 'annupro', 'osm', 'web', 'erp'].map(sourceInfo);
  sourceInfo = sourceInfo;
  weightKeys = Object.entries(SCORE_PARTS).map(([key, label]) => ({ key, label }));
  weights: Record<string, number> = { fit: 35, location: 20, contactability: 30, data_quality: 15 };
  icp: IcpIn = { name: '', description: '', sectors: [], categories: [], governorates: [], localities: [],
                 keywords: [], exclude_keywords: [], sources: ['overture', 'annupro', 'osm', 'web'], require_contact: false,
                 min_score: 0, weights: {} };
  localities = ''; keywords = ''; excludes = ''; categories = '';

  ngOnInit() {
    this.api.sectors().subscribe((s) => this.sectors.set(s));
    this.api.governorates().subscribe((g) => this.governorates.set(g));
    const id = this.id();
    if (id && id !== 'new') {
      this.api.icp(id).subscribe((i) => {
        this.icp = { ...i };
        this.weights = { ...this.weights, ...i.weights };
        this.localities = i.localities.join(', '); this.keywords = i.keywords.join(', ');
        this.excludes = i.exclude_keywords.join(', '); this.categories = i.categories.join(', ');
      });
    }
  }

  entries(o: Record<string, number>) { return Object.entries(o); }

  toggle(arr: string[], v: string) {
    const i = arr.indexOf(v);
    if (i >= 0) arr.splice(i, 1); else arr.push(v);
  }

  private body(): IcpIn {
    return { ...this.icp, localities: toList(this.localities), keywords: toList(this.keywords),
             exclude_keywords: toList(this.excludes), categories: toList(this.categories),
             weights: { ...this.weights } };
  }

  doPreview() {
    this.api.preview(this.body()).subscribe({ next: (p) => this.preview.set(p), error: (e) => this.showError(e) });
  }

  save(run: boolean) {
    const id = this.id();
    const req = id && id !== 'new' ? this.api.updateIcp(id, this.body()) : this.api.createIcp(this.body());
    req.subscribe({
      next: (saved) => {
        if (!run) { this.router.navigate(['/icps']); return; }
        this.api.createList(saved.id, 200).subscribe({
          next: (l) => this.router.navigate(['/lists', l.id]),
          error: (e) => {
            // The profile exists now: staying on this form would create it a second time.
            this.toasts.error(`Le profil est enregistré, mais la recherche n'a pas démarré.\n${errorMessage(e)}`);
            this.router.navigate(['/icps']);
          },
        });
      },
      error: (e) => this.showError(e),
    });
  }

  private showError(e: unknown) { this.toasts.error(errorMessage(e)); }
}
