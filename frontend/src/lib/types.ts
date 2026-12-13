export interface UserProfile {
  id: number;
  email: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface PlaybookGenerateRequest {
  prompt: string;
  handoff_number?: string;
  activate?: boolean;
}

export interface Playbook {
  id: number;
  slug: string;
  name: string;
  industry: string;
  business_name: string;
  greeting: string;
  system_prompt: string;
  faq_json: string;
  avg_ticket_value: number;
  currency: string;
  open_hour: number;
  close_hour: number;
  slot_minutes: number;
  voice_name: string;
  language_code: string;
  handoff_number: string;
  allow_human_handoff: boolean;
  is_active: boolean;
  created_at: string;
}

export interface PlaybookPatch {
  business_name?: string;
  greeting?: string;
  system_prompt?: string;
  faq_json?: string;
  avg_ticket_value?: number;
  currency?: string;
  open_hour?: number;
  close_hour?: number;
  slot_minutes?: number;
  voice_name?: string;
  language_code?: string;
  handoff_number?: string;
  allow_human_handoff?: boolean;
}

export interface PlaybookCreate {
  slug: string;
  name: string;
  industry: string;
  business_name: string;
  greeting: string;
  system_prompt: string;
  faq_json: string;
  avg_ticket_value: number;
  currency: string;
  open_hour: number;
  close_hour: number;
  slot_minutes: number;
  voice_name: string;
  language_code: string;
  handoff_number: string;
  allow_human_handoff: boolean;
  activate?: boolean;
}

export interface RuntimeStatus {
  environment: string;
  public_base_url: string;
  flow_url: string;
  webhooks_url: string;
  ws_media_url: string;
  teler_from_number: string;
  teler_api_configured: boolean;
  teler_from_configured: boolean;
  webhook_secret_configured: boolean;
  gemini_configured: boolean;
  handoff_env_configured: boolean;
  ops_auth_required: boolean;
  ready_for_calls: boolean;
}

export interface VoiceOption {
  voice_name: string;
  tone: string;
  description: string;
}

export interface Appointment {
  id: number;
  playbook_slug: string;
  caller_name: string;
  caller_phone: string;
  service_type: string;
  slot_start: string;
  status: "booked" | "rescheduled" | "cancelled" | "completed";
  notes: string;
  call_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface Lead {
  id: number;
  playbook_slug: string;
  name: string;
  phone: string;
  source: "missed_call" | "after_hours" | "web_form";
  status: "pending" | "calling" | "recovered" | "handoff" | "lost";
  notes: string;
  last_call_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface CallRecord {
  id: string;
  direction: "inbound" | "outbound";
  from_number: string;
  to_number: string;
  playbook_slug: string;
  lead_id: number | null;
  status: string;
  outcome: string;
  recording_url: string;
  started_at: string;
  ended_at: string | null;
  duration_seconds: number;
}

export interface CallEvent {
  id: number;
  call_id: string;
  event_type: string;
  payload_json: string;
  created_at: string;
}

export interface CallDetail {
  call: CallRecord;
  events: CallEvent[];
}

export interface WebhookReceipt {
  event_id: string;
  event_type: string;
  signature_valid: boolean;
  received_at: string;
}

export interface RoiSummary {
  active_playbook_slug: string;
  active_playbook_name: string;
  business_name: string;
  currency: string;
  avg_ticket_value: number;
  total_calls: number;
  active_calls: number;
  appointments_booked: number;
  appointments_rescheduled: number;
  appointments_cancelled: number;
  missed_leads_total: number;
  leads_recovered: number;
  recovery_rate_pct: number;
  estimated_recovered_revenue: number;
}


export type TaskKind = "booking" | "inform" | "direct_call" | "follow_up";
export type TaskStatus = "pending" | "in_progress" | "done";
export type TaskSource = "ai_tool" | "transcript_intent" | "operator";

export interface ActionTask {
  id: number;
  playbook_slug: string;
  call_id: string | null;
  kind: TaskKind;
  title: string;
  detail: string;
  target_person: string;
  caller_name: string;
  caller_phone: string;
  status: TaskStatus;
  source: TaskSource;
  created_at: string;
  updated_at: string;
}

export type ActionTaskCreate = Pick<ActionTask, "title"> &
  Partial<Omit<ActionTask, "id" | "title" | "status" | "created_at" | "updated_at">>;
export type ActionTaskUpdate = Partial<Pick<ActionTask, "title" | "detail" | "status" | "target_person">>;

export interface CallLeg {
  id: string;
  direction: string | null;
  role: string | null;
  state: string | null;
  parent_leg_id: string | null;
  answered_at: string | null;
  ended_at: string | null;
}

export interface StreamLevels {
  caller_rms: number;
  agent_rms: number;
}
