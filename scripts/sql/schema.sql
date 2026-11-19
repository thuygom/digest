-- Digest schema. Applied once to a fresh database (Compose does this); every statement is idempotent.

-- ---- schema ----
CREATE SCHEMA IF NOT EXISTS digest;
CREATE TABLE IF NOT EXISTS digest.payload_fields (
    api text NOT NULL, field_path text[] NOT NULL, column_name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(api,field_path), UNIQUE(api,column_name)
);
CREATE TABLE IF NOT EXISTS digest.ir_cache (
    account_id uuid NOT NULL,
    company_id uuid NOT NULL,
    report_year integer NOT NULL CHECK (report_year BETWEEN 2015 AND 2100),
    company_name text NOT NULL,
    normalized_name text NOT NULL,
    q1 jsonb,
    q2 jsonb,
    q3 jsonb,
    q4 jsonb,
    is_deliverable boolean NOT NULL DEFAULT false,
    delivery_reason text NOT NULL,
    payload_json jsonb NOT NULL,
    collected_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(account_id,company_id,report_year),
    CHECK(expires_at>collected_at),
    CHECK(NOT is_deliverable OR jsonb_array_length(payload_json->'ir_materials')>0)
);
COMMENT ON TABLE digest.ir_cache IS
    'Digest 기업·연도별 분기 리포트. IR 미발견도 저장, is_deliverable=false면 뉴스 전송 금지. TTL은 신선도 판정에만 사용하며 행을 삭제하지 않는다.';
COMMENT ON COLUMN digest.ir_cache.q1 IS '1분기 결과 원본 JSON. collected_at/expires_at 포함. 조회하지 않은 분기는 NULL.';
COMMENT ON COLUMN digest.ir_cache.q2 IS '2분기 결과 원본 JSON. 조회했으나 IR이 없으면 is_deliverable=false인 객체.';
COMMENT ON COLUMN digest.ir_cache.q3 IS '3분기 결과 원본 JSON. 연도는 report_year 기준.';
COMMENT ON COLUMN digest.ir_cache.q4 IS '4분기 결과 원본 JSON. 다음 연도는 새 행으로 보존.';
CREATE INDEX IF NOT EXISTS ir_cache_lookup_name_idx
    ON digest.ir_cache(account_id,normalized_name,collected_at DESC);
CREATE TABLE IF NOT EXISTS digest.ir_items (
    link_key text PRIMARY KEY,
    link text NOT NULL,
    payload_json jsonb NOT NULL,
    extra_parameters jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK(link_key=encode(sha256(convert_to(link,'UTF8')),'hex'))
);
-- HTML publication is separate from discovery of issuer-provided IR PDFs.
ALTER TABLE digest.ir_cache ADD COLUMN IF NOT EXISTS report_url text;
ALTER TABLE digest.ir_cache ADD COLUMN IF NOT EXISTS report_is_deliverable boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN digest.ir_cache.report_url IS 'Digest 공개 기업 HTML URL. 계정·원본 API JSON은 공개하지 않는다.';
COMMENT ON COLUMN digest.ir_cache.report_is_deliverable IS '공개 HTML이 준비되어 공유 가능한지. 기존 is_deliverable은 기업 발행 IR 원본 존재 여부로 유지.';
CREATE TABLE IF NOT EXISTS digest.ir_report_versions (
    account_id uuid NOT NULL, company_id uuid NOT NULL, report_year integer NOT NULL,
    report_quarter integer NOT NULL CHECK(report_quarter BETWEEN 1 AND 4),
    content_hash text NOT NULL, payload_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(account_id,company_id,report_year,report_quarter,content_hash)
);
CREATE TABLE IF NOT EXISTS digest.ir_documents (
    company_id uuid NOT NULL, content_sha256 text NOT NULL,
    document_kind text NOT NULL, payload_json jsonb NOT NULL,
    first_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY(company_id,content_sha256)
);

-- ---- company_evidence ----
CREATE TABLE IF NOT EXISTS digest.company_evidence (
    record_key text PRIMARY KEY CHECK (record_key ~ '^[0-9a-f]{64}$'),
    provider text NOT NULL,
    subject_key text NOT NULL CHECK (subject_key ~ '^(bizno:[0-9]{10}|industry:[a-z0-9][a-z0-9._:-]{0,199})$'),
    company_name text,
    source_id text NOT NULL,
    source_url text NOT NULL CHECK (source_url ~ '^https?://'),
    title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    kind text NOT NULL,
    as_of_raw text NOT NULL,
    as_of date NOT NULL,
    as_of_precision text NOT NULL CHECK (as_of_precision IN ('year','quarter','month','day','instant')),
    collected_at timestamptz NOT NULL,
    tier smallint NOT NULL CHECK (tier IN (1,2)),
    tier_reason text NOT NULL,
    authority text NOT NULL CHECK (authority IN ('primary','secondary')),
    review_version text NOT NULL,
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    policy_reference text NOT NULL CHECK (policy_reference ~ '^https?://'),
    payload_json jsonb NOT NULL CHECK (jsonb_typeof(payload_json)='object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (subject_key NOT LIKE 'industry:%' OR company_name IS NULL)
);
CREATE INDEX IF NOT EXISTS company_evidence_subject_date_idx
    ON digest.company_evidence(subject_key,as_of DESC,collected_at DESC);
COMMENT ON TABLE digest.company_evidence IS
    'Reviewed public connector evidence; full business-number identity or explicit industry scope. Append-only, no account/contact context and no automatic cache replacement.';
COMMENT ON COLUMN digest.company_evidence.as_of IS
    'Parsed source period for ordering; as_of_raw and as_of_precision preserve year/month/quarter granularity. Collection time is separate.';
REVOKE ALL ON digest.company_evidence FROM PUBLIC;

-- ---- toon_storage ----
DO $migration$
DECLARE relation text; field text;
BEGIN
 FOREACH relation IN ARRAY ARRAY['ir_cache','ir_items','ir_report_versions','ir_documents','company_evidence'] LOOP
  EXECUTE format('ALTER TABLE digest.%I ADD COLUMN IF NOT EXISTS payload_toon text', relation);
  EXECUTE format('ALTER TABLE digest.%I ALTER COLUMN payload_json DROP NOT NULL', relation);
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass('digest.'||relation) AND conname=relation||'_document_storage') THEN
   EXECUTE format('ALTER TABLE digest.%I ADD CONSTRAINT %I CHECK (num_nonnulls(payload_json,payload_toon)=1)', relation, relation||'_document_storage');
  END IF;
 END LOOP;
 FOREACH field IN ARRAY ARRAY['q1','q2','q3','q4'] LOOP
  EXECUTE format('ALTER TABLE digest.ir_cache ADD COLUMN IF NOT EXISTS %I text', field||'_toon');
 END LOOP;
END $migration$;
ALTER TABLE digest.ir_cache ADD COLUMN IF NOT EXISTS ir_material_count integer NOT NULL DEFAULT 0;
UPDATE digest.ir_cache SET ir_material_count=coalesce(jsonb_array_length(payload_json->'ir_materials'),0) WHERE payload_json IS NOT NULL;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='digest.ir_cache'::regclass AND conname='ir_cache_delivery_material_count') THEN
  ALTER TABLE digest.ir_cache ADD CONSTRAINT ir_cache_delivery_material_count CHECK (payload_json IS NOT NULL OR NOT is_deliverable OR ir_material_count>0);
 END IF;
END $$;
