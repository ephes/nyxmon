//! Result handling (`service_layer/handlers.py:add_check_result` and the
//! `result_received` callback of `execute_checks`; PLAN.md 3.4, 5.3).
//!
//! Per sample: maintenance suppression (fetched once, only for error and
//! warning samples that are neither forced nor collector-internal), then up
//! to [`MAX_NOTIFICATION_STATE_ATTEMPTS`] rounds of read state, decide,
//! persist with the compare-and-swap transition, then the notification and
//! its acknowledgement. A raised delivery error is logged separately from
//! result handling failures. Neither stops sibling results.

use std::fmt;
use std::future::Future;
use std::pin::Pin;
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use nyxmon_checks::suppression_fetch::fetch_payload;
use nyxmon_core::decision::{DecisionContext, SiteLimits, decide};
use nyxmon_core::env::{Env, delivery_retry_seconds, notify_immediate_cooldown_seconds};
use nyxmon_core::log::WarnOnce;
use nyxmon_core::model::{Check, CheckResult, NotificationState, ResultStatus};
use nyxmon_core::pyjson::{PyJson, PyNumError, py_truthy};
use nyxmon_core::site::SiteSnapshot;
use nyxmon_core::suppression::{SuppressionRequest, evaluate, suppression_request};
use nyxmon_notify::{Notifier, NotifyRaised};
use nyxmon_store::{PersistRequest, Store, StoreError};

/// `MAX_NOTIFICATION_STATE_ATTEMPTS`.
pub const MAX_NOTIFICATION_STATE_ATTEMPTS: usize = 3;
/// Pause before a save the database refused is tried once more. A lock was
/// already waited for (the busy timeout of the store).
const SAVE_RETRY_DELAY: Duration = Duration::from_secs(1);

/// The store operations of the result path.
pub trait ResultStore: Send + Sync + 'static {
    fn get_notification_state(
        &self,
        check_id: i64,
    ) -> impl Future<Output = Result<NotificationState, StoreError>> + Send;

    fn persist_check_result(
        &self,
        request: PersistRequest,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send;

    fn acknowledge_notification_attempt(
        &self,
        check_id: i64,
        attempt_seq: i64,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send;
}

impl ResultStore for Store {
    fn get_notification_state(
        &self,
        check_id: i64,
    ) -> impl Future<Output = Result<NotificationState, StoreError>> + Send {
        Store::get_notification_state(self, check_id)
    }

    fn persist_check_result(
        &self,
        request: PersistRequest,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send {
        Store::persist_check_result(self, request)
    }

    fn acknowledge_notification_attempt(
        &self,
        check_id: i64,
        attempt_seq: i64,
    ) -> impl Future<Output = Result<bool, StoreError>> + Send {
        Store::acknowledge_notification_attempt(self, check_id, attempt_seq)
    }
}

/// `int(time.time())`.
pub type Clock = Arc<dyn Fn() -> i64 + Send + Sync>;

/// The wall clock in whole seconds.
pub fn system_clock() -> Clock {
    Arc::new(|| {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |elapsed| {
                i64::try_from(elapsed.as_secs()).unwrap_or(i64::MAX)
            })
    })
}

/// The maintenance-suppression fetch: the decoded payload, or `None` on any
/// failure (fail open).
pub type SuppressionFetch = Arc<
    dyn Fn(SuppressionRequest) -> Pin<Box<dyn Future<Output = Option<PyJson>> + Send>>
        + Send
        + Sync,
>;

/// `_fetch_payload` over HTTP, one fresh session per fetch.
pub fn http_suppression_fetch() -> SuppressionFetch {
    Arc::new(|request| Box::pin(async move { fetch_payload(&request).await }))
}

/// Where the result handler reads the site connectivity state from
/// (`SiteStateProvider`).
pub trait SiteState: Send + Sync {
    /// The latest snapshot; `None` when nothing is observed.
    fn snapshot(&self) -> Option<SiteSnapshot>;
    /// The hold bounds (`_site_config`).
    fn limits(&self) -> SiteLimits;
}

/// `NullSiteState`: site connectivity off, nothing is ever held.
#[derive(Clone, Copy, Debug, Default)]
pub struct NullSiteState;

impl SiteState for NullSiteState {
    fn snapshot(&self) -> Option<SiteSnapshot> {
        None
    }

    fn limits(&self) -> SiteLimits {
        SiteLimits::default()
    }
}

/// An exception escaping `add_check_result`.
#[derive(Debug)]
pub enum HandlerError {
    Store(StoreError),
    /// A Python number conversion that raises in the suppression path.
    Value(PyNumError),
    /// The notifier raised (PLAN.md 4.2 `NotifyRaised`).
    Notify(NotifyRaised),
}

impl fmt::Display for HandlerError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            HandlerError::Store(err) => write!(f, "{err}"),
            HandlerError::Value(err) => write!(f, "{}: {err}", err.python_class()),
            HandlerError::Notify(err) => write!(f, "{err}"),
        }
    }
}

impl std::error::Error for HandlerError {}

impl From<StoreError> for HandlerError {
    fn from(err: StoreError) -> Self {
        HandlerError::Store(err)
    }
}

impl From<PyNumError> for HandlerError {
    fn from(err: PyNumError) -> Self {
        HandlerError::Value(err)
    }
}

impl From<NotifyRaised> for HandlerError {
    fn from(err: NotifyRaised) -> Self {
        HandlerError::Notify(err)
    }
}

/// The persistence outcome and any error raised while delivering its notification.
pub(crate) struct ResultReceipt {
    pub(crate) persisted: bool,
    notification_triggered: bool,
    notification_error: Option<NotifyRaised>,
}

/// The result handler of one agent process.
pub struct ResultHandler<S> {
    store: S,
    notifier: Arc<dyn Notifier>,
    env: Arc<Env>,
    warnings: Arc<WarnOnce>,
    site: Arc<dyn SiteState>,
    clock: Clock,
    fetch: SuppressionFetch,
}

impl<S: ResultStore> ResultHandler<S> {
    /// A handler on the wall clock, without site connectivity, fetching
    /// suppression payloads over HTTP.
    pub fn new(
        store: S,
        notifier: Arc<dyn Notifier>,
        env: Arc<Env>,
        warnings: Arc<WarnOnce>,
    ) -> Self {
        ResultHandler {
            store,
            notifier,
            env,
            warnings,
            site: Arc::new(NullSiteState),
            clock: system_clock(),
            fetch: http_suppression_fetch(),
        }
    }

    pub fn with_clock(mut self, clock: Clock) -> Self {
        self.clock = clock;
        self
    }

    pub fn with_site_state(mut self, site: Arc<dyn SiteState>) -> Self {
        self.site = site;
        self
    }

    pub fn with_suppression_fetch(mut self, fetch: SuppressionFetch) -> Self {
        self.fetch = fetch;
        self
    }

    pub fn store(&self) -> &S {
        &self.store
    }

    /// The process notifier (also used for collector incidents).
    pub fn notifier(&self) -> &Arc<dyn Notifier> {
        &self.notifier
    }

    /// The process-wide warn-once state.
    pub fn warnings(&self) -> &Arc<WarnOnce> {
        &self.warnings
    }

    /// `int(time.time())` of this handler.
    pub fn now(&self) -> i64 {
        (self.clock)()
    }

    /// `execute_checks.result_received`: schedule the next run of `check`
    /// and record `result`; a failure is logged. Returns whether the claim is
    /// settled: `false` when the result could not be stored.
    pub async fn receive(&self, mut check: Check, result: CheckResult) -> bool {
        check.schedule_next_check(self.now());
        let check_id = result.check_id;
        match self
            .add_check_result_with_receipt(&check, result, false)
            .await
        {
            Ok(ResultReceipt {
                notification_error: Some(err),
                ..
            }) => {
                tracing::error!(
                    target: "nyxmon.service_layer.handlers",
                    "notification delivery failed for persisted result check_id={check_id}\n{err}"
                );
                true
            }
            Ok(_) => true,
            Err(err) => {
                tracing::error!(
                    target: "nyxmon.service_layer.handlers",
                    "result handling failed for check_id={check_id}\n{err}"
                );
                false
            }
        }
    }

    /// `notification_suppression_details(check)`: fetched only when
    /// configured.
    async fn suppression_details(
        &self,
        check: &Check,
    ) -> Result<Option<nyxmon_core::pyjson::PyDict>, PyNumError> {
        let Some(request) = suppression_request(&check.data)? else {
            return Ok(None);
        };
        let url = request.url.clone();
        let Some(payload) = (self.fetch)(request).await else {
            return Ok(None);
        };
        let Some(config) = check
            .data
            .get("notification_suppression")
            .and_then(PyJson::as_dict)
        else {
            return Ok(None);
        };
        evaluate(config, &url, &payload, self.now())
    }

    /// Store the sample of a claim, once more after an SQLite error (a lock
    /// outlasting the busy timeout, a short I/O error). The claim makes the
    /// repeat safe: if the first save did commit, the claim is completed and
    /// the store drops the second sample. A forced or reclaimed sample has no
    /// such fence and is saved only once.
    async fn persist(&self, request: PersistRequest) -> Result<bool, StoreError> {
        if !(request.complete_check && request.check.claim_is_processing) {
            return self.store.persist_check_result(request).await;
        }
        match self.store.persist_check_result(request.clone()).await {
            Err(err @ StoreError::Sqlite(_)) => {
                tracing::warn!(
                    target: "nyxmon.service_layer.handlers",
                    "storing the result failed for check_id={}; trying once more\n{err}",
                    request.check.check_id
                );
                tokio::time::sleep(SAVE_RETRY_DELAY).await;
                self.store.persist_check_result(request).await
            }
            outcome => outcome,
        }
    }

    /// `add_check_result`: persist the sample and alert about it when policy
    /// and site state allow. Returns whether a notification was triggered.
    ///
    /// # Errors
    /// Store failures (other than an exhausted notification-state conflict)
    /// and a raising notifier. Suppression conversion errors fail open;
    /// a failed acknowledgement is only logged.
    pub async fn add_check_result(
        &self,
        check: &Check,
        result: CheckResult,
        force_notification: bool,
    ) -> Result<bool, HandlerError> {
        let receipt = self
            .add_check_result_with_receipt(check, result, force_notification)
            .await?;
        match receipt.notification_error {
            Some(err) => Err(err.into()),
            None => Ok(receipt.notification_triggered),
        }
    }

    pub(crate) async fn add_check_result_with_receipt(
        &self,
        check: &Check,
        mut result: CheckResult,
        force_notification: bool,
    ) -> Result<ResultReceipt, HandlerError> {
        if matches!(result.status, ResultStatus::Error | ResultStatus::Warning)
            && !force_notification
            && !result.data.get("collector_internal").is_some_and(py_truthy)
        {
            match self.suppression_details(check).await {
                Ok(Some(details)) if !details.is_empty() => {
                    result
                        .data
                        .insert("notification_suppressed".to_owned(), PyJson::Dict(details));
                }
                Err(err) => {
                    // Never copy configuration, payloads or exception text to logs.
                    tracing::warn!(
                        target: "nyxmon.service_layer.handlers",
                        "suppression evaluation failed for check_id={}; continuing unsuppressed ({})",
                        check.check_id,
                        err.python_class(),
                    );
                }
                _ => {}
            }
        }
        let retry_seconds = delivery_retry_seconds(&self.env);
        let mut attempt = 0;
        let (result, receipt, attempt_seq) = loop {
            attempt += 1;
            // Keep the sample and its one-time suppression metadata as the
            // baseline. Site annotations belong to this attempt's snapshot.
            let mut result = result.clone();
            let cooldown = notify_immediate_cooldown_seconds(&self.env);
            let state = self.store.get_notification_state(check.check_id).await?;
            let snapshot = self.site.snapshot();
            let ctx = DecisionContext {
                env: &self.env,
                warnings: &self.warnings,
                snapshot: snapshot.as_ref(),
                limits: self.site.limits(),
                retry_seconds,
                immediate_cooldown: &cooldown,
            };
            let now = self.now();
            let decision = decide(
                &ctx,
                state,
                check,
                result.status,
                &mut result.data,
                force_notification,
                now,
            );
            let request = PersistRequest {
                check: check.clone(),
                result: result.clone(),
                transition: Some((decision.expected, decision.next_state)),
                complete_check: !force_notification,
                hold_marker: None,
            };
            match self.persist(request).await {
                Ok(persisted) => {
                    break (
                        result,
                        ResultReceipt {
                            persisted,
                            notification_triggered: persisted && decision.should_notify,
                            notification_error: None,
                        },
                        decision.attempt_seq,
                    );
                }
                Err(StoreError::NotificationStateConflict { .. })
                    if attempt == MAX_NOTIFICATION_STATE_ATTEMPTS =>
                {
                    tracing::error!(
                        target: "nyxmon.service_layer.handlers",
                        "notification state remained contended for check_id={}; persisting \
                         result without changing alert state",
                        check.check_id
                    );
                    // The streak bookkeeping is dropped, but a hold is not.
                    let fallback = PersistRequest {
                        check: check.clone(),
                        result,
                        transition: None,
                        complete_check: !force_notification,
                        hold_marker: decision.held.then_some(decision.now),
                    };
                    return Ok(ResultReceipt {
                        persisted: self.persist(fallback).await?,
                        notification_triggered: false,
                        notification_error: None,
                    });
                }
                Err(StoreError::NotificationStateConflict { .. }) => {
                    tracing::warn!(
                        target: "nyxmon.service_layer.handlers",
                        "notification state changed concurrently for check_id={}; retrying",
                        check.check_id
                    );
                }
                Err(err) => return Err(err.into()),
            }
        };

        if receipt.notification_triggered {
            let delivery = match self.notifier.notify_check_failed(check, &result).await {
                Ok(delivery) => delivery,
                Err(err) => {
                    return Ok(ResultReceipt {
                        notification_error: Some(err),
                        ..receipt
                    });
                }
            };
            // Acknowledged unless the send failed, whatever the retry knob.
            if !delivery.is_failure()
                && attempt_seq > 0
                && let Err(err) = self
                    .store
                    .acknowledge_notification_attempt(check.check_id, attempt_seq)
                    .await
            {
                tracing::error!(
                    target: "nyxmon.service_layer.handlers",
                    "failed to acknowledge notification attempt {attempt_seq} for \
                     check_id={}\n{err}",
                    check.check_id
                );
            }
        }
        Ok(receipt)
    }
}

#[cfg(test)]
mod tests;
