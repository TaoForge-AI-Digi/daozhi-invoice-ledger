export enum InvoiceStatus {
  UPLOADED = '已上传',      // File uploaded, waiting for OCR processing
  PROCESSING = '解析中',    // OCR/LLM processing in progress
  PENDING = '待处理',       // Processing complete, no conflicts
  REVIEWING = '待审核',     // Has conflicts or missing fields, needs manual review
  CONFIRMED = '已确认',     // Manually reviewed and confirmed
  REIMBURSED = '已报销',    // Reimbursement completed
  NOT_REIMBURSED = '未报销', // Not yet reimbursed
}

export type FieldBBoxes = Record<string, [number, number, number, number]>;

export interface Invoice {
  id: number;
  file_name: string;
  file_type: string;
  invoice_number: string | null;
  issue_date: string | null;
  buyer_name: string | null;
  buyer_tax_id: string | null;
  seller_name: string | null;
  seller_tax_id: string | null;
  item_name: string | null;
  total_with_tax: number | null;
  specification: string | null;
  unit: string | null;
  quantity: number | null;
  unit_price: number | null;
  amount: number | null;
  tax_rate: string | null;
  tax_amount: number | null;
  reimbursable_amount?: number | null;
  reimbursement_note?: string | null;
  field_bboxes?: FieldBBoxes | null;
  category?: string | null;
  reimbursement_set_id?: number | null;
  reimbursement_set_name?: string | null;
  unresolved_diff_count?: number;
  status: InvoiceStatus;
  owner: string | null;
  duplicate_warning?: string | null;
  jev_score?: number | null;      // 本地 MiniCPM-OCR-Jev 一致性评分 0~1
  jev_verdict?: string | null;    // scored / error / unavailable
  ocr_engine?: string | null;     // 实际识别引擎：pdf_text_layer / minicpm_ocr_1_0(_sdk) / paddleocr
  created_at: string;
  updated_at: string;
}

export interface OcrResult {
  id: number;
  invoice_id: number;
  raw_text: string | null;
  invoice_number: string | null;
  issue_date: string | null;
  buyer_name: string | null;
  buyer_tax_id: string | null;
  seller_name: string | null;
  seller_tax_id: string | null;
  item_name: string | null;
  total_with_tax: string | null;
  specification: string | null;
  unit: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  tax_rate: string | null;
  tax_amount: string | null;
  created_at: string;
}

export interface LlmResult {
  id: number;
  invoice_id: number;
  invoice_number: string | null;
  issue_date: string | null;
  buyer_name: string | null;
  buyer_tax_id: string | null;
  seller_name: string | null;
  seller_tax_id: string | null;
  item_name: string | null;
  total_with_tax: string | null;
  specification: string | null;
  unit: string | null;
  quantity: string | null;
  unit_price: string | null;
  amount: string | null;
  tax_rate: string | null;
  tax_amount: string | null;
  created_at: string;
}

export interface ParsingDiff {
  id: number;
  invoice_id: number;
  field_name: string;
  ocr_value: string | null;
  llm_value: string | null;
  final_value: string | null;
  source: string | null;
  resolved: number;
}

export interface InvoiceDetail extends Invoice {
  ocr_result: OcrResult | null;
  llm_result: LlmResult | null;
  parsing_diffs: ParsingDiff[];
}

export interface InvoiceListResponse {
  items: Invoice[];
  total: number;
  page: number;
  page_size: number;
}

export interface CategoryBreakdownItem {
  category: string;
  count: number;
  amount: number | string;
  total_with_tax: number | string;
}

export interface TaxRateBreakdownItem {
  tax_rate: string;
  count: number;
  tax_amount: number | string;
}

export interface Statistics {
  count: number;
  total_count: number;
  pending_count: number;
  confirmed_count: number;
  reimbursed_count: number;
  duplicate_count: number;
  total_amount: number | string;
  total_tax: number | string;
  total_with_tax: number | string;
  total_reimbursable: number | string;
  status_breakdown: Record<string, number>;
  category_breakdown: CategoryBreakdownItem[];
  tax_rate_breakdown: TaxRateBreakdownItem[];
  buyers: string[];
  owners: string[];
  global_counts: {
    all?: number;
    pending?: number;
    duplicate?: number;
    confirmed?: number;
    reimbursed?: number;
  };
}

export interface UploadResponse {
  id: number;
  file_name: string;
  status: string;
  message: string;
  duplicate_warning?: string | null;
}

export interface CheckIssue {
  level: 'error' | 'warning' | string;
  code: string;
  seqs: number[];
  message: string;
  suggestion?: string;
}

export interface ReimbursementSetSummary {
  id: number;
  name: string;
  description: string | null;
  item_count: number;
  total_amount: number | string;
  total_tax: number | string;
  total_with_tax: number | string;
  total_reimbursable?: number | string;
  created_at: string;
  updated_at: string;
}

export interface ReimbursementSetItem {
  position: number;
  invoice_id: number;
  file_name: string;
  file_type: string;
  invoice_number: string | null;
  issue_date: string | null;
  buyer_name: string | null;
  buyer_tax_id: string | null;
  seller_name: string | null;
  seller_tax_id: string | null;
  item_name: string | null;
  amount: number | string | null;
  tax_amount: number | string | null;
  total_with_tax: number | string | null;
  reimbursable_amount?: number | string | null;
  reimbursement_note?: string | null;
  status: InvoiceStatus;
}

export interface ReimbursementSetDetail extends ReimbursementSetSummary {
  items: ReimbursementSetItem[];
  issues: CheckIssue[];
  error_count: number;
  warning_count: number;
}

// LLM Configuration Types
export interface PresetModelInfo {
  id: string;
  name: string;
  vision: boolean;
}

export interface ProviderPresetInfo {
  id: string;
  name: string;
  category: 'recommended' | 'domestic' | 'global' | 'custom' | string;
  protocol: 'openai_compatible' | 'anthropic' | string;
  base_url: string;
  docs_url: string;
  default_model: string;
  models: PresetModelInfo[];
  supports_vision: boolean;
  recommended: boolean;
  description?: string;
}

export interface LLMProviderInfo {
  name: string;
  display_name: string;
  is_configured: boolean;
  model: string | null;
  base_url: string | null;
  category?: string | null;
  supports_vision?: boolean | null;
  docs_url?: string | null;
}

export interface LLMStatusResponse {
  is_configured: boolean;
  /** Dual-engine switch: whether the online model takes part in recognition. */
  online_model_enabled?: boolean;
  active_provider: string | null;
  default_provider?: string;
  active_provider_display: string | null;
  active_model?: string | null;
  active_base_url?: string | null;
  supports_vision?: boolean;
  configured_providers: string[];
  available_providers: LLMProviderInfo[];
  presets?: ProviderPresetInfo[];
}

export interface LLMConfigRequest {
  provider: string;
  api_key: string;
  model?: string;
  base_url?: string;
  supports_vision?: boolean;
}

export interface LLMConfigTestRequest {
  provider: string;
  api_key: string;
  model?: string;
  base_url?: string;
  supports_vision?: boolean;
}

export interface LLMConfigResponse {
  success: boolean;
  message: string;
  provider: string | null;
}

export interface LLMTestResponse {
  success: boolean;
  provider: string;
  provider_display: string;
  message: string;
  response: string;
}

// Model Registry Types
export interface ModelInfo {
  id: string;
  name: string;
  vision: boolean;
  context_length?: number;
  pricing?: {
    prompt?: string;
    completion?: string;
  };
}

export interface ModelsResponse {
  models: ModelInfo[];
  source: 'openrouter' | 'fallback';
}

// Local engine types (PaddleOCR + MiniCPM-OCR-Jev GGUF)
export interface JevStatus {
  reachable: boolean;
  status: string;
  detail: string;
  enabled: boolean;
  mode: 'rm_score' | 'score' | 'chat' | string;
  endpoint: string;
  model: string;
  threshold: number;
  timeout: number;
  gguf_file: string;
  mmproj_file: string;
  model_repo: string;
  model_card: string;
}

export interface MiniCpmOcrStatus {
  reachable: boolean;
  status: string;
  detail: string;
  enabled: boolean;
  backend: 'direct' | 'sdk';
  endpoint: string;
  model: string;
  output_mode: 'fields' | 'text';
  timeout: number;
  dpi: number;
  sdk_ready: boolean;
  sdk_python_path: string | null;
  sdk_device: string;
  model_card: string;
  model_repo: string;
  [key: string]: unknown;
}

export interface LocalEnginesResponse {
  /** PaddleOCR importable in the main venv (not the whole story on its own). */
  paddleocr_installed: boolean;
  /** PaddleOCR usable at all — main venv or the isolated .venv-ocr subprocess. */
  paddleocr_ready?: boolean;
  /** "main" | "subprocess" | "none" */
  paddleocr_source?: string;
  paddleocr_note: string;
  jev: JevStatus;
  minicpm_ocr: MiniCpmOcrStatus;
}

export interface MiniCpmOcrConfigRequest {
  enabled: boolean;
  backend: string;
  endpoint: string;
  model: string;
  output_mode: string;
  timeout: number;
  dpi: number;
  sdk_python: string;
  sdk_device: string;
}

export interface MiniCpmOcrActionResponse {
  success: boolean;
  message: string;
}

export interface MiniCpmOcrTestResponse {
  success: boolean;
  message: string;
  verdict?: string | null;
  fields_count?: number;
  response_time_ms?: number | null;
}

export interface JevConfigRequest {
  enabled: boolean;
  endpoint: string;
  mode: string;
  model: string;
  threshold: number;
  timeout: number;
}

export interface JevActionResponse {
  success: boolean;
  message: string;
}

export interface JevTestResponse {
  success: boolean;
  message: string;
  score?: number | null;
  verdict?: string | null;
  response_time_ms?: number | null;
}

// ---------------------------------------------------------------------------
// Task layer (batch goal + delivery contract + approval)
// ---------------------------------------------------------------------------

export type TaskStatus = '草稿' | '解析中' | '待审核' | '已通过' | '已驳回' | '解析失败';

export interface DeliveryContract {
  require_fields?: string[];
  require_balanced?: boolean;
  balance_tolerance?: number;
  max_pending?: number;
  min_jev_score?: number;
}

export interface TaskInvoiceBrief {
  id: number;
  file_name: string;
  status: string;
  invoice_number?: string | null;
  seller_name?: string | null;
  total_with_tax?: number | string | null;
  jev_score?: number | string | null;
  jev_verdict?: string | null;
  ocr_engine?: string | null;
}

export interface TaskVerification {
  checked_at?: string;
  agent_complete?: boolean;
  ready?: number;
  pending?: number;
  total_invoices?: number;
  engines?: Record<string, number>;
  violations?: Array<{ invoice_id: number; file_name: string; violations: string[] }>;
  per_invoice?: Array<{
    id: number;
    file_name: string;
    ready: boolean;
    violations: string[];
    jev_score?: number | null;
    jev_verdict?: string | null;
    ocr_engine?: string | null;
  }>;
}

export interface Task {
  id: number;
  goal: string;
  deliverable_contract?: DeliveryContract | null;
  aggregation?: Record<string, unknown> | null;
  status: TaskStatus;
  agent_complete: boolean;
  approved: boolean;
  total_invoices: number;
  processed_count: number;
  ready_count: number;
  pending_count: number;
  total_amount: number | string;
  total_tax: number | string;
  total_with_tax: number | string;
  verification?: TaskVerification | null;
  created_by?: string | null;
  approved_by?: string | null;
  approved_at?: string | null;
  reject_reason?: string | null;
  created_at: string;
  updated_at: string;
}

export interface TaskDetail extends Task {
  invoices: TaskInvoiceBrief[];
}

export interface TaskListResponse {
  items: Task[];
  total: number;
}
