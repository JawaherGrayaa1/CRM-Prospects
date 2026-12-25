import { HttpClient, HttpInterceptorFn, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';
import { catchError, throwError } from 'rxjs';
import { AuthService } from './auth.service';
import {
  Campaign, CampaignDetail, CampaignIn, Dashboard, Draft, DraftBatch, DraftPage, Exclusion, Governorate, Icp, IcpIn, Language, Lead, LeadList, LeadPage, LeadStatus,
  Logo, MailboxIn, NextStep, Opportunity, OpportunityDetail, Reply, ReplyCategory, ReplyPage, Sector, SenderProfile, SenderProfileOut, Sending, SignatureFile,
} from './models';

const BASE = '/api/v1';

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const token = auth.session()?.token;
  const r = token ? req.clone({ setHeaders: { Authorization: `Bearer ${token}` } }) : req;
  return next(r).pipe(
    catchError((err) => {
      if (err.status === 401) { auth.logout(); router.navigate(['/login']); }
      return throwError(() => err);
    }),
  );
};

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);

  devLogin(body: { erp_tenant_id: string; tenant_name: string; email: string; roles: string[] }) {
    return this.http.post<{ access_token: string; tenant_id: string }>(`${BASE}/auth/dev-login`, body);
  }

  dashboard(days: number) { return this.http.get<Dashboard>(`${BASE}/dashboard`, { params: { days } }); }

  sectors() { return this.http.get<Sector[]>(`${BASE}/reference/sectors`); }
  governorates() { return this.http.get<Governorate[]>(`${BASE}/reference/governorates`); }
  sourceStats() { return this.http.get<any[]>(`${BASE}/reference/stats`); }

  icps() { return this.http.get<Icp[]>(`${BASE}/icps`); }
  icp(id: string) { return this.http.get<Icp>(`${BASE}/icps/${id}`); }
  createIcp(b: IcpIn) { return this.http.post<Icp>(`${BASE}/icps`, b); }
  updateIcp(id: string, b: IcpIn) { return this.http.put<Icp>(`${BASE}/icps/${id}`, b); }
  archiveIcp(id: string) { return this.http.delete<void>(`${BASE}/icps/${id}`); }
  preview(b: IcpIn) {
    return this.http.post<{ candidates_by_source: Record<string, number>; total_candidates: number }>(
      `${BASE}/icps/preview`, b);
  }

  lists(icpId?: string) {
    let params = new HttpParams();
    if (icpId) params = params.set('icp_id', icpId);
    return this.http.get<LeadList[]>(`${BASE}/lead-lists`, { params });
  }
  list(id: string) { return this.http.get<LeadList>(`${BASE}/lead-lists/${id}`); }
  createList(icp_id: string, max_leads: number, name?: string) {
    return this.http.post<LeadList>(`${BASE}/lead-lists`, { icp_id, max_leads, name });
  }
  cancelList(id: string) { return this.http.post<LeadList>(`${BASE}/lead-lists/${id}/cancel`, {}); }

  leads(listId: string, f: { status?: string; min_score?: number | null; q?: string; limit: number; offset: number }) {
    let params = new HttpParams().set('limit', f.limit).set('offset', f.offset);
    if (f.status) params = params.set('status', f.status);
    if (f.min_score != null) params = params.set('min_score', f.min_score);
    if (f.q) params = params.set('q', f.q);
    return this.http.get<LeadPage>(`${BASE}/lead-lists/${listId}/leads`, { params });
  }
  setLeadStatus(id: string, status: LeadStatus) {
    return this.http.patch<Lead>(`${BASE}/leads/${id}`, { status });
  }
  bulkStatus(listId: string, status: LeadStatus, min_score: number) {
    return this.http.post<{ updated: number }>(`${BASE}/lead-lists/${listId}/leads/bulk-status`,
      { status, min_score, only_status: 'to_validate' });
  }

  messaging() { return this.http.get<SenderProfileOut>(`${BASE}/settings/messaging`); }
  saveMessaging(b: SenderProfile) { return this.http.put<SenderProfileOut>(`${BASE}/settings/messaging`, b); }

  logo() { return this.http.get<Logo>(`${BASE}/settings/logo`); }
  saveLogo(file: File) { return this.http.put<Logo>(`${BASE}/settings/logo`, file); }
  deleteLogo() { return this.http.delete<void>(`${BASE}/settings/logo`); }
  signatureFile() { return this.http.get<SignatureFile>(`${BASE}/settings/signature-file`); }
  saveSignatureFile(file: File) { return this.http.put<SignatureFile>(`${BASE}/settings/signature-file`, file); }
  deleteSignatureFile() { return this.http.delete<void>(`${BASE}/settings/signature-file`); }
  previewSignature(b: SenderProfile) { return this.http.post<{ html: string }>(`${BASE}/settings/messaging/preview`, b); }

  sending() { return this.http.get<Sending>(`${BASE}/settings/sending`); }
  saveMailbox(b: MailboxIn & { password?: string }) { return this.http.put<Sending>(`${BASE}/settings/mailbox`, b); }
  pauseSending(paused: boolean) { return this.http.post<Sending>(`${BASE}/settings/sending/pause`, { paused }); }
  exclusions() { return this.http.get<Exclusion[]>(`${BASE}/settings/exclusions`); }
  addExclusion(value: string) { return this.http.post<Exclusion[]>(`${BASE}/settings/exclusions`, { value }); }
  removeExclusion(id: string) { return this.http.delete<void>(`${BASE}/settings/exclusions/${id}`); }

  drafts(listId: string) {
    return this.http.get<DraftPage>(`${BASE}/lead-lists/${listId}/drafts`, { params: { limit: 500 } });
  }
  createDrafts(listId: string, language: Language, instructions: string) {
    return this.http.post<DraftBatch>(`${BASE}/lead-lists/${listId}/drafts`, { language, instructions });
  }
  editDraft(id: string, b: { version: number; subject: string; body: string; to_email?: string }) {
    return this.http.patch<Draft>(`${BASE}/drafts/${id}`, b);
  }
  regenerateDraft(id: string, language: Language, instructions: string) {
    return this.http.post<Draft>(`${BASE}/drafts/${id}/regenerate`, { language, instructions });
  }
  reviewDraft(id: string, version: number, decision: 'approved' | 'rejected') {
    return this.http.post<Draft>(`${BASE}/drafts/${id}/review`, { version, decision });
  }

  previewDraft(id: string) { return this.http.get<{ html: string }>(`${BASE}/drafts/${id}/preview`); }
  testDraft(id: string, version: number) {
    return this.http.post<{ to_email: string }>(`${BASE}/drafts/${id}/test-send`, { version });
  }
  sendDraft(id: string, version: number) { return this.http.post<Draft>(`${BASE}/drafts/${id}/send`, { version }); }
  cancelSend(id: string) { return this.http.post<Draft>(`${BASE}/drafts/${id}/cancel-send`, {}); }
  sendApproved(listId: string) {
    return this.http.post<{ queued: number; refused: number }>(`${BASE}/lead-lists/${listId}/send-approved`, {});
  }

  campaigns() { return this.http.get<Campaign[]>(`${BASE}/campaigns`); }
  campaign(id: string) { return this.http.get<CampaignDetail>(`${BASE}/campaigns/${id}`); }
  launchCampaign(b: CampaignIn) { return this.http.post<CampaignDetail>(`${BASE}/campaigns`, b); }
  setCampaignStatus(id: string, status: 'active' | 'paused' | 'stopped') {
    return this.http.post<CampaignDetail>(`${BASE}/campaigns/${id}/status`, { status });
  }
  stopEnrollment(id: string, enrollment: string) {
    return this.http.post<CampaignDetail>(`${BASE}/campaigns/${id}/enrollments/${enrollment}/stop`, {});
  }

  replies(f: { todo?: boolean; planned?: boolean; category?: ReplyCategory; limit: number; offset: number }) {
    let params = new HttpParams().set('limit', f.limit).set('offset', f.offset);
    if (f.todo) params = params.set('todo', true);
    if (f.planned) params = params.set('planned', true);
    if (f.category) params = params.set('category', f.category);
    return this.http.get<ReplyPage>(`${BASE}/replies`, { params });
  }
  checkReplies() { return this.http.post<{ new: number }>(`${BASE}/replies/check`, {}); }
  editReply(id: string, b: { category?: ReplyCategory; handled?: boolean }) { return this.http.patch<Reply>(`${BASE}/replies/${id}`, b); }

  askAgent(id: string) { return this.http.post<Reply>(`${BASE}/replies/${id}/decision`, {}); }
  takeStep(id: string, action: NextStep | 'dismiss', date: string | null) {
    return this.http.post<Reply>(`${BASE}/replies/${id}/next-step`, { action, date });
  }
  suggestAnswer(id: string) { return this.http.post<Reply>(`${BASE}/replies/${id}/suggestion`, {}); }
  sendAnswer(id: string, body: string) { return this.http.post<Reply>(`${BASE}/replies/${id}/answer`, { body }); }

  opportunities() { return this.http.get<Opportunity[]>(`${BASE}/opportunities`); }
  opportunity(id: string) { return this.http.get<OpportunityDetail>(`${BASE}/opportunities/${id}`); }
  retryOpportunity(id: string) { return this.http.post<OpportunityDetail>(`${BASE}/opportunities/${id}/retry`, {}); }

  exportCsv(listId: string, status?: string) {
    let params = new HttpParams();
    if (status) params = params.set('status', status);
    return this.http.get(`${BASE}/lead-lists/${listId}/export.csv`, { params, responseType: 'blob' });
  }
}
