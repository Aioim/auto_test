//! Cooperative cancellation and deadline for workspace scans.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Instant;

use crate::error::HostError;

pub const CANCELLED: &str = "E_V5_SCAN_CANCELLED";
pub const TIMEOUT: &str = "E_V5_SCAN_TIMEOUT";

#[derive(Clone)]
pub struct ScanControl {
    cancelled: Arc<AtomicBool>,
    deadline: Option<Instant>,
}

impl Default for ScanControl {
    fn default() -> Self {
        Self {
            cancelled: Arc::new(AtomicBool::new(false)),
            deadline: None,
        }
    }
}

impl ScanControl {
    pub fn new(deadline: Option<Instant>) -> Self {
        Self {
            cancelled: Arc::new(AtomicBool::new(false)),
            deadline,
        }
    }

    pub fn cancel(&self) {
        self.cancelled.store(true, Ordering::SeqCst);
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::SeqCst)
    }

    pub fn deadline(&self) -> Option<Instant> {
        self.deadline
    }

    pub fn check(&self) -> Result<(), HostError> {
        if self.is_cancelled() {
            return Err(HostError::new(CANCELLED, "扫描已取消。"));
        }
        if self
            .deadline
            .map(|deadline| Instant::now() >= deadline)
            .unwrap_or(false)
        {
            return Err(HostError::new(TIMEOUT, "扫描超过时间上限，已停止。"));
        }
        Ok(())
    }
}
