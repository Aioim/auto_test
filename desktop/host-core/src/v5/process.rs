//! Supervised child processes.
//!
//! Every host Python invocation is wrapped by the host-owned
//! `pytest_supervisor.py` script. The supervisor owns the actual adapter
//! process group (or Windows Job Object) and only starts the real child after
//! the host writes `GO` to the control pipe. The host keeps that pipe open for
//! the entire operation: if the host dies, EOF reaches the supervisor, which
//! kills the whole process tree even when test code would block a Python
//! signal handler.

use std::collections::VecDeque;
use std::ffi::OsStr;
use std::io::{Read, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, ChildStdout, ChildStderr, Command, ExitStatus, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

const MAX_CAPTURE_BYTES: usize = 256 * 1024;
const DRAIN_GRACE: Duration = Duration::from_secs(2);

/// Build the host-owned supervisor invocation. The supervisor itself is run in
/// isolated mode so project `PYTHONPATH`/site hooks cannot tamper with it; the
/// target command receives the caller's unmodified environment.
pub fn supervisor_command(runtime: &Path, supervisor: &Path) -> Command {
    let mut command = Command::new(runtime);
    command
        .arg("-I")
        .arg("-S")
        .arg("-B")
        .arg(supervisor);
    command
}

/// Append the `-- <program> <args...>` target command to a supervisor.
pub fn target_args<I, S>(
    command: &mut Command,
    program: &Path,
    args: I,
)
where
    I: IntoIterator<Item = S>,
    S: AsRef<OsStr>,
{
    command.arg("--").arg(program);
    for arg in args {
        command.arg(arg);
    }
}

#[derive(Debug, Clone)]
pub struct ProcessOutput {
    pub success: bool,
    pub code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
    pub timed_out: bool,
    pub cancelled: bool,
    pub stdout_truncated: bool,
    pub stderr_truncated: bool,
}

/// A child that owns a process tree (Unix process group or Windows Job Object).
pub struct SupervisedChild {
    child: Child,
    control: ChildStdin,
    tree: ProcessTree,
}

impl SupervisedChild {
    pub fn pid(&self) -> u32 {
        self.child.id()
    }

    pub fn take_stdout(&mut self) -> Option<ChildStdout> {
        self.child.stdout.take()
    }

    pub fn take_stderr(&mut self) -> Option<ChildStderr> {
        self.child.stderr.take()
    }

    /// Release the supervised child to start running. The supervisor must not
    /// launch the real process before this succeeds.
    pub fn write_go(&mut self) -> Result<(), String> {
        self.control
            .write_all(b"GO\n")
            .and_then(|_| self.control.flush())
            .map_err(|error| format!("无法通知子进程启动：{error}"))
    }

    pub fn try_wait(&mut self) -> std::io::Result<Option<ExitStatus>> {
        self.child.try_wait()
    }

    pub fn wait(&mut self) -> std::io::Result<ExitStatus> {
        self.child.wait()
    }

    pub fn kill_tree(&mut self) {
        self.tree.kill();
        let _ = self.child.kill();
    }
}

impl Drop for SupervisedChild {
    fn drop(&mut self) {
        self.kill_tree();
    }
}

#[cfg(unix)]
struct ProcessTree {
    pgid: i32,
}

#[cfg(unix)]
impl ProcessTree {
    fn new(pid: u32) -> Self {
        Self { pgid: pid as i32 }
    }

    fn kill(&self) {
        if self.pgid > 1 {
            unsafe {
                let _ = libc::kill(-self.pgid, libc::SIGKILL);
            }
        }
    }
}

#[cfg(unix)]
impl Drop for ProcessTree {
    fn drop(&mut self) {
        self.kill();
    }
}

#[cfg(windows)]
struct ProcessTree {
    // Raw Win32 handles are not `Send` by themselves, but a Job Object handle
    // can be safely owned and terminated from the run thread.
    job: usize,
}

#[cfg(windows)]
impl ProcessTree {
    fn attach(child: &Child) -> Result<Self, String> {
        use std::mem::{size_of, zeroed};
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
        use windows_sys::Win32::System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };

        let job: HANDLE = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if job.is_null() {
            return Err(format!(
                "无法创建进程 Job 对象：{}",
                std::io::Error::last_os_error()
            ));
        }

        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let configured = unsafe {
            SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &limits as *const _ as *const std::ffi::c_void,
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if configured == 0 {
            let error = std::io::Error::last_os_error();
            unsafe {
                CloseHandle(job);
            }
            return Err(format!("无法配置进程 Job 对象：{error}"));
        }

        let assigned = unsafe {
            AssignProcessToJobObject(job, child.as_raw_handle() as HANDLE)
        };
        if assigned == 0 {
            let error = std::io::Error::last_os_error();
            unsafe {
                TerminateJobObject(job, 1);
                CloseHandle(job);
            }
            return Err(format!("无法把子进程加入 Job 对象：{error}"));
        }
        Ok(Self { job: job as usize })
    }

    fn kill(&self) {
        unsafe {
            let _ = windows_sys::Win32::System::JobObjects::TerminateJobObject(
                self.job as windows_sys::Win32::Foundation::HANDLE,
                1,
            );
        }
    }
}

#[cfg(windows)]
impl Drop for ProcessTree {
    fn drop(&mut self) {
        unsafe {
            let _ = windows_sys::Win32::Foundation::CloseHandle(
                self.job as windows_sys::Win32::Foundation::HANDLE,
            );
        }
    }
}

/// Spawn a host-owned supervisor and attach it to a process tree before any
/// real command is allowed to start.
pub fn spawn_supervised(command: &mut Command) -> Result<SupervisedChild, String> {
    command.stdin(Stdio::piped());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0);
    }
    let mut child = command
        .spawn()
        .map_err(|error| format!("无法启动受控子进程：{error}"))?;
    #[cfg(unix)]
    let tree = ProcessTree::new(child.id());
    #[cfg(windows)]
    let tree = match ProcessTree::attach(&child) {
        Ok(tree) => tree,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    let control = child
        .stdin
        .take()
        .ok_or_else(|| "受控子进程没有控制管道".to_string())?;
    Ok(SupervisedChild {
        child,
        control,
        tree,
    })
}

/// Run a supervisor command with a total timeout. stdout/stderr are drained
/// concurrently, so a child that writes more than the OS pipe buffer cannot
/// block the wait. The timeout covers both process wait and pipe drain.
pub fn run_with_timeout(
    command: &mut Command,
    timeout: Duration,
) -> Result<ProcessOutput, String> {
    run_with_timeout_and_cancel(command, timeout, None)
}

/// Run a supervisor command with a timeout and an optional cooperative cancel
/// probe. When the probe returns `true`, the whole process tree is killed and
/// the returned output has `cancelled = true`.
pub fn run_with_timeout_and_cancel(
    command: &mut Command,
    timeout: Duration,
    cancel: Option<&dyn Fn() -> bool>,
) -> Result<ProcessOutput, String> {
    command
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = spawn_supervised(command)?;
    let stdout = child.take_stdout();
    let stderr = child.take_stderr();
    let (sender, receiver) = mpsc::channel();
    let out_sender = sender.clone();
    if let Some(stdout) = stdout {
        thread::spawn(move || {
            let capture = read_capture(stdout, MAX_CAPTURE_BYTES);
            let _ = out_sender.send((StreamKind::Stdout, capture));
        });
    }
    if let Some(stderr) = stderr {
        thread::spawn(move || {
            let capture = read_capture(stderr, MAX_CAPTURE_BYTES);
            let _ = sender.send((StreamKind::Stderr, capture));
        });
    }

    child.write_go()?;
    let deadline = Instant::now() + timeout;
    let mut timed_out = false;
    let mut cancelled = false;
    let status: Option<ExitStatus>;
    loop {
        if cancel.map(|probe| probe()).unwrap_or(false) {
            cancelled = true;
            child.kill_tree();
            status = child.wait().ok();
            break;
        }
        match child.try_wait() {
            Ok(Some(value)) => {
                status = Some(value);
                break;
            }
            Ok(None) => {}
            Err(error) => {
                child.kill_tree();
                let _ = child.wait();
                return Err(format!("等待受控子进程失败：{error}"));
            }
        }
        if Instant::now() >= deadline {
            timed_out = true;
            child.kill_tree();
            status = child.wait().ok();
            break;
        }
        thread::sleep(Duration::from_millis(20));
    }

    let mut drain_deadline = if timed_out || cancelled {
        Instant::now() + DRAIN_GRACE
    } else {
        deadline
    };
    let mut stdout_capture = StreamCapture::default();
    let mut stderr_capture = StreamCapture::default();
    let mut got_stdout = false;
    let mut got_stderr = false;
    while !(got_stdout && got_stderr) {
        let remaining = drain_deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            if !timed_out && !cancelled {
                timed_out = true;
                child.kill_tree();
                drain_deadline = Instant::now() + DRAIN_GRACE;
                continue;
            }
            break;
        }
        match receiver.recv_timeout(remaining) {
            Ok((StreamKind::Stdout, capture)) => {
                stdout_capture = capture;
                got_stdout = true;
            }
            Ok((StreamKind::Stderr, capture)) => {
                stderr_capture = capture;
                got_stderr = true;
            }
            Err(mpsc::RecvTimeoutError::Timeout) => continue,
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }

    Ok(ProcessOutput {
        success: !timed_out && !cancelled && status.map(|value| value.success()).unwrap_or(false),
        code: status.and_then(|value| value.code()),
        stdout: stdout_capture.text(),
        stderr: stderr_capture.text(),
        timed_out,
        cancelled,
        stdout_truncated: stdout_capture.truncated,
        stderr_truncated: stderr_capture.truncated,
    })
}

enum StreamKind {
    Stdout,
    Stderr,
}

#[derive(Default)]
struct StreamCapture {
    bytes: Vec<u8>,
    truncated: bool,
}

impl StreamCapture {
    fn text(&self) -> String {
        String::from_utf8_lossy(&self.bytes).into_owned()
    }
}

fn read_capture(mut reader: impl Read, limit: usize) -> StreamCapture {
    let mut tail = VecDeque::with_capacity(limit);
    let mut buffer = [0u8; 8192];
    let mut truncated = false;
    loop {
        let read = match reader.read(&mut buffer) {
            Ok(0) => break,
            Ok(read) => read,
            Err(_) => break,
        };
        if read >= limit {
            tail.clear();
            tail.extend(&buffer[read - limit..read]);
            truncated = true;
        } else {
            tail.extend(&buffer[..read]);
            if tail.len() > limit {
                let excess = tail.len() - limit;
                tail.drain(..excess);
                truncated = true;
            }
        }
    }
    StreamCapture {
        bytes: tail.into_iter().collect(),
        truncated,
    }
}
