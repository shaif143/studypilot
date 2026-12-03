//! The macOS application shell.
//!
//! Responsibilities, deliberately kept narrow: start and supervise the Python
//! backend, hand the webview its address and secret, and shut the backend down
//! on exit. All application logic lives in the shared frontend and the backend.
//!
//! Startup is asynchronous. The bundled backend is a self-extracting
//! executable and takes a few seconds on a cold launch, so blocking the setup
//! hook would leave the user looking at an unresponsive window. Instead the
//! window appears straight away and the webview's first `backend_info` call
//! waits for readiness, which is also what lets the frontend show a startup
//! failure rather than an app that silently cannot load anything.
//!
//! A start that fails is not the end of the launch. One that could go
//! differently a second time is tried again without being shown, and when it
//! is shown the window offers to start the engine again, so quitting the app
//! is never the way to recover.

mod backend;

use std::sync::{Arc, Mutex};
use std::time::Duration;

use backend::{Backend, BackendInfo};
use tauri::{AppHandle, Manager, RunEvent, WindowEvent};

const POLL_INTERVAL: Duration = Duration::from_millis(120);
/// Starts tried before a failure is shown.
const ATTEMPTS: u32 = 2;

enum Startup {
    Starting,
    Ready,
    Failed(String),
}

struct Supervisor {
    startup: Startup,
    /// The engine process, from the moment it exists.
    backend: Option<Arc<Backend>>,
    /// Counts starts, so a start that was replaced cannot report over its
    /// replacement.
    generation: u64,
}

#[derive(Clone)]
struct BackendState(Arc<Mutex<Supervisor>>);

impl BackendState {
    fn new() -> Self {
        Self(Arc::new(Mutex::new(Supervisor {
            startup: Startup::Starting,
            backend: None,
            generation: 0,
        })))
    }

    /// Current state: `Ok(Some(info))` once ready, `Ok(None)` while starting.
    fn poll(&self) -> Result<Option<BackendInfo>, String> {
        let guard = self
            .0
            .lock()
            .map_err(|_| "The engine supervisor stopped responding.".to_string())?;
        match (&guard.startup, &guard.backend) {
            (Startup::Ready, Some(backend)) => Ok(Some(backend.info())),
            (Startup::Failed(message), _) => Err(message.clone()),
            _ => Ok(None),
        }
    }

    fn shutdown(&self) {
        if let Ok(guard) = self.0.lock() {
            if let Some(backend) = &guard.backend {
                backend.shutdown();
            }
        }
    }

    /// Stop whatever engine there is and start a new one, off the caller's
    /// thread.
    fn launch(&self, app: AppHandle) {
        let generation = {
            let Ok(mut guard) = self.0.lock() else { return };
            if let Some(backend) = guard.backend.take() {
                backend.shutdown();
            }
            guard.generation += 1;
            guard.startup = Startup::Starting;
            guard.generation
        };
        let state = self.clone();
        std::thread::spawn(move || state.run(&app, generation));
    }

    /// Whether `generation` is still the start in charge; if so, record its
    /// process so it can be stopped.
    fn adopt(&self, generation: u64, backend: &Arc<Backend>) -> bool {
        match self.0.lock() {
            Ok(mut guard) if guard.generation == generation => {
                guard.backend = Some(backend.clone());
                true
            }
            _ => false,
        }
    }

    fn conclude(&self, generation: u64, startup: Startup) {
        if let Ok(mut guard) = self.0.lock() {
            if guard.generation == generation {
                guard.startup = startup;
            }
        }
    }

    fn run(&self, app: &AppHandle, generation: u64) {
        let mut attempt = 1;
        loop {
            let result = backend::spawn(app).map(Arc::new).and_then(|backend| {
                if !self.adopt(generation, &backend) {
                    // Replaced while it was being spawned: nobody wants it.
                    backend.shutdown();
                    return Ok(None);
                }
                backend.wait_ready().map(|()| Some(backend))
            });
            match result {
                Ok(Some(_)) => return self.conclude(generation, Startup::Ready),
                Ok(None) => return,
                Err(error) => {
                    eprintln!("[studypilot] backend failed to start: {error}");
                    // Do not leave an orphaned process behind on a failed start.
                    let superseded = match self.0.lock() {
                        Ok(mut guard) if guard.generation == generation => {
                            if let Some(backend) = guard.backend.take() {
                                backend.shutdown();
                            }
                            false
                        }
                        _ => true,
                    };
                    if superseded {
                        return;
                    }
                    if attempt < ATTEMPTS && error.worth_retrying() {
                        attempt += 1;
                        continue;
                    }
                    return self.conclude(generation, Startup::Failed(error.to_string()));
                }
            }
        }
    }
}

/// Return the local backend's address and this launch's token.
///
/// Waits for the engine to finish starting, however long that takes: the
/// supervisor always ends in ready or failed. The token exists only in the
/// shell's memory and in the sidecar's environment, so this command is the
/// only way the webview can obtain it.
#[tauri::command]
async fn backend_info(state: tauri::State<'_, BackendState>) -> Result<BackendInfo, String> {
    loop {
        match state.poll()? {
            Some(info) => return Ok(info),
            None => tokio::time::sleep(POLL_INTERVAL).await,
        }
    }
}

/// Stop the engine, if there is one, and start it again. For the window's
/// "Try again", so a failed start does not mean quitting the app.
#[tauri::command]
fn restart_backend(app: AppHandle, state: tauri::State<'_, BackendState>) {
    state.launch(app);
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![backend_info, restart_backend])
        .setup(|app| {
            let state = BackendState::new();
            app.manage(state.clone());

            // Started off the main thread so the window paints immediately.
            state.launch(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::Destroyed = event {
                if let Some(state) = window.app_handle().try_state::<BackendState>() {
                    state.shutdown();
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building the StudyPilot application")
        .run(|app, event| {
            // Exit and ExitRequested both fire on quit paths; shutdown is
            // idempotent, so covering both is safe and avoids an orphan.
            if matches!(event, RunEvent::ExitRequested { .. } | RunEvent::Exit) {
                if let Some(state) = app.try_state::<BackendState>() {
                    state.shutdown();
                }
            }
        });
}
