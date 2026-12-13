// Mirrors the FastAPI response schemas (backend/app/schemas/*.py).

export type NamedRef = { id: number; name: string };

export type Me = {
  user_id: number;
  name: string;
  email: string;
  is_admin: boolean;
  clearance: number;
  clearance_label: string;
  company: NamedRef;
  role: NamedRef | null;
  department: NamedRef | null;
};

export type TokenOut = { access_token: string; token_type: string; expires_in: number; user: Me };

export type IngestionStatus = "uploaded" | "parsed" | "redacted" | "chunked" | "indexed" | "failed" | "superseded";

export type VersionSummary = {
  version_no: number;
  ingestion_status: IngestionStatus;
  effective_date: string | null;
  uploaded_at: string;
  indexed_at: string | null;
};

export type VersionDetail = VersionSummary & {
  version_id: number;
  original_filename: string;
  file_size: number;
  file_sha256: string;
  page_count: number | null;
  change_note: string | null;
  error_message: string | null;
  embedding_model: string | null;
  stats: {
    chunks: number;
    embedded: number;
    reused: number;
    deleted: number;
    pii_redacted: Record<string, number>;
    pii_total: number;
    avg_chunk_tokens: number;
    max_chunk_tokens: number;
  } | null;
  stage_timings: Record<string, number> | null;
};

export type DocumentOut = {
  document_id: number;
  title: string;
  description: string | null;
  department_id: number | null;
  classification: number;
  classification_label: string;
  allowed_role_ids: number[];
  status: "active" | "archived";
  current_version: number | null;
  latest_version_no: number;
  created_at: string;
  updated_at: string;
  latest_version: VersionSummary | null;
};

export type DocumentDetail = DocumentOut & { versions: VersionDetail[] };

export type DocumentPage = { items: DocumentOut[]; total: number; page: number; page_size: number };

export type UploadAccepted = {
  document_id: number;
  version_id: number;
  version_no: number;
  ingestion_status: IngestionStatus;
  job_id: number;
  status_url: string;
};

export type ChunkOut = {
  chunk_id: number;
  chunk_index: number;
  heading_path: string | null;
  page_start: number;
  page_end: number;
  token_count: number;
  text: string;
  vector_ref: string;
};

export type DocumentContent = {
  document_id: number;
  title: string;
  version_no: number;
  effective_date: string | null;
  text: string;
};

export type OrgOut = { company_id: number; name: string; join_code: string | null; user_count: number; document_count: number };

export type UserOut = {
  user_id: number;
  name: string;
  email: string;
  role_id: number | null;
  department_id: number | null;
  clearance: number;
  is_admin: boolean;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
};

export const CLASSIFICATIONS = [
  { value: 0, key: "public", label: "Public" },
  { value: 1, key: "internal", label: "Internal" },
  { value: 2, key: "confidential", label: "Confidential" },
  { value: 3, key: "restricted", label: "Restricted" },
] as const;

export const PIPELINE_STAGES: IngestionStatus[] = ["uploaded", "parsed", "redacted", "chunked", "indexed"];
