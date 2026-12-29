//! Check scheduling: claims, stale reclaim, release, holds
//! (`SqliteCheckRepository`; PLAN.md section 3.4).

use std::path::Path;

use nyxmon_core::env::{MAX_CHECK_BATCH_SIZE, MIN_PROCESSING_LEASE_SECONDS};
use nyxmon_core::model::{Check, HeldCheck, NotificationState};
use rusqlite::{Connection, OptionalExtension, TransactionBehavior, params, params_from_iter};

use crate::actor::{Store, open_read_only};
use crate::error::StoreError;
use crate::rows::{
    CHECK_COLUMNS, decode_check_data, int_or_zero, row_to_check, select_notification_state,
    text_or_empty, truthy,
};
use crate::schema::{SchemaReport, verify_schema};

/// The stage at which a read-only check could not be loaded.
#[derive(Debug)]
pub enum ReadValidatedCheckError {
    VerifySchema(StoreError),
    InvalidSchema(SchemaReport),
    ReadCheck(StoreError),
}

/// Validate the schema and load one check on the same read-only SQLite snapshot.
/// The snapshot ends before the caller executes the check.
///
/// # Errors
/// Opening or verifying the database failed, the schema is incompatible, or
/// reading the row failed. A compatible schema with no matching row gives `Ok(None)`.
pub fn read_validated_check(
    path: &Path,
    check_id: i64,
) -> Result<Option<Check>, ReadValidatedCheckError> {
    read_check_after_schema(path, check_id, || {})
}

fn read_check_after_schema(
    path: &Path,
    check_id: i64,
    after_schema: impl FnOnce(),
) -> Result<Option<Check>, ReadValidatedCheckError> {
    let mut connection = open_read_only(path).map_err(ReadValidatedCheckError::VerifySchema)?;
    let snapshot = connection
        .transaction()
        .map_err(|err| ReadValidatedCheckError::VerifySchema(err.into()))?;
    let report = verify_schema(&snapshot).map_err(ReadValidatedCheckError::VerifySchema)?;
    if !report.is_ok() {
        return Err(ReadValidatedCheckError::InvalidSchema(report));
    }
    after_schema();
    select_check(&snapshot, check_id).map_err(ReadValidatedCheckError::ReadCheck)
}

fn validate_batch_size(batch_size: i64) -> Result<(), StoreError> {
    if !(1..=MAX_CHECK_BATCH_SIZE).contains(&batch_size) {
        return Err(StoreError::InvalidArgument("batch_size must be in 1..=100"));
    }
    Ok(())
}

/// `list_async`: every check, in table order.
pub(crate) fn list_checks(connection: &Connection) -> Result<Vec<Check>, StoreError> {
    let mut statement = connection.prepare(&format!("SELECT {CHECK_COLUMNS} FROM health_check"))?;
    let rows = statement.query_map([], row_to_check)?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

/// One check by id, from a read-only connection, as the claim would load it.
pub fn read_check(path: &Path, check_id: i64) -> Result<Option<Check>, StoreError> {
    let connection = open_read_only(path)?;
    select_check(&connection, check_id)
}

fn select_check(connection: &Connection, check_id: i64) -> Result<Option<Check>, StoreError> {
    let check = connection
        .query_row(
            &format!("SELECT {CHECK_COLUMNS} FROM health_check WHERE id = ?"),
            params![check_id],
            row_to_check,
        )
        .optional()?;
    Ok(check)
}

/// `list_due_checks_async`: atomically claim up to `batch_size` due checks.
///
/// Nothing schedules a check further ahead than its interval, so a later
/// time was written before the clock stepped back (or the interval was
/// shortened): the check is due now, not when the old time is reached.
pub(crate) fn claim_due_checks(
    connection: &mut Connection,
    now: i64,
    batch_size: i64,
) -> Result<Vec<Check>, StoreError> {
    validate_batch_size(batch_size)?;
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let mut claimed = {
        let mut statement = transaction.prepare(&format!(
            "UPDATE health_check
                SET status                = 'processing',
                    processing_started_at = ?,
                    claim_generation = lower(hex(randomblob(16)))
                WHERE id IN (SELECT id
                             FROM health_check
                             WHERE (next_check_time <= ?
                                    OR next_check_time > ? + MAX(1, check_interval))
                               AND status = 'idle'
                               AND disabled = 0
                             ORDER BY next_check_time ASC, id ASC
                             LIMIT ?
                )
                RETURNING {CHECK_COLUMNS}"
        ))?;
        let rows = statement.query_map(params![now, now, now, batch_size], row_to_check)?;
        rows.collect::<rusqlite::Result<Vec<_>>>()?
    };
    transaction.commit()?;
    // RETURNING does not preserve the subquery's order.
    claimed.sort_unstable_by_key(|check| (check.next_check_time, check.check_id));
    Ok(claimed)
}

/// `reclaim_stale_checks_async`: release up to `batch_size` claims whose
/// lease of `lease_seconds` expired, oldest first.
///
/// A claim without a start time, or with one more than a lease ahead (the
/// clock stepped back), gets one full lease from `now`.
///
/// The probe runs before the write transaction, as in Python (a `SELECT`
/// does not open an implicit transaction there), so an iteration without
/// stale claims takes no write lock.
pub(crate) fn reclaim_stale_checks(
    connection: &mut Connection,
    now: i64,
    lease_seconds: i64,
    batch_size: i64,
) -> Result<Vec<Check>, StoreError> {
    validate_batch_size(batch_size)?;
    if lease_seconds < MIN_PROCESSING_LEASE_SECONDS {
        return Err(StoreError::InvalidArgument(
            "lease_seconds must be at least 30",
        ));
    }
    let stale_before = now.saturating_sub(lease_seconds);
    let ahead_after = now.saturating_add(lease_seconds);
    let candidate = connection
        .query_row(
            "SELECT 1 FROM health_check
             WHERE status = 'processing'
               AND (COALESCE(processing_started_at, 0) <= 0
                    OR processing_started_at <= ?
                    OR processing_started_at > ?)
             LIMIT 1",
            [stale_before, ahead_after],
            |_| Ok(()),
        )
        .optional()?;
    if candidate.is_none() {
        return Ok(Vec::new());
    }
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let reclaimed = {
        let mut statement = transaction.prepare(&format!(
            "UPDATE health_check
                SET status = 'idle', processing_started_at = 0
                WHERE id IN (
                    SELECT id FROM health_check
                    WHERE status = 'processing'
                      AND processing_started_at > 0
                      AND processing_started_at <= ?
                    ORDER BY processing_started_at ASC, id ASC
                    LIMIT ?
                )
                RETURNING {CHECK_COLUMNS}"
        ))?;
        let rows = statement.query_map(params![stale_before, batch_size], row_to_check)?;
        rows.collect::<rusqlite::Result<Vec<_>>>()?
    };
    // Expired claims take priority; stamp the other rows by ID using the remaining
    // write allowance. Empty reclaim output ends this collector sweep, but later
    // iterations keep repairing the backlog without holding one unbounded lock.
    transaction.execute(
        "UPDATE health_check SET processing_started_at = ?
         WHERE id IN (
             SELECT id FROM health_check
             WHERE status = 'processing'
               AND (COALESCE(processing_started_at, 0) <= 0
                    OR processing_started_at > ?)
             ORDER BY id ASC LIMIT ?
         )",
        params![
            now,
            ahead_after,
            batch_size - i64::try_from(reclaimed.len()).unwrap_or(batch_size)
        ],
    )?;
    transaction.commit()?;
    Ok(reclaimed)
}

/// `release_claims_async`: hand this process's own claims back on shutdown.
/// Only a claim still carrying the exact nonempty generation is released.
pub(crate) fn release_claims(
    connection: &mut Connection,
    now: i64,
    claims: &[(i64, String)],
) -> Result<usize, StoreError> {
    if claims.is_empty() {
        return Ok(0);
    }
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let mut released = 0;
    {
        let mut statement = transaction.prepare(
            "UPDATE health_check
                SET status = 'idle', processing_started_at = 0,
                    next_check_time = ? + MAX(1, check_interval)
                WHERE id = ? AND status = 'processing'
                  AND claim_generation = ? AND ? <> ''",
        )?;
        for (check_id, generation) in claims {
            released += statement.execute(params![now, check_id, generation, generation])?;
        }
    }
    transaction.commit()?;
    Ok(released)
}

/// `_acknowledge_notification_attempt_async`.
fn acknowledge_notification_attempt(
    connection: &mut Connection,
    check_id: i64,
    attempt_seq: i64,
) -> Result<bool, StoreError> {
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let changed = transaction.execute(
        "UPDATE check_notification_state SET attempt_at = 0
            WHERE check_id = ? AND attempt_seq = ? AND attempt_at <> 0",
        [check_id, attempt_seq],
    )?;
    transaction.commit()?;
    Ok(changed > 0)
}

/// `list_held_checks_async`: every check with `held_since > 0`, by id.
fn list_held_checks(connection: &Connection) -> Result<Vec<HeldCheck>, StoreError> {
    let mut statement = connection.prepare(
        "SELECT hc.id, hc.data, hc.status, hc.disabled, hc.next_check_time,
                ns.held_since
            FROM check_notification_state AS ns
            JOIN health_check AS hc ON hc.id = ns.check_id
            WHERE ns.held_since > 0
            ORDER BY hc.id ASC",
    )?;
    let rows = statement.query_map([], |row| {
        Ok(HeldCheck {
            check_id: int_or_zero(row, 0)?,
            data: decode_check_data(row.get_ref(1)?),
            status: text_or_empty(row, 2)?,
            disabled: truthy(row, 3)?,
            next_check_time: int_or_zero(row, 4)?,
            held_since: int_or_zero(row, 5)?,
        })
    })?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

fn count(connection: &Connection, sql: &str, params: &[i64]) -> Result<i64, StoreError> {
    let value = connection.query_row(sql, params_from_iter(params), |row| int_or_zero(row, 0))?;
    Ok(value)
}

/// `reschedule_checks_async`: pull idle, enabled checks forward to `run_at`
/// (never delays a check that is already due earlier).
fn reschedule_checks(
    connection: &mut Connection,
    check_ids: &[i64],
    run_at: i64,
) -> Result<usize, StoreError> {
    if check_ids.is_empty() {
        return Ok(0);
    }
    // Two parameters are reserved for the due time. Use the connection's
    // actual limit (which embedding callers can lower), with a small SQL cap.
    let limit = connection.limit(rusqlite::limits::Limit::SQLITE_LIMIT_VARIABLE_NUMBER)?;
    if limit <= 2 {
        return Err(StoreError::InvalidArgument(
            "reschedule needs at least three SQL variables",
        ));
    }
    let chunk_size = ((limit - 2) as usize).min(500);
    let mut ids = check_ids.to_vec();
    ids.sort_unstable();
    ids.dedup();
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let mut changed = 0;
    for chunk in ids.chunks(chunk_size) {
        let placeholders = vec!["?"; chunk.len()].join(",");
        let sql = format!(
            "UPDATE health_check SET next_check_time = ?
                WHERE id IN ({placeholders})
                  AND status = 'idle'
                  AND disabled = 0
                  AND next_check_time > ?"
        );
        let values = std::iter::once(run_at)
            .chain(chunk.iter().copied())
            .chain([run_at]);
        changed += transaction.execute(&sql, params_from_iter(values))?;
    }
    transaction.commit()?;
    Ok(changed)
}

impl Store {
    /// Every check (`list_async`; startup validation, lease estimation).
    pub async fn list_checks(&self) -> Result<Vec<Check>, StoreError> {
        self.call(|connection| list_checks(connection)).await
    }

    /// Claim up to `batch_size` due checks at `now` (`list_due_checks_async`;
    /// the collector passes its execution admission,
    /// `min(check_batch_size(), 5)`).
    pub async fn claim_due_checks(
        &self,
        now: i64,
        batch_size: i64,
    ) -> Result<Vec<Check>, StoreError> {
        self.call(move |connection| claim_due_checks(connection, now, batch_size))
            .await
    }

    /// Reclaim up to `batch_size` expired leases (`reclaim_stale_checks_async`).
    /// Returned checks have `processing_started_at = claim_started_at = 0`.
    pub async fn reclaim_stale_checks(
        &self,
        now: i64,
        lease_seconds: i64,
        batch_size: i64,
    ) -> Result<Vec<Check>, StoreError> {
        self.call(move |connection| {
            reclaim_stale_checks(connection, now, lease_seconds, batch_size)
        })
        .await
    }

    /// Release this process's claims on shutdown (`release_claims_async`);
    /// returns how many rows were released.
    pub async fn release_claims(&self, now: i64, claims: &[Check]) -> Result<usize, StoreError> {
        let claims: Vec<(i64, String)> = claims
            .iter()
            .map(|check| (check.check_id, check.claim_generation.clone()))
            .collect();
        self.call(move |connection| release_claims(connection, now, &claims))
            .await
    }

    /// The notification state of a check; a missing row reads as zeros.
    pub async fn get_notification_state(
        &self,
        check_id: i64,
    ) -> Result<NotificationState, StoreError> {
        self.call(move |connection| select_notification_state(connection, check_id))
            .await
    }

    /// Clear the pending delivery marker of attempt `attempt_seq`
    /// (`_acknowledge_notification_attempt_async`).
    pub async fn acknowledge_notification_attempt(
        &self,
        check_id: i64,
        attempt_seq: i64,
    ) -> Result<bool, StoreError> {
        self.call(move |connection| {
            acknowledge_notification_attempt(connection, check_id, attempt_seq)
        })
        .await
    }

    /// Checks held by a site dependency (`list_held_checks_async`).
    pub async fn list_held_checks(&self) -> Result<Vec<HeldCheck>, StoreError> {
        self.call(|connection| list_held_checks(connection)).await
    }

    /// `count_held_checks_async`.
    pub async fn count_held_checks(&self) -> Result<i64, StoreError> {
        self.call(|connection| {
            count(
                connection,
                "SELECT COUNT(*) FROM check_notification_state WHERE held_since > 0",
                &[],
            )
        })
        .await
    }

    /// Executions claimed before `epoch` that are still in flight
    /// (`count_processing_claims_before_async`).
    pub async fn count_processing_claims_before(&self, epoch: i64) -> Result<i64, StoreError> {
        self.call(move |connection| {
            count(
                connection,
                "SELECT COUNT(*) FROM health_check
                    WHERE status = 'processing'
                      AND processing_started_at > 0
                      AND processing_started_at < ?",
                &[epoch],
            )
        })
        .await
    }

    /// Pull idle, enabled checks forward to `run_at` (`reschedule_checks_async`).
    pub async fn reschedule_checks(
        &self,
        check_ids: &[i64],
        run_at: i64,
    ) -> Result<usize, StoreError> {
        let check_ids = check_ids.to_vec();
        self.call(move |connection| reschedule_checks(connection, &check_ids, run_at))
            .await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rusqlite::limits::Limit;

    fn snapshot_fixture(path: &Path) -> Connection {
        let connection = Connection::open(path).unwrap();
        connection
            .execute_batch(concat!(
                "BEGIN;",
                include_str!("../../../fixtures/schema/schema.sql"),
                "INSERT INTO service (id, name) VALUES (1, 'service');
                 INSERT INTO health_check (id, service_id, name, check_type, url,
                     check_interval, next_check_time, processing_started_at, status, disabled, data)
                 VALUES (1, 1, 'admitted', 'http', '', 60, 0, 0, 'idle', 0, '{}');
                 COMMIT;"
            ))
            .unwrap();
        connection
    }

    #[test]
    fn pending_and_claimed_checks_decode_status_once() {
        use crate::rows::CHECK_STATUS_READS;

        let dir = tempfile::tempdir().unwrap();
        let mut connection = snapshot_fixture(&dir.path().join("db.sqlite3"));

        CHECK_STATUS_READS.set(0);
        let pending = select_check(&connection, 1).unwrap().unwrap();
        assert_eq!(pending.status, "idle");
        assert!(!pending.claim_is_processing);
        assert_eq!(CHECK_STATUS_READS.get(), 1, "pending row");

        CHECK_STATUS_READS.set(0);
        let [claimed] = claim_due_checks(&mut connection, 100, 1)
            .unwrap()
            .try_into()
            .unwrap();
        assert_eq!(claimed.status, "processing");
        assert!(claimed.claim_is_processing);
        assert_eq!(CHECK_STATUS_READS.get(), 1, "claimed row");
    }

    #[test]
    fn validated_check_uses_admitted_file_after_path_replacement() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("db.sqlite3");
        let replacement = dir.path().join("replacement.sqlite3");
        drop(snapshot_fixture(&path));
        snapshot_fixture(&replacement)
            .execute_batch(
                "DELETE FROM django_migrations;
                 UPDATE health_check SET name = 'replacement';",
            )
            .unwrap();

        let check = read_check_after_schema(&path, 1, || {
            std::fs::rename(&replacement, &path).unwrap();
        })
        .unwrap()
        .unwrap();

        assert_eq!(check.name, "admitted");
    }

    #[test]
    fn validated_check_uses_admitted_snapshot_after_wal_commit() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("db.sqlite3");
        let writer = snapshot_fixture(&path);
        writer.execute_batch("PRAGMA journal_mode = WAL").unwrap();

        let check = read_check_after_schema(&path, 1, || {
            writer
                .execute_batch(
                    "BEGIN;
                     DELETE FROM django_migrations;
                     UPDATE health_check SET name = 'updated';
                     COMMIT;",
                )
                .unwrap();
        })
        .unwrap()
        .unwrap();

        assert_eq!(check.name, "admitted");
    }

    fn fixture() -> Connection {
        let connection = Connection::open_in_memory().unwrap();
        connection
            .execute_batch(
                "CREATE TABLE health_check (
                id INTEGER PRIMARY KEY, status TEXT, disabled INTEGER, next_check_time INTEGER
             );
             WITH RECURSIVE ids(id) AS (VALUES(1) UNION ALL SELECT id+1 FROM ids WHERE id<20)
             INSERT INTO health_check SELECT id, 'idle', 0, 9000 FROM ids;
             UPDATE health_check SET status = 'processing' WHERE id = 2;
             UPDATE health_check SET disabled = 1 WHERE id = 3;
             UPDATE health_check SET next_check_time = 100 WHERE id = 4;",
            )
            .unwrap();
        connection
            .set_limit(Limit::SQLITE_LIMIT_VARIABLE_NUMBER, 6)
            .unwrap();
        connection
    }

    fn due(connection: &Connection, at: i64) -> Vec<i64> {
        connection
            .prepare("SELECT id FROM health_check WHERE next_check_time = ? ORDER BY id")
            .unwrap()
            .query_map([at], |row| row.get(0))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap()
    }

    #[test]
    fn held_rechecks_fit_connection_parameter_limit_and_count_unique_changes() {
        let mut connection = fixture();
        let ids: Vec<_> = (1..=20).chain(1..=20).chain([99]).collect();
        assert_eq!(reschedule_checks(&mut connection, &ids, 5000).unwrap(), 17);
        assert_eq!(
            due(&connection, 5000),
            (1..=20)
                .filter(|id| ![2, 3, 4].contains(id))
                .collect::<Vec<_>>()
        );
        assert_eq!(reschedule_checks(&mut connection, &ids, 5000).unwrap(), 0);
        assert_eq!(due(&connection, 100), [4]);
    }

    #[test]
    fn held_recheck_middle_chunk_failure_rolls_back_prior_chunks() {
        let mut connection = fixture();
        connection
            .execute_batch(
                "CREATE TRIGGER reject_recheck BEFORE UPDATE ON health_check WHEN OLD.id = 9
             BEGIN SELECT RAISE(ABORT, 'synthetic middle chunk failure'); END;",
            )
            .unwrap();
        let error =
            reschedule_checks(&mut connection, &(1..=20).collect::<Vec<_>>(), 5000).unwrap_err();
        assert!(
            error.to_string().contains("synthetic middle chunk failure"),
            "{error}"
        );
        assert!(due(&connection, 5000).is_empty());
        assert_eq!(due(&connection, 9000).len(), 19);
    }
}
