//! Supervision of the local Python backend.
//!
//! The backend runs as a Tauri sidecar: a self-contained ARM64 executable
//! bundled inside the `.app`, so the installed application does not depend on
//! a Python interpreter, a virtual environment, Docker, or the user's `PATH`.
//!
//! Three things make the local service safe to run:
//!
//! * **A per-launch secret.** The shell generates a random token and passes it
//!   to the sidecar in its environment. Only the webview can obtain it (via the
//!   `backend_info` command), so another process on the machine that finds the
//!   open port cannot read the student's documents.
//! * **An ephemeral loopback port.** The port is chosen by asking the OS for a
//!   free one and binding to `127.0.0.1`, so the service is never reachable
//!   from the network and never collides with another application.
//! * **Explicit lifecycle.** Startup is confirmed by polling the liveness
//!   endpoint, and the process is killed when the app exits rather than left
//!   running.
//!
//! Starting is in two steps, `spawn` and `wait_ready`, so the shell holds the
//! process from the moment it exists and can stop it while it is still
//! starting. How long a start takes is not the engine's to decide: unpacking
//! after an update takes a while, and macOS may be asking the user for their
//! password before it lets the engine read the saved keys. So the wait ends
//! when the engine answers or when its process is gone, and the time limit is
//! only a backstop for a process that is alive and silent.

use std::collections::VecDeque;
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use base64::Engine as _;
use rand::RngCore;
use serde::Serialize;
use tauri::{AppHandle, Manager};
use tauri_plugin_shell::process::CommandChild;
use tauri_plugin_shell::ShellExt;

/// Name of the bundled executable, matching `externalBin` in `tauri.conf.json`.
const SIDECAR: &str = "studypilot-api";

/// The backstop for an engine that is running but never answers. Long,
/// because a person may be reading a system prompt in the meantime.
const STARTUP_TIMEOUT: Duration = Duration::from_secs(300);

/// How much of the engine's last output is kept to explain an early exit.
const TAIL_LINES: usize = 6;

#[derive(Debug, Clone, Serialize)]
pub struct BackendInfo {
    pub base_url: String,
    pub token: String,
}

/// The backend process, held on the Tauri app state from the moment it is
/// spawned.
pub struct Backend {
    info: BackendInfo,
    child: Mutex<Option<CommandChild>>,
    /// Set when the process has gone, whoever ended it.
    exited: Arc<AtomicBool>,
    /// The last lines it wrote, for the message when it exits while starting.
    tail: Arc<Mutex<VecDeque<String>>>,
}

impl Backend {
    pub fn info(&self) -> BackendInfo {
        self.info.clone()
    }

    /// Terminate the sidecar. Safe to call more than once.
    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(child) = guard.take() {
                // `kill` sends SIGKILL; the backend holds no un-flushed state
                // because SQLite commits per request in WAL mode.
                let _ = child.kill();
            }
        }
    }

    /// Poll the unauthenticated liveness endpoint until the backend answers,
    /// its process ends, or the backstop passes.
    pub fn wait_ready(&self) -> Result<(), StartError> {
        let deadline = Instant::now() + STARTUP_TIMEOUT;
        let url = format!("{}/healthz", self.info.base_url);
        let mut last_error = String::from("no response");

        while Instant::now() < deadline {
            if self.exited.load(Ordering::SeqCst) {
                return Err(StartError::Exited(self.last_output()));
            }
            match ureq::get(&url).timeout(Duration::from_secs(2)).call() {
                Ok(response) if response.status() == 200 => return Ok(()),
                Ok(response) => last_error = format!("status {}", response.status()),
                Err(error) => last_error = error.to_string(),
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        Err(StartError::Timeout(last_error))
    }

    fn last_output(&self) -> String {
        let lines = match self.tail.lock() {
            Ok(tail) => tail.iter().cloned().collect::<Vec<_>>().join(" "),
            Err(_) => String::new(),
        };
        let text: String = lines.chars().take(400).collect();
        if text.trim().is_empty() {
            "it wrote nothing before it stopped".into()
        } else {
            text
        }
    }
}

#[derive(Debug)]
pub enum StartError {
    NoPort(String),
    Spawn(String),
    /// The process ended before it answered.
    Exited(String),
    Timeout(String),
}

impl StartError {
    /// Whether starting again straight away could go differently. A port
    /// taken in the moment between choosing it and using it, or a process
    /// that died, can; a process that sat silent for minutes will not.
    pub fn worth_retrying(&self) -> bool {
        matches!(self, Self::NoPort(_) | Self::Exited(_))
    }
}

impl std::fmt::Display for StartError {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::NoPort(detail) => {
                write!(formatter, "Could not reserve a local port: {detail}")
            }
            Self::Spawn(detail) => write!(
                formatter,
                "The bundled StudyPilot engine could not be started: {detail}"
            ),
            Self::Exited(detail) => write!(
                formatter,
                "The StudyPilot engine stopped while it was starting: {detail}"
            ),
            Self::Timeout(detail) => write!(
                formatter,
                "The StudyPilot engine was running but did not answer for five minutes: {detail}"
            ),
        }
    }
}

/// Generate a 32-byte URL-safe token for this launch.
fn generate_token() -> String {
    let mut bytes = [0u8; 32];
    rand::thread_rng().fill_bytes(&mut bytes);
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

/// Ask the OS for a free loopback port.
///
/// There is an unavoidable race between releasing the listener and the backend
/// binding it; it is small, and a bind failure surfaces as a startup timeout
/// with a clear message rather than a silent hang.
fn reserve_port() -> Result<u16, StartError> {
    let listener = TcpListener::bind("127.0.0.1:0")
        .map_err(|error| StartError::NoPort(error.to_string()))?;
    let port = listener
        .local_addr()
        .map_err(|error| StartError::NoPort(error.to_string()))?
        .port();
    drop(listener);
    Ok(port)
}

/// Start the sidecar. It is not ready yet: call `wait_ready` on the result.
pub fn spawn(app: &AppHandle) -> Result<Backend, StartError> {
    let port = reserve_port()?;
    let token = generate_token();
    let base_url = format!("http://127.0.0.1:{port}");

    // The backend writes the database and uploaded files here. Using Tauri's
    // resolver keeps it inside the sandboxed application-support directory.
    let data_dir = app
        .path()
        .app_data_dir()
        .map_err(|error| StartError::Spawn(format!("no application data directory: {error}")))?;
    if let Err(error) = std::fs::create_dir_all(&data_dir) {
        return Err(StartError::Spawn(format!(
            "could not create {}: {error}",
            data_dir.display()
        )));
    }

    let command = app
        .shell()
        .sidecar(SIDECAR)
        .map_err(|error| StartError::Spawn(error.to_string()))?
        // `env` replaces the inherited environment for these keys only, so the
        // backend does not depend on the user's shell configuration.
        .env("STUDYPILOT_PORT", port.to_string())
        .env("STUDYPILOT_HOST", "127.0.0.1")
        .env("STUDYPILOT_API_TOKEN", token.clone())
        .env("STUDYPILOT_DATA_DIR", data_dir.to_string_lossy().to_string())
        .env("STUDYPILOT_LOG_LEVEL", "INFO")
        // The sidecar watches this pid and exits when the shell does. Killing
        // the child is not enough on its own: a one-file PyInstaller build
        // forks a worker, which would otherwise survive as an orphan holding
        // the port and the student's database.
        .env("STUDYPILOT_PARENT_PID", std::process::id().to_string());

    let (mut rx, child) = command
        .spawn()
        .map_err(|error| StartError::Spawn(error.to_string()))?;

    let exited = Arc::new(AtomicBool::new(false));
    let tail = Arc::new(Mutex::new(VecDeque::with_capacity(TAIL_LINES)));

    // Drain the sidecar's output so its pipe cannot fill and block it, and so
    // its structured logs reach the shell's stderr for diagnosis.
    let (seen_exit, kept) = (exited.clone(), tail.clone());
    tauri::async_runtime::spawn(async move {
        use tauri_plugin_shell::process::CommandEvent;
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                    let text = String::from_utf8_lossy(&line);
                    eprint!("[studypilot-api] {text}");
                    if let Ok(mut kept) = kept.lock() {
                        if kept.len() == TAIL_LINES {
                            kept.pop_front();
                        }
                        kept.push_back(text.trim().to_string());
                    }
                }
                CommandEvent::Error(error) => eprintln!("[studypilot-api] error: {error}"),
                CommandEvent::Terminated(status) => {
                    eprintln!("[studypilot-api] exited: {status:?}");
                    break;
                }
                _ => {}
            }
        }
        // The channel closing means the process is gone, however it went.
        seen_exit.store(true, Ordering::SeqCst);
    });

    Ok(Backend {
        info: BackendInfo { base_url, token },
        child: Mutex::new(Some(child)),
        exited,
        tail,
    })
}
