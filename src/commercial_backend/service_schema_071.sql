CREATE SCHEMA IF NOT EXISTS commercial_service
-- statement
REVOKE ALL ON SCHEMA commercial_service FROM PUBLIC
-- statement
GRANT USAGE ON SCHEMA commercial_service TO legal_research_api
-- statement
CREATE TABLE IF NOT EXISTS commercial_service.object_version (
 tenant_id varchar(320) NOT NULL, dataset_id varchar(320) NOT NULL,
 document_id varchar(320) NOT NULL, version_id varchar(320) NOT NULL,
 pdf_sha256 varchar(64) NOT NULL CHECK(pdf_sha256 ~ '^[a-f0-9]{64}$'),
 byte_count bigint NOT NULL CHECK(byte_count>0),
 access_scope text NOT NULL CHECK(access_scope='PRIVATE_RESEARCH'),
 PRIMARY KEY(tenant_id,dataset_id,document_id,version_id),
 FOREIGN KEY(tenant_id,dataset_id,document_id,version_id)
 REFERENCES public.lre_document_version(tenant_id,dataset_id,document_id,version_id)
)
-- statement
ALTER TABLE commercial_service.object_version ENABLE ROW LEVEL SECURITY
-- statement
DROP POLICY IF EXISTS object_scope ON commercial_service.object_version
-- statement
CREATE POLICY object_scope ON commercial_service.object_version FOR SELECT TO legal_research_api USING (
 tenant_id=nullif(current_setting('legal.tenant',true),'') AND dataset_id=nullif(current_setting('legal.dataset',true),'') AND access_scope='PRIVATE_RESEARCH')
-- statement
REVOKE ALL ON commercial_service.object_version FROM PUBLIC,legal_research_api
-- statement
GRANT SELECT ON commercial_service.object_version TO legal_research_api
-- statement
CREATE TABLE IF NOT EXISTS commercial_service.revoked_token (
 token_key varchar(64) PRIMARY KEY CHECK(token_key ~ '^[a-f0-9]{64}$'),
 expires_at timestamptz NOT NULL
)
-- statement
REVOKE ALL ON commercial_service.revoked_token FROM PUBLIC,legal_research_api
-- statement
GRANT SELECT,INSERT ON commercial_service.revoked_token TO legal_research_api
