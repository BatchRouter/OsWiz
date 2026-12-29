//! Opt-in offline deployment. The only hard drive is created here in tmpfs.
//! Neither a path supplied by the host nor a block device can be the target.
use super::{Channel, Kind, Machine, invalid, machine, optical, packet, stage};
use serde_json::json;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt, chown, fchown};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::Path;
use std::time::{Duration, Instant};

const RAM: &str = "/run/guestwiz-fresh";
const DISK: &str = "/run/guestwiz-fresh/test.raw";
pub const DRIVE: &str = "if=none,id=test,format=raw,file=/run/guestwiz-fresh/test.raw,discard=unmap,detect-zeroes=unmap";
const WIRE: &str = "/run/guestwiz-deploy.sock";
const SIZE: u64 = 64 << 30;
const STEPS: [(&[u8], &str); 8] = [
    (b"CHECK\n", "Checking the new disk in memory"),
    (b"PARTITION\n", "Creating Windows and recovery partitions"),
    (b"APPLY\n", "Applying the Tiny11 image"),
    (b"DRIVER\n", "Adding the signed Windows guest driver"),
    (b"PROFILE\n", "Configuring the temporary Windows session"),
    (b"BOOT\n", "Creating EFI boot files"),
    (b"RECOVERY\n", "Registering Windows Recovery"),
    (b"READY\n", "Waiting for Windows Setup to shut down"),
];

pub fn check() -> io::Result<()> {
    machine::check_discs(&[Kind::Deploy])?;
    if !Path::new("/run/guestwiz-kvm.ready").is_file()
        || !fs::read_to_string("/proc/mounts")?.lines().any(|line| {
            let mut fields = line.split_whitespace();
            fields.nth(1) == Some(RAM) && fields.next() == Some("tmpfs")
        })
        || fs::read_dir(RAM)?.next().is_some()
    {
        return invalid("requires KVM and an empty RAM disk");
    }
    Ok(())
}

fn ticket(data: &[u8]) -> io::Result<&[u8]> {
    if data.len() != 4096
        || !data[..32].iter().all(u8::is_ascii_hexdigit)
        || data[32..].iter().any(|v| *v != 0)
    {
        return invalid("invalid one-time disk marker");
    }
    Ok(&data[..32])
}

pub struct Scratch(File);
impl Scratch {
    // Rewritten blocks inflate QEMU's cumulative write counter. Report the
    // actual tmpfs allocation separately, even across the firmware switch.
    pub fn report(&self) {
        use std::os::unix::fs::MetadataExt;
        if let Ok(meta) = self.0.metadata() {
            let allocated = meta.blocks() / 2048;
            if let Some(available) = fs::read_to_string("/proc/meminfo")
                .ok()
                .and_then(|s| available_mib(&s))
            {
                println!("OW_LINUX_RAM_MIB disk={allocated} available={available}");
            }
        }
    }

    fn create() -> io::Result<Self> {
        let mut marker = [0; 4096];
        File::open("/dev/vda")?.read_exact(&mut marker)?;
        let token = ticket(&marker)?;
        let mut disk = OpenOptions::new()
            .read(true)
            .write(true)
            .mode(0o600)
            .create_new(true)
            .open(DISK)?;
        disk.set_len(SIZE)?;
        disk.write_all(token)?;
        disk.sync_all()?;
        let uid = Kind::Deploy.uid();
        fchown(&disk, Some(uid), Some(uid))?;
        Ok(Self(disk))
    }

    fn verify(&self) -> io::Result<()> {
        use std::os::unix::fs::FileExt;
        let mut header = [0; 8];
        self.0.read_exact_at(&mut header, 512)?;
        if self.0.metadata()?.len() != SIZE || &header != b"EFI PART" {
            return invalid("missing Windows GPT header");
        }
        // Only this verified disk passes between the two security contexts.
        let uid = Kind::FreshApps.uid();
        fchown(&self.0, Some(uid), Some(uid))
    }
}
fn available_mib(data: &str) -> Option<u64> {
    let mut fields = data
        .lines()
        .find_map(|s| s.strip_prefix("MemAvailable:"))?
        .split_whitespace();
    let kib = fields.next()?.parse::<u64>().ok()?;
    (fields.next() == Some("kB") && fields.next().is_none()).then_some(kib / 1024)
}

impl Drop for Scratch {
    fn drop(&mut self) {
        if let Err(e) = fs::remove_file(DISK) {
            println!("OW_LINUX_RAM_RELEASE_FAILED {:?}", e.kind())
        } else {
            println!("OW_LINUX_RAM_RELEASED")
        }
    }
}

#[derive(Default)]
struct Steps {
    count: usize,
    offset: usize,
}
impl Steps {
    fn push(&mut self, byte: u8) -> io::Result<Option<&'static str>> {
        let Some((line, label)) = STEPS.get(self.count) else {
            return invalid("extra deployment message");
        };
        if line.get(self.offset) != Some(&byte) {
            return invalid("unexpected deployment message");
        }
        self.offset += 1;
        if self.offset == line.len() {
            self.offset = 0;
            self.count += 1;
            return Ok(Some(label));
        }
        Ok(None)
    }
    fn complete(&self) -> bool {
        self.count == STEPS.len()
    }
}

#[derive(Default)]
pub struct Display {
    pub watch: bool,
    pub video: Channel,
}
fn checkpoint(panel: &mut impl Write, count: usize, label: &str) -> io::Result<()> {
    packet(
        panel,
        b'S',
        json!({
            "step":3, "message":label, "install":[count,STEPS.len()],
        })
        .to_string()
        .as_bytes(),
    )
}
impl Display {
    fn poll(&mut self, panel: &mut UnixStream) -> io::Result<()> {
        let mut data = [0; 8];
        match panel.read(&mut data) {
            Ok(0) => return Err(io::ErrorKind::Interrupted.into()),
            Ok(n) => {
                for event in &data[..n] {
                    match event {
                        b'V' => self.watch = true,
                        b'v' => self.watch = false,
                        b'F' => self.video.ack()?,
                        b'X' | b'H' => return Err(io::ErrorKind::Interrupted.into()),
                        _ => return invalid("unexpected deployment panel command"),
                    }
                }
            }
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) => {}
            Err(e) => return Err(e),
        }
        Ok(())
    }
}

pub fn install(panel: &mut UnixStream, display: &mut Display) -> io::Result<Scratch> {
    check()?;
    let second = match fs::read_to_string("/sys/block/vda/serial")?.trim_end() {
        "ow-new-dvd0" => false,
        "ow-new-dvd1" => true,
        _ => return invalid("invalid deployment DVD index"),
    };
    println!("OW_LINUX_FRESH_DVD sr{}", u8::from(second));
    panel.set_read_timeout(Some(Duration::from_millis(100)))?;
    let views = optical::Views::open(optical::Profile::Deploy, second, |percent| {
        if percent % 10 == 0 {
            stage(panel, 2, &format!("Verifying the Tiny11 DVD  {percent}%"))?;
            display.poll(panel)?;
        }
        Ok(())
    })?;
    let scratch = Scratch::create()?;
    let software = cfg!(feature = "software-setup");
    stage(
        panel,
        2,
        if software {
            "Starting Windows Setup with software CPU emulation"
        } else {
            "Starting Windows Setup in memory with KVM"
        },
    )?;
    let listener = UnixListener::bind(WIRE)?;
    fs::set_permissions(WIRE, fs::Permissions::from_mode(0o600))?;
    let uid = Kind::Deploy.uid();
    chown(WIRE, Some(uid), Some(uid))?;
    let mut vm = Machine::start_with_media(Kind::Deploy, Some(&views))?;
    listener.set_nonblocking(true)?;
    let (mut wire, _) = listener.accept()?;
    drop(listener);
    fs::remove_file(WIRE)?;
    wire.set_nonblocking(true)?;
    let start = Instant::now();
    let mut deadline = start + Duration::from_secs(if software { 1200 } else { 420 });
    let mut key_at = start + Duration::from_secs(1);
    let mut capture = start;
    let mut health_at = start + Duration::from_secs(3);
    let mut io_at = start + Duration::from_secs(30);
    let mut steps = Steps::default();
    let mut eof = false;
    loop {
        let now = Instant::now();
        if now >= deadline {
            return Err(io::ErrorKind::TimedOut.into());
        }
        let mut data = [0; 128];
        if !eof {
            match wire.read(&mut data) {
                Ok(0) if steps.complete() => eof = true,
                Ok(0) => return Err(vm.deployment_interrupted()),
                Ok(n) => {
                    for &byte in &data[..n] {
                        if let Some(label) = steps.push(byte)? {
                            println!("OW_LINUX_DEPLOY {} {label}", steps.count);
                            deadline = now
                                + Duration::from_secs(match (software, steps.count) {
                                    (true, 3) => 7200,
                                    (false, 3) => 2400,
                                    (true, _) => 1200,
                                    _ => 450,
                                });
                            checkpoint(panel, steps.count, label)?;
                        }
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {}
                Err(e) => return Err(e),
            }
        }
        if vm.clean_exit()? {
            if eof {
                break;
            }
            // Drain any last bytes sent just before shutdown.
            std::thread::sleep(Duration::from_millis(10));
            continue;
        }
        if !steps.complete() {
            // After READY the guest is expected to shut down. From that
            // point only the clean exit and disk checks can prove success.
            if now >= health_at {
                vm.check_execution()?;
                health_at = now + Duration::from_secs(3);
            }
            if steps.count == 0
                && now >= key_at
                && now - start < Duration::from_secs(if software { 60 } else { 20 })
            {
                vm.boot_key()?;
                key_at = now + Duration::from_secs(1);
            }
            if display.watch && now >= capture {
                display.video.send(&mut vm, panel, b'P')?;
                capture = now + Duration::from_secs(2);
            }
            if now >= io_at {
                scratch.report();
                if let Some((r, w)) = vm.progress()? {
                    println!("OW_LINUX_DEPLOY_IO read={r} written={w}");
                    if steps.count == 3 {
                        checkpoint(
                            panel,
                            steps.count,
                            &format!("Applying Tiny11   {} MiB written to memory", w >> 20),
                        )?;
                    }
                }
                io_at = now + Duration::from_secs(30);
            }
        }
        display.poll(panel)?;
    }
    drop(vm);
    scratch.verify()?;
    scratch.report();
    println!("OW_LINUX_FRESH_GPT");
    Ok(scratch)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_linux_available_memory_in_kib() {
        assert_eq!(
            available_mib("MemFree: 77 kB\nMemAvailable:    4097 kB\n"),
            Some(4)
        );
        for line in [
            "MemFree: 1024 kB",
            "MemAvailable: 4 MB",
            "MemAvailable: -7 kB",
            "MemAvailable: 2048 kB extra",
            "MemAvailable:",
        ] {
            assert_eq!(available_mib(line), None);
        }
    }
    #[test]
    fn setupwiz_checkpoints_require_step_three() {
        for (i, (_, label)) in STEPS.iter().enumerate() {
            let mut data = Vec::new();
            checkpoint(&mut data, i + 1, label).unwrap();
            assert_eq!(data[0], b'S');
            assert!(data.len() <= 517);
            let p: serde_json::Value = serde_json::from_slice(&data[5..]).unwrap();
            assert_eq!(p["step"], 3);
            assert_eq!(p["install"], json!([i + 1, 8]));
        }
    }
    #[test]
    fn exact_fresh_marker() {
        let mut block = [0; 4096];
        assert!(ticket(&block).is_err());
        block[..32].fill(b'7');
        assert_eq!(ticket(&block).unwrap(), [b'7'; 32]);
        assert!(ticket(&block[..32]).is_err());
        block[521] = 1;
        assert!(ticket(&block).is_err());
    }
    #[test]
    fn only_a_complete_ordered_report_passes() {
        let mut s = Steps::default();
        for b in b"CHECK\nPARTITION\nAPPLY\nDRIVER\nPROFILE\nBOOT\nRECOVERY\nREADY" {
            s.push(*b).unwrap();
            assert!(!s.complete());
        }
        s.push(b'\n').unwrap();
        assert!(s.complete());
        assert!(s.push(0).is_err());
        for wrong in [
            &b"FAILED\n"[..],
            b"READY\n",
            b"CHECK\nAPPLY\n",
            b"CHECK\nCHECK\n",
        ] {
            let mut s = Steps::default();
            assert!(wrong.iter().any(|b| s.push(*b).is_err()));
        }
    }
}
