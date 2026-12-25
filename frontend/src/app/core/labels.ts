import { Injectable, inject, signal } from '@angular/core';
import { ApiService } from './api.service';
import { IconName } from '../shared/icon';
import { Lead, LeadList, LeadStatus, ReplyCategory, Campaign, DraftIssue, EnrollmentStatus, NextStep, Opportunity } from './models';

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

export const SENDING_ERRORS: Record<string, string> = {
  login_refused: "Le serveur a refusé l'identifiant ou le mot de passe",
  password_required: 'Saisissez le mot de passe de la boîte',
  host_not_found: "Serveur d'envoi introuvable", host_not_allowed: "Ce serveur d'envoi n'est pas autorisé",
  port_not_allowed: 'Utilisez le port 465 ou 587', connection_failed: "Le serveur d'envoi ne répond pas",
  tls_failed: "La connexion sécurisée avec le serveur d'envoi a échoué", not_supported: "Le serveur n'accepte pas la connexion par mot de passe",
  recipient_refused: "Le serveur a refusé l'adresse du destinataire", message_refused: "Le serveur a refusé le message",
  delivery_unknown: "La connexion a été coupée pendant l'envoi : l'email est peut-être parti",
  no_mailbox: "Connectez d'abord une boîte d'envoi", no_test_recipient: "Indiquez d'abord votre adresse de test dans « Boîte d'envoi »",
  mailbox_reconnect: "Saisissez à nouveau le mot de passe de la boîte d'envoi",
  test_recipient_is_prospect: "L'adresse de test appartient à un prospect : choisissez la vôtre",
  test_limit: 'Trop de tests depuis hier, réessayez demain', empty: "L'objet ou le message est vide",
  sending_off: 'Les envois sont désactivés', mode_not_live: "L'envoi aux entreprises est désactivé",
  public_url: "L'adresse publique de l'application n'est pas configurée : le lien de désinscription ne marcherait pas",
  already_contacted: 'Cette entreprise a déjà reçu un email', excluded: "Le destinataire est dans la liste d'exclusion",
  lead_not_validated: "Le prospect n'est plus validé", draft_changed: "L'email a changé après la demande d'envoi",
  sending: "L'envoi de cet email est déjà prévu", wrong_recipient: "L'adresse du destinataire a changé : relisez l'email avant de l'envoyer",
  profile_incomplete: "Complétez d'abord votre profil d'expéditeur", guardrails: "Corrigez les points signalés en rouge avant d'approuver l'email",
  nothing_to_send: 'Aucun email approuvé à envoyer dans cette liste et cette langue',
  replies_not_read: "Les réponses ne sont pas relevées : complétez « Boîte d'envoi » pour que les relances puissent s'arrêter",
  campaign_stopped: 'Cette campagne est arrêtée définitivement', already_ended: 'Les relances de cette entreprise sont déjà terminées',
  no_recipient: "L'adresse du destinataire n'est plus valide", paused: 'Les envois sont arrêtés',
  not_sent: "Le premier email n'est pas parti",
  bounce_is_final: "Un email non remis ne peut pas être reclassé",
  no_answer_wanted: "Ce message n'appelle pas de réponse", already_answered: 'Cette réponse a déjà été envoyée',
  date_missing: 'Choisissez la date de la relance', date_too_soon: 'La relance doit être prévue au moins 2 jours plus tard',
  date_too_far: "La relance doit être prévue dans l'année", already_opportunity: 'Une opportunité est déjà ouverte pour cette entreprise',
  nothing_to_decide: "Il n'y a pas d'étape à choisir pour cette réponse", agent_off: "L'agent IA n'est pas activé",
  prospect_deleted: "Le prospect n'existe plus",
  answer_placeholder: 'Il reste un texte à compléter dans votre réponse', answer_empty_body: 'Votre réponse est vide',
  answer_forbidden_word: 'Votre réponse contient un mot que vous avez interdit',
  too_late: "Trop tard : l'email est déjà parti",
};
const ISSUES: Record<string, string> = {
  empty_subject: "L'objet est vide", empty_body: 'Le message est vide',
  subject_too_long: "L'objet est trop long", body_too_long: 'Le message est trop long (mots)',
  placeholder: 'Texte à compléter', forbidden_word: 'Mot interdit',
  unverified_number: 'Chiffre absent des informations connues, à vérifier',
  unverified_link: 'Lien ou adresse absent des informations connues, à vérifier',
  wrong_language: 'La langue du message semble différente',
  profile_incomplete: "Le profil d'expéditeur est incomplet",
  no_recipient: 'Aucun destinataire', excluded: "Destinataire dans la liste d'exclusion", personal_mailbox: 'Adresse de messagerie personnelle',
};
export function draftIssue(i: DraftIssue): string {
  return (ISSUES[i.code] ?? 'Point à vérifier') + (i.detail && i.code !== 'profile_incomplete' ? ` : ${i.detail}` : '');
}
export const REPLY_CATEGORY: Record<ReplyCategory, string> = {
  interested: 'Intéressé', not_now: 'Pas maintenant', wrong_person: 'Mauvais contact', other: 'À lire',
  refused: 'Refus', unsubscribe: 'Désinscription', absent: 'Absent', bounce: 'Non remis',
};
export const NEXT_STEP: Record<NextStep, string> = {
  answer: 'Répondre', follow_up: 'Relancer plus tard', opportunity: 'Créer une opportunité',
  hand_over: 'Confier à un commercial', stop: 'Arrêter là',
};
export const CAMPAIGN_STATUS: Record<Campaign['status'], string> = {
  active: 'En cours', paused: 'En pause', stopped: 'Arrêtée', finished: 'Terminée',
};
export const ENROLLMENT_STATUS: Record<EnrollmentStatus, string> = {
  active: 'En cours', finished: 'Terminé', replied: 'A répondu', bounced: 'Non remis',
  unsubscribed: 'Désinscrit', stopped: 'Arrêté', failed: 'Échec',
};
export const HAND_OVER: Record<Opportunity['status'], string> = {
  pending: 'En cours de transfert', synced: 'Transférée', failed: 'Échec du transfert',
};
/** Why the mailbox could not be read for replies. */
export const READING_ERRORS: Record<string, string> = {
  login_refused: "La boîte email refuse la lecture des réponses : vérifiez le mot de passe et que l'accès IMAP est autorisé",
  mailbox_reconnect: "Saisissez à nouveau le mot de passe de la boîte d'envoi pour lire les réponses",
  host_not_found: 'Serveur de réception introuvable', host_not_allowed: "Ce serveur de réception n'est pas autorisé",
  port_not_allowed: "Ce serveur de réception n'est pas autorisé",
  connection_failed: 'Le serveur de réception ne répond pas', tls_failed: 'La connexion sécurisée avec le serveur de réception a échoué',
};
/** For the codes stored by the backend as "code" or "code: words of the mail server".
 *  Those words are technical English, so only the code is explained. */
export function sendingReason(error: string): string {
  return SENDING_ERRORS[error.split(': ')[0]] ?? "L'envoi a échoué";
}

export interface SourceInfo { key: string; label: string; icon: IconName; }
const SOURCES: Record<string, Omit<SourceInfo, 'key'>> = {
  overture: { label: 'Overture Maps', icon: 'pin' },
  osm: { label: 'OpenStreetMap', icon: 'map' },
  web: { label: 'Recherche web', icon: 'prospecting' },
  erp: { label: 'Wind ERP', icon: 'deal' },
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
