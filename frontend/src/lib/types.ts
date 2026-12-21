export type Role = 'administrator' | 'interviewer' | 'reviewer' | 'principal'

export interface User {
  id: string
  email: string
  full_name: string
  role: Role
  is_active: boolean
  created_at?: string
}

export interface PageMeta {
  total: number
  skip: number
  limit: number
  has_more: boolean
}

export interface Page<T> {
  items: T[]
  meta: PageMeta
}

export interface Candidate {
  id: string
  reference_number: string
  name: string
  application_reference: string | null
  grade: string | null
  interview_datetime: string | null
  assigned_interviewer_id: string | null
  metadata_json: Record<string, unknown>
  created_at: string
  updated_at: string
}

export interface CandidateInput {
  name: string
  application_reference?: string | null
  grade?: string | null
  interview_datetime?: string | null
  assigned_interviewer_id?: string | null
}

export type InterviewStatus =
  | 'draft'
  | 'recording'
  | 'uploading'
  | 'uploaded'
  | 'queued'
  | 'transcribing'
  | 'transcript_ready'
  | 'summarizing'
  | 'form_draft_ready'
  | 'needs_review'
  | 'submitted'
  | 'principal_review'
  | 'correction_requested'
  | 'reviewed'
  | 'finalized'
  | 'failed'
  | 'cancelled'

export interface Interview {
  id: string
  candidate_id: string
  interviewer_id: string
  status: InterviewStatus
  template_version_id: string | null
  submitted_at: string | null
  finalized_at: string | null
  created_at: string
  updated_at: string
  candidate_reference: string | null
  candidate_name: string | null
  candidate_grade: string | null
  consent_status: 'confirmed' | 'withdrawn' | null
}

export interface InterviewStats {
  total: number
  by_status: Partial<Record<InterviewStatus, number>>
}

export interface InterviewAnalytics {
  total_interviews: number
  total_candidates: number
  by_status: Partial<Record<InterviewStatus, number>>
  by_grade: Array<{ grade: string; count: number }>
  daily_activity: Array<{ date: string; interviews: number }>
  review_actions: Record<string, number>
  interviewer_performance: Array<{
    interviewer_id: string
    name: string
    total_interviews: number
    submitted: number
    corrections_requested: number
    finalized: number
  }>
  scope: 'system' | 'review_queue' | 'assigned'
}

export interface Recording {
  id: string
  interview_id: string
  original_filename: string
  mime_type: string
  size_bytes: number
  sha256: string
  duration_seconds: number | null
  created_at: string
}

export interface UnarchivedInterview {
  interview_id: string
  candidate_name: string
  candidate_reference: string
  finalized_at: string | null
}

export interface StorageHealth {
  provider: string
  connection: 'connected' | 'degraded' | 'error'
  connection_error: string | null
  recordings: number
  pdfs: number
  pending_archives: number
  checked_objects: number
  missing_count: number
  missing_assets: Array<{ id: string; kind: 'recording' | 'pdf'; filename: string }>
  failed_archivals: number
  checked_limit: number
}

export interface StorageAsset {
  id: string
  kind: 'recording' | 'pdf'
  interview_id: string
  candidate_reference: string
  candidate_name: string
  filename: string
  mime_type: string
  size_bytes: number
  created_at: string
  version_number: number | null
}

export interface ProcessingJob {
  id: string
  type: string
  status: string
  attempts: number
  error: string | null
}

export interface ProcessingStatus {
  interview_status: InterviewStatus
  jobs: ProcessingJob[]
}

export interface TranscriptSegment {
  id: string
  sequence: number
  start_seconds: number
  end_seconds: number
  text: string
  speaker_label: string | null
  confidence: number | null
  is_human_edited: boolean
}

export interface Transcript {
  id: string
  interview_id: string
  original_text: string
  language: string | null
  provider: string
  model_name: string
  model_version: string | null
  processing_seconds: number | null
  created_at: string
  /**
   * Set when an automatic check suggests the recognition may have failed -- today, the
   * Whisper repetition loop. null means nothing was detected, NOT that the transcript
   * is correct.
   */
  quality_warning: string | null
  segments: TranscriptSegment[]
}

export interface SummaryEvidence {
  segment_sequence: number | null
  start_seconds: number | null
  end_seconds: number | null
  quote: string | null
}

export interface StructuredSummary {
  interview_overview: string | null
  parent_guardian_statements: string[]
  student_statements: string[]
  educational_background: string[]
  interests_and_activities: string[]
  school_expectations: string[]
  interviewer_documented_observations: string[]
  important_topics: string[]
  follow_up_questions: string[]
  unclear_or_missing_information: string[]
  evidence: SummaryEvidence[]
  additional_conversation?: AdditionalConversationItem[]
}

export interface AdditionalConversationItem {
  question: string
  answer: string
  asked_by: 'interviewer' | 'parent' | 'other' | 'unclear'
  answered_by: 'parent' | 'interviewer' | 'other' | 'unanswered' | 'unclear'
  evidence_quotes: string[]
}

export interface Summary {
  id: string
  interview_id: string
  data: StructuredSummary
  provider: string
  model_name: string
  prompt_version: string
  created_at: string
  updated_at: string
}

export type FieldSource = 'ai_summary' | 'not_mentioned' | 'manual_required' | 'human'

export interface FormFieldValue {
  text: string
  source?: FieldSource
}

export interface FormField {
  id: string
  field_id: string
  value: FormFieldValue
  generated_value: FormFieldValue | null
  evidence: unknown[]
  review_status: 'needs_review' | 'reviewed'
  human_edited: boolean
  updated_at: string
}

export interface InterviewForm {
  id: string
  interview_id: string
  template_version_id: string
  status: string
  version_number: number
  created_at: string
  updated_at: string
  fields: FormField[]
}

export interface TemplateFieldSpec {
  id: string
  label: string
  section?: string
  type?: string
  required?: boolean
  human_review?: boolean
  source?: string
}

export interface TemplateVersion {
  id: string
  template_id: string
  template_name: string | null
  template_description: string | null
  version: string
  fields: TemplateFieldSpec[]
  is_current: boolean
}

export interface TemplateSummary {
  id: string
  name: string
  description: string | null
  active: boolean
}

export type ReviewAction = 'review' | 'request_correction' | 'finalize'

export interface ReviewEntry {
  id: string
  interview_id: string
  reviewer_id: string
  reviewer_name?: string | null
  action: ReviewAction
  remarks: string | null
  recommendation: string | null
  status_from?: string | null
  status_to?: string | null
  created_at: string
}

export interface AdminJob {
  id: string
  interview_id: string
  type: string
  status: string
  attempts: number
  max_attempts: number
  next_attempt_at: string | null
  error: string | null
}

export interface AuditEntry {
  id: string
  actor_user_id: string | null
  action: string
  resource_type: string
  resource_id: string | null
  created_at: string
}

export interface AppMeta {
  application: string
  api_version: string
  environment: string
  features: Record<string, boolean>
  external_ai: string[]
  upload: { max_bytes: number; allowed_mime_types: string[] }
}

// --- Organization, branches and invitations (multi-tenancy) ---

/** The six roles of the tenancy model. Distinct from the legacy global `Role`. */
export type OrgRole = 'super_admin' | 'school_admin' | 'principal' | 'hr_manager' | 'interviewer' | 'reviewer'

export interface SchoolSummary {
  id: string
  name: string
  is_active: boolean
}

export interface BranchSummary {
  id: string
  school_id: string
  name: string
  address: string | null
  is_active: boolean
}

export interface Organization {
  id: string
  name: string
  slug: string
  status: string
  primary_color: string | null
  secondary_color: string | null
  contact_email: string | null
  contact_phone: string | null
  recording_retention_days: number | null
  report_retention_days: number | null
  logo_storage_key: string | null
}

/** `GET /organizations/me` -- the organization plus the caller's place in it. */
export interface MyOrganization extends Organization {
  schools: SchoolSummary[]
  branches: BranchSummary[]
  role: OrgRole
  branch_scope: string | null
}

export interface OrganizationUpdate {
  name?: string
  primary_color?: string | null
  secondary_color?: string | null
  contact_email?: string | null
  contact_phone?: string | null
  recording_retention_days?: number | null
  report_retention_days?: number | null
}

export interface Invitation {
  id: string
  email: string
  role: OrgRole
  status: 'pending' | 'accepted' | 'revoked' | 'expired'
  expires_at: string
  accepted_at: string | null
}

/** The plaintext token is returned ONCE, on creation, and can never be read again. */
export interface CreatedInvitation {
  id: string
  email: string
  role: OrgRole
  expires_at: string
  token: string
}

// --- Notifications (spec section 14) ---

export type NotificationEvent =
  | 'user.invitation'
  | 'interview.assigned'
  | 'interview.scheduled'
  | 'interview.rescheduled'
  | 'interview.completed'
  | 'transcription.completed'
  | 'ai.processing_failed'
  | 'review.requested'
  | 'review.correction_requested'
  | 'review.approved'
  | 'review.rejected'
  | 'report.ready'
  | 'account.security'

export interface AppNotification {
  id: string
  event: NotificationEvent
  title: string
  /** A short line. Never transcript, summary or assessment text -- see spec section 14. */
  body: string
  resource_type: string | null
  resource_id: string | null
  status: string
  read_at: string | null
  created_at: string
}

export interface NotificationPage {
  items: AppNotification[]
  meta: { total: number; skip: number; limit: number; has_more: boolean }
  unread: number
}

export interface NotificationPreference {
  event: NotificationEvent
  channel: string
  enabled: boolean
  /** Account security cannot be switched off; render the control as locked. */
  locked: boolean
}
