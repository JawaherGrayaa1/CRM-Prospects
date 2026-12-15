import { Component, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { Governorate, IcpIn, Sector } from '../core/models';

const toList = (s: string) => s.split(',').map((x) => x.trim()).filter(Boolean);

@Component({
  selector: 'app-icp-form',
  imports: [FormsModule, RouterLink],
  template: `
    <div class="page-head">
      <h1>{{ id() ? 'Modifier le profil' : 'Nouveau profil de client idéal' }}</h1>
      <a routerLink="/icps">← Retour</a>
    </div>
    <form class="card" (ngSubmit)="save(false)">
      <label>Nom du profil<input name="name" [(ngModel)]="icp.name" required /></label>
      <label>Description (utilisée par l'IA pour juger la pertinence)
        <textarea name="desc" rows="3" [(ngModel)]="icp.description"
          placeholder="Ex. : hôtels 3 à 5 étoiles qui pourraient utiliser notre logiciel de réservation"></textarea>
      </label>

      <fieldset>
        <legend>Secteurs</legend>
        <div class="chips">
          @for (s of sectors(); track s.key) {
            <label class="check"><input type="checkbox" [checked]="icp.sectors.includes(s.key)"
              (change)="toggle(icp.sectors, s.key)" />{{ s.label_fr }}</label>
          }
        </div>
      </fieldset>

      <fieldset>
        <legend>Gouvernorats (vide = toute la Tunisie)</legend>
        <div class="chips">
          @for (g of governorates(); track g.code) {
            <label class="check"><input type="checkbox" [checked]="icp.governorates.includes(g.code)"
              (change)="toggle(icp.governorates, g.code)" />{{ g.name_fr }} <span class="ar">{{ g.name_ar }}</span></label>
          }
        </div>
      </fieldset>

      <div class="cols">
        <label>Villes / localités (bonus de score, séparées par des virgules)
          <input name="loc" [(ngModel)]="localities" placeholder="Sousse, Hammam Sousse, حمام سوسة" /></label>
        <label>Mots-clés dans le nom
          <input name="kw" [(ngModel)]="keywords" placeholder="clinique, hôtel" /></label>
        <label>Mots exclus
          <input name="xkw" [(ngModel)]="excludes" placeholder="ministère, école primaire" /></label>
        <label>Catégories exactes (avancé)
          <input name="cat" [(ngModel)]="categories" placeholder="manufacturer, wholesaler" /></label>
      </div>

      <fieldset>
        <legend>Score</legend>
        <div class="cols">
          @for (w of weightKeys; track w.key) {
            <label>{{ w.label }} : {{ weights[w.key] }}
              <input type="range" min="0" max="100" [name]="'w' + w.key" [(ngModel)]="weights[w.key]" /></label>
          }
        </div>
        <div class="cols">
          <label>Score minimum pour figurer dans la liste : {{ icp.min_score }}
            <input type="range" min="0" max="100" name="min" [(ngModel)]="icp.min_score" /></label>
          <label class="check"><input type="checkbox" name="rc" [(ngModel)]="icp.require_contact" />
            Exiger un email, un téléphone ou un site</label>
          <span>Sources :
            @for (s of allSources; track s) {
              <label class="check"><input type="checkbox" [checked]="icp.sources.includes(s)"
                (change)="toggle(icp.sources, s)" />{{ s }}</label>
            }
          </span>
        </div>
      </fieldset>

      @if (preview(); as p) {
        <p class="info">Candidats bruts avant dédoublonnage :
          @for (e of entries(p.candidates_by_source); track e[0]) { <b>{{ e[0] }}</b> {{ e[1] }} · }
          total {{ p.total_candidates }}</p>
      }
      @if (error()) { <p class="error">{{ error() }}</p> }
      <div class="row">
        <button type="button" (click)="doPreview()">Aperçu du volume</button>
        <span class="spacer"></span>
        <button type="submit">Enregistrer</button>
        <button type="button" class="primary" (click)="save(true)">Enregistrer et lancer la recherche</button>
      </div>
    </form>
  `,
})
export class IcpFormPage implements OnInit {
  id = input<string>();
  private api = inject(ApiService);
  private router = inject(Router);
  sectors = signal<Sector[]>([]);
  governorates = signal<Governorate[]>([]);
  preview = signal<{ candidates_by_source: Record<string, number>; total_candidates: number } | null>(null);
  error = signal('');
  allSources = ['overture', 'osm'];
  weightKeys = [
    { key: 'fit', label: 'Adéquation secteur' }, { key: 'location', label: 'Localisation' },
    { key: 'contactability', label: 'Joignabilité' }, { key: 'data_quality', label: 'Fiabilité des données' },
  ];
  weights: Record<string, number> = { fit: 35, location: 20, contactability: 30, data_quality: 15 };
  icp: IcpIn = { name: '', description: '', sectors: [], categories: [], governorates: [], localities: [],
                 keywords: [], exclude_keywords: [], sources: ['overture', 'osm'], require_contact: false,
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
        if (run) this.api.createList(saved.id, 200).subscribe((l) => this.router.navigate(['/lists', l.id]));
        else this.router.navigate(['/icps']);
      },
      error: (e) => this.showError(e),
    });
  }

  private showError(e: any) {
    const d = e.error?.detail;
    this.error.set(Array.isArray(d) ? d.map((x: any) => x.msg).join(' · ') : d ?? 'Erreur');
  }
}
