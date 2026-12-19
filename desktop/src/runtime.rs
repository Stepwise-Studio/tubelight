use std::{
    io::{self, BufRead, BufReader},
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

pub struct Runtime(Child);

fn valid_link(link: &str) -> bool {
    let Some((port, token)) = link.strip_prefix("http://127.0.0.1:").and_then(|s| s.split_once("/#")) else { return false; };
    port.parse::<u16>().is_ok_and(|p| p > 0)
        && port.bytes().all(|c| c.is_ascii_digit())
        && token.len() == 43
        && token.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))
}

impl Runtime {
    pub fn start(root: &Path) -> io::Result<(Self, String)> {
        #[cfg(feature = "portable")]
        let mut command = {
            let _ = root;
            let shell = std::env::current_exe()?;
            let executable = if cfg!(windows) { "runtime.exe" } else { "runtime" };
            Command::new(shell.with_file_name("runtime").join(executable))
        };
        #[cfg(not(feature = "portable"))]
        let mut command = {
            let python = if cfg!(windows) { "Scripts/python.exe" } else { "bin/python" };
            let mut cmd = Command::new(root.parent().unwrap().join("agent-service/.venv").join(python));
            cmd.arg("-I").arg(root.join("sidecar.py"));
            cmd
        };
        let mut runtime = Self(command.stdin(Stdio::piped()).stdout(Stdio::piped()).spawn()?);
        let stdout = runtime.0.stdout.take().unwrap();
        let (send, recv) = mpsc::sync_channel(1);
        thread::spawn(move || {
            if let Some(Ok(line)) = BufReader::new(stdout).lines().next() {
                let _ = send.send(line);
            }
        });
        let link = recv.recv_timeout(Duration::from_secs(20)).ok().filter(|s| valid_link(s))
            .ok_or_else(|| io::Error::other("Local service failed to start"))?;
        Ok((runtime, link))
    }

    pub fn ended(&mut self) -> bool {
        !matches!(self.0.try_wait(), Ok(None))
    }
}

impl Drop for Runtime {
    fn drop(&mut self) {
        drop(self.0.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            if self.ended() { return; }
            thread::sleep(Duration::from_millis(50));
        }
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn handshake_is_loopback_only() {
        let token = "a".repeat(43);
        for bad in ["localhost:12", "127.0.0.1:0", "127.0.0.1:99999", "127.0.0.1:12@host", "127.0.0.1:12/path"] {
            assert!(!valid_link(&format!("http://{bad}/#{token}")));
        }
        assert!(valid_link(&format!("http://127.0.0.1:5555/#{token}")));
    }
    #[cfg(not(feature = "portable"))]
    #[test]
    fn session_ends_with_shell() {
        let dir = std::env::temp_dir().join(format!("tl-shell-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        std::env::set_var("TL_LOCAL_DB", dir.join("test.sqlite"));
        let (runtime, link) = Runtime::start(&std::env::current_dir().unwrap()).unwrap();
        let addr = link.strip_prefix("http://").unwrap().split('/').next().unwrap();
        assert!(std::net::TcpStream::connect(addr).is_ok());
        drop(runtime);
        assert!(std::net::TcpStream::connect(addr).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
