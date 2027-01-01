export type PermissionAction = "view_all" | "view" | "edit" | "delete";

export interface PermissionFlags {
  view_all: boolean;
  view: boolean;
  edit: boolean;
  delete: boolean;
}

export type PermissionMap = Record<string, PermissionFlags>;

export interface UserMe {
  id: string;
  name: string;
  email: string;
  role_id: string;
  role_name: string;
  branch_id: string | null;
  employee_id: string | null;
  status: string;
  permissions: PermissionMap;
  modules: string[];
  has_avatar?: boolean;
}

export interface AccountEmployee {
  employee_code: string;
  full_name: string;
  phone: string | null;
  email: string | null;
  department: string | null;
  designation: string | null;
  branch: string | null;
  joining_date: string | null;
  date_of_birth: string | null;
  gender: string | null;
  address: string | null;
  total_experience_years: number | null;
  real_estate_experience_years: number | null;
  basic_salary: number;
  status: string;
}

export interface AccountInfo {
  id: string;
  name: string;
  email: string;
  job_id: string | null;
  role_name: string;
  status: string;
  branch: string | null;
  last_login_at: string | null;
  created_at: string;
  has_avatar: boolean;
  employee: AccountEmployee | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface Branch {
  id: string;
  name: string;
  code: string;
  address: string | null;
  phone: string | null;
  email: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface Department {
  id: string;
  name: string;
  code: string;
  is_active: boolean;
  created_at: string;
}

export interface Designation {
  id: string;
  name: string;
  code: string;
  department_id: string | null;
  is_active: boolean;
  created_at: string;
}

export interface Employee {
  id: string;
  employee_code: string;
  full_name: string;
  department_id: string | null;
  designation_id: string | null;
  branch_id: string | null;
  phone: string | null;
  email: string | null;
  joining_date: string | null;
  date_of_birth: string | null;
  gender: string | null;
  address: string | null;
  basic_salary: number;
  total_experience_years: number | null;
  real_estate_experience_years: number | null;
  sales_targets: { year: number; target_amount: number; collection_amount: number }[];
  status: string;
  created_at: string;
}

export type ChainLevel = "admin" | "gl" | "co" | "tl" | "employee";

/** One person: the employee record, the sales chain and the sign-in account. */
export interface Person extends Employee {
  job_id: string;
  name: string;
  level: ChainLevel;
  level_label: string;
  gl_employee_id: string | null;
  co_employee_id: string | null;
  tl_employee_id: string | null;
  gl_name: string | null;
  co_name: string | null;
  tl_name: string | null;
  user_id: string | null;
  role_id: string | null;
  role_name: string | null;
  last_login_at: string | null;
}

/** A G.L, C.O or T.L, for the chain dropdowns. */
export interface ChainPerson {
  id: string;
  name: string;
  job_id: string;
  level: ChainLevel;
  gl_employee_id: string | null;
  co_employee_id: string | null;
  tl_employee_id: string | null;
}

export interface User {
  id: string;
  name: string;
  email: string;
  role_id: string;
  branch_id: string | null;
  employee_id: string | null;
  job_id: string | null;
  status: string;
  last_login_at: string | null;
  created_at: string;
}

export interface Role {
  id: string;
  name: string;
  slug: string;
  description: string | null;
  is_system: boolean;
  created_at: string;
}

export interface UserOption {
  id: string;
  name: string;
  email: string;
}

export interface PermissionGroup {
  id: string;
  code: string;
  name: string;
  module: string;
  sort_order: number;
}

export interface PermissionRow {
  group_id: string;
  view_all: boolean;
  view: boolean;
  edit: boolean;
  delete: boolean;
}

export interface PermissionMatrix {
  role_id: string;
  role_name: string;
  groups: PermissionGroup[];
  permissions: PermissionRow[];
}

export interface ApprovalStep {
  id: string;
  layer: number;
  name: string | null;
  approver_user_id: string | null;
  approver_role_id: string | null;
}

export interface ApprovalWorkflow {
  id: string;
  name: string;
  document_type: string;
  description: string | null;
  is_active: boolean;
  steps: ApprovalStep[];
  created_at: string;
}

export interface AppModule {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_enabled: boolean;
  sort_order: number;
}

export interface FinancialYear {
  id: string;
  name: string;
  start_date: string;
  end_date: string;
  is_current: boolean;
  is_closed: boolean;
  created_at: string;
}

export interface SmsTemplate {
  id: string;
  name: string;
  trigger_key: string;
  body: string;
  is_active: boolean;
  created_at: string;
}

export interface PrintTemplate {
  id: string;
  name: string;
  document_type: string;
  header: string | null;
  footer: string | null;
  terms: string | null;
  signature: string | null;
  is_default: boolean;
  created_at: string;
}

export interface IntegrationCredential {
  id: string;
  provider: "sms" | "facebook" | "email";
  key_name: string;
  masked_hint: string;
  is_active: boolean;
  updated_at: string;
}

export interface NotificationItem {
  id: string;
  title: string;
  message: string;
  notification_type: string;
  entity_type: string | null;
  entity_id: string | null;
  is_read: boolean;
  created_at: string;
}

export interface AuditLog {
  id: string;
  user_id: string | null;
  user_name: string | null;
  action: string;
  entity_type: string;
  entity_id: string | null;
  old_values: Record<string, unknown> | null;
  new_values: Record<string, unknown> | null;
  ip_address: string | null;
  created_at: string;
}

export interface ImportJob {
  id: string;
  import_type: string;
  filename: string;
  status: string;
  total_rows: number;
  success_rows: number;
  failed_rows: number;
  created_by: string | null;
  created_at: string;
  completed_at: string | null;
  errors: { id: string; row_number: number; error_message: string }[];
}

export interface Setting {
  id: string;
  key: string;
  value: unknown;
  group_name: string;
  description: string | null;
  updated_at: string;
}
export interface DocumentSequence {
  key: string;
  prefix: string;
  padding: number;
  next_number: number;
  reset_period: string;
  description: string | null;
}

// --------------------------------------------------------------------------- //
// CRM
// --------------------------------------------------------------------------- //
export interface CrmLookup {
  id: string;
  name: string;
  description: string | null;
  is_active: boolean;
  sort_order: number;
  probability?: number | null;
  mapped_stage_id?: string | null;
  mapped_stage_name?: string | null;
  source_id?: string | null;
  source_name?: string | null;
  facebook_form_id?: string | null;
  leader_user_id?: string | null;
  leader_name?: string | null;
  member_ids?: string[];
  member_names?: string[];
  min_amount?: number | null;
  max_amount?: number | null;
  created_at?: string;
}

export interface CrmLookupOption {
  id: string;
  name: string;
  probability?: number;
  mapped_stage_id?: string | null;
  source_id?: string | null;
  facebook_form_id?: string | null;
}

export type CrmLookups = Record<string, CrmLookupOption[]>;

export interface CrmAssignableUser {
  id: string;
  name: string;
  email: string;
  role_id: string | null;
  role_name: string | null;
  role_slug?: string | null;
  team_id: string | null;
  team_name: string | null;
  job_id?: string | null;
  phone?: string | null;
}

export interface CrmScope {
  scope: "all" | "team" | "own";
  label: string;
  team_ids: string[];
  /** G.L / C.O / T.L and View All users may assign, transfer and shuffle leads. */
  can_reassign?: boolean;
}

export interface CrmConfigRow {
  id: string;
  name: string;
  description?: string | null;
  is_active: boolean;
  sort_order: number;
  probability?: number | null;
  funnel_order?: number | null;
  mapped_stage_id?: string | null;
  mapped_stage_name?: string | null;
  source_id?: string | null;
  source_name?: string | null;
  facebook_form_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  min_amount?: number | null;
  max_amount?: number | null;
  created_at?: string | null;
}

export interface CrmTeam extends CrmConfigRow {
  leader_user_id: string | null;
  leader_name: string | null;
  member_ids: string[];
  member_names: string[];
  warnings?: string[];
}

export interface CrmLead {
  id: string;
  lead_code: string;
  lead_date: string | null;
  name: string;
  mobile: string;
  secondary_phone: string | null;
  email: string | null;
  address: string | null;
  organization: string | null;
  designation: string | null;
  profession_id: string | null;
  profession_name?: string | null;
  birth_date: string | null;
  anniversary_date: string | null;
  lead_source_id: string | null;
  source_name?: string | null;
  campaign_id: string | null;
  campaign_name?: string | null;
  lead_category_id: string | null;
  category_name?: string | null;
  area_id: string | null;
  area_name?: string | null;
  project_id: string | null;
  project_name?: string | null;
  assigned_sr_id: string | null;
  assigned_cr_id: string | null;
  assigned_sr_name: string | null;
  assigned_sr_job_id?: string | null;
  assigned_sr_phone?: string | null;
  assigned_cr_name: string | null;
  assigned_cr_job_id?: string | null;
  assigned_cr_phone?: string | null;
  team_id: string | null;
  team_name: string | null;
  stage_id: string | null;
  stage_name: string | null;
  stage_probability: number | null;
  status: string;
  is_deleted: boolean;
  junk_reason: string | null;
  junked_at?: string | null;
  junked_by_name?: string | null;
  converted_at: string | null;
  sold_at: string | null;
  sold_date?: string | null;
  sold_amount: number | null;
  sold_by_name?: string | null;
  last_activity_at: string | null;
  next_activity_at: string | null;
  next_activity_type: string | null;
  next_assignee_id: string | null;
  next_activity_note: string | null;
  created_by: string | null;
  created_by_name: string | null;
  created_at: string | null;
  updated_at: string | null;
  duplicate_warning?: string;
  duplicates?: CrmDuplicateInfo;
}

export interface CrmAssigneeLeadSummary {
  id: string;
  lead_code: string;
  name: string;
  mobile: string;
  stage_id: string | null;
  stage_name: string | null;
  status: string;
  next_activity_at: string | null;
}

export interface CrmLeadsPage extends Page<CrmLead> {
  assignee_leads?: Record<string, CrmAssigneeLeadSummary[]>;
}

export interface CrmDuplicateInfo {
  duplicate: boolean;
  count: number;
  visible_matches: { id: string; lead_code: string; name: string }[];
  hidden_count: number;
}

export interface CrmActivity {
  id: string;
  communication_status_id: string | null;
  communication_status_name: string | null;
  activity_type: string;
  comment: string;
  sales_possibility: number | null;
  property_project_id: string | null;
  property_project_name?: string | null;
  property_type: string | null;
  property_description: string | null;
  listed_price: number | null;
  offered_price: number | null;
  pricing_notes: string | null;
  next_activity_type: string | null;
  next_activity_at: string | null;
  next_assignee_id: string | null;
  next_assignee_name: string | null;
  next_note: string | null;
  fulfilled_due_at?: string | null;
  visit_id?: string | null;
  created_by: string | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CrmStageJourney {
  id: string;
  from_stage_id: string | null;
  from_stage_name: string | null;
  to_stage_id: string | null;
  to_stage_name: string | null;
  changed_by: string | null;
  changed_by_name: string | null;
  reason: string;
  note: string | null;
  created_at: string;
}

export interface CrmVisit {
  id: string;
  lead_id: string;
  lead_code: string | null;
  lead_name: string | null;
  lead_mobile: string | null;
  lead_status?: string | null;
  visit_type?: "visit" | "task";
  task_type_id?: string | null;
  task_type_name?: string | null;
  visit_place_id: string | null;
  visit_place_name: string | null;
  visit_date: string;
  visit_time: string | null;
  assigned_user_id: string | null;
  assigned_user_name: string | null;
  visit_status_id: string | null;
  visit_status_name: string | null;
  /** Backend-derived status: Scheduled, Visited, Cancelled or Missed. */
  status?: "Scheduled" | "Visited" | "Cancelled" | "Missed";
  is_missed?: boolean;
  note: string | null;
  outcome: string | null;
  cancel_reason?: string | null;
  completed_at: string | null;
  created_at: string;
}

export interface CrmVisitCalendarDay {
  date: string;
  scheduled: number;
  visited: number;
  missed: number;
  cancelled: number;
  total: number;
}

export interface CrmRequirement {
  id: string;
  price_range_id: string | null;
  price_range_name: string | null;
  requirement_type_id: string | null;
  requirement_type_name: string | null;
  size: string | null;
  area_id: string | null;
  area_name?: string | null;
  property_type: string | null;
  project_id?: string | null;
  project_name?: string | null;
  pricing_notes?: string | null;
  description: string | null;
  created_by_name?: string | null;
  created_at: string;
}

export interface CrmNote {
  id: string;
  note: string;
  created_by: string | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CrmAssignment {
  id: string;
  from_user_id: string | null;
  from_user_name: string | null;
  to_user_id: string | null;
  to_user_name: string | null;
  assignment_type: string;
  assignment_role?: string;
  note: string | null;
  created_by_name: string | null;
  created_at: string;
}

export interface CrmTransferRow extends CrmAssignment {
  lead_id: string;
  lead_code: string | null;
  lead_name: string | null;
}

export type CrmMeetingType = "indoor" | "outdoor" | "team" | "mg" | "fair";
export type CrmMeetingStatus = "in_progress" | "done" | "cancelled";

/** A meeting synced from the Sunset Call Dashboard. */
export interface CrmMeeting {
  id: string;
  external_id: string;
  meeting_date: string;
  start_time: string | null;
  end_time: string | null;
  duration_min: number;
  user_id: string | null;
  employee_name: string | null;
  job_id: string;
  type: CrmMeetingType;
  title: string | null;
  status: CrmMeetingStatus;
  cancel_reason: string | null;
  purpose: string | null;
  lead_id: string | null;
  lead_code: string | null;
  lead_name: string | null;
  customer_name: string | null;
  customer_mobile: string | null;
  customer_stage: string | null;
  clients: number;
  guests: number;
  extra_clients: number;
  extra_guests: number;
  campaign_id: string | null;
  campaign_name: string | null;
  note: string | null;
  updated_at: string;
}

export interface CrmMeetingSummary {
  total: number;
  in_progress: number;
  done: number;
  cancelled: number;
  duration_min: number;
  clients: number;
  guests: number;
}

/** Pull from the Call Dashboard API (GET /crm/meetings/fetch-status). */
export interface CrmMeetingFetchStatus {
  configured: boolean;
  source: string | null;
  interval_minutes: number;
  status: "ok" | "error" | "not_configured" | "running" | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  error: string | null;
  result: {
    received: number;
    created: number;
    updated: number;
    skipped: number;
    leads_created?: number;
    leads_updated?: number;
    error_count?: number;
  } | null;
}

/** GET /crm/analytics */
export interface CrmAnalyticsKpis {
  new_leads: number;
  junk: number;
  sold: number;
  sales_value: number;
  conversion_pct: number | null;
  avg_days_to_sale: number | null;
  median_response_hours: number | null;
  touched_pct: number | null;
  calls: number;
  connect_pct: number | null;
  visits_done: number;
}

export interface CrmAnalyticsCount {
  label: string;
  value: number;
}

export interface CrmAnalyticsPerson {
  user_id: string;
  name: string;
  leads: number;
  sold: number;
  sales_value: number;
  calls: number;
  visits: number;
  meetings: number;
  conversion_pct: number | null;
  connect_pct: number | null;
  median_response_hours: number | null;
}

export interface CrmAnalytics {
  range: { from: string; to: string; days: number };
  previous: { from: string; to: string };
  scope: { code: string; label: string };
  teams: { id: string; name: string }[];
  kpis: CrmAnalyticsKpis;
  previous_kpis: CrmAnalyticsKpis;
  trend: { unit: "day" | "week" | "month"; labels: string[]; leads: number[]; sold: number[]; sales_value: number[]; calls: number[] };
  sources: {
    source: string;
    leads: number;
    junk: number;
    sold: number;
    value: number;
    conversion_pct: number | null;
    junk_pct: number | null;
    share_pct: number | null;
  }[];
  pipeline: {
    open: number;
    weighted: number;
    overdue: number;
    stale: number;
    stage_mix: (CrmAnalyticsCount & { probability: number })[];
    age: CrmAnalyticsCount[];
    idle: CrmAnalyticsCount[];
    stage_moves: CrmAnalyticsCount[];
  };
  people: CrmAnalyticsPerson[];
  targets: {
    year: number;
    year_elapsed_pct: number | null;
    rows: { user_id: string; name: string; target: number; achieved: number; collection: number; achieved_pct: number | null }[];
  };
  speed: { median_hours: number | null; buckets: CrmAnalyticsCount[] };
  visit_effect: { with_visit: number; with_visit_pct: number | null; without_visit: number; without_visit_pct: number | null };
  activity: {
    heatmap: { days: string[]; counts: number[][]; connected: number[][] };
    hours: { hour: number; calls: number; connect_pct: number | null }[];
    visit_status: CrmAnalyticsCount[];
    meeting_types: CrmAnalyticsCount[];
    meeting_status: CrmAnalyticsCount[];
    leads_by_weekday: CrmAnalyticsCount[];
  };
  demand: Record<"areas" | "projects" | "categories" | "professions" | "junk_reasons", CrmAnalyticsCount[]>;
  insights: { tone: "good" | "bad" | "info"; text: string }[];
}

/** Lead exchanges and dials from the Call Dashboard (GET /crm/sales-activity). */
export interface CrmSalesActivity {
  id: string;
  kind: "exchange" | "dial" | "junk";
  external_id: string;
  happened_at: string | null;
  lead_id: string | null;
  lead_code: string | null;
  customer_name: string | null;
  customer_mobile: string | null;
  user_id: string | null;
  job_id: string | null;
  employee_name: string | null;
  from_user_id: string | null;
  from_job_id: string | null;
  from_name: string | null;
  by_user_id: string | null;
  by_job_id: string | null;
  by_name: string | null;
  duration_sec: number | null;
  result: string | null;
  connected: boolean | null;
  note: string | null;
}

export interface CrmSalesActivityPage extends Page<CrmSalesActivity> {
  summary: { total: number; connected: number; not_connected: number };
}

type SalesActivityCounts = { received: number; created: number; updated: number; skipped: number; error_count: number };

export interface CrmSalesActivityFetchStatus {
  configured: boolean;
  source: string | null;
  interval_minutes: number;
  status: "ok" | "error" | "not_configured" | "running" | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  error: string | null;
  result: { exchange?: SalesActivityCounts; dial?: SalesActivityCounts; junk?: SalesActivityCounts } | null;
}

export interface CrmMeetingsPage extends Page<CrmMeeting> {
  can_delete: boolean;
  summary: CrmMeetingSummary;
}

export interface CrmQueueCounts {
  due_today: number;
  overdue: number;
  upcoming: number;
  completed: number;
  untouched: number;
}

export interface CrmCompletedItem {
  id: string;
  lead_id: string;
  lead_code: string;
  name: string;
  mobile: string;
  stage_name: string | null;
  communication_status_name: string | null;
  activity_type: string;
  comment: string;
  done_by_name: string | null;
  done_at: string;
  fulfilled_due_at: string | null;
  next_activity_at: string | null;
  next_activity_type: string | null;
}

export interface CrmCallLog {
  id: string;
  lead_id: string | null;
  user_id: string | null;
  user_name: string | null;
  phone: string | null;
  call_type: string;
  duration_seconds: number;
  connected: boolean;
  call_time: string;
  notes: string | null;
  source: string;
}

export interface CrmMessage {
  id: string;
  channel: string;
  recipient: string;
  body: string;
  status: string;
  created_at: string;
  sent_at?: string | null;
}

export interface CrmLeadDetail extends CrmLead {
  stage_journey: CrmStageJourney[];
  activities: CrmActivity[];
  visits: CrmVisit[];
  requirements: CrmRequirement[];
  notes: CrmNote[];
  assignments: CrmAssignment[];
  call_logs: CrmCallLog[];
  messages: CrmMessage[];
  customer_id: string | null;
}

export interface CrmCustomer {
  id: string;
  customer_code?: string | null;
  name: string;
  mobile: string;
  email: string | null;
  address: string | null;
  profession_id: string | null;
  profession_name: string | null;
  source_lead_id: string | null;
  converted_at: string;
  converted_by: string | null;
  converted_by_name: string | null;
  created_at: string;
}

export interface CrmCustomerDetail extends CrmCustomer {
  same_mobile_count: number;
  activity_count: number;
  visit_count: number;
  source_lead: {
    id: string;
    lead_code: string;
    name: string;
    mobile: string;
    status: string;
    stage_name: string | null;
    source_name: string | null;
    project_name: string | null;
    assigned_sr_name: string | null;
    assigned_cr_name: string | null;
    lead_date: string | null;
    sold_at: string | null;
    sold_date: string | null;
    sold_amount: number | null;
    is_deleted: boolean;
  } | null;
  stage_journey: {
    id: string;
    from_stage_name: string | null;
    to_stage_name: string | null;
    changed_by_name: string | null;
    reason: string;
    note: string | null;
    created_at: string;
  }[];
}

export interface CrmFbLead {
  id: string;
  name: string;
  mobile: string | null;
  email: string | null;
  project_id: string | null;
  campaign_id: string | null;
  campaign_name: string | null;
  form_id: string | null;
  remarks: string | null;
  received_at: string;
  duplicate_flag: boolean;
  assigned_user_id: string | null;
  assigned_user_name: string | null;
  converted: boolean;
  converted_lead_id: string | null;
}

export interface CrmSmsLog {
  id: string;
  lead_id: string | null;
  lead_name: string | null;
  recipient: string;
  body: string;
  status: string;
  created_at: string;
}

export interface CrmAttachment {
  id: string;
  entity_type: string;
  entity_id: string;
  filename: string;
  mime_type: string;
  size_bytes: number;
  uploaded_by: string | null;
  created_at: string;
}

export interface CrmTodoCounts {
  today: number;
  missed: number;
  next: number;
}

export interface CrmCalendarDay {
  date: string;
  follow_up: number;
  call: number;
  visit: number;
  total: number;
}

export interface CrmFunnelStep {
  stage: string;
  reached: number;
  step_pct: number | null;
  overall_pct: number | null;
}

export interface CrmDashboard {
  range: { from: string; to: string };
  today: string;
  scope: { code: "all" | "team" | "own"; label: string };
  totals: { total: number; junk: number; sold: number; converted: number };
  stage_cards: { stage_id: string; name: string; probability: number; count: number }[];
  todos: {
    follow_up: CrmTodoCounts;
    call: CrmTodoCounts;
    visit: CrmTodoCounts;
    untouched: number;
  };
  sources: { name: string; count: number }[];
  categories: { name: string; count: number }[];
  funnel: {
    stages: CrmFunnelStep[];
    outside: { stage: string; current: number }[];
    never_in_funnel: number;
  };
  calendar: { month: string; days: CrmCalendarDay[] };
  top_performers: {
    user_id: string;
    name: string;
    leads: number;
    sold: number;
    converted: number;
    activities: number;
  }[];
}

export type CrmReportColumnType = "text" | "number" | "percent" | "money" | "date" | "datetime" | "lead";

export interface CrmReportColumn {
  key: string;
  label: string;
  type: CrmReportColumnType;
  sortable: boolean;
}

export type CrmReportRow = Record<string, string | number | null | undefined>;

export interface CrmReport {
  slug: string;
  title: string;
  description?: string;
  columns: CrmReportColumn[];
  rows: CrmReportRow[];
  totals: CrmReportRow | null;
  total: number;
  page: number;
  page_size: number;
  sort?: string;
  order?: "asc" | "desc";
  summary: Record<string, string | number | null>;
  limits_note?: string | null;
  scope: "all" | "team" | "own";
  scope_label: string;
  date_from?: string | null;
  date_to?: string | null;
  include_junk?: boolean;
  chart?: { label: string; value: number }[];
  outside?: { stage: string; current: number }[];
}

export interface CrmReportIndexItem {
  slug: string;
  title: string;
  description: string;
}

export type CrmWorkloadBand = "green" | "amber" | "red";

export interface CrmWorkloadThresholds {
  amber: number;
  red: number;
}

export interface CrmWorkloadUser {
  user_id: string;
  name: string;
  team_id: string | null;
  team_name: string | null;
  open_leads: number;
  upcoming: number;
  overdue: number;
  due_today: number;
  untouched: number;
  visits_upcoming: number;
  load: number;
  load_score: number;
  band: CrmWorkloadBand;
  leads_90d: number;
  won_90d: number;
  conversion_rate: number | null;
  expected_rate: number | null;
  vs_expected: number | null;
  follow_ups_due_30d: number;
  follow_up_on_time: number;
  on_time_rate: number | null;
}

export interface CrmWorkload {
  generated_at: string;
  upcoming_days: number;
  thresholds: CrmWorkloadThresholds;
  scope: { code: "all" | "team" | "own"; label: string };
  can_rebalance: boolean;
  summary: {
    people: number;
    red: number;
    amber: number;
    green: number;
    upcoming: number;
    overdue: number;
    untouched: number;
  };
  users: CrmWorkloadUser[];
}

export interface CrmPatternGroup {
  name: string;
  total: number;
  won: number;
  conversion_rate: number | null;
  avg_days_to_convert: number | null;
}

export interface CrmLeadPatterns {
  range: { from: string; to: string };
  scope: { code: "all" | "team" | "own"; label: string };
  totals: {
    leads: number;
    won: number;
    conversion_rate: number | null;
  };
  by_source: CrmPatternGroup[];
  by_category: CrmPatternGroup[];
  by_area: CrmPatternGroup[];
  aging: { label: string; count: number }[];
  untouched: number;
  touches: { won: number | null; open: number | null };
}

export interface CrmRebalanceMove {
  lead_id: string;
  lead_code: string;
  name: string;
  from_user_id: string;
  from_name: string;
  to_user_id: string;
  to_name: string;
  next_activity_at: string | null;
  last_activity_at: string | null;
  reason: string;
}

export interface CrmRebalancePeopleCount {
  user_id: string;
  name: string;
  count: number;
}

export interface CrmRebalancePreview {
  dry_run: true;
  candidates: number;
  moved: number;
  moves: CrmRebalanceMove[];
  truncated: boolean;
  by_source: CrmRebalancePeopleCount[];
  by_target: CrmRebalancePeopleCount[];
  message: string;
}

export interface CrmRebalanceResult {
  applied: number;
  skipped: number;
  message: string;
}

export interface CrmRebalancePayload {
  user_ids?: string[];
  role?: "sr" | "cr";
  team_id?: string | null;
  include_upcoming?: boolean;
  max_per_user?: number | null;
}
