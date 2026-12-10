# Runtime Concurrency Model

Production uses the Rust agent; the Python sections below describe the retired
implementation. Since `agent-rs-v0.1.6` the Rust agent uses an ordered actor close:
submissions and the terminal marker share a short mutex, new submissions are
refused after close, and accepted jobs run before SQLite closes. Shutdown waits
up to 15 seconds for acknowledgement and fails on timeout/actor death. The actor
owns AgentLock through connection closure, including after async cancellation
or runtime teardown, so a new embedded agent cannot overlap surviving writes.
Claim completion/release use fresh random generation tokens; wall timestamps
only govern observation timing, expiry and scheduling. See {doc}`agent-rs`.

NyxMon combines synchronous command handling with asynchronous I/O by composing three kinds of execution contexts: the uvloop event loop started by the CLI, background portals created from `BlockingPortalProvider`, and AnyIO worker threads. This document describes how those pieces fit together.

## 1. Startup Timeline (`entrypoints/cli.py:start_agent`)

1. **Main thread**
   - Parses CLI arguments, sets up logging, validates the SQLite path.
   - Calls `anyio.run(main, backend_options={"loop_factory": uvloop.new_event_loop})`; this starts a uvloop-based event loop on the current thread.
2. **`main()` coroutine**
   - Instantiates repositories, collector, cleaner, notifier via `bootstrap()`.
   - Enters `async with running_collector(...)` and (optionally) `running_cleaner(...)` contexts.
   - Blocks inside `await anyio.sleep_forever()` until the agent is stopped.

At this point the uvloop event loop is running on the main thread and drives every async task started by the agent (collector loops, cleaner jobs, Telegram notifier, etc.).

## 2. Portal Thread (`BlockingPortalProvider`)

Several components need to invoke async code from synchronous contexts (message bus handlers, SQLite repositories). `bootstrap()` creates a shared `BlockingPortalProvider` and injects it wherever needed. The first time a portal is requested, the provider spins up a **dedicated worker thread** hosting an AnyIO event loop. Each `with provider as portal:` block borrows that thread/loop; when it exits the portal returns to an idle pool but the thread stays alive for reuse.

Responsibilities running on the portal loop:

- `AsyncCheckRunner._async_run_all` / `_run_one`
- Async repository methods when invoked from synchronous code (`SqliteStore`)
- Notification adapters that require async tasks but expose sync hooks to the bus

## 3. Message Bus and Handlers

The service-layer message bus is synchronous. Handlers such as `handlers.execute_checks` run on whichever thread submitted the command. When a handler needs to perform async work (e.g. executing checks) it enters the portal and blocks until the async portion completes:

```
with portal_provider as portal:
    portal.call(run_checks, result_received)
```

The handler thread (often a worker created by the collector, see below) blocks during `portal.call`, but the portal’s event loop remains free to execute the async tasks.

## 4. Collector and Cleaner Threads

- **Collector (`AsyncCheckCollector`)**
  - Runs in its own daemon thread started from `collector.start()`.
  - Inside that thread it borrows the shared portal to drive the async polling loop (`_async_start`).
  - When due checks are found it dispatches `ExecuteChecks` commands by offloading `bus.handle(...)` to AnyIO’s thread pool via `anyio.to_thread.run_sync`.

- **Cleaner (`AsyncResultsCleaner`)**
  - Follows the same pattern: dedicated thread + portal + thread-pool handoff when it needs to call back into the bus.

Because the collector and cleaner trigger commands from their own threads, the message bus may service requests concurrently (subject to Python’s GIL). Each handler remains synchronous, but portal-based sections allow async work without blocking the initiating thread.

## 5. Worker Thread Pool (`anyio.to_thread.run_sync`)

Whenever async code needs to invoke a synchronous function without blocking the event loop, it calls `await anyio.to_thread.run_sync(...)`. Examples:

- `AsyncCheckRunner` delivering results via `result_received`.
- Repository adapters executing SQLite operations synchronously.
- Collector dispatching `bus.handle` while its async loop continues.

AnyIO manages a shared thread pool (backed by `concurrent.futures.ThreadPoolExecutor`). Threads are created on demand and reused; they stop when the agent shuts down or become idle between tasks.

## 6. Streaming Results (`anyio.create_memory_object_stream`)

`AsyncCheckRunner` uses a memory object stream to decouple producers and consumers:

1. `_async_run_batch` creates `(send_channel, receive_channel)` with `anyio.create_memory_object_stream(max_buffer_size=100)`.
2. Each `_run_one` coroutine runs concurrently in the portal loop and pushes a `Result` onto `send_channel`.
3. The consumer inside `_async_run_batch` iterates over `receive_channel` and awaits the result callback as samples arrive, within the same task group.
4. The result callback forwards each result to the synchronous callback via `to_thread.run_sync`, allowing the event loop to continue scheduling other checks while the callback persists data.

When all `_run_one` tasks finish, the producer closes the send channel so the consumer terminates cleanly.

## 7. Concurrency Summary

| Component | Thread / Loop | Concurrency behaviour |
|-----------|---------------|-----------------------|
| CLI main (`main()` coroutine) | Main thread, uvloop | Drives long-lived async services (collector loop, cleaner loop, notifier). |
| `BlockingPortalProvider` | Dedicated portal thread | Executes bursty async work invoked from synchronous handlers (check execution, async DB ops). |
| Collector thread | Separate daemon thread | Polls for due checks; uses portal + thread pool to issue commands without blocking its loop. |
| Cleaner thread | Separate daemon thread | Same pattern as collector. |
| Thread-pool workers | Managed by AnyIO | Run synchronous callbacks (result persistence, `bus.handle`). Spawned as needed. |

## 8. Interaction Between Handlers and Async Code

1. Collector finds due checks → uses thread pool to call `bus.handle(ExecuteChecks)`.
2. `execute_checks` handler (running on that worker thread) collects the checks and invokes `runner.run_all`.
3. `run_all` enters the portal and launches `_async_run_batch` on the portal loop.
4. Each `_run_one` executes the appropriate executor; when it produces a `Result` it sends it through the channel.
5. The consumer receives each result and hands it back to the handler via `to_thread.run_sync`. The handler thread processes the callback (stores result, schedules next run) and returns.
6. Once all results are processed, the batch task group and its bounded resource cleanup finish, the handler returns, and the collector loop resumes polling. The shared portal stays available to the collector.

## 9. Shutdown

- The CLI receives SIGTERM/SIGINT explicitly, stops new check claims, and exits
  its collector/cleaner contexts.
- The collector allows active or abandoned batches a bounded grace period. It
  then sets the batch's `IntakeStop`: the runner cancels the checks still
  running, hands every result queued before that point to the result handler
  and reports `drained` (bounded to 15 seconds). Only then are the remaining
  owned claims released, without failure results or alerts. Idle shutdown
  skips the grace wait.
- The collector cancels remaining portal tasks after release. Uninterruptible
  executor threads are daemon threads and cannot hold process exit. Async
  executor/client cleanup is cancellation-shielded and bounded to one second.
- Stale-lease recovery (reclaim, its results and the batch alert) is shielded
  from shutdown cancellation, so a stop during recovery waits for it.
- See the operations runbook in `configuration.md` for the grace setting and
  the systemd timeout assumption.

## 10. The Rust agent runtime (`agent-rs/`)

The Rust port (`nyxmon-agent`, see {doc}`agent-rs`) keeps the observable
ordering described above, not the thread and portal plumbing:

- **One tokio runtime** (`multi_thread`, two worker threads, up to 32
  blocking threads for `getaddrinfo`) runs every task: the collector loop,
  the cleaner loop (unless `--disable-cleaner`), the site observer (only when
  `NYXMON_SITE_CONNECTIVITY_MODE` is not `off`) and the main task, which
  waits for SIGTERM/SIGINT. The signal handlers are installed before the
  collector starts.
- **One database thread** (the "DB actor") owns the only read-write SQLite
  connection. Every store operation is a closure sent to it and is one
  transaction; write transactions start with `BEGIN IMMEDIATE`, so the agent
  waits for Django or backup locks (up to the 5 s busy timeout) instead of
  failing on a lock upgrade. A dead database thread is fatal (exit 1).
- **Batches.** Each collector iteration claims due checks and runs them
  concurrently in one batch task; finished results are handled one at a time
  in completion order (suppression fetch, decision, persistence, alert,
  acknowledgement), as the Python runner does through its memory stream.
  The batch deadline, abandoned batches and the execution-paused incident
  follow the Python collector.
- **Shutdown.** The grace period and the intake stop work as above; when
  the grace ends the batch task is aborted *before* its claims are released,
  so no result can be written after the release (PLAN.md D-3). Executor work
  stuck in the system resolver does not hold process exit (the runtime is
  shut down in the background, like Python's daemon threads).
