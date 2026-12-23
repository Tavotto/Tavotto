//! A single application-start process, with no session or project. It may import
//! libraries while the UI loads. Only the first open can take it, before ping.
use std::sync::{
    mpsc::{channel, Receiver, Sender},
    Arc, Mutex,
};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use serde_json::json;

use crate::worker::{SpawnSpec, WorkerEvent, WorkerProc};

// Private activation line, including LF. The Python reader enforces the same
// bound. Larger requests keep the ordinary argv path.
const ACTIVATION_LIMIT: usize = 1 << 20;

pub(crate) struct Prepared {
    pub worker: WorkerProc,
    pub tx: Sender<WorkerEvent>,
    pub rx: Receiver<WorkerEvent>,
}

pub(crate) struct Preload {
    spec: SpawnSpec,
    deadline: Instant,
    slot: Arc<Mutex<Option<Prepared>>>,
    stop: Option<Sender<()>>,
    task: Option<JoinHandle<()>>,
}

impl Preload {
    pub fn start(spec: SpawnSpec, ttl: Duration) -> std::io::Result<Self> {
        let deadline = Instant::now()
            .checked_add(ttl)
            .ok_or_else(|| std::io::Error::other("invalid preload deadline"))?;
        let slot = Arc::new(Mutex::new(None));
        let (stop, cancel) = channel();
        let storage = Arc::clone(&slot);
        let launch = spec.clone();
        let task = std::thread::Builder::new()
            .name("workerd-preload".into())
            .spawn(move || {
                let (tx, rx) = channel();
                // Spawn and reap off the supervisor loop. Dropping the sender also
                // handles shutdown or the first open arriving during CreateProcess.
                let worker = match WorkerProc::spawn(&launch, 1, tx.clone()) {
                    Ok(worker) => worker,
                    Err(err) => {
                        eprintln!("worker preload failed: {err}");
                        return;
                    }
                };
                *storage.lock().unwrap() = Some(Prepared { worker, tx, rx });
                let _ = cancel.recv_timeout(deadline.saturating_duration_since(Instant::now()));
                let unused = storage.lock().unwrap().take();
                if let Some(unused) = unused {
                    unused.worker.discard_startup();
                }
            })?;
        Ok(Self {
            spec,
            deadline,
            slot,
            stop: Some(stop),
            task: Some(task),
        })
    }

    // The last token of the preparatory command is a placeholder. Replace
    // just that token with the real suffix. Never infer a runtime or a task.
    pub fn take(&mut self, spec: &SpawnSpec, allowed: bool) -> Option<Prepared> {
        let stop = self.stop.take()?;
        let (_, prefix) = self.spec.argv.split_last()?;
        if !allowed
            || prefix.is_empty()
            || !spec.argv.starts_with(prefix)
            || spec.argv.get(prefix.len()).map(String::as_str) != Some("--script")
            || spec.log_path.is_none()
            || spec.env != self.spec.env
            || spec.cwd != self.spec.cwd
            || spec.max_frame_bytes != self.spec.max_frame_bytes
            || Instant::now() >= self.deadline
        {
            return None;
        }
        let header =
            json!({"argv":&spec.argv[prefix.len()..],"log_path":spec.log_path}).to_string();
        if header.len() >= ACTIVATION_LIMIT {
            return None;
        }
        let mut slot = self.slot.lock().unwrap();
        if Instant::now() >= self.deadline || !slot.as_ref()?.worker.is_alive() {
            return None;
        }
        let prepared = slot.take()?;
        drop(slot);
        drop(stop);
        prepared.worker.send_line(header);
        Some(prepared)
    }
}

impl Drop for Preload {
    fn drop(&mut self) {
        self.stop.take();
        if let Some(task) = self.task.take() {
            let _ = task.join();
        }
    }
}
