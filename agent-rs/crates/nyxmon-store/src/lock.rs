//! The agent lock (PLAN.md section 3.6, D-10).
//!
//! The Rust agent resolves the existing regular database path before taking
//! a stable sibling lock. Symlink/relative spellings therefore share ownership.
//! The separate lock avoids interfering with SQLite's own locking.

use rustix::fs::OFlags;
use std::ffi::OsString;
use std::fmt;
use std::fs::{File, OpenOptions, TryLockError};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

/// Suffix appended to the database path.
pub const LOCK_SUFFIX: &str = ".agent.lock";

/// Append the lock suffix to a database path. Acquisition supplies the canonical path.
pub fn agent_lock_path(db_path: &Path) -> PathBuf {
    let mut path = OsString::from(db_path.as_os_str());
    path.push(LOCK_SUFFIX);
    PathBuf::from(path)
}

/// Why the lock was not taken.
#[derive(Debug)]
pub enum LockError {
    /// Another process holds the lock.
    Held { path: PathBuf },
    /// The lock file cannot be opened or locked.
    Io {
        path: PathBuf,
        source: std::io::Error,
    },
}

impl fmt::Display for LockError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            LockError::Held { path } => write!(
                f,
                "another nyxmon agent holds {}; refusing to start",
                path.display()
            ),
            LockError::Io { path, source } => {
                write!(f, "cannot take the agent lock {}: {source}", path.display())
            }
        }
    }
}

impl std::error::Error for LockError {}

/// A held agent lock; released when dropped (or when the process exits).
#[derive(Debug)]
pub struct AgentLock {
    path: PathBuf,
    database_path: PathBuf,
    database_identity: (u64, u64),
    _file: File,
}

impl AgentLock {
    /// Take the lock of the database at `db_path` without blocking. The
    /// lock file is created with mode 0600 if missing.
    ///
    /// # Errors
    /// [`LockError::Held`] when another process (or another open of the
    /// file) holds it, [`LockError::Io`] otherwise.
    pub fn acquire(db_path: &Path) -> Result<AgentLock, LockError> {
        Self::acquire_with(db_path, |_| {})
    }

    fn acquire_with(db_path: &Path, hook: impl Fn(bool)) -> Result<AgentLock, LockError> {
        // Missing files (including dangling aliases) are refused: initialize the
        // database through Django before starting an agent.
        let database_path = db_path.canonicalize().map_err(|source| LockError::Io {
            path: db_path.to_owned(),
            source,
        })?;
        let metadata = database_path.metadata().map_err(|source| LockError::Io {
            path: database_path.clone(),
            source,
        })?;
        if !metadata.is_file() || metadata.nlink() != 1 {
            return Err(LockError::Io {
                path: database_path,
                source: std::io::Error::other("database must be a regular file with one hard link"),
            });
        }
        let database_identity = (metadata.dev(), metadata.ino());
        let path = agent_lock_path(&database_path);
        let io_error = |source| LockError::Io {
            path: path.clone(),
            source,
        };
        let parent = path.parent().expect("canonical database has parent");
        let directory = OpenOptions::new()
            .read(true)
            .custom_flags((OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::NONBLOCK).bits() as i32)
            .open(parent)
            .map_err(io_error)?;
        let parent_metadata = directory.metadata().map_err(io_error)?;
        // std opens with O_CLOEXEC, so ping children do not inherit it.
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .mode(0o600)
            .custom_flags((OFlags::NOFOLLOW | OFlags::NONBLOCK).bits() as i32)
            .open(&path)
            .map_err(io_error)?;
        let metadata = file.metadata().map_err(io_error)?;
        if !metadata.is_file() || metadata.nlink() != 1 {
            return Err(io_error(std::io::Error::other(
                "agent lock must be a regular file with one hard link",
            )));
        }
        // `File::try_lock` is `flock(LOCK_EX | LOCK_NB)` on Unix, the same
        // lock Python's `fcntl.flock` takes.
        hook(false);
        match file.try_lock() {
            Ok(()) => {
                hook(true);
                let named = std::fs::symlink_metadata(&path).map_err(io_error)?;
                let named_parent = std::fs::symlink_metadata(parent).map_err(io_error)?;
                let held = file.metadata().map_err(io_error)?;
                if !named.is_file()
                    || held.nlink() != 1
                    || (held.dev(), held.ino()) != (named.dev(), named.ino())
                    || (parent_metadata.dev(), parent_metadata.ino())
                        != (named_parent.dev(), named_parent.ino())
                {
                    return Err(io_error(std::io::Error::other(
                        "agent lock namespace changed during admission",
                    )));
                }
                Ok(AgentLock {
                    path,
                    database_path,
                    database_identity,
                    _file: file,
                })
            }
            Err(TryLockError::WouldBlock) => Err(LockError::Held { path }),
            Err(TryLockError::Error(source)) => Err(io_error(source)),
        }
    }

    /// The admitted canonical database path, also used to open SQLite so the
    /// caller's alias cannot be retargeted between locking and opening.
    pub fn database_path(&self) -> &Path {
        &self.database_path
    }

    pub(crate) fn verify_database_generation(&self) -> std::io::Result<()> {
        let path = &self.database_path;
        let metadata = path.symlink_metadata().map_err(|err| {
            std::io::Error::new(
                err.kind(),
                format!("cannot verify locked database {}: {err}", path.display()),
            )
        })?;
        if !metadata.is_file()
            || metadata.nlink() != 1
            || (metadata.dev(), metadata.ino()) != self.database_identity
        {
            return Err(std::io::Error::other(format!(
                "locked database generation changed: {}",
                path.display()
            )));
        }
        Ok(())
    }

    /// The lock file path.
    pub fn path(&self) -> &Path {
        &self.path
    }
}

/// Held while a test of this binary starts a child process.
#[cfg(test)]
static STARTING_CHILD: std::sync::Mutex<()> = std::sync::Mutex::new(());

/// [`AgentLock::acquire`] for a lock another owner in this process has just
/// released. Until a starting child reaches its `exec` it holds a copy of
/// every open descriptor, so a `flock` outlives its owner for that moment:
/// no child of a parallel test may be starting here.
#[cfg(test)]
pub(crate) fn acquire_released(db_path: &Path) -> Result<AgentLock, LockError> {
    let _no_child = STARTING_CHILD.lock().unwrap_or_else(|e| e.into_inner());
    AgentLock::acquire(db_path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn competing_process_replaces_name_before_or_after_flock() {
        use std::io::{BufRead, BufReader, Write};
        use std::process::{Command, Stdio};
        for after_lock in [false, true] {
            let dir = tempfile::tempdir().unwrap();
            let db = dir.path().join("db");
            File::create(&db).unwrap();
            let path = agent_lock_path(&db);
            let child = std::cell::RefCell::new(None);
            let outcome = AgentLock::acquire_with(&db, |locked| {
                if locked != after_lock {
                    return;
                }
                // Until "ready": then the child is past its exec.
                let _starting = STARTING_CHILD.lock().unwrap_or_else(|e| e.into_inner());
                let mut process = Command::new("python3")
                    .args(["-c", "import os,sys,fcntl; p=sys.argv[1]; os.rename(p,p+'.old'); f=open(p,'w'); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB); print('ready',flush=True); sys.stdin.readline()"])
                    .arg(&path).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
                let mut ready = String::new();
                BufReader::new(process.stdout.take().unwrap())
                    .read_line(&mut ready)
                    .unwrap();
                assert_eq!(ready, "ready\n");
                *child.borrow_mut() = Some(process);
            });
            assert!(outcome.is_err());
            let mut process = child.into_inner().unwrap();
            process.stdin.take().unwrap().write_all(b"done\n").unwrap();
            assert!(process.wait().unwrap().success());
            assert!(path.exists());
        }
    }

    #[test]
    fn replaced_lock_or_parent_is_refused_during_admission() {
        for after_lock in [false, true] {
            for parent in [false, true] {
                let dir = tempfile::tempdir().unwrap();
                let home = dir.path().join("home");
                std::fs::create_dir(&home).unwrap();
                let db = home.join("db");
                File::create(&db).unwrap();
                let path = agent_lock_path(&db);
                let outcome = AgentLock::acquire_with(&db, |locked| {
                    if locked != after_lock {
                        return;
                    }
                    if parent {
                        std::fs::rename(&home, dir.path().join("old")).unwrap();
                        std::fs::create_dir(&home).unwrap();
                        File::create(&db).unwrap();
                    } else {
                        std::fs::rename(&path, home.join("old-lock")).unwrap();
                    }
                    File::create(&path).unwrap();
                    let owner = AgentLock::acquire(&db).unwrap();
                    drop(owner);
                });
                assert!(outcome.is_err(), "admitted displaced lock");
                assert!(path.exists(), "must not delete replacement");
            }
        }
    }
}
