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
