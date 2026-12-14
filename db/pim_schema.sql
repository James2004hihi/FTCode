-- =====================================================================
-- Datamodel for Product Information Management (PostgreSQL 13+)
-- Svarer til ERD'et "Figur ERD PIM med ML".
-- Kør hele filen i fx pgAdmin (Query Tool) eller med:
--   psql -U <bruger> -d <database> -f pim_schema.sql
-- =====================================================================

-- Hver bounded context har sit eget skema
CREATE SCHEMA IF NOT EXISTS pim;
SET search_path TO pim;

-- ---------------------------------------------------------------------
-- Product-aggregatet: product + bom_line, sync_status,
-- validation_issue og change_log_entry gemmes samlet i én transaktion
-- ---------------------------------------------------------------------

-- Aggregate root
CREATE TABLE product (
    product_id        uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    sku               varchar(7)    NOT NULL UNIQUE
                                    CHECK (sku ~ '^[0-9]{7}$'),          -- SKU value object: 7 cifre
    supplier_id       uuid          NOT NULL,                             -- reference til Supplier, ingen FK
    product_name      varchar(200),
    origin_country    varchar(2)    CHECK (origin_country ~ '^[A-Z]{2}$'),
    customs_code      varchar(10)   CHECK (customs_code ~ '^[0-9]{6,10}$'),
    validation_status varchar(20)   NOT NULL DEFAULT 'NOT_VALIDATED'
                                    CHECK (validation_status IN ('NOT_VALIDATED', 'VALID', 'INVALID')),
    edit_deadline     date          NOT NULL,
    version           int           NOT NULL DEFAULT 1                    -- optimistisk lås
);

-- Value object: styklisten (BOM)
CREATE TABLE bom_line (
    product_id  uuid           NOT NULL REFERENCES product (product_id) ON DELETE CASCADE,
    line_no     int            NOT NULL CHECK (line_no > 0),
    material    varchar(200)   NOT NULL,
    quantity    numeric(12,3)  NOT NULL CHECK (quantity > 0),
    unit        varchar(10)    NOT NULL CHECK (unit IN ('pcs', 'g', 'kg', 'cm', 'm', 'ml', 'l')),
    PRIMARY KEY (product_id, line_no)
);

-- Value object: status for overførsel pr. legacy-system
CREATE TABLE sync_status (
    product_id       uuid         NOT NULL REFERENCES product (product_id) ON DELETE CASCADE,
    system           varchar(20)  NOT NULL CHECK (system IN ('AX', 'PRODUCT_TOOL')),
    state            varchar(20)  NOT NULL DEFAULT 'PENDING'
                                  CHECK (state IN ('PENDING', 'SUCCEEDED', 'FAILED')),
    last_attempt_at  timestamptz,
    -- Tilføjet i forhold til den oprindelige model: antal fejl i træk og seneste fejlbesked
    -- (bruges af genforsøg og dashboardet)
    failed_attempts  int          NOT NULL DEFAULT 0,
    last_error       text,
    PRIMARY KEY (product_id, system)
);

-- Value object: felter der mangler eller er ugyldige ved seneste validering
CREATE TABLE validation_issue (
    product_id  uuid         NOT NULL REFERENCES product (product_id) ON DELETE CASCADE,
    field_name  varchar(50)  NOT NULL,
    kind        varchar(20)  NOT NULL CHECK (kind IN ('MISSING', 'INVALID')),
    PRIMARY KEY (product_id, field_name)
);

-- Entity: hver ændring har sin egen identitet (hvem, hvornår, hvad, hvorfor)
CREATE TABLE change_log_entry (
    entry_id       uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id     uuid          NOT NULL REFERENCES product (product_id) ON DELETE CASCADE,
    changed_by     varchar(100)  NOT NULL,
    changed_at     timestamptz   NOT NULL DEFAULT now(),
    changed_field  varchar(50)   NOT NULL,
    old_value      text,                                                  -- NULL hvis feltet var tomt før
    new_value      text,
    reason        text          NOT NULL CHECK (length(trim(reason)) > 0)
);

-- ---------------------------------------------------------------------
-- RiskAssessment-aggregatet (ML): uden for Product-aggregatet
-- ---------------------------------------------------------------------
CREATE TABLE risk_assessment (
    assessment_id  uuid          PRIMARY KEY DEFAULT gen_random_uuid(),
    product_id     uuid          NOT NULL REFERENCES product (product_id) ON DELETE RESTRICT, -- beskytter ML-historikken
    risk_score     numeric(5,4)  NOT NULL CHECK (risk_score BETWEEN 0 AND 1),
    model_version  varchar(20)   NOT NULL,
    features       jsonb         NOT NULL,                                -- de værdier modellen brugte
    scored_at      timestamptz   NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------
-- Domain events (outbox-mønsteret): logisk reference, ingen FK
-- ---------------------------------------------------------------------
CREATE TABLE outbox_event (
    event_id      uuid         PRIMARY KEY DEFAULT gen_random_uuid(),
    aggregate_id  uuid         NOT NULL,
    event_type    varchar(50)  NOT NULL,
    payload       jsonb        NOT NULL,
    occurred_at   timestamptz  NOT NULL DEFAULT now(),
    published_at  timestamptz                                             -- NULL = endnu ikke publiceret
);

-- ---------------------------------------------------------------------
-- Indekser til de mest brugte opslag
-- ---------------------------------------------------------------------
CREATE INDEX ix_product_supplier        ON product (supplier_id);
CREATE INDEX ix_change_log_product_time ON change_log_entry (product_id, changed_at);
CREATE INDEX ix_risk_product_time       ON risk_assessment (product_id, scored_at);
CREATE INDEX ix_outbox_aggregate        ON outbox_event (aggregate_id);
CREATE INDEX ix_outbox_unpublished      ON outbox_event (occurred_at) WHERE published_at IS NULL;

-- ---------------------------------------------------------------------
-- Beskrivelser (vises i pgAdmin og andre værktøjer)
-- ---------------------------------------------------------------------
COMMENT ON TABLE product          IS 'Aggregate root: Product';
COMMENT ON TABLE bom_line         IS 'Value object i Product-aggregatet: BomLine';
COMMENT ON TABLE sync_status      IS 'Value object i Product-aggregatet: SyncStatus';
COMMENT ON TABLE validation_issue IS 'Value object i Product-aggregatet: ValidationIssue';
COMMENT ON TABLE change_log_entry IS 'Entity i Product-aggregatet: ChangeLogEntry';
COMMENT ON TABLE risk_assessment  IS 'Aggregate root: RiskAssessment (ML-vurdering fra ValidationRiskService)';
COMMENT ON TABLE outbox_event     IS 'Domain events der venter på at blive publiceret (outbox)';
