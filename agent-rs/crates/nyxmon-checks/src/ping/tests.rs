//! The ping executor: the scripted Python runs of `fixtures/ping_text.json`
//! replayed with stub runner, resolver and sleep, and the real process
//! runner against fake `ping` scripts.

use std::ffi::OsString;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use nyxmon_core::pyjson::{loads, py_str_repr};

use super::*;

/// Seconds for a process that is expected to end by itself.
const AMPLE: f64 = 60.0;

fn fixture() -> PyJson {
    loads(include_str!("../../../../fixtures/ping_text.json")).expect("valid fixture")
}

fn field<'a>(value: &'a PyJson, key: &str) -> &'a PyJson {
    value
        .get(key)
        .unwrap_or_else(|| panic!("fixture field {key:?} missing"))
}

fn text<'a>(value: &'a PyJson, key: &str) -> &'a str {
    field(value, key).as_str().expect("a string")
}

fn list<'a>(value: &'a PyJson, key: &str) -> &'a [PyJson] {
    field(value, key).as_list().expect("a list")
}

fn number(value: &PyJson) -> f64 {
    match value {
        PyJson::Float(x) => *x,
        PyJson::Int(n) => *n as f64,
        other => panic!("not a number: {other:?}"),
    }
}

fn check(url: &str, data: &str) -> Check {
    Check {
        check_id: 7,
        service_id: 1,
        name: "ping".to_owned(),
        check_type: "ping".to_owned(),
        url: url.to_owned(),
        check_interval: 60,
        next_check_time: 0,
        processing_started_at: 0,
        status: "processing".to_owned(),
        disabled: false,
        data: loads(data).expect("valid data"),
        claim_started_at: 0,
        claim_generation: String::new(),
        claim_is_processing: false,
    }
}

fn data_json(result: &CheckResult) -> String {
    PyJson::Dict(result.data.clone())
        .to_json_string()
        .expect("serialisable")
}

type Calls = Arc<Mutex<Vec<(Vec<String>, f64)>>>;

/// `_PingStubRunner`: replays scripted outcomes, recording the calls.
fn stub_runner(outcomes: &[PyJson]) -> (RunProcess, Calls) {
    let outcomes: Arc<Mutex<Vec<PyJson>>> = Arc::new(Mutex::new(outcomes.to_vec()));
    let calls: Calls = Arc::default();
    let recorded = calls.clone();
    let runner: RunProcess = Arc::new(move |command: Vec<String>, timeout: f64| {
        recorded.lock().unwrap().push((command.clone(), timeout));
        let outcome = outcomes.lock().unwrap().remove(0);
        let spawn_error =
            |errno: i32| RunError::from_spawn(&io::Error::from_raw_os_error(errno), &command[0]);
        let result = match outcome.get("raise").and_then(PyJson::as_str) {
            Some("timeout") => Err(RunError::Timeout),
            Some("not_found") => Err(spawn_error(2)),
            Some("permission") => Err(spawn_error(13)),
            Some("exec_format") => Err(spawn_error(8)),
            Some(other) => panic!("unknown outcome {other}"),
            None => Ok(ProcessOutput {
                returncode: field(&outcome, "returncode").as_i64().expect("int"),
                stdout: text(&outcome, "stdout").to_owned(),
                stderr: text(&outcome, "stderr").to_owned(),
            }),
        };
        Box::pin(async move { result })
    });
    (runner, calls)
}

/// The scenario resolver: addresses, an error message or a hang.
fn stub_resolver(spec: &PyJson) -> (Resolver, Arc<Mutex<Vec<String>>>) {
    let calls: Arc<Mutex<Vec<String>>> = Arc::default();
    let recorded = calls.clone();
    let spec = spec.clone();
    let resolver: Resolver = Arc::new(move |host: String| {
        recorded.lock().unwrap().push(host);
        let outcome = match &spec {
            PyJson::Str(hang) if hang == "hang" => None,
            PyJson::Dict(error) => Some(Err(error["error"].as_str().unwrap().to_owned())),
            PyJson::List(addresses) => Some(Ok(addresses
                .iter()
                .map(|a| a.as_str().unwrap().to_owned())
                .collect())),
            other => panic!("unknown resolver {other:?}"),
        };
        Box::pin(async move {
            match outcome {
                Some(result) => result,
                None => std::future::pending().await,
            }
        })
    });
    (resolver, calls)
}

#[tokio::test]
async fn scripted_runs_match_python() {
    let fixture = fixture();
    let scenarios = list(&fixture, "scenarios");
    assert!(scenarios.len() > 40);
    for scenario in scenarios {
        let name = text(scenario, "name");
        let (runner, runner_calls) = stub_runner(list(scenario, "outcomes"));
        let (resolver, resolver_calls) = stub_resolver(field(scenario, "resolver"));
        let (sleeper, sleeps) = Sleeper::recording();
        let executor = PingExecutor::default()
            .with_runner(runner)
            .with_resolver(resolver)
            .with_sleeper(sleeper)
            .with_platform(text(scenario, "platform"))
            .with_binaries(Some("/bin/ping"), Some("/sbin/ping6"));
        let outcome = executor
            .execute(&check(text(scenario, "url"), text(scenario, "data_json")))
            .await;
        match scenario.get("exception") {
            Some(class) => {
                assert_eq!(
                    outcome.map(|_| ()),
                    Err(PyException(match class.as_str().unwrap() {
                        "ValueError" => "ValueError",
                        other => panic!("{name}: unexpected class {other}"),
                    })),
                    "{name}"
                );
            }
            None => {
                let result = outcome.unwrap_or_else(|exc| panic!("{name}: {exc:?}"));
                assert_eq!(result.status.as_str(), text(scenario, "status"), "{name}");
                assert_eq!(data_json(&result), text(scenario, "result_json"), "{name}");
            }
        }
        let expected_calls: Vec<(Vec<String>, u64)> = list(scenario, "runner_calls")
            .iter()
            .map(|call| {
                let call = call.as_list().unwrap();
                let command = call[0]
                    .as_list()
                    .unwrap()
                    .iter()
                    .map(|arg| arg.as_str().unwrap().to_owned())
                    .collect();
                (command, number(&call[1]).to_bits())
            })
            .collect();
        let actual_calls: Vec<(Vec<String>, u64)> = runner_calls
            .lock()
            .unwrap()
            .iter()
            .map(|(command, timeout)| (command.clone(), timeout.to_bits()))
            .collect();
        assert_eq!(actual_calls, expected_calls, "{name}");
        let expected_hosts: Vec<String> = list(scenario, "resolver_calls")
            .iter()
            .map(|host| host.as_str().unwrap().to_owned())
            .collect();
        assert_eq!(*resolver_calls.lock().unwrap(), expected_hosts, "{name}");
        let expected_sleeps: Vec<u64> = list(scenario, "sleeps")
            .iter()
            .map(|s| number(s).to_bits())
            .collect();
        let actual_sleeps: Vec<u64> = sleeps.lock().unwrap().iter().map(|s| s.to_bits()).collect();
        assert_eq!(actual_sleeps, expected_sleeps, "{name}");
    }
}

#[tokio::test]
async fn terminal_failure_retains_prior_reply() {
    for (failure, error_type) in [
        ("permission", "permission_error"),
        ("not_found", "ping_unavailable"),
    ] {
        let outcomes = loads(&format!(
            r#"[{{"returncode":0,"stdout":"64 bytes from 192.0.2.1: icmp_seq=1 ttl=64 time=1.5 ms","stderr":""}},{{"raise":"{failure}"}}]"#
        ))
        .unwrap();
        let (runner, calls) = stub_runner(outcomes.as_list().unwrap());
        let result = PingExecutor::default()
            .with_runner(runner)
            .with_sleeper(Sleeper::recording().0)
            .with_platform("linux")
            .with_binaries(Some("/bin/ping"), None)
            .execute(&check("192.0.2.1", r#"{"count":3}"#))
            .await
            .unwrap();

        assert_eq!(result.status, ResultStatus::Error);
        assert_eq!(result.data["error_type"], PyJson::from(error_type));
        assert_eq!(calls.lock().unwrap().len(), 2);
        assert_eq!(result.data["packets_sent"], PyJson::Int(2));
        assert_eq!(result.data["packets_received"], PyJson::Int(1));
        assert_eq!(result.data["packet_loss_percent"], PyJson::Float(50.0));
        let attempts = result.data["attempts"].as_list().unwrap();
        assert_eq!(attempts.len(), 2);
        assert_eq!(number(field(&attempts[0], "rtt_ms")), 1.5);
    }
}

// ------------------------------------------------------------ real processes

/// A temporary directory with executable scripts.
struct Scripts {
    dir: tempfile::TempDir,
}

impl Scripts {
    fn new() -> Self {
        Scripts {
            dir: tempfile::tempdir().expect("temp dir"),
        }
    }

    fn path(&self, name: &str) -> PathBuf {
        self.dir.path().join(name)
    }

    fn write(&self, name: &str, body: &str, mode: u32) -> String {
        let path = self.path(name);
        std::fs::write(&path, format!("#!/bin/sh\n{body}\n")).expect("write script");
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).expect("chmod");
        path.to_str().expect("UTF-8 temp path").to_owned()
    }
}

fn text_file_busy(message: &str) -> bool {
    // Another test thread forking while a script was being written can
    // briefly hold it open for writing (ETXTBSY); such a run is repeated.
    message.contains("Text file busy")
}

async fn run(command: &[&str], timeout: f64) -> Result<ProcessOutput, RunError> {
    for _ in 0..20 {
        let outcome = run_process(command.iter().map(|s| (*s).to_owned()).collect(), timeout).await;
        match &outcome {
            Err(RunError::Os(message)) if text_file_busy(message) => {
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
            _ => return outcome,
        }
    }
    panic!("script stayed busy");
}

async fn execute(executor: &PingExecutor, check: &Check) -> CheckResult {
    for _ in 0..20 {
        let result = executor.execute(check).await.expect("no exception");
        if !data_json(&result).contains("Text file busy") {
            return result;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    panic!("script stayed busy");
}

#[tokio::test]
async fn the_process_runner_captures_output_and_exit_code() {
    let output = run(&["sh", "-c", "echo out; echo err >&2; exit 3"], AMPLE).await;
    assert_eq!(
        output,
        Ok(ProcessOutput {
            returncode: 3,
            stdout: "out\n".to_owned(),
            stderr: "err\n".to_owned(),
        })
    );
}

#[tokio::test]
async fn the_process_runner_sets_the_c_locale_and_closes_stdin() {
    let output = run(
        &["sh", "-c", "echo \"$LC_ALL $LANG\"; cat; echo done"],
        AMPLE,
    )
    .await
    .expect("runs");
    assert_eq!(output.stdout, "C C\ndone\n");
}

#[tokio::test]
async fn the_process_runner_rejects_invalid_deadlines_before_spawn() {
    let scripts = Scripts::new();
    let marker = scripts.path("started");
    let marker = marker.to_str().unwrap();

    for timeout in [
        f64::NAN,
        -1.0,
        0.0,
        f64::INFINITY,
        f64::MAX,
        f64::MIN_POSITIVE,
    ] {
        let result = run(&["/bin/sh", "-c", ": > \"$1\"", "sh", marker], timeout).await;
        assert_eq!(
            (result, Path::new(marker).exists()),
            (Err(RunError::Exception(PyException::VALUE_ERROR)), false),
            "timeout={timeout}"
        );
    }
}

#[tokio::test]
async fn the_process_runner_kills_after_the_timeout() {
    let start = tokio::time::Instant::now();
    assert_eq!(run(&["sleep", "60"], 0.1).await, Err(RunError::Timeout));
    assert!(start.elapsed() < Duration::from_secs(30));
}

#[tokio::test]
async fn the_process_runner_reports_signals_and_replaces_bad_bytes() {
    let output = run(&["sh", "-c", "printf 'a\\377b'; kill -9 $$"], AMPLE)
        .await
        .expect("runs");
    assert_eq!(output.returncode, -9);
    assert_eq!(output.stdout, "a\u{fffd}b");
}

#[tokio::test]
async fn start_failures_map_to_the_python_os_errors() {
    let scripts = Scripts::new();
    let missing = scripts.path("missing").to_str().unwrap().to_owned();
    assert_eq!(
        run(&[&missing], AMPLE).await,
        Err(RunError::NotFound(format!(
            "[Errno 2] No such file or directory: {}",
            py_str_repr(&missing)
        )))
    );
    let plain = scripts.write("plain", "exit 0", 0o644);
    let dir = scripts.dir.path().to_str().unwrap().to_owned();
    for program in [&plain, &dir] {
        assert_eq!(
            run(&[program.as_str()], AMPLE).await,
            Err(RunError::PermissionDenied(format!(
                "[Errno 13] Permission denied: {}",
                py_str_repr(program)
            )))
        );
    }
    assert_eq!(
        run(&["sh", "-c", "a\0b"], AMPLE).await,
        Err(RunError::Exception(PyException::VALUE_ERROR))
    );
}

/// A fake iputils `ping` that logs its arguments.
fn fake_ping(scripts: &Scripts, body: &str) -> String {
    let log = scripts.path("args.log");
    scripts.write(
        "ping",
        &format!("printf '%s\\n' \"$*\" >> '{}'\n{body}", log.display()),
        0o755,
    )
}

fn logged_args(scripts: &Scripts) -> String {
    std::fs::read_to_string(scripts.path("args.log")).unwrap_or_default()
}

fn linux_executor(ping: &str) -> PingExecutor {
    PingExecutor::default()
        .with_platform("linux")
        .with_binaries(Some(ping), None)
}

#[tokio::test]
async fn a_fake_iputils_ping_reports_round_trip_times() {
    let scripts = Scripts::new();
    let ping = fake_ping(
        &scripts,
        "echo 'PING 127.0.0.1 (127.0.0.1) 56(84) bytes of data.'\n\
         echo '64 bytes from 127.0.0.1: icmp_seq=1 ttl=64 time=0.046 ms'",
    );
    let result = execute(
        &linux_executor(&ping),
        &check(
            "127.0.0.1",
            r#"{"count": 2, "interval": 0, "timeout": 1.5}"#,
        ),
    )
    .await;
    assert_eq!(result.status, ResultStatus::Ok);
    assert_eq!(
        data_json(&result),
        "{\"host\": \"127.0.0.1\", \"timeout\": 1.5, \"count\": 2, \"interval\": 0.0, \
         \"target\": \"127.0.0.1\", \"packets_sent\": 2, \"packets_received\": 2, \
         \"packet_loss_percent\": 0.0, \"attempts\": [{\"attempt\": 1, \"status\": \"ok\", \
         \"rtt_ms\": 0.046}, {\"attempt\": 2, \"status\": \"ok\", \"rtt_ms\": 0.046}], \
         \"rtt_min_ms\": 0.046, \"rtt_max_ms\": 0.046, \"rtt_avg_ms\": 0.046, \
         \"rtt_list_ms\": [0.046, 0.046]}"
    );
    assert!(logged_args(&scripts).ends_with("-n -c 1 -W 2 127.0.0.1\n"));
}

#[tokio::test]
async fn a_fake_ping_without_privilege_stops_at_once() {
    let scripts = Scripts::new();
    let ping = fake_ping(
        &scripts,
        "echo 'ping: socktype: SOCK_RAW' >&2\n\
         echo 'ping: socket: Operation not permitted' >&2\nexit 2",
    );
    let result = execute(&linux_executor(&ping), &check("127.0.0.1", "{}")).await;
    assert_eq!(
        result.data["error_type"],
        PyJson::Str("permission_error".to_owned())
    );
    assert_eq!(
        result.data["error_msg"],
        PyJson::Str(format!(
            "{PERMISSION_HINT} (ping: socket: Operation not permitted)"
        ))
    );
    assert_eq!(result.data["packets_sent"], PyJson::Int(1));
    assert_eq!(logged_args(&scripts).lines().count(), 1);
}

#[tokio::test]
async fn a_hanging_ping_is_killed_after_the_grace_period() {
    let scripts = Scripts::new();
    let ping = fake_ping(&scripts, "exec sleep 30");
    let start = tokio::time::Instant::now();
    let result = execute(
        &linux_executor(&ping),
        &check("127.0.0.1", r#"{"count": 1, "timeout": 0.05}"#),
    )
    .await;
    let elapsed = start.elapsed();
    assert!(elapsed >= Duration::from_millis(2000), "{elapsed:?}");
    assert!(elapsed < Duration::from_secs(10), "{elapsed:?}");
    assert_eq!(result.data["error_type"], PyJson::Str("timeout".to_owned()));
    assert_eq!(
        result.data["error_msg"],
        PyJson::Str("No reply from 127.0.0.1 within 0.05s (1 attempt(s))".to_owned())
    );
}

#[tokio::test]
async fn a_name_resolves_before_pinging() {
    let scripts = Scripts::new();
    let ping = fake_ping(&scripts, "echo 'icmp_seq=1 ttl=64 time=1.5 ms'");
    let result = execute(
        &linux_executor(&ping),
        &check("localhost", r#"{"count": 1}"#),
    )
    .await;
    assert_eq!(result.status, ResultStatus::Ok, "{:?}", result.data);
    let target = result.data["target"].as_str().expect("target").to_owned();
    assert!(target == "127.0.0.1" || target == "::1", "{target}");
    assert_eq!(result.data["hostname"], PyJson::Str("localhost".to_owned()));
    assert!(logged_args(&scripts).ends_with(&format!(" {target}\n")));
}

#[tokio::test]
async fn resolver_errors_use_the_python_texts() {
    let addresses = resolve_host("localhost".to_owned())
        .await
        .expect("resolves");
    assert!(!addresses.is_empty());
    let unique: std::collections::HashSet<_> = addresses.iter().collect();
    assert_eq!(unique.len(), addresses.len());
    // An invalid IDNA name fails before any lookup (`idna.IDNAError`,
    // whose text is P2).
    let error = resolve_host("a\u{200d}b.example".to_owned())
        .await
        .expect_err("invalid IDNA name");
    assert!(error.contains("U+200D"), "{error}");
}

#[test]
fn addresses_are_rendered_like_inet_ntop() {
    let v6 = |text: &str| text.parse::<std::net::Ipv6Addr>().unwrap();
    assert_eq!(ipv6_text(v6("::102:304")), "::1.2.3.4");
    assert_eq!(ipv6_text(v6("::1")), "::1");
    assert_eq!(ipv6_text(v6("::")), "::");
    assert_eq!(ipv6_text(v6("::ffff:1.2.3.4")), "::ffff:1.2.3.4");
    assert_eq!(ipv6_text(v6("2001:db8::1")), "2001:db8::1");
    let scoped = SocketAddr::V6(std::net::SocketAddrV6::new(v6("fe80::1"), 0, 0, 4));
    assert_eq!(address_text(scoped), "fe80::1%4");
}

#[test]
fn which_handles_unusable_entries_and_unset_path() {
    let scripts = Scripts::new();
    let base = scripts.dir.path();
    for dir in ["a", "b", "c"] {
        std::fs::create_dir(base.join(dir)).unwrap();
    }
    // `a/ping` is not executable, `b/ping` is a directory, `c/ping` works.
    std::fs::write(base.join("a/ping"), "").unwrap();
    std::fs::create_dir(base.join("b/ping")).unwrap();
    let good = base.join("c/ping");
    std::fs::write(&good, "#!/bin/sh\n").unwrap();
    std::fs::set_permissions(&good, std::fs::Permissions::from_mode(0o755)).unwrap();
    let entry = |dir: &str| base.join(dir).to_str().unwrap().to_owned();
    let path = OsString::from(format!("{}:{}:{}/", entry("a"), entry("b"), entry("c")));
    assert_eq!(
        which("ping", Some(&path)),
        Some(format!("{}/ping", entry("c")))
    );
    assert_eq!(which("ping", Some(OsStr::new(""))), None);
    assert_eq!(which("ping", Some(OsStr::new(&entry("a")))), None);
    // Without PATH, `os.confstr("CS_PATH")`.
    let expected = CS_PATH
        .split(':')
        .map(|dir| format!("{dir}/sh"))
        .find(|candidate| Path::new(candidate).exists());
    assert_eq!(which("sh", None), expected);
    // Fallbacks need a regular, executable file.
    let fallbacks = [
        base.join("a/ping").to_str().unwrap().to_owned(),
        base.join("b/ping").to_str().unwrap().to_owned(),
        good.to_str().unwrap().to_owned(),
    ];
    let fallbacks: Vec<&str> = fallbacks.iter().map(String::as_str).collect();
    assert_eq!(
        find_binary_in("ping", &fallbacks, Some(OsStr::new(""))),
        Some(good.to_str().unwrap().to_owned())
    );
    assert_eq!(
        find_binary_in("ping", &fallbacks[..2], Some(OsStr::new(""))),
        None
    );
}

#[test]
fn which_skips_an_executable_fifo_and_accepts_a_symlink_to_an_executable() {
    let first = Scripts::new();
    let second = Scripts::new();
    let fifo = first.path("ping");
    assert!(
        std::process::Command::new("mkfifo")
            .arg(&fifo)
            .status()
            .unwrap()
            .success()
    );
    std::fs::set_permissions(&fifo, std::fs::Permissions::from_mode(0o755)).unwrap();

    let program = second.write("fake-ping", "exit 0", 0o755);
    let symlink = second.path("ping");
    std::os::unix::fs::symlink(&program, &symlink).unwrap();
    let path = std::env::join_paths([first.dir.path(), second.dir.path()]).unwrap();

    assert_eq!(which("ping", Some(&path)).as_deref(), symlink.to_str());
    assert_eq!(
        find_binary_in("ping", &[&program], Some(&path)).as_deref(),
        symlink.to_str()
    );
}

#[test]
fn which_skips_entries_that_are_not_utf8() {
    use std::os::unix::ffi::OsStringExt;
    let path = OsString::from_vec(b"/nonexistent/\xff:/bin".to_vec());
    let found = which("sh", Some(&path));
    assert_eq!(found.as_deref(), Some("/bin/sh"));
}

#[tokio::test]
async fn noisy_process_capture_is_rejected_without_deadlocking() {
    for destination in ["", ">&2", "&"] {
        let command = if destination == "&" {
            "(i=0; while [ $i -lt 3500 ]; do printf '0123456789abcdef'; i=$((i+1)); done) & i=0; while [ $i -lt 3500 ]; do printf '0123456789abcdef' >&2; i=$((i+1)); done; wait".to_owned()
        } else {
            format!(
                "i=0; while [ $i -lt 10000 ]; do printf '0123456789abcdef' {destination}; i=$((i+1)); done"
            )
        };
        let result = run(&["sh", "-c", &command], AMPLE).await;
        assert_eq!(
            result,
            Err(RunError::OutputLimit),
            "noisy output must be rejected"
        );
    }
}

#[tokio::test]
async fn overflow_is_one_failed_attempt_without_rejected_output() {
    let check = check("127.0.0.1", r#"{"count":3,"interval":0}"#);
    let calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let counter = calls.clone();
    let executor = PingExecutor::default()
        .with_binaries(Some("synthetic-ping"), None)
        .with_runner(Arc::new(move |_, _| {
            counter.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            Box::pin(run_process(
                vec![
                    "sh".into(),
                    "-c".into(),
                    "i=0; while [ $i -lt 10000 ]; do printf 'rejected-output!'; i=$((i+1)); done"
                        .into(),
                ],
                AMPLE,
            ))
        }));
    let result = executor.execute(&check).await.unwrap();
    assert_eq!(result.status, ResultStatus::Error);
    let data = data_json(&result);
    assert!(data.contains("output_limit"));
    assert_eq!(calls.load(std::sync::atomic::Ordering::Relaxed), 1);
    assert!(!data.contains("rejected-output"));
}

/// Wait until the process `pid` (a decimal line) is gone.
async fn wait_gone(pid: &str) {
    use rustix::process::{Pid, test_kill_process};
    let pid = Pid::from_raw(pid.trim().parse().unwrap()).unwrap();
    tokio::time::timeout(Duration::from_secs(30), async {
        while test_kill_process(pid) != Err(rustix::io::Errno::SRCH) {
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
    })
    .await
    .expect("descendant outlived the owned check");
}

#[tokio::test]
async fn timeout_and_cancellation_kill_descendants_holding_pipes() {
    for cancel in [false, true] {
        let dir = tempfile::tempdir().unwrap();
        let ready = dir.path().join("ready");
        // The child holds both capture pipes after its parent exits, for
        // longer than this test waits for its end.
        let script = format!(
            "sleep 60 & echo $! > '{0}.new'; mv '{0}.new' '{0}'; exit 0",
            ready.display()
        );
        let task = tokio::spawn(run_process(
            vec!["sh".into(), "-c".into(), script],
            if cancel { 1000.0 } else { 100.0 },
        ));
        tokio::time::timeout(Duration::from_secs(30), async {
            while !ready.exists() {
                tokio::time::sleep(Duration::from_millis(5)).await;
            }
        })
        .await
        .expect("child started");
        if cancel {
            task.abort();
            assert!(task.await.unwrap_err().is_cancelled());
        } else {
            crate::testutil::skip_time(Duration::from_secs(100)).await;
            assert_eq!(task.await.unwrap(), Err(RunError::Timeout));
        }
        assert!(run(&["sh", "-c", "echo next"], AMPLE).await.is_ok());
        wait_gone(&std::fs::read_to_string(&ready).unwrap()).await;
    }
}

#[tokio::test]
async fn success_signals_the_group_before_reaping_the_leader() {
    use rustix::process::{WaitIdOptions, waitid};
    for script in ["printf ready; exit 7", "exec 1>&- 2>&-; sleep 0.05; exit 7"] {
        let held = std::sync::atomic::AtomicBool::new(false);
        let result = run_process_with_signal(
            vec!["sh".into(), "-c".into(), script.into()],
            AMPLE,
            |group| {
                held.store(
                    waitid(
                        rustix::process::WaitId::Pid(group),
                        WaitIdOptions::EXITED | WaitIdOptions::NOHANG | WaitIdOptions::NOWAIT,
                    )
                    .is_ok_and(|status| status.is_some()),
                    std::sync::atomic::Ordering::Relaxed,
                );
                kill_owned_group(group)
            },
        )
        .await
        .unwrap();
        assert!(
            held.load(std::sync::atomic::Ordering::Relaxed),
            "leader identity was released before group signal"
        );
        assert_eq!(result.returncode, 7);
    }
}

#[tokio::test]
async fn group_signal_failure_cannot_return_successful_output() {
    let result = run_process_with_signal(
        vec![
            "sh".into(),
            "-c".into(),
            "printf 'reply time=1 ms'; exit 0".into(),
        ],
        AMPLE,
        |_| Err(rustix::io::Errno::PERM),
    )
    .await;
    assert!(
        result.is_err(),
        "denied group retirement must fail closed: {result:?}"
    );
}

#[tokio::test]
async fn a_failed_reap_is_not_successful_output() {
    let result = run_process_with_signal(
        vec!["sh".into(), "-c".into(), "exit 0".into()],
        AMPLE,
        |group| {
            // Simulate a lost wait result without leaving any real process.
            rustix::process::waitpid(Some(group), rustix::process::WaitOptions::empty())?;
            Ok(())
        },
    )
    .await;
    assert!(
        result.is_err(),
        "uncertain wait cannot be success: {result:?}"
    );
}

#[tokio::test]
async fn cleanup_signal_failure_keeps_timeout_and_output_limit_primary() {
    for (script, timeout, expected) in [
        ("exec 1>&- 2>&-; sleep 5", 0.02, RunError::Timeout),
        (
            "i=0; while [ $i -lt 10000 ]; do printf 0123456789abcdef; i=$((i+1)); done",
            AMPLE,
            RunError::OutputLimit,
        ),
    ] {
        let result = run_process_with_signal(
            vec!["sh".into(), "-c".into(), script.into()],
            timeout,
            |group| {
                // Retire the real fixture, but inject uncertain signal evidence.
                let _ = rustix::process::kill_process_group(group, rustix::process::Signal::KILL);
                Err(rustix::io::Errno::PERM)
            },
        )
        .await;
        assert_eq!(result, Err(expected));
    }
}

#[tokio::test]
async fn retirement_failure_overrides_an_earlier_ping_reply_without_retry() {
    let calls = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let counter = calls.clone();
    let executor = linux_executor("synthetic-ping").with_runner(Arc::new(move |_, _| {
        let attempt = counter.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        Box::pin(async move {
            if attempt == 0 {
                Ok(ProcessOutput {
                    returncode: 0,
                    stdout: "64 bytes from 127.0.0.1: icmp_seq=1 ttl=64 time=1.0 ms".into(),
                    stderr: String::new(),
                })
            } else {
                Err(RunError::Retirement("group kill: denied".into()))
            }
        })
    }));
    let result = executor
        .execute(&check("127.0.0.1", r#"{"count":3,"interval":0}"#))
        .await
        .unwrap();
    assert_eq!(result.status, ResultStatus::Error);
    assert!(data_json(&result).contains("process_retirement_error"));
    assert_eq!(calls.load(std::sync::atomic::Ordering::Relaxed), 2);
}

#[tokio::test]
async fn direct_child_kill_errors_are_retained() {
    let child = tokio::process::Command::new("sh")
        .args(["-c", "exit 0"])
        .process_group(0)
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let mut owned = OwnedProcess {
        group: rustix::process::Pid::from_raw(child.id().unwrap() as i32),
        child,
    };
    observe_exit(owned.group.unwrap()).await.unwrap();
    let errors = owned.terminate_with(&kill_owned_group, |_| Err(io::Error::from_raw_os_error(1)));
    assert_eq!(errors.len(), 1);
    assert!(errors[0].starts_with("child kill: "));
    owned.child.wait().await.unwrap();
    assert!(owned.group.is_none());
}

#[tokio::test]
async fn successful_wrappers_retire_descendants_that_closed_capture_pipes() {
    let script = "(exec 1>&- 2>&-; sleep 60) & echo $!; exit 0";
    let output = run(&["sh", "-c", script], AMPLE).await.unwrap();
    assert_eq!(output.returncode, 0);
    wait_gone(&output.stdout).await;
}

#[cfg(target_os = "macos")]
#[tokio::test]
async fn macos_zombie_exception_requires_the_held_leader_to_be_alone() {
    let dir = tempfile::tempdir().unwrap();
    let ready = dir.path().join("ready");
    let script = format!("sleep 5 & echo ready > '{}'; exit 0", ready.display());
    let child = tokio::process::Command::new("sh")
        .args(["-c", &script])
        .process_group(0)
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let mut owned = OwnedProcess {
        group: rustix::process::Pid::from_raw(child.id().unwrap() as i32),
        child,
    };
    let group = owned.group.unwrap();
    observe_exit(group).await.unwrap();
    assert!(ready.exists());
    let alone = only_exited_leader_remains(group);
    // Always retire the fixture before asserting, even if inspection regresses.
    let retired = owned.retire(&kill_owned_group).await;
    assert!(
        !alone,
        "a live descendant must prevent the zombie exception"
    );
    assert!(retired.is_ok(), "{retired:?}");

    let child = tokio::process::Command::new("sh")
        .args(["-c", "exit 0"])
        .process_group(0)
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let mut owned = OwnedProcess {
        group: rustix::process::Pid::from_raw(child.id().unwrap() as i32),
        child,
    };
    let group = owned.group.unwrap();
    observe_exit(group).await.unwrap();
    assert!(only_exited_leader_remains(group));
    owned.retire(&kill_owned_group).await.unwrap();
    assert!(
        !only_exited_leader_remains(group),
        "reaped leaders confer no exception"
    );
}
