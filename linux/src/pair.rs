//! Two independent Linux boots exchange one word per cooperative handoff.
use super::USER;
use std::arch::asm;
use std::ffi::OsString;
use std::fs;
use std::io::{self, Write};
use std::os::unix::process::CommandExt;
use std::process::Command;

const ID: u16 = 0x5780;
const SEND: u16 = ID + 4;
const RECV: u16 = ID + 8;
const ROUNDS: u32 = 8;
const STOP: u32 = 0x5aa5_ffff;
const FILE: &str = "/tmp/oswiz-pair";

fn permission(enable: bool) -> io::Result<()> {
    // SAFETY: Linux x86-64 ioperm takes three scalar values. Only PID 1
    // enables this one 16-byte range, never across fork or exec.
    let result =
        unsafe { libc::syscall(libc::SYS_ioperm, u64::from(ID), 16_u64, u64::from(enable)) };
    if result != 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

fn read(port: u16) -> io::Result<u32> {
    permission(true)?;
    let value: u32;
    // SAFETY: both call sites select a permitted, aligned monitor register.
    unsafe { asm!("in eax, dx", in("dx") port, out("eax") value, options(nostack)) };
    permission(false)?;
    Ok(value)
}

fn send(slot: u32, word: u32) -> io::Result<()> {
    let canary = (u64::from(slot) << 32) | u64::from(word);
    let resumed: u64;
    permission(true)?;
    // SAFETY: SEND is in the enabled range. One assembly block keeps the
    // canary live across the OUT that switches guests, without stack use.
    unsafe {
        asm!(
            "movq xmm15, {before}",
            "out dx, eax",
            "movq {after}, xmm15",
            before = in(reg) canary,
            after = lateout(reg) resumed,
            in("dx") SEND,
            in("eax") word,
            out("xmm15") _,
            options(nostack)
        );
    }
    permission(false)?;
    if resumed != canary {
        return Err(io::Error::other("pair XMM15 changed during handoff"));
    }
    check_file(slot)
}

pub(super) fn finish(slot: u32) -> io::Result<()> {
    io::stdout().flush()?;
    // SAFETY: fd 1 is the lab serial console. Wait for the final bytes
    // before leaving the guest at a known userspace boundary.
    if unsafe { libc::tcdrain(1) } != 0 {
        return Err(io::Error::last_os_error());
    }
    permission(true)?;
    // SAFETY: this dedicated output lies within the PID 1 I/O range.
    unsafe { asm!("out dx, eax", in("dx") ID+12, in("eax") 0x444f_4e00 | slot, options(nostack)) };
    permission(false)?;
    Err(io::Error::other("monitor resumed finished guest"))
}

fn check_file(slot: u32) -> io::Result<()> {
    if fs::read(FILE)? != slot.to_le_bytes() {
        return Err(io::Error::other("pair filesystem canary changed"));
    }
    Ok(())
}

fn request(n: u32) -> u32 {
    0x5aa5_0000 | n
}

fn reply(n: u32) -> u32 {
    0xcafe_0000 | (n * n)
}

fn compute(word: u32) -> io::Result<u32> {
    let n = word & 0xffff;
    if !(1..=ROUNDS).contains(&n) || word != request(n) {
        return Err(io::Error::other("invalid pair request"));
    }
    Ok(reply(n))
}

pub(super) fn worker(mut args: impl Iterator<Item = OsString>) -> io::Result<()> {
    // SAFETY: geteuid and getegid have no preconditions.
    if unsafe { (libc::geteuid(), libc::getegid()) } != (USER, USER) {
        return Err(io::Error::other("pair worker must be unprivileged"));
    }
    let word = args
        .next()
        .and_then(|arg| arg.to_str()?.parse().ok())
        .filter(|_| args.next().is_none())
        .ok_or_else(|| io::Error::other("expected one pair request"))?;
    io::stdout().write_all(&compute(word)?.to_le_bytes())
}

fn dispatch(word: u32) -> io::Result<u32> {
    let output = Command::new("/init")
        .arg("pair-worker")
        .arg(word.to_string())
        .env_clear()
        .current_dir("/home/lab")
        .gid(USER)
        .uid(USER)
        .output()?;
    if !output.status.success() || !output.stderr.is_empty() {
        return Err(io::Error::other("pair worker failed"));
    }
    let bytes = output
        .stdout
        .try_into()
        .map_err(|_| io::Error::other("expected one worker word"))?;
    Ok(u32::from_le_bytes(bytes))
}

fn receive(expected: u32) -> io::Result<u32> {
    let actual = read(RECV)?;
    if actual != expected {
        return Err(io::Error::other(format!(
            "pair expected {expected:#x}, got {actual:#x}"
        )));
    }
    Ok(actual)
}

fn prepare(slot: u32) -> io::Result<()> {
    if read(ID)? != (0x4b57_0000 | slot) {
        return Err(io::Error::other("pair monitor slot mismatch"));
    }
    fs::File::create_new(FILE)?.write_all(&slot.to_le_bytes())?;
    Ok(())
}

pub(super) fn firmware() -> io::Result<()> {
    prepare(1)?;
    send(1, 0x5545_4649)?;
    let address = receive(0x80b000)?;
    println!("OSWIZ_FIRMWARE_OK slot=1 first_write={address:#x}");
    Ok(())
}

pub(super) fn run(slot: u32) -> io::Result<()> {
    prepare(slot)?;
    for n in 1..=ROUNDS {
        if slot == 1 {
            send(slot, request(n))?;
            receive(reply(n))?;
        } else {
            let word = receive(request(n))?;
            send(slot, dispatch(word)?)?;
        }
    }
    if slot == 1 {
        // The monitor resumes us only after slot 2 reports OSWIZ_DONE.
        send(slot, STOP)?;
    } else {
        receive(STOP)?;
    }
    check_file(slot)?;
    println!("OSWIZ_PAIR_OK slot={slot} rounds={ROUNDS}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fixed_request_and_reply_words() {
        for (n, square) in (1..=ROUNDS).zip([1, 4, 9, 16, 25, 36, 49, 64]) {
            assert_eq!(request(n), 0x5aa5_0000 + n);
            assert_eq!(compute(request(n)).unwrap(), 0xcafe_0000 + square);
        }
    }

    #[test]
    fn worker_rejects_stop_replies_and_out_of_range_calls() {
        for word in [
            0,
            request(0),
            request(9),
            STOP,
            reply(1),
            0x5ba5_0001,
            u32::MAX,
        ] {
            assert!(compute(word).is_err());
        }
    }
}
