import { Injectable, inject, signal } from '@angular/core';
import { ApiService } from './api.service';
import { IconName } from '../shared/icon';
import { Lead, LeadList, LeadStatus } from './models';

export const LIST_STATUS: Record<LeadList['status'], string> = {
  queued: 'En attente', running: 'En cours', completed: 'Terminée', failed: 'Échec', cancelled: 'Annulée',
};
export const LEAD_STATUS: Record<LeadStatus, string> = {
  to_validate: 'À valider', validated: 'Validé', rejected: 'Rejeté',
};
export const SCORE_PARTS: Record<string, string> = {
  fit: 'Adéquation', location: 'Localisation', contactability: 'Joignabilité', data_quality: 'Fiabilité des données',
};
export const CONTACT_KIND: Record<string, string> = {
  email: 'Email', phone: 'Téléphone', website: 'Site web', social: 'Réseau social',
};
export const CONTACT_LABEL: Record<string, string> = {
  nominative: 'nominatif', generic: 'générique', personal: 'messagerie personnelle',
  mobile: 'mobile', fixed: 'fixe', other: 'autre',
};

export interface SourceInfo { key: string; label: string; icon: IconName; }
const SOURCES: Record<string, Omit<SourceInfo, 'key'>> = {
  overture: { label: 'Overture Maps', icon: 'pin' },
  osm: { label: 'OpenStreetMap', icon: 'map' },
  web: { label: 'Recherche web', icon: 'prospecting' },
  website: { label: 'Site web', icon: 'globe' },
};
export const sourceInfo = (key: string): SourceInfo => ({ key, ...(SOURCES[key] ?? { label: key, icon: 'info' as const }) });

/** Where the company record and its contact details came from, map sources first. */
export function leadSources(lead: Lead): SourceInfo[] {
  const found = new Set([
    ...lead.company.source_refs.map((r) => r.source),
    ...lead.contacts.flatMap((c) => c.provenance.map((p) => p['source'] as string)),
  ].filter(Boolean));
  const order = Object.keys(SOURCES);
  const pos = (k: string) => (order.indexOf(k) + 1 || order.length + 1);
  return [...found].sort((a, b) => pos(a) - pos(b)).map(sourceInfo);
}

const FIXED_REASONS: Record<string, string> = {
  'named business email': 'Email professionnel nominatif',
  'generic business email': 'Email professionnel générique',
  'email (free mailbox)': 'Email sur messagerie personnelle',
  'mobile phone': 'Téléphone mobile',
  'landline phone': 'Téléphone fixe',
  'no contact found': 'Aucune coordonnée trouvée',
};

/** French names for the keys and codes the API returns. */
@Injectable({ providedIn: 'root' })
export class Labels {
  private sectors = signal<Record<string, string>>({});
  private governorates = signal<Record<string, string>>({});

  constructor() {
    const api = inject(ApiService);
    api.sectors().subscribe((r) => this.sectors.set(Object.fromEntries(r.map((s) => [s.key, s.label_fr]))));
    api.governorates().subscribe((r) => this.governorates.set(Object.fromEntries(r.map((g) => [g.code, g.name_fr]))));
  }

  sector(key: string) { return this.sectors()[key] ?? key; }
  governorate(code: string) { return this.governorates()[code] ?? code; }
  category(c: string | null) { return c?.replaceAll('_', ' ') ?? ''; }

  /** Rule reasons are stored in English with each lead (scoring/rules.py). Anything
   *  else, such as the AI's own French explanation, is returned unchanged. */
  reason(r: string): string {
    if (FIXED_REASONS[r]) return FIXED_REASONS[r];
    let m: RegExpMatchArray | null;
    if ((m = r.match(/^sector match: (.+)$/))) return `Secteur ciblé : ${m[1].split(', ').map((s) => this.sector(s)).join(', ')}`;
    if ((m = r.match(/^category match: (.+)$/))) return `Catégorie ciblée : ${this.category(m[1])}`;
    if ((m = r.match(/^keyword in name: (.+)$/))) return `Mot-clé dans le nom : ${m[1]}`;
    if ((m = r.match(/^keyword on website: (.+)$/))) return `Mot-clé sur le site web : ${m[1]}`;
    if ((m = r.match(/^in target governorate (.+)$/))) return `Gouvernorat ciblé : ${this.governorate(m[1])}`;
    if ((m = r.match(/^confirmed by (\d+) sources$/))) return `Confirmé par ${m[1]} sources`;
    if ((m = r.match(/^in (.+)$/))) return `Localité ciblée : ${m[1]}`;
    return r;
  }
}
