export interface Sector { key: string; label_fr: string; label_en: string; }
export interface Governorate { code: string; name_fr: string; name_ar: string; }

export interface IcpIn {
  name: string;
  description: string;
  sectors: string[];
  categories: string[];
  governorates: string[];
  localities: string[];
  keywords: string[];
  exclude_keywords: string[];
  sources: string[];
  require_contact: boolean;
  min_score: number;
  weights: Record<string, number>;
}
export interface Icp extends IcpIn { id: string; archived: boolean; created_at: string; updated_at: string; }

export interface Job { id: string; status: string; attempts: number; progress: Record<string, any>; last_error: string | null; }
export interface LeadList {
  id: string; icp_id: string; name: string; status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled';
  max_leads: number; stats: Record<string, any>; error: string | null; created_by: string;
  created_at: string; started_at: string | null; completed_at: string | null;
  job: Job | null; counts: Record<string, number>;
  websites?: { found: number; read: number; emails: number } | null;
}
export interface Contact { kind: string; value: string; label: string | null; confidence: number; verification: string; provenance: Record<string, any>[]; }
export interface Company {
  id: string; name: string; domain: string | null; category: string | null; sectors: string[];
  governorate_code: string | null; locality: string | null; address: string | null;
  source_refs: { source: string; source_id: string }[]; website_summary: string | null;
}
export type LeadStatus = 'to_validate' | 'validated' | 'rejected';
export interface Lead {
  id: string; rank: number; score: number; rule_score: number; ai_score: number | null; ai_reason: string | null;
  breakdown: { components?: Record<string, number>; reasons?: string[]; ai_status?: string };
  status: LeadStatus; note: string | null; company: Company; contacts: Contact[];
}
export interface LeadPage { items: Lead[]; total: number; limit: number; offset: number; }

export type Language = 'fr' | 'en' | 'ar';
export interface SenderProfile {
  company_name: string; offer: string; value_proposition: string; call_to_action: string;
  tone: 'professional' | 'friendly' | 'direct'; default_language: Language;
  signature: string; website: string; accent_color: string; postal_address: string; source_notice: string;
  forbidden_words: string[]; max_words: number;
}
export interface SenderProfileOut extends SenderProfile { missing_fields: string[]; ai_provider: string; }

export type DraftStatus = 'pending' | 'draft' | 'approved' | 'rejected' | 'failed' | 'sending' | 'sent';
export interface DraftIssue { code: string; severity: 'block' | 'warn'; detail: string; }
export interface Draft {
  id: string; list_id: string; lead_id: string; status: DraftStatus; version: number; language: Language;
  instructions: string; to_email: string | null; subject: string; body: string;
  origin: 'ai' | 'template' | null; model: string | null; error: string | null;
  edited_by: string | null; reviewed_by: string | null; reviewed_at: string | null; generated_at: string | null;
  company_name: string; lead_rank: number; lead_score: number; lead_status: LeadStatus;
  selection_reasons: string[]; facts_used: string[];
  email_options: { value: string; label: string | null }[];
  issues: DraftIssue[];
  footer: { signature: string; company: string; postal_address: string; source_notice: string; unsubscribe_label: string };
}
export interface DraftPage { items: Draft[]; total: number; counts: Partial<Record<DraftStatus, number>>; }
export interface DraftBatch {
  queued: number; already_drafted: number; drafted_in_other_list: number; without_email: number; over_limit: number;
}

export interface Logo { data_url: string | null; width: number | null; height: number | null; }
export interface SignatureFile { active: boolean; warnings: string[]; }
export interface MailboxIn {
  email: string; from_name: string; host: string; port: number; security: 'ssl' | 'starttls' | 'none'; username: string;
  imap_host: string | null; imap_port: number;
  test_recipient: string | null; daily_limit: number; timezone: string; hour_start: number; hour_end: number;
}
export interface Sending {
  mode: 'off' | 'test' | 'live'; live_blockers: string[]; sent_today: number;
  mailbox: (MailboxIn & {
    paused: boolean; paused_reason: string | null; verified_at: string | null; synced_at: string | null; sync_error: string | null;
  }) | null;
}
export interface Exclusion { id: string; value: string; reason: 'unsubscribed' | 'manual' | 'reply'; created_at: string; }

export type ReplyCategory = 'interested' | 'not_now' | 'wrong_person' | 'refused' | 'unsubscribe' | 'absent' | 'bounce' | 'other';
export type NextStep = 'answer' | 'follow_up' | 'opportunity' | 'hand_over' | 'stop';
/** The next step for a reply: proposed by the agent, then settled by a person. */
export interface Decision {
  status: 'thinking' | 'proposed' | 'approved' | 'dismissed' | 'failed' | 'due' | 'done';
  action: NextStep | null; by: 'agent' | 'person' | null; reason: string; date: string | null; owner: string | null;
}
export interface Reply {
  id: string; test: boolean; company_id: string | null; company_name: string | null; list_id: string | null;
  from_email: string; from_name: string; subject: string; body: string; attachments: string[]; received_at: string;
  category: ReplyCategory | null; category_source: 'ai' | 'rules' | 'person' | null; bounce: 'hard' | 'soft' | 'blocked' | null;
  handled_at: string | null; handled_by: string | null;
  sent_to: string; sent_subject: string; sent_body: string | null; sent_at: string | null;
  suggestion: { status: 'writing' | 'ready'; body: string; origin: 'ai' | 'template' | null; issues: DraftIssue[] } | null;
  decision: Decision | null; follow_up_at: string | null;
  answers: { body: string; to_email: string; sent_at: string; sent_by: string; uncertain: boolean }[];
  answer_to: string | null; answer_blocked: string | null; opportunity_id: string | null;
}
export interface Opportunity {
  id: string; test: boolean; company_name: string; contact_name: string; contact_email: string; owner: string;
  open: boolean; status: 'pending' | 'synced' | 'failed'; reference: string | null; known_company: boolean;
  simulated: boolean; created_at: string;
}
export interface Exchange {
  direction: 'in' | 'out'; at: string; address: string; subject: string; text: string; category: ReplyCategory | null;
}
export interface OpportunityDetail extends Opportunity {
  phones: string[]; website: string | null; address: string | null; history: Exchange[];
}
export interface ReplyPage {
  items: Reply[]; total: number; counts: Partial<Record<ReplyCategory, number>>; todo: number; planned: number;
  reading: boolean; mailbox: string | null; synced_at: string | null; sync_error: string | null; ai: boolean; agent: boolean;
}

export interface CampaignStep { delay_days: number; body: string; }
export interface CampaignIn { list_id: string; name: string; kind: 'test' | 'real'; language: Language; steps: CampaignStep[]; }
export type EnrollmentStatus = 'active' | 'finished' | 'replied' | 'bounced' | 'unsubscribed' | 'stopped' | 'failed';
export interface Campaign extends CampaignIn {
  id: string; list_name: string; status: 'active' | 'paused' | 'stopped' | 'finished';
  counts: Partial<Record<EnrollmentStatus, number>>; created_at: string;
}
export interface Enrollment {
  id: string; company_name: string; status: EnrollmentStatus; sent: number;
  last_sent_at: string | null; next_at: string | null; error: string | null;
}
export interface CampaignDetail extends Campaign { enrollments: Enrollment[]; }

export interface DashboardFigures { sent: number; contacted: number; replied: number; meetings: number | null; opportunities: number; }
export interface DashboardWeek { start: string; number: number; replies: number; }
export interface DashboardEvent {
  type: 'sent' | 'follow_up' | 'reply' | 'blocked' | 'paused' | 'to_validate' | 'unsubscribed'; at: string; count: number;
  company: string | null; list_id: string | null; list_name: string | null; detail: string | null;
}
export interface DashboardCampaign {
  id: string; name: string; test: boolean; status: 'active' | 'paused'; contacted: number; replied: number; meetings: number | null;
}
export interface Dashboard {
  days: number; test: boolean; current: DashboardFigures; previous: DashboardFigures;
  weeks: DashboardWeek[]; activity: DashboardEvent[]; campaigns: DashboardCampaign[];
}
