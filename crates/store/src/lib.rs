#![forbid(unsafe_code)]

use applyforge_domain::{
    ApplicationRecord, ApplicationState, ApprovalSnapshot, DogfoodingLog, FormReviewToken,
    JobIdentity,
};
use applyforge_policy::validate_transition;
use applyforge_profile::{redact_sensitive_data, restrict_local_permissions};
use chrono::Utc;
use rusqlite::{Connection, OptionalExtension, params};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum StoreError {
    #[error("sqlite error: {0}")]
    Sql(#[from] rusqlite::Error),
    #[error("filesystem error: {0}")]
    Io(#[from] std::io::Error),
    #[error("policy error: {0}")]
    Policy(#[from] applyforge_policy::PolicyError),
    #[error("application {0} not found")]
    NotFound(i64),
    #[error("approval replay rejected: {0}")]
    ReplayBlocked(String),
}

const SCHEMA_SQL: &str = r#"
CREATE TABLE IF NOT EXISTS applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    external_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    job_title TEXT NOT NULL,
    company TEXT NOT NULL,
    location TEXT,
    salary TEXT,
    apply_url TEXT NOT NULL,
    match_score INTEGER NOT NULL,
    resume_path TEXT,
    cover_letter_path TEXT,
    cover_letter_text TEXT,
    description_path TEXT,
    status TEXT NOT NULL DEFAULT 'discovered',
    workflow_state TEXT NOT NULL DEFAULT 'NEW',
    requisition_id TEXT,
    resume_sha256 TEXT,
    fit_decision TEXT,
    scam_status TEXT,
    error_message TEXT,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    notes TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_dedup ON applications(external_id, platform);
CREATE INDEX IF NOT EXISTS idx_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_applied_at ON applications(applied_at);

CREATE TABLE IF NOT EXISTS application_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    from_state TEXT NOT NULL,
    to_state TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'system',
    reason TEXT,
    confirmation_evidence TEXT,
    metadata_json TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ae_app_id ON application_events(application_id);

CREATE TABLE IF NOT EXISTS approval_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    employer TEXT NOT NULL,
    job_title TEXT NOT NULL,
    job_url TEXT NOT NULL,
    resume_sha256 TEXT NOT NULL,
    cover_letter_sha256 TEXT NOT NULL,
    proposed_answers_sha256 TEXT NOT NULL,
    proposed_answers_json TEXT DEFAULT '{}',
    policy_version TEXT NOT NULL,
    snapshot_sha256 TEXT NOT NULL,
    approval_status TEXT NOT NULL DEFAULT 'approved',
    approved_at TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_as_app_id ON approval_snapshots(application_id);

CREATE TABLE IF NOT EXISTS verification_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    passed INTEGER NOT NULL,
    deterministic_passed INTEGER NOT NULL,
    resume_sha256 TEXT DEFAULT '',
    summary TEXT,
    issues_json TEXT,
    ats_report_json TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_vr_app_id ON verification_reports(application_id);

CREATE TABLE IF NOT EXISTS company_research (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    company TEXT NOT NULL,
    official_domain TEXT,
    report_json TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_cr_company ON company_research(company);

CREATE TABLE IF NOT EXISTS dogfooding_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER REFERENCES applications(id),
    job_url TEXT NOT NULL,
    requisition_id TEXT,
    company TEXT NOT NULL,
    job_title TEXT NOT NULL,
    portal TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'analysis',
    fit_decision TEXT,
    fit_score INTEGER,
    research_sources_json TEXT DEFAULT '[]',
    resume_md_path TEXT,
    resume_pdf_path TEXT,
    resume_sha256 TEXT,
    cover_letter_path TEXT,
    cover_letter_sha256 TEXT,
    verification_passed INTEGER,
    verification_summary TEXT,
    form_fields_json TEXT DEFAULT '[]',
    approval_snapshot_sha256 TEXT,
    workflow_state TEXT NOT NULL DEFAULT 'NEW',
    submission_receipt TEXT,
    failure_stage TEXT,
    failure_root_cause TEXT,
    retry_safe INTEGER NOT NULL DEFAULT 0,
    user_intervention_required INTEGER NOT NULL DEFAULT 0,
    invalidates_previous_approval INTEGER NOT NULL DEFAULT 0,
    recovery_action TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS form_review_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES applications(id),
    portal_url TEXT NOT NULL,
    dom_fingerprint_sha256 TEXT NOT NULL,
    approved_answers_sha256 TEXT NOT NULL,
    resume_sha256 TEXT NOT NULL,
    cover_letter_sha256 TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    token_sha256 TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);
"#;

#[derive(Debug, Clone, Default)]
pub struct ApplicationMetadataUpdate<'a> {
    pub match_score: Option<i32>,
    pub resume_path: Option<&'a str>,
    pub cover_letter_path: Option<&'a str>,
    pub cover_letter_text: Option<&'a str>,
    pub requisition_id: Option<&'a str>,
    pub resume_sha256: Option<&'a str>,
    pub fit_decision: Option<&'a str>,
    pub scam_status: Option<&'a str>,
}

#[derive(Debug, Clone)]
pub struct NewApplication<'a> {
    pub external_id: &'a str,
    pub platform: &'a str,
    pub job_title: &'a str,
    pub company: &'a str,
    pub location: &'a str,
    pub apply_url: &'a str,
    pub match_score: i32,
    pub status: &'a str,
}

#[derive(Debug, Clone)]
pub struct SqliteStore {
    db_path: PathBuf,
}

impl SqliteStore {
    pub fn open(db_path: PathBuf) -> Result<Self, StoreError> {
        if let Some(parent) = db_path.parent() {
            fs::create_dir_all(parent)?;
            let _ = restrict_local_permissions(parent, true);
            // Automatic pre-migration backup when existing DB is opened
            if db_path.exists() {
                let backup_dir = parent.join("backups");
                let _ = fs::create_dir_all(&backup_dir);
                let _ = restrict_local_permissions(&backup_dir, true);
                let stamp = Utc::now().format("%Y%m%d%H%M%S");
                let backup_path = backup_dir.join(format!("autoapply.auto-{stamp}.db"));
                if !backup_path.exists() && fs::copy(&db_path, &backup_path).is_ok() {
                    let _ = restrict_local_permissions(&backup_path, false);
                }
            }
        }
        let store = Self { db_path };
        store.init_schema()?;
        Ok(store)
    }

    #[must_use]
    pub fn db_path(&self) -> &Path {
        &self.db_path
    }

    fn connect(&self) -> Result<Connection, StoreError> {
        let conn = Connection::open(&self.db_path)?;
        conn.execute_batch("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;")?;
        let _ = restrict_local_permissions(&self.db_path, false);
        Ok(conn)
    }

    fn init_schema(&self) -> Result<(), StoreError> {
        let mut conn = self.connect()?;
        conn.execute_batch(SCHEMA_SQL)?;
        let tx = conn.transaction()?;
        Self::migrate(&tx)?;
        tx.commit()?;
        Ok(())
    }

    fn migrate(conn: &Connection) -> Result<(), StoreError> {
        let mut stmt = conn.prepare("PRAGMA table_info(applications)")?;
        let cols: Vec<String> = stmt
            .query_map([], |r| r.get::<_, String>(1))?
            .filter_map(Result::ok)
            .collect();
        for col in [
            "salary",
            "cover_letter_path",
            "description_path",
            "requisition_id",
            "resume_sha256",
            "fit_decision",
            "scam_status",
            "error_message",
        ] {
            if !cols.iter().any(|c| c == col) {
                conn.execute(
                    &format!("ALTER TABLE applications ADD COLUMN {col} TEXT"),
                    [],
                )?;
            }
        }
        if !cols.iter().any(|c| c == "workflow_state") {
            conn.execute(
                "ALTER TABLE applications ADD COLUMN workflow_state TEXT NOT NULL DEFAULT 'NEW'",
                [],
            )?;
        }
        Ok(())
    }

    pub fn exists(&self, external_id: &str, platform: &str) -> Result<bool, StoreError> {
        let conn = self.connect()?;
        let found: Option<i64> = conn
            .query_row(
                "SELECT id FROM applications WHERE external_id = ?1 AND platform = ?2 LIMIT 1",
                params![external_id, platform],
                |r| r.get(0),
            )
            .optional()?;
        Ok(found.is_some())
    }

    pub fn save_application(&self, input: &NewApplication<'_>) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "INSERT INTO applications (external_id, platform, job_title, company, location, apply_url, match_score, status, workflow_state)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, 'NEW')",
            params![
                input.external_id,
                input.platform,
                input.job_title,
                input.company,
                input.location,
                input.apply_url,
                input.match_score,
                input.status
            ],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn update_status(
        &self,
        application_id: i64,
        status: &str,
        notes: Option<&str>,
    ) -> Result<(), StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "UPDATE applications SET status = ?1, notes = COALESCE(?2, notes), updated_at = CURRENT_TIMESTAMP WHERE id = ?3",
            params![status, notes, application_id],
        )?;
        Ok(())
    }

    pub fn update_metadata(
        &self,
        application_id: i64,
        meta: &ApplicationMetadataUpdate<'_>,
    ) -> Result<(), StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "UPDATE applications SET
                match_score = COALESCE(?1, match_score),
                resume_path = COALESCE(?2, resume_path),
                cover_letter_path = COALESCE(?3, cover_letter_path),
                cover_letter_text = COALESCE(?4, cover_letter_text),
                requisition_id = COALESCE(?5, requisition_id),
                resume_sha256 = COALESCE(?6, resume_sha256),
                fit_decision = COALESCE(?7, fit_decision),
                scam_status = COALESCE(?8, scam_status),
                updated_at = CURRENT_TIMESTAMP
             WHERE id = ?9",
            params![
                meta.match_score,
                meta.resume_path,
                meta.cover_letter_path,
                meta.cover_letter_text,
                meta.requisition_id,
                meta.resume_sha256,
                meta.fit_decision,
                meta.scam_status,
                application_id
            ],
        )?;
        Ok(())
    }

    pub fn get_application(
        &self,
        application_id: i64,
    ) -> Result<Option<ApplicationRecord>, StoreError> {
        let conn = self.connect()?;
        conn.query_row(
            "SELECT id, external_id, platform, job_title, company, location, apply_url, match_score,
                    resume_path, cover_letter_path, cover_letter_text, status, workflow_state,
                    requisition_id, resume_sha256, fit_decision, scam_status, error_message,
                    applied_at, updated_at, notes
             FROM applications WHERE id = ?1",
            params![application_id],
            Self::map_application,
        )
        .optional()
        .map_err(StoreError::from)
    }

    pub fn list_applications(
        &self,
        status: Option<&str>,
        platform: Option<&str>,
        limit: usize,
    ) -> Result<Vec<ApplicationRecord>, StoreError> {
        let conn = self.connect()?;
        let mut stmt = conn.prepare(
            "SELECT id, external_id, platform, job_title, company, location, apply_url, match_score,
                    resume_path, cover_letter_path, cover_letter_text, status, workflow_state,
                    requisition_id, resume_sha256, fit_decision, scam_status, error_message,
                    applied_at, updated_at, notes
             FROM applications
             WHERE (?1 IS NULL OR status = ?1) AND (?2 IS NULL OR platform = ?2)
             ORDER BY id DESC LIMIT ?3",
        )?;
        let rows = stmt.query_map(
            params![status, platform, limit as i64],
            Self::map_application,
        )?;
        let mut out = Vec::new();
        for row in rows {
            out.push(row?);
        }
        Ok(out)
    }

    fn map_application(r: &rusqlite::Row<'_>) -> rusqlite::Result<ApplicationRecord> {
        let raw_score: f64 = r.get(7).unwrap_or(0.0);
        Ok(ApplicationRecord {
            id: r.get(0)?,
            external_id: r.get(1)?,
            platform: r.get(2)?,
            job_title: r.get(3)?,
            company: r.get(4)?,
            location: r.get(5)?,
            apply_url: r.get(6)?,
            match_score: raw_score.round() as i32,
            resume_path: r.get(8)?,
            cover_letter_path: r.get(9)?,
            cover_letter_text: r.get(10)?,
            status: r.get(11)?,
            workflow_state: r.get(12)?,
            requisition_id: r.get(13)?,
            resume_sha256: r.get(14)?,
            fit_decision: r.get(15)?,
            scam_status: r.get(16)?,
            error_message: r.get(17)?,
            applied_at: r.get(18)?,
            updated_at: r.get(19)?,
            notes: r.get(20)?,
        })
    }

    pub fn get_known_job_identities(
        &self,
        limit: usize,
    ) -> Result<Vec<(i64, JobIdentity)>, StoreError> {
        let conn = self.connect()?;
        let mut stmt = conn.prepare(
            "SELECT id, company, job_title, COALESCE(location, ''), COALESCE(requisition_id, ''), apply_url
             FROM applications ORDER BY id DESC LIMIT ?1",
        )?;
        let rows = stmt.query_map(params![limit as i64], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                JobIdentity {
                    company_name: r.get(1)?,
                    job_title_normalized: r.get::<_, String>(2)?.trim().to_ascii_lowercase(),
                    location_normalized: r.get::<_, String>(3)?.trim().to_ascii_lowercase(),
                    employment_type: String::new(),
                    requisition_id: r.get(4)?,
                    canonical_url: r.get(5)?,
                    description: String::new(),
                },
            ))
        })?;
        Ok(rows.filter_map(Result::ok).collect())
    }

    pub fn get_workflow_state(
        &self,
        application_id: i64,
    ) -> Result<Option<ApplicationState>, StoreError> {
        let conn = self.connect()?;
        let raw: Option<String> = conn
            .query_row(
                "SELECT workflow_state FROM applications WHERE id = ?1",
                params![application_id],
                |r| r.get(0),
            )
            .optional()?;
        Ok(raw.and_then(|s| ApplicationState::parse(&s)))
    }

    pub fn transition_application(
        &self,
        application_id: i64,
        to_state: ApplicationState,
        actor: &str,
        reason: Option<&str>,
        confirmation_evidence: Option<&str>,
        metadata: Option<&Value>,
    ) -> Result<ApplicationState, StoreError> {
        let mut conn = self.connect()?;
        let tx = conn.transaction()?;
        let cur_raw: String = tx
            .query_row(
                "SELECT workflow_state FROM applications WHERE id = ?1",
                params![application_id],
                |r| r.get(0),
            )
            .optional()?
            .ok_or(StoreError::NotFound(application_id))?;
        let from_state = ApplicationState::parse(&cur_raw).unwrap_or(ApplicationState::New);
        validate_transition(from_state, to_state)?;
        if to_state == ApplicationState::Confirmed
            && confirmation_evidence.is_none_or(|ev| ev.trim().is_empty())
        {
            return Err(StoreError::Policy(
                applyforge_policy::PolicyError::ApprovalMismatch(
                    "Cannot transition to CONFIRMED without non-empty confirmation_evidence"
                        .to_owned(),
                ),
            ));
        }
        let safe_reason = reason.map(redact_sensitive_data);
        let safe_ev = confirmation_evidence.map(redact_sensitive_data);
        let meta_str = metadata.map(|m| redact_sensitive_data(&m.to_string()));
        tx.execute(
            "INSERT INTO application_events (application_id, from_state, to_state, actor, reason, confirmation_evidence, metadata_json)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            params![
                application_id,
                from_state.as_str(),
                to_state.as_str(),
                actor,
                safe_reason,
                safe_ev,
                meta_str
            ],
        )?;
        tx.execute(
            "UPDATE applications SET workflow_state = ?1, updated_at = CURRENT_TIMESTAMP WHERE id = ?2",
            params![to_state.as_str(), application_id],
        )?;
        tx.commit()?;
        Ok(to_state)
    }

    pub fn save_approval_snapshot(
        &self,
        snapshot: &ApprovalSnapshot,
        proposed_answers: &Value,
    ) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "UPDATE approval_snapshots SET approval_status = 'invalidated' WHERE application_id = ?1 AND approval_status = 'approved'",
            params![snapshot.application_id],
        )?;
        conn.execute(
            "INSERT INTO approval_snapshots (
                application_id, employer, job_title, job_url,
                resume_sha256, cover_letter_sha256, proposed_answers_sha256,
                proposed_answers_json, policy_version, snapshot_sha256,
                approval_status, approved_at
             ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)",
            params![
                snapshot.application_id,
                snapshot.employer,
                snapshot.job_title,
                snapshot.job_url,
                snapshot.resume_sha256,
                snapshot.cover_letter_sha256,
                snapshot.proposed_answers_sha256,
                proposed_answers.to_string(),
                snapshot.policy_version,
                snapshot.snapshot_sha256,
                snapshot.approval_status,
                snapshot.approved_at
            ],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn get_latest_approval_snapshot(
        &self,
        application_id: i64,
    ) -> Result<Option<ApprovalSnapshot>, StoreError> {
        let conn = self.connect()?;
        conn.query_row(
            "SELECT application_id, employer, job_title, job_url, resume_sha256,
                    cover_letter_sha256, proposed_answers_sha256, policy_version,
                    snapshot_sha256, approval_status, approved_at
             FROM approval_snapshots WHERE application_id = ?1 ORDER BY id DESC LIMIT 1",
            params![application_id],
            |r| {
                Ok(ApprovalSnapshot {
                    application_id: r.get(0)?,
                    employer: r.get(1)?,
                    job_title: r.get(2)?,
                    job_url: r.get(3)?,
                    resume_sha256: r.get(4)?,
                    cover_letter_sha256: r.get(5)?,
                    proposed_answers_sha256: r.get(6)?,
                    policy_version: r.get(7)?,
                    snapshot_sha256: r.get(8)?,
                    approval_status: r.get(9)?,
                    approved_at: r.get(10)?,
                })
            },
        )
        .optional()
        .map_err(StoreError::from)
    }

    pub fn invalidate_approval_snapshots(&self, application_id: i64) -> Result<usize, StoreError> {
        let conn = self.connect()?;
        Ok(conn.execute(
            "UPDATE approval_snapshots SET approval_status = 'invalidated' WHERE application_id = ?1 AND approval_status = 'approved'",
            params![application_id],
        )?)
    }

    pub fn consume_approval_snapshot_once(&self, snapshot_sha256: &str) -> Result<(), StoreError> {
        let mut conn = self.connect()?;
        let tx = conn.transaction()?;
        let status: Option<String> = tx
            .query_row(
                "SELECT approval_status FROM approval_snapshots WHERE snapshot_sha256 = ?1 ORDER BY id DESC LIMIT 1",
                params![snapshot_sha256],
                |r| r.get(0),
            )
            .optional()?;
        match status.as_deref() {
            None => Err(StoreError::ReplayBlocked(
                "missing approval snapshot".to_owned(),
            )),
            Some("approved") => {
                tx.execute(
                    "UPDATE approval_snapshots SET approval_status = 'consumed' WHERE snapshot_sha256 = ?1 AND approval_status = 'approved'",
                    params![snapshot_sha256],
                )?;
                tx.commit()?;
                Ok(())
            }
            Some(other) => Err(StoreError::ReplayBlocked(format!(
                "approval snapshot replay blocked: status is '{other}'"
            ))),
        }
    }

    pub fn save_verification_report(
        &self,
        application_id: i64,
        passed: bool,
        deterministic_passed: bool,
        resume_sha256: &str,
        summary: &str,
        issues_json: &str,
    ) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "INSERT INTO verification_reports (application_id, passed, deterministic_passed, resume_sha256, summary, issues_json)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            params![
                application_id,
                i32::from(passed),
                i32::from(deterministic_passed),
                resume_sha256,
                redact_sensitive_data(summary),
                redact_sensitive_data(issues_json),
            ],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn get_latest_verification_report(
        &self,
        application_id: i64,
    ) -> Result<Option<Value>, StoreError> {
        let conn = self.connect()?;
        conn.query_row(
            "SELECT id, passed, deterministic_passed, resume_sha256, summary, issues_json, created_at
             FROM verification_reports WHERE application_id = ?1 ORDER BY id DESC LIMIT 1",
            params![application_id],
            |r| {
                let issues_str: String = r.get::<_, Option<String>>(5)?.unwrap_or_else(|| "[]".to_owned());
                Ok(serde_json::json!({
                    "id": r.get::<_, i64>(0)?,
                    "passed": r.get::<_, i32>(1)? != 0,
                    "deterministic_passed": r.get::<_, i32>(2)? != 0,
                    "resume_sha256": r.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    "summary": r.get::<_, Option<String>>(4)?.unwrap_or_default(),
                    "issues": serde_json::from_str::<Value>(&issues_str).unwrap_or_else(|_| Value::Array(vec![])),
                    "created_at": r.get::<_, String>(6)?,
                }))
            },
        )
        .optional()
        .map_err(StoreError::from)
    }

    pub fn save_company_research(
        &self,
        company: &str,
        official_domain: &str,
        report_json: &str,
    ) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "INSERT INTO company_research (company, official_domain, report_json) VALUES (?1, ?2, ?3)",
            params![company, official_domain, report_json],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn get_latest_company_research(&self, company: &str) -> Result<Option<Value>, StoreError> {
        let conn = self.connect()?;
        conn.query_row(
            "SELECT report_json FROM company_research WHERE LOWER(company) = LOWER(?1) ORDER BY id DESC LIMIT 1",
            params![company],
            |r| {
                let s: String = r.get(0)?;
                Ok(serde_json::from_str::<Value>(&s).unwrap_or(Value::Null))
            },
        )
        .optional()
        .map_err(StoreError::from)
    }

    pub fn save_form_review_token(&self, token: &FormReviewToken) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        conn.execute(
            "UPDATE form_review_tokens SET status = 'superseded' WHERE application_id = ?1 AND status = 'active'",
            params![token.application_id],
        )?;
        conn.execute(
            "INSERT INTO form_review_tokens (
                application_id, portal_url, dom_fingerprint_sha256, approved_answers_sha256,
                resume_sha256, cover_letter_sha256, policy_version, token_sha256, status, created_at
             ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, 'active', ?9)",
            params![
                token.application_id,
                token.portal_url,
                token.dom_fingerprint_sha256,
                token.approved_answers_sha256,
                token.resume_sha256,
                token.cover_letter_sha256,
                token.policy_version,
                token.token_sha256,
                token.created_at,
            ],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn save_dogfooding_log(&self, entry: &DogfoodingLog) -> Result<i64, StoreError> {
        let conn = self.connect()?;
        let safe_failure = entry
            .failure_root_cause
            .as_deref()
            .map(redact_sensitive_data);
        let safe_receipt = entry
            .submission_receipt
            .as_deref()
            .map(redact_sensitive_data);
        let safe_recovery = entry.recovery_action.as_deref().map(redact_sensitive_data);
        let safe_summary = entry
            .verification_summary
            .as_deref()
            .map(redact_sensitive_data);
        let ver_int = entry.verification_passed.map(i32::from);
        conn.execute(
            "INSERT INTO dogfooding_logs (
                application_id, job_url, requisition_id, company, job_title, portal,
                stage, fit_decision, fit_score, research_sources_json,
                resume_md_path, resume_pdf_path, resume_sha256,
                cover_letter_path, cover_letter_sha256,
                verification_passed, verification_summary,
                form_fields_json, approval_snapshot_sha256, workflow_state,
                submission_receipt, failure_stage, failure_root_cause,
                retry_safe, user_intervention_required, invalidates_previous_approval, recovery_action
             ) VALUES (?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12,?13,?14,?15,?16,?17,?18,?19,?20,?21,?22,?23,?24,?25,?26,?27)",
            params![
                entry.application_id,
                entry.job_url,
                entry.requisition_id,
                entry.company,
                entry.job_title,
                entry.portal,
                entry.stage,
                entry.fit_decision,
                entry.fit_score,
                entry.research_sources_json,
                entry.resume_md_path,
                entry.resume_pdf_path,
                entry.resume_sha256,
                entry.cover_letter_path,
                entry.cover_letter_sha256,
                ver_int,
                safe_summary,
                entry.form_fields_json,
                entry.approval_snapshot_sha256,
                entry.workflow_state,
                safe_receipt,
                entry.failure_stage,
                safe_failure,
                i32::from(entry.retry_safe),
                i32::from(entry.user_intervention_required),
                i32::from(entry.invalidates_previous_approval),
                safe_recovery,
            ],
        )?;
        Ok(conn.last_insert_rowid())
    }

    pub fn list_dogfooding_logs(
        &self,
        application_id: Option<i64>,
        limit: usize,
    ) -> Result<Vec<DogfoodingLog>, StoreError> {
        let conn = self.connect()?;
        let mut stmt = conn.prepare(
            "SELECT id, application_id, job_url, requisition_id, company, job_title, portal,
                    stage, fit_decision, fit_score, research_sources_json,
                    resume_md_path, resume_pdf_path, resume_sha256,
                    cover_letter_path, cover_letter_sha256,
                    verification_passed, verification_summary,
                    form_fields_json, approval_snapshot_sha256, workflow_state,
                    submission_receipt, failure_stage, failure_root_cause,
                    retry_safe, user_intervention_required, invalidates_previous_approval, recovery_action
             FROM dogfooding_logs
             WHERE (?1 IS NULL OR application_id = ?1)
             ORDER BY id DESC LIMIT ?2",
        )?;
        let rows = stmt.query_map(params![application_id, limit as i64], |r| {
            let ver: Option<i32> = r.get(16)?;
            Ok(DogfoodingLog {
                id: r.get(0)?,
                application_id: r.get(1)?,
                job_url: r.get(2)?,
                requisition_id: r.get(3)?,
                company: r.get(4)?,
                job_title: r.get(5)?,
                portal: r.get(6)?,
                stage: r.get(7)?,
                fit_decision: r.get(8)?,
                fit_score: r.get(9)?,
                research_sources_json: r
                    .get::<_, Option<String>>(10)?
                    .unwrap_or_else(|| "[]".to_owned()),
                resume_md_path: r.get(11)?,
                resume_pdf_path: r.get(12)?,
                resume_sha256: r.get(13)?,
                cover_letter_path: r.get(14)?,
                cover_letter_sha256: r.get(15)?,
                verification_passed: ver.map(|v| v != 0),
                verification_summary: r.get(17)?,
                form_fields_json: r
                    .get::<_, Option<String>>(18)?
                    .unwrap_or_else(|| "[]".to_owned()),
                approval_snapshot_sha256: r.get(19)?,
                workflow_state: r.get(20)?,
                submission_receipt: r.get(21)?,
                failure_stage: r.get(22)?,
                failure_root_cause: r.get(23)?,
                retry_safe: r.get::<_, i32>(24)? != 0,
                user_intervention_required: r.get::<_, i32>(25)? != 0,
                invalidates_previous_approval: r.get::<_, i32>(26)? != 0,
                recovery_action: r.get(27)?,
            })
        })?;
        Ok(rows.filter_map(Result::ok).collect())
    }

    pub fn list_application_events(&self, application_id: i64) -> Result<Vec<Value>, StoreError> {
        let conn = self.connect()?;
        let mut stmt = conn.prepare(
            "SELECT id, from_state, to_state, actor, reason, confirmation_evidence, created_at
             FROM application_events WHERE application_id = ?1 ORDER BY id ASC",
        )?;
        let rows = stmt.query_map(params![application_id], |r| {
            Ok(serde_json::json!({
                "id": r.get::<_, i64>(0)?,
                "from_state": r.get::<_, String>(1)?,
                "to_state": r.get::<_, String>(2)?,
                "actor": r.get::<_, String>(3)?,
                "reason": r.get::<_, Option<String>>(4)?,
                "confirmation_evidence": r.get::<_, Option<String>>(5)?,
                "created_at": r.get::<_, String>(6)?,
            }))
        })?;
        Ok(rows.filter_map(Result::ok).collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use applyforge_policy::{ApprovalPayload, POLICY_VERSION, create_approval_snapshot};
    use tempfile::tempdir;

    #[test]
    fn enforces_state_machine_and_single_use_replay_block() {
        let dir = tempdir().expect("tmp");
        let store = SqliteStore::open(dir.path().join("test.db")).expect("open");
        let app_id = store
            .save_application(&NewApplication {
                external_id: "ext-1",
                platform: "greenhouse",
                job_title: "SWE",
                company: "Acme",
                location: "Remote",
                apply_url: "https://boards.greenhouse.io/acme/jobs/1",
                match_score: 90,
                status: "discovered",
            })
            .expect("save");
        assert!(
            store
                .transition_application(
                    app_id,
                    ApplicationState::DocumentsVerified,
                    "test",
                    None,
                    None,
                    None
                )
                .is_err()
        );
        store
            .transition_application(app_id, ApplicationState::Analyzed, "test", None, None, None)
            .expect("analyzed");

        let answers = serde_json::json!({});
        let snap = create_approval_snapshot(&ApprovalPayload {
            application_id: app_id,
            employer: "Acme",
            job_title: "SWE",
            job_url: "https://boards.greenhouse.io/acme/jobs/1",
            resume_bytes: b"pdf",
            cover_letter_text: "cl",
            proposed_answers: &answers,
            policy_version: POLICY_VERSION,
        });
        store
            .save_approval_snapshot(&snap, &answers)
            .expect("save snap");
        store
            .consume_approval_snapshot_once(&snap.snapshot_sha256)
            .expect("first use ok");
        assert!(
            store
                .consume_approval_snapshot_once(&snap.snapshot_sha256)
                .is_err()
        );
    }

    #[test]
    fn filters_dogfooding_logs_redacts_secrets_and_orders_events() {
        let dir = tempdir().expect("tmp");
        let store = SqliteStore::open(dir.path().join("logs.db")).expect("open");
        let app1 = store
            .save_application(&NewApplication {
                external_id: "ext-a",
                platform: "greenhouse",
                job_title: "SWE Intern",
                company: "Acme",
                location: "Remote",
                apply_url: "https://boards.greenhouse.io/acme/jobs/1",
                match_score: 91,
                status: "discovered",
            })
            .expect("app1");
        let app2 = store
            .save_application(&NewApplication {
                external_id: "ext-b",
                platform: "ashby",
                job_title: "AI Intern",
                company: "Beta",
                location: "Remote",
                apply_url: "https://jobs.ashbyhq.com/beta/2",
                match_score: 88,
                status: "discovered",
            })
            .expect("app2");

        store
            .transition_application(
                app1,
                ApplicationState::Analyzed,
                "cli:analyze",
                Some("parsed"),
                None,
                None,
            )
            .expect("analyzed");
        store
            .transition_application(
                app1,
                ApplicationState::FitApproved,
                "cli:score",
                Some("fit"),
                None,
                None,
            )
            .expect("fit");

        let events = store.list_application_events(app1).expect("events");
        assert_eq!(events.len(), 2);
        assert_eq!(events[0]["to_state"], "ANALYZED");
        assert_eq!(events[1]["to_state"], "FIT_APPROVED");

        store
            .save_dogfooding_log(&DogfoodingLog {
                id: None,
                application_id: Some(app1),
                job_url: "https://boards.greenhouse.io/acme/jobs/1".into(),
                requisition_id: None,
                company: "Acme".into(),
                job_title: "SWE Intern".into(),
                portal: "greenhouse".into(),
                stage: "prepare".into(),
                fit_decision: Some("strong_match".into()),
                fit_score: Some(91),
                research_sources_json: "[]".into(),
                resume_md_path: None,
                resume_pdf_path: None,
                resume_sha256: None,
                cover_letter_path: None,
                cover_letter_sha256: None,
                verification_passed: Some(true),
                verification_summary: Some("ok".into()),
                form_fields_json: "[]".into(),
                approval_snapshot_sha256: None,
                workflow_state: "DOCUMENTS_VERIFIED".into(),
                submission_receipt: None,
                failure_stage: Some("prefill".into()),
                failure_root_cause: Some("failed using key nvapi-SECRETKEY1234567890".into()),
                retry_safe: true,
                user_intervention_required: false,
                invalidates_previous_approval: false,
                recovery_action: Some("retry later".into()),
            })
            .expect("log1");
        store
            .save_dogfooding_log(&DogfoodingLog {
                id: None,
                application_id: Some(app2),
                job_url: "https://jobs.ashbyhq.com/beta/2".into(),
                requisition_id: None,
                company: "Beta".into(),
                job_title: "AI Intern".into(),
                portal: "ashby".into(),
                stage: "analyze".into(),
                fit_decision: None,
                fit_score: None,
                research_sources_json: "[]".into(),
                resume_md_path: None,
                resume_pdf_path: None,
                resume_sha256: None,
                cover_letter_path: None,
                cover_letter_sha256: None,
                verification_passed: None,
                verification_summary: None,
                form_fields_json: "[]".into(),
                approval_snapshot_sha256: None,
                workflow_state: "ANALYZED".into(),
                submission_receipt: None,
                failure_stage: None,
                failure_root_cause: None,
                retry_safe: true,
                user_intervention_required: false,
                invalidates_previous_approval: false,
                recovery_action: None,
            })
            .expect("log2");

        let app1_logs = store.list_dogfooding_logs(Some(app1), 10).expect("list");
        assert_eq!(app1_logs.len(), 1);
        let root_cause = app1_logs[0]
            .failure_root_cause
            .as_deref()
            .unwrap_or_default();
        assert!(!root_cause.contains("nvapi-SECRETKEY1234567890"));
    }
}
