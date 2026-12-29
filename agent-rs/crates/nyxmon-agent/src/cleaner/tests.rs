//! Counterparts of `tests/unit/cleaner_test.py`.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use super::*;
use crate::logging;
use crate::testutil::TestDb;

/// Reports a fixed sequence of deleted counts (`_FakeResults`); an
/// `Err` entry fails that batch.
#[derive(Clone, Default)]
struct FakeResults {
    counts: Arc<Mutex<Vec<Result<CleanupBatch, ()>>>>,
    calls: Arc<Mutex<Vec<(i64, i64)>>>,
}

impl FakeResults {
    fn new(counts: impl IntoIterator<Item = usize>) -> Self {
        Self::with_batches(counts.into_iter().map(|results_deleted| {
            Ok(CleanupBatch {
                results_deleted,
                sessions_deleted: 0,
            })
        }))
    }

    fn with_batches(batches: impl IntoIterator<Item = Result<CleanupBatch, ()>>) -> Self {
        Self {
            counts: Arc::new(Mutex::new(batches.into_iter().collect())),
            ..Self::default()
        }
    }

    fn calls(&self) -> Vec<(i64, i64)> {
        self.calls.lock().unwrap().clone()
    }
}

impl ResultsPruner for FakeResults {
    async fn delete_old_results(
        &self,
        retention: i64,
        batch: i64,
    ) -> Result<CleanupBatch, StoreError> {
        self.calls.lock().unwrap().push((retention, batch));
        let mut counts = self.counts.lock().unwrap();
        if counts.is_empty() {
            return Ok(CleanupBatch::default());
        }
        counts
            .remove(0)
            .map_err(|()| StoreError::Json("database is locked".to_owned()))
    }
}

fn cleaner(results: &FakeResults, retention: i64, batch: i64, max: i64) -> Cleaner<FakeResults> {
    Cleaner::new(results.clone(), 3600, retention, batch, max).unwrap()
}

#[tokio::test]
async fn a_cycle_drains_full_batches_until_a_short_batch() {
    let results = FakeResults::new([100, 100, 100, 37]);
    let cleaner = cleaner(&results, 60, 100, DEFAULT_MAX_BATCHES_PER_CYCLE);
    assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 337);
    assert_eq!(results.calls(), [(60, 100); 4]);
}

#[tokio::test]
async fn a_cycle_stops_after_one_call_when_nothing_expired() {
    let results = FakeResults::new([0]);
    let cleaner = cleaner(&results, 86400, 100, DEFAULT_MAX_BATCHES_PER_CYCLE);
    let (capture, _guard) = logging::capture();
    assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 0);
    assert_eq!(results.calls().len(), 1);
    assert!(capture.lines().is_empty());
}

#[tokio::test]
async fn the_cycle_cap_stops_a_runaway_loop() {
    let results = FakeResults::new([50; 1000]);
    let cleaner = cleaner(&results, 86400, 50, 3);
    let (capture, _guard) = logging::capture();
    assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 150);
    assert_eq!(results.calls().len(), 3);
    assert_eq!(
        capture.messages(),
        [
            "Cleaned up 150 old check results and 0 expired sessions in 3 batch(es)",
            "Result cleanup stopped after 3 batches (150 check results, 0 expired sessions); \
             the remaining backlog is deleted next cycle",
        ]
    );
    assert_eq!(capture.lines()[1].level, "WARNING");
    assert_eq!(capture.lines()[1].logger, "nyxmon.adapters.cleaner");
}

#[tokio::test]
async fn a_session_only_cycle_logs_progress_and_warns_only_at_the_cap() {
    for (cap, last_batch, sessions_deleted) in [(2, 50, 100), (3, 7, 57)] {
        let results = FakeResults::with_batches([50, last_batch].map(|sessions_deleted| {
            Ok(CleanupBatch {
                results_deleted: 0,
                sessions_deleted,
            })
        }));
        let cleaner = cleaner(&results, 86400, 50, cap);
        let (capture, _guard) = logging::capture();

        assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 0);
        assert_eq!(results.calls(), [(86400, 50); 2]);
        let lines = capture.lines();
        assert_eq!(lines.len(), if cap == 2 { 2 } else { 1 });
        assert_eq!(lines[0].level, "INFO");
        assert_eq!(
            lines[0].message,
            format!(
                "Cleaned up 0 old check results and {sessions_deleted} expired sessions in 2 batch(es)"
            )
        );
        if cap == 2 {
            assert_eq!(lines[1].level, "WARNING");
            assert_eq!(
                lines[1].message,
                "Result cleanup stopped after 2 batches (0 check results, 100 expired sessions); \
                 the remaining backlog is deleted next cycle"
            );
        }
    }
}

#[tokio::test]
async fn a_cycle_logs_the_total_deleted() {
    let results = FakeResults::new([10, 4]);
    let cleaner = cleaner(&results, 86400, 10, DEFAULT_MAX_BATCHES_PER_CYCLE);
    let (capture, _guard) = logging::capture();
    cleaner.run_cleanup_cycle().await.unwrap();
    assert_eq!(
        capture.lines()[0],
        logging::LogLine {
            level: "INFO",
            logger: "nyxmon.adapters.cleaner".to_owned(),
            message: "Cleaned up 14 old check results and 0 expired sessions in 2 batch(es)"
                .to_owned(),
        }
    );
}

#[test]
fn non_positive_limits_are_rejected() {
    let results = FakeResults::default();
    assert_eq!(
        Cleaner::new(results.clone(), 3600, 86400, 0, 100).err(),
        Some(CleanerConfigError("batch_size must be in 1..=1000"))
    );
    assert_eq!(
        Cleaner::new(results, 3600, 86400, 1, 0).err(),
        Some(CleanerConfigError(
            "max_batches_per_cycle must be at least 1"
        ))
    );
}

#[tokio::test(start_paused = true)]
async fn the_loop_runs_a_cycle_at_once_and_survives_errors() {
    let results = FakeResults::new([5, 5, 2, 0, 1]);
    results.counts.lock().unwrap()[3] = Err(());
    let cleaner = Cleaner::new(results.clone(), 3600, 86400, 5, 100).unwrap();
    let (capture, _guard) = logging::capture();
    let run = cleaner.run();
    tokio::pin!(run);
    // The first cycle runs at once.
    assert!(
        tokio::time::timeout(Duration::from_secs(1), &mut run)
            .await
            .is_err()
    );
    assert_eq!(results.calls().len(), 3);
    // The next cycle, an interval later, fails and is logged; the one after
    // runs normally.
    assert!(
        tokio::time::timeout(Duration::from_secs(7200), &mut run)
            .await
            .is_err()
    );
    assert_eq!(results.calls().len(), 5);
    assert_eq!(
        capture.messages(),
        [
            "Cleaned up 12 old check results and 0 expired sessions in 3 batch(es)",
            "Error during result cleanup after 0 completed batch(es) (0 check results, \
             0 expired sessions): database is locked",
            "Cleaned up 1 old check results and 0 expired sessions in 1 batch(es)",
        ]
    );
}

#[tokio::test]
async fn a_later_batch_error_logs_only_completed_work_and_propagates() {
    let results = FakeResults::with_batches([
        Ok(CleanupBatch {
            results_deleted: 5,
            sessions_deleted: 3,
        }),
        Err(()),
        Ok(CleanupBatch {
            results_deleted: 2,
            sessions_deleted: 1,
        }),
    ]);
    let cleaner = cleaner(&results, 86400, 5, 100);
    let (capture, _guard) = logging::capture();

    assert!(matches!(
        cleaner.run_cleanup_cycle().await,
        Err(StoreError::Json(message)) if message == "database is locked"
    ));
    assert_eq!(results.calls(), [(86400, 5); 2]);
    assert_eq!(
        capture.lines(),
        [logging::LogLine {
            level: "ERROR",
            logger: "nyxmon.adapters.cleaner".to_owned(),
            message: "Error during result cleanup after 1 completed batch(es) (5 check results, \
                      3 expired sessions): database is locked"
                .to_owned(),
        }]
    );
}

#[tokio::test]
async fn a_result_delete_error_reports_committed_sessions_and_can_retry() {
    let db = TestDb::new();
    db.insert(&crate::testutil::check(1));
    db.execute(
        "INSERT INTO django_session VALUES
         ('expired-1', '', '2000-01-01 00:00:00'),
         ('expired-2', '', '2000-01-02 00:00:00'),
         ('expired-3', '', '2000-01-03 00:00:00'),
         ('live', '', '2999-01-01 00:00:00');
         INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES
         (1, 1, 'ok', '{}', '2000-01-01 00:00:00'),
         (2, 1, 'ok', '{}', '2000-01-01 00:00:00'),
         (3, 1, 'ok', '{}', '2000-01-01 00:00:00');
         CREATE TRIGGER reject_result_delete BEFORE DELETE ON check_result
         WHEN OLD.id = 3
         BEGIN
             SELECT RAISE(ABORT, 'result deletion blocked');
         END;",
    );
    let cleaner = Cleaner::new(db.store(), 3600, 86400, 2, 100).unwrap();
    let (capture, _guard) = logging::capture();

    let error = cleaner.run_cleanup_cycle().await.unwrap_err();
    assert!(matches!(
        error,
        StoreError::Sqlite(rusqlite::Error::SqliteFailure(_, Some(message)))
            if message == "result deletion blocked"
    ));
    let connection = db.raw();
    assert_eq!(
        connection
            .query_row(
                "SELECT group_concat(session_key) FROM django_session",
                [],
                |row| row.get::<_, String>(0)
            )
            .unwrap(),
        "live"
    );
    assert_eq!(db.results().len(), 1);
    assert_eq!(
        capture.messages(),
        [
            "Error during result cleanup after 1 completed batch(es) (2 check results, \
             3 expired sessions): result deletion blocked"
        ]
    );

    db.execute("DROP TRIGGER reject_result_delete");
    assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 1);
    assert!(db.results().is_empty());
    assert_eq!(
        capture.messages().last().unwrap(),
        "Cleaned up 1 old check results and 0 expired sessions in 1 batch(es)"
    );
}

#[tokio::test]
async fn a_cycle_drains_an_sqlite_backlog() {
    let db = TestDb::new();
    db.execute(
        "INSERT INTO health_check (id, service_id, name, check_type, url, check_interval,
            next_check_time, processing_started_at, status, disabled, data)
         VALUES (1, 1, 'c', 'http', 'https://example.test', 60, 0, 0, 'idle', 0, '{}')",
    );
    let mut connection = db.raw();
    let tx = connection.transaction().unwrap();
    for id in 1..=2510 {
        let age = if id <= 2500 { "-2 days" } else { "-1 minutes" };
        tx.execute(
            "INSERT INTO check_result (id, health_check_id, status, data, created_at)
             VALUES (?, 1, 'ok', '{}', datetime('now', ?))",
            rusqlite::params![id, age],
        )
        .unwrap();
    }
    tx.commit().unwrap();
    let cleaner = Cleaner::new(db.store(), 3600, 86400, 1000, 100).unwrap();
    assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 2500);
    let mut statement = connection
        .prepare("SELECT id FROM check_result ORDER BY id")
        .unwrap();
    let remaining: Vec<i64> = statement
        .query_map([], |row| row.get(0))
        .unwrap()
        .collect::<rusqlite::Result<_>>()
        .unwrap();
    assert_eq!(remaining, (2501..=2510).collect::<Vec<_>>());
}

#[test]
fn invalid_retention_or_interval_never_reaches_the_pruner() {
    let results = FakeResults::default();
    for value in [-1, 0] {
        assert!(Cleaner::new(results.clone(), 3600, value, 100, 100).is_err());
        assert!(Cleaner::new(results.clone(), value, 86400, 100, 100).is_err());
    }
    assert!(results.calls().is_empty());
}

#[tokio::test]
async fn session_backlogs_drain_even_with_fewer_than_one_batch_of_results() {
    for expired_results in [0, 1] {
        for budget in [2, 10] {
            let db = TestDb::new();
            db.insert(&crate::testutil::check(1));
            let mut connection = db.raw();
            let tx = connection.transaction().unwrap();
            for id in 0..7 {
                tx.execute(
                    "INSERT INTO django_session VALUES (?, '', '2000-01-01 00:00:00')",
                    [format!("expired-{id}")],
                )
                .unwrap();
            }
            tx.execute(
                "INSERT INTO django_session VALUES ('live', '', '2999-01-01 00:00:00')",
                [],
            )
            .unwrap();
            for id in 0..expired_results {
                tx.execute(
                    "INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES (?, 1, 'ok', '{}', '2000-01-01 00:00:00')",
                    [id],
                )
                .unwrap();
            }
            tx.execute(
                "INSERT INTO check_result (id, health_check_id, status, data, created_at) VALUES (99, 1, 'ok', '{}', '2999-01-01 00:00:00')",
                [],
            )
            .unwrap();
            tx.commit().unwrap();
            let cleaner = Cleaner::new(db.store(), 3600, 86400, 2, budget).unwrap();
            assert_eq!(
                cleaner.run_cleanup_cycle().await.unwrap(),
                expired_results as u64
            );
            let sessions: i64 = connection
                .query_row("SELECT COUNT(*) FROM django_session", [], |r| r.get(0))
                .unwrap();
            assert_eq!(sessions, if budget == 2 { 4 } else { 1 });
            assert_eq!(cleaner.run_cleanup_cycle().await.unwrap(), 0);
            assert_eq!(
                connection
                    .query_row("SELECT session_key FROM django_session", [], |r| r
                        .get::<_, String>(0))
                    .unwrap(),
                "live"
            );
            assert_eq!(db.results().len(), 1);
        }
    }
}

#[test]
fn oversized_batches_are_rejected_before_pruning() {
    let results = FakeResults::default();
    assert!(Cleaner::new(results.clone(), 3600, 86400, 1001, 100).is_err());
    assert!(Cleaner::new(results.clone(), 3600, 86400, 1000, 100).is_ok());
    assert!(results.calls().is_empty());
}
