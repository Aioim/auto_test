//! Platform process-tree guards for a spawned command.
//!
//! Windows puts the direct child into a Job Object with
//! `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so terminating the job (or dropping its
//! handle) also takes down pytest/webdriver descendants even when `taskkill`
//! cannot run. Other platforms keep the existing taskkill/kill fallback.
//!
//! `ProcessHandle` keeps termination available after the `Child` handle itself
//! moves to a waiter thread: Windows duplicates the process handle, Unix keeps
//! the pid and sends SIGKILL directly. The command worker can then block on a
//! condvar until the waiter reports exit instead of polling `try_wait` every
//! 20 ms.

use std::process::Child;

#[cfg(windows)]
mod platform {
    use super::Child;
    use std::ffi::c_void;
    use std::mem::size_of;
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Foundation::{
        CloseHandle, DuplicateHandle, DUPLICATE_SAME_ACCESS, HANDLE,
    };
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{GetCurrentProcess, TerminateProcess};

    pub(crate) struct ProcessJob {
        handle: HANDLE,
    }

    // SAFETY: the handle is a kernel object handle. Job/process operations and
    // CloseHandle may be called from any thread; ownership stays with this
    // value and moves with it into the run worker.
    unsafe impl Send for ProcessJob {}

    impl ProcessJob {
        pub(crate) fn attach(child: &Child) -> Option<Self> {
            let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
            if handle.is_null() {
                return None;
            }
            let job = Self { handle };
            let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let configured = unsafe {
                SetInformationJobObject(
                    job.handle,
                    JobObjectExtendedLimitInformation,
                    &limits as *const _ as *const c_void,
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                )
            };
            if configured == 0 {
                return None;
            }
            let assigned =
                unsafe { AssignProcessToJobObject(job.handle, child.as_raw_handle() as HANDLE) };
            if assigned == 0 {
                return None;
            }
            Some(job)
        }

        pub(crate) fn terminate(&self) -> bool {
            unsafe { TerminateJobObject(self.handle, 1) != 0 }
        }
    }

    impl Drop for ProcessJob {
        fn drop(&mut self) {
            // KILL_ON_JOB_CLOSE makes this the final cleanup for a process that
            // exited while descendants kept inherited pipes open.
            unsafe {
                CloseHandle(self.handle);
            }
        }
    }

    /// A second termination path that does not borrow the `Child`.
    pub(crate) struct ProcessHandle {
        handle: HANDLE,
    }

    // SAFETY: this is an owned process handle; TerminateProcess and
    // CloseHandle may be called from any thread.
    unsafe impl Send for ProcessHandle {}

    impl ProcessHandle {
        pub(crate) fn from_child(child: &Child) -> Option<Self> {
            let current = unsafe { GetCurrentProcess() };
            let mut duplicated: HANDLE = std::ptr::null_mut();
            let duplicated_ok = unsafe {
                DuplicateHandle(
                    current,
                    child.as_raw_handle() as HANDLE,
                    current,
                    &mut duplicated,
                    0,
                    0,
                    DUPLICATE_SAME_ACCESS,
                )
            };
            (duplicated_ok != 0 && !duplicated.is_null()).then_some(Self { handle: duplicated })
        }

        pub(crate) fn terminate(&self) -> bool {
            unsafe { TerminateProcess(self.handle, 1) != 0 }
        }
    }

    impl Drop for ProcessHandle {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.handle);
            }
        }
    }
}

#[cfg(not(windows))]
mod platform {
    use super::Child;

    pub(crate) struct ProcessJob;

    impl ProcessJob {
        pub(crate) fn attach(_child: &Child) -> Option<Self> {
            None
        }

        pub(crate) fn terminate(&self) -> bool {
            false
        }
    }

    pub(crate) struct ProcessHandle {
        pid: u32,
    }

    impl ProcessHandle {
        pub(crate) fn from_child(child: &Child) -> Option<Self> {
            Some(Self { pid: child.id() })
        }

        pub(crate) fn terminate(&self) -> bool {
            #[cfg(unix)]
            {
                // Child::kill needs `&mut Child`, which belongs to the waiter
                // thread; keep the same SIGKILL fallback without moving it.
                extern "C" {
                    fn kill(pid: i32, signal: i32) -> i32;
                }
                self.pid != 0 && unsafe { kill(self.pid as i32, 9) == 0 }
            }
            #[cfg(not(unix))]
            {
                let _ = self.pid;
                false
            }
        }
    }
}

pub(crate) use platform::{ProcessHandle, ProcessJob};
