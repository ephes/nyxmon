//! The json-metrics executor against `fixtures/config_json_metrics.json`
//! (`executor_cases`) and fake-server tests of the body rules.

use std::sync::Arc;

use nyxmon_core::config::json_metrics::{MAX_METRIC_CHECKS, rule_admission_count};
use nyxmon_core::lease::estimated_check_runtime_seconds;
use nyxmon_core::pyjson::loads;

use super::*;
use crate::ctx::Sleeper;
use crate::http_client::HttpSession;
use crate::registry::{Executors, Registry};
use crate::testutil::{Action, Executor, FakeServer, head, run_fixture_case};

#[tokio::test]
async fn executor_cases_match_fixture() {
    let fixture = loads(include_str!(
        "../../../../fixtures/config_json_metrics.json"
    ))
    .unwrap();
    let cases = fixture.get("executor_cases").unwrap().as_list().unwrap();
    assert!(cases.len() >= 50);
    let mut outside_domain = 0;
    for case in cases {
        let data = case.get("data").unwrap();
        // Intentional difference: Python ran with a 10**300 s timeout; the
        // finite clock domain rejects it before any request.
        if matches!(data.get("timeout"), Some(PyJson::BigInt(_))) {
            outside_domain += 1;
            let result = execute(&check_with(data.clone()), &ctx()).await.unwrap();
            assert_eq!(
                result.data["error_type"].as_str(),
                Some("configuration_error"),
                "{data:?}"
            );
            continue;
        }
        run_fixture_case(case, Executor::JsonMetrics, "metrics.test").await;
    }
    assert_eq!(outside_domain, 1);
}

fn check(data: &str) -> Check {
    check_with(loads(data).unwrap())
}

fn check_with(data: PyJson) -> Check {
    Check {
        check_id: 3,
        service_id: 1,
        name: "m".to_owned(),
        check_type: "json-metrics".to_owned(),
        url: String::new(),
        check_interval: 300,
        next_check_time: 0,
        processing_started_at: 0,
        status: "idle".to_owned(),
        disabled: false,
        data,
        claim_started_at: 0,
        claim_generation: String::new(),
        claim_is_processing: false,
    }
}

fn ctx() -> BatchCtx {
    BatchCtx {
        http: HttpSession::new(),
        sleeper: Sleeper::recording().0,
    }
}

const RULES: &str = r#"[{"path": "$.a", "op": "<", "value": 10, "severity": "critical"}]"#;

#[tokio::test]
async fn registry_admits_max_rules_once_per_execution() {
    let server = FakeServer::start(vec![crate::testutil::respond(200, &[], br#"{"a": 1}"#)]).await;
    let rules = vec![RULES.trim_matches(['[', ']']); MAX_METRIC_CHECKS].join(",");
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": [{rules}]}}"#,
        server.port()
    );
    let before = rule_admission_count();
    let result = Registry::new()
        .execute(check(&data), Arc::new(ctx()))
        .unwrap()
        .await
        .unwrap();
    assert_eq!(result.status, ResultStatus::Ok, "{result:?}");
    assert_eq!(server.requests().len(), 1);
    assert_eq!(rule_admission_count() - before, 1);
}

#[tokio::test]
async fn only_complete_successful_responses_can_pass_thresholds() {
    let body = br#"{"a": 1}"#;
    let server = FakeServer::start(vec![
        crate::testutil::respond(300, &[], body),
        crate::testutil::respond(206, &[("Content-Range", "bytes 0-7/32")], body),
        crate::testutil::respond(200, &[("Content-Range", "bytes 0-7/32")], body),
        crate::testutil::respond(200, &[], body),
    ])
    .await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "retries": 1}}"#,
        server.port()
    );
    let check = check(&data);
    let ctx = ctx();
    for message in ["HTTP 300", "HTTP 206", "response contains Content-Range"] {
        let result = execute(&check, &ctx).await.unwrap();
        assert_eq!(result.status, ResultStatus::Error, "{result:?}");
        assert_eq!(result.data["error_type"].as_str(), Some("http_error"));
        assert_eq!(result.data["error_msg"].as_str(), Some(message));
    }
    let result = execute(&check, &ctx).await.unwrap();
    assert_eq!(result.status, ResultStatus::Ok, "{result:?}");
    assert_eq!(server.requests().len(), 4);
}

#[tokio::test]
async fn a_body_without_declared_length_is_capped_while_streaming() {
    let mut step = vec![Action::Write(head(200, &[]))];
    for _ in 0..10 {
        step.push(Action::Write(vec![b' '; 50]));
    }
    let server = FakeServer::start(vec![step]).await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "max_body_bytes": 120}}"#,
        server.port()
    );
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(result.data["error_type"].as_str(), Some("body_too_large"));
    assert_eq!(
        result.data["error_msg"].as_str(),
        Some("response body exceeds the 120 byte limit")
    );
}

#[tokio::test]
async fn an_error_response_body_is_not_read() {
    let step = vec![
        Action::Write(head(404, &[("Content-Length", "100000000")])),
        Action::Hold,
    ];
    let server = FakeServer::start(vec![step]).await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "timeout": 50}}"#,
        server.port()
    );
    let started = std::time::Instant::now();
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(result.data["error_msg"].as_str(), Some("HTTP 404"));
    assert!(started.elapsed() < std::time::Duration::from_secs(20));
}

#[tokio::test]
async fn transport_errors_are_request_errors_and_retried() {
    let (_closed, addr) = crate::testutil::closed_port();
    let port = addr.port();
    for url in [
        format!("http://127.0.0.1:{port}/m"),
        "example.com/m".to_owned(),
        "ftp://example.com/m".to_owned(),
    ] {
        let (sleeper, delays) = Sleeper::recording();
        let ctx = BatchCtx {
            http: HttpSession::new(),
            sleeper,
        };
        let data = format!(r#"{{"url": "{url}", "checks": {RULES}}}"#);
        let result = execute(&check(&data), &ctx).await.unwrap();
        let keys: Vec<&str> = result.data.keys().map(String::as_str).collect();
        assert_eq!(keys, ["error_type", "error_msg"]);
        assert_eq!(
            result.data["error_type"].as_str(),
            Some("request_error"),
            "{url}"
        );
        assert_eq!(*delays.lock().unwrap(), vec![2.0], "{url}");
    }
}

#[tokio::test]
async fn clock_values_outside_the_finite_domain_are_configuration_errors() {
    // Python accepted these and then waited or retried without end; they
    // fail before any request or delay.
    let server = FakeServer::start(vec![]).await;
    let (sleeper, delays) = Sleeper::recording();
    let ctx = BatchCtx {
        http: HttpSession::new(),
        sleeper,
    };
    let huge = format!("1{}", "0".repeat(400));
    for (field, message) in [
        (
            format!(r#""timeout": {huge}"#),
            "timeout must be finite and at most 300 seconds",
        ),
        (
            r#""timeout": Infinity"#.to_owned(),
            "timeout must be finite and at most 300 seconds",
        ),
        (
            r#""timeout": NaN"#.to_owned(),
            "timeout must be finite and at most 300 seconds",
        ),
        (
            r#""timeout": 301"#.to_owned(),
            "timeout must be finite and at most 300 seconds",
        ),
        (
            r#""retry_delay": "inf""#.to_owned(),
            "retry_delay must be finite and at most 300 seconds",
        ),
        (
            r#""retry_delay": NaN"#.to_owned(),
            "retry_delay must be finite and at most 300 seconds",
        ),
        (
            r#""retries": 101"#.to_owned(),
            "retries must be at most 100",
        ),
        (
            format!(r#""retries": {huge}"#),
            "retries must be at most 100",
        ),
    ] {
        let data = format!(
            r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, {field}}}"#,
            server.port()
        );
        let result = execute(&check(&data), &ctx).await.unwrap();
        assert_eq!(
            result.data["error_type"].as_str(),
            Some("configuration_error"),
            "{field}"
        );
        assert_eq!(result.data["error_msg"].as_str(), Some(message), "{field}");
    }
    assert!(server.requests().is_empty());
    assert!(delays.lock().unwrap().is_empty());
}

#[tokio::test]
async fn the_first_attempt_respects_the_execution_budget() {
    let server = FakeServer::start(vec![vec![
        Action::Write(head(200, &[("Content-Length", "8")])),
        Action::Skip(Duration::from_secs(150)),
        Action::Hold,
    ]])
    .await;
    // The server lets 150 s pass (skipped, not waited for): the 100 s budget
    // ends the attempt, its own 300 s timeout does not.
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "timeout": 300,
             "retries": 2, "max_runtime_seconds": 100}}"#,
        server.port()
    );
    let check = check(&data);
    let ctx = ctx();
    let result = tokio::time::timeout(Duration::from_secs(200), execute(&check, &ctx))
        .await
        .expect("the metrics check should return before the watchdog")
        .unwrap();
    assert_eq!(result.status, ResultStatus::Error, "{result:?}");
    assert_eq!(result.data["error_type"].as_str(), Some("timeout"));
    assert_eq!(server.requests().len(), 1);
}

#[tokio::test]
async fn retries_stop_when_the_execution_budget_is_spent() {
    // A 12 s budget: after the first 503 the delay plus a whole attempt
    // (1 + 10.1 s) still fit, after the second (at 1 s or later) they no
    // longer do. Without the budget all six attempts would run. The budget
    // runs on the system clock, so the 0.9 s left for the first answer are
    // the margin of this test.
    let busy = || crate::testutil::respond(503, &[], b"");
    let server = FakeServer::start((0..6).map(|_| busy()).collect()).await;
    let ctx = BatchCtx {
        http: HttpSession::new(),
        sleeper: Sleeper::real(),
    };
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "timeout": 10.1,
             "retries": 5, "retry_delay": 1, "max_runtime_seconds": 12}}"#,
        server.port()
    );
    let started = std::time::Instant::now();
    let result = execute(&check(&data), &ctx).await.unwrap();
    assert_eq!(
        result.data["error_msg"].as_str(),
        Some("HTTP 503"),
        "{result:?}"
    );
    assert_eq!(server.requests().len(), 2);
    assert!(started.elapsed() < std::time::Duration::from_secs(12));
}

#[tokio::test]
async fn retries_within_the_derived_budget_are_unchanged() {
    // Without max_runtime_seconds the budget is the derived estimate, which
    // covers every configured retry.
    let busy = || crate::testutil::respond(503, &[], b"");
    let server = FakeServer::start((0..4).map(|_| busy()).collect()).await;
    let (sleeper, delays) = Sleeper::recording();
    let ctx = BatchCtx {
        http: HttpSession::new(),
        sleeper,
    };
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "retries": 3}}"#,
        server.port()
    );
    let result = execute(&check(&data), &ctx).await.unwrap();
    assert_eq!(
        result.data["error_msg"].as_str(),
        Some("HTTP 503"),
        "{result:?}"
    );
    assert_eq!(server.requests().len(), 4);
    assert_eq!(*delays.lock().unwrap(), vec![2.0, 2.0, 2.0]);
}

#[tokio::test]
async fn the_timeout_bounds_the_whole_attempt_including_the_body() {
    // The body drips in 10 s apart (skipped, not waited for); every read is
    // fast enough, the attempt is not.
    let mut step = vec![Action::Write(head(200, &[("Content-Length", "10")]))];
    for _ in 0..10 {
        step.push(Action::Skip(Duration::from_secs(10)));
        step.push(Action::Write(b" ".to_vec()));
    }
    let server = FakeServer::start(vec![step]).await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "timeout": 40, "retries": 0}}"#,
        server.port()
    );
    let started = tokio::time::Instant::now();
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(
        result.data["error_type"].as_str(),
        Some("timeout"),
        "{result:?}"
    );
    assert!(started.elapsed() < Duration::from_secs(80));
}

#[tokio::test]
async fn cookies_never_cross_from_one_check_to_another_of_the_batch() {
    let server = FakeServer::start(vec![
        crate::testutil::respond(200, &[("Set-Cookie", "sid=secret; Path=/")], br#"{"a": 1}"#),
        crate::testutil::respond(200, &[], br#"{"a": 1}"#),
    ])
    .await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}}}"#,
        server.port()
    );
    let batch = ctx();
    for _ in 0..2 {
        let result = execute(&check(&data), &batch).await.unwrap();
        assert_eq!(result.status, ResultStatus::Ok, "{result:?}");
    }
    assert_eq!(server.requests()[1].header("cookie"), None);
}

#[tokio::test]
async fn external_metrics_reject_ambiguous_members_and_nonfinite_numbers() {
    for body in [
        r#"{"a":100,"a":1}"#,
        r#"{"healthy":false,"healthy":true,"a":1}"#,
        r#"{"nested":{"count":100,"count":1},"a":1}"#,
        r#"{"a":1,"other":NaN}"#,
        r#"{"a":1,"other":Infinity}"#,
        r#"{"a":1,"other":-Infinity}"#,
        r#"{"a":1,"other":1e999}"#,
        r#"{"a":1,"items":[{"ok":false,"\u006fk":true}]}"#,
    ] {
        let server = FakeServer::start(vec![vec![
            Action::Write(head(200, &[("Content-Length", &body.len().to_string())])),
            Action::Write(body.as_bytes().to_vec()),
        ]])
        .await;
        let data = format!(
            r#"{{"url":"http://127.0.0.1:{}/m","checks":{RULES}}}"#,
            server.port()
        );
        let result = execute(&check(&data), &ctx()).await.unwrap();
        assert_eq!(result.status, ResultStatus::Error, "{body}");
        assert_eq!(
            result.data["error_type"].as_str(),
            Some("json_error"),
            "{body}"
        );
    }
}

#[tokio::test]
async fn finite_nested_metrics_keep_their_threshold_results() {
    let body = r#"{"a":1,"healthy":true,"nested":{"count":2.5},"items":[null,{},false,-1e20]}"#;
    let server = FakeServer::start(vec![vec![
        Action::Write(head(200, &[("Content-Length", &body.len().to_string())])),
        Action::Write(body.as_bytes().to_vec()),
    ]])
    .await;
    let data = format!(
        r#"{{"url":"http://127.0.0.1:{}/m","checks":{RULES}}}"#,
        server.port()
    );
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(result.status, ResultStatus::Ok);
}

#[tokio::test]
async fn excessive_metric_work_is_refused_before_transport() {
    let rule = r#"{"path":"$","op":"==","value":0,"severity":"critical"}"#;
    let data = format!(
        r#"{{"url":"http://127.0.0.1:1/","checks":[{}]}}"#,
        vec![rule; 257].join(",")
    );
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(
        result.data["error_type"].as_str(),
        Some("configuration_error")
    );
}

#[test]
fn the_default_retry_fits_into_the_derived_budget() {
    // A 60 s timeout and no retry fields: the config retries once after
    // 2 s, so the budget must hold a first attempt that used 59 s plus the
    // delay and a whole second attempt.
    let used = Duration::from_secs(59);
    let defaults = check(&format!(
        r#"{{"url": "http://m.test/m", "checks": {RULES}, "timeout": 60}}"#
    ));
    let config = JsonMetricsConfig::from_data(&defaults.data).unwrap();
    assert_eq!((config.retries, config.retry_delay), (1, 2.0));
    let budget = execution_budget(&defaults, &config);
    assert_eq!(budget, Duration::from_secs(152));
    assert!(retry_fits(&config, budget - used));

    // An explicit shorter runtime ceiling still suppresses the retry.
    let capped = check(&format!(
        r#"{{"url": "http://m.test/m", "checks": {RULES}, "timeout": 60,
             "max_runtime_seconds": 90}}"#
    ));
    let config = JsonMetricsConfig::from_data(&capped.data).unwrap();
    assert!(!retry_fits(
        &config,
        execution_budget(&capped, &config) - used
    ));
}

#[test]
fn the_execution_budget_matches_the_capped_scheduler_estimate() {
    for (fields, expected) in [
        (r#""timeout": 60"#, 152),
        (r#""timeout": 60, "retries": false"#, 90),
        (r#""timeout": 10.25, "retries": 2, "retry_delay": 0.75"#, 63),
        (r#""timeout": 60, "max_runtime_seconds": "90.25""#, 91),
        (r#""timeout": 60, "max_runtime_seconds": "invalid""#, 152),
        (r#""timeout": 300, "retries": 100"#, 3600),
        (r#""max_runtime_seconds": 4000"#, 3600),
    ] {
        let check = check(&format!(
            r#"{{"url": "http://m.test/m", "checks": {RULES}, {fields}}}"#
        ));
        let config = JsonMetricsConfig::from_data(&check.data).unwrap();
        let scheduled =
            estimated_check_runtime_seconds(check.check_id, &check.check_type, &check.data, None)
                .min(MAX_DERIVED_PROCESSING_LEASE_SECONDS);
        assert_eq!(scheduled, expected, "{fields}");
        assert_eq!(
            execution_budget(&check, &config).as_secs(),
            expected as u64,
            "{fields}"
        );
    }
}

#[tokio::test]
async fn an_over_ceiling_body_cap_is_refused_before_any_request() {
    let server = FakeServer::start(vec![crate::testutil::respond(200, &[], br#"{"a": 1}"#)]).await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "max_body_bytes": 16777217}}"#,
        server.port()
    );
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(
        result.data["error_type"].as_str(),
        Some("configuration_error"),
        "{result:?}"
    );
    assert!(server.requests().is_empty());
}

#[tokio::test]
async fn a_compressed_body_stays_bounded_at_the_ceiling() {
    use flate2::{Compression, write::GzEncoder};
    use std::io::Write;
    let mut encoder = GzEncoder::new(Vec::new(), Compression::default());
    encoder
        .write_all(&vec![b' '; 16 * 1024 * 1024 + 1])
        .unwrap();
    let body = encoder.finish().unwrap();
    let server = FakeServer::start(vec![crate::testutil::respond(
        200,
        &[("Content-Encoding", "gzip")],
        &body,
    )])
    .await;
    let data = format!(
        r#"{{"url": "http://127.0.0.1:{}/m", "checks": {RULES}, "max_body_bytes": 16777216,
             "retries": 0}}"#,
        server.port()
    );
    let result = execute(&check(&data), &ctx()).await.unwrap();
    assert_eq!(
        result.data["error_msg"].as_str(),
        Some("response body exceeds the 16777216 byte limit"),
        "{result:?}"
    );
}
