import { HttpErrorResponse } from '@angular/common/http';
import { ErrorHandler, Injectable, inject } from '@angular/core';
import { READING_ERRORS, SENDING_ERRORS } from './labels';
import { Toasts } from './toasts';

/** What the user calls each field of the API. */
const FIELDS: Record<string, string> = {
  // target profile
  name: 'Nom du profil', description: 'Description', sectors: 'Secteurs', categories: 'Catégories exactes',
  governorates: 'Gouvernorats', localities: 'Villes ou localités', keywords: 'Mots-clés dans le nom',
  exclude_keywords: 'Mots exclus', sources: 'Sources', min_score: 'Score minimum', weights: 'Score',
  // sender profile
  company_name: 'Nom de votre entreprise', offer: 'Votre offre', value_proposition: 'Ce que le client y gagne',
  call_to_action: 'Action proposée', signature: 'Signature', website: 'Site web', accent_color: 'Couleur du nom et des liens',
  postal_address: 'Adresse postale', source_notice: 'Mention de la source des données', forbidden_words: 'Mots interdits',
  max_words: 'Longueur maximale (mots)',
  // mailbox
  from_name: 'Nom affiché', host: "Serveur d'envoi", port: 'Port et sécurité', username: 'Identifiant',
  password: 'Mot de passe', imap_host: 'Serveur de réception', test_recipient: 'Votre adresse de test', daily_limit: 'Emails par jour',
  hour_start: 'À partir de (heure)', hour_end: "Jusqu'à (heure)", timezone: 'Fuseau horaire', value: 'Adresse ou domaine',
  // campaigns
  delay_days: "Jours après l'email précédent", list_id: 'Liste de prospects', steps: 'Relances',
  date: 'Date de la relance',
  // emails and login
  subject: 'Objet', body: 'Message', to_email: 'À', instructions: 'Consigne',
  erp_tenant_id: 'Identifiant partenaire ERP', tenant_name: "Nom de l'entreprise", email: 'Email',
};
/** Rules that need more than "this field is not valid". Keys: field, or type of a whole-form rule. */
const RULES: Record<string, string> = {
  sources: 'Choisissez au moins une source de recherche.',
  website: "L'adresse du site web n'est pas valide. Exemple : www.entreprise.tn.",
  value: "Saisissez une adresse email ou un domaine, par exemple contact@exemple.tn ou exemple.tn.",
  hours_order: "L'heure de début des envois doit être avant l'heure de fin.",
};

interface FieldError { type: string; loc: (string | number)[]; ctx?: Record<string, unknown>; }

function fieldMessage({ type, loc, ctx }: FieldError): string {
  if (RULES[type]) return RULES[type];
  const key = String((loc[1] === 'steps' && loc[3]) || loc[1] || '');
  const field = FIELDS[key];
  if (!field) return 'Vérifiez les informations saisies.';
  switch (type) {
    case 'missing': case 'string_too_short': return `Remplissez le champ « ${field} ».`;
    case 'string_too_long': return `Le champ « ${field} » est trop long (${ctx?.['max_length']} caractères au plus).`;
    case 'too_long': return `Le champ « ${field} » contient trop d'éléments (${ctx?.['max_length']} au plus).`;
    case 'greater_than_equal': return `« ${field} » doit être au moins ${ctx?.['ge']}.`;
    case 'less_than_equal': return `« ${field} » doit être au plus ${ctx?.['le']}.`;
    case 'int_type': case 'int_parsing': case 'int_from_float': return `« ${field} » doit être un nombre entier.`;
    default: return RULES[key] ?? `Le champ « ${field} » n'est pas valide.`;
  }
}

/** A French sentence for any failed request. The API's own words never reach the screen;
 *  the browser's network panel still has them. `byStatus` holds what a page can say better. */
export function errorMessage(e: unknown, byStatus: Record<number, string> = {}): string {
  const status = e instanceof HttpErrorResponse ? e.status : -1;
  const detail = e instanceof HttpErrorResponse ? e.error?.detail : undefined;
  if (Array.isArray(detail) && detail.length) return [...new Set((detail as FieldError[]).map(fieldMessage))].join('\n');
  if (SENDING_ERRORS[detail?.code]) return SENDING_ERRORS[detail.code] + '.';
  const reading = String(detail?.code ?? '').match(/^read_(.+)$/)?.[1];
  if (reading) return (READING_ERRORS[reading] ?? "La boîte email n'a pas pu être lue. Réessayez dans un instant") + '.';
  if (byStatus[status]) return byStatus[status];
  switch (status) {
    case 0: return 'Connexion au serveur impossible. Vérifiez votre connexion Internet, puis réessayez.';
    case 401: return 'Votre session a expiré. Reconnectez-vous.';
    case 403: return 'Votre rôle ne permet pas cette action.';
    case 404: return "Cet élément est introuvable. Il a peut-être été supprimé.";
    case 409: return 'Ces informations ont changé entre-temps. Rechargez la page avant de continuer.';
    case 413: return 'Le fichier est trop lourd.';
    case 422: return 'Vérifiez les informations saisies.';
    case 502: case 503: case 504: return 'Le serveur ne répond pas. Réessayez dans un instant.';
    default: return "L'opération a échoué. Réessayez dans un instant.";
  }
}

/** Requests whose page has no error handling of its own still tell the user. */
@Injectable()
export class AppErrorHandler extends ErrorHandler {
  private toasts = inject(Toasts);
  override handleError(e: unknown): void {
    if (e instanceof HttpErrorResponse) this.toasts.error(errorMessage(e));
    super.handleError(e);
  }
}
