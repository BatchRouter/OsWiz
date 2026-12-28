//! Experimental one-CPU monitor for trusted payloads in a disposable QEMU TCG VM.
//! No host devices, real disks, real profiles or untrusted guest input.
#[cfg(any(not(feature = "svm-media"), feature = "svm-uefi"))]
mod duo;
mod linux;
#[cfg(any(not(feature = "svm-media"), feature = "svm-uefi"))]
mod optical;
#[cfg(not(feature = "svm-media"))]
mod pair;
#[cfg(feature = "svm-nt")]
mod ports;
mod projection;
use super::Serial;
#[cfg(feature = "svm-media")]
mod bridge;
#[cfg(feature = "svm-media")]
mod console;
#[cfg(feature = "direct-media")]
mod direct;
#[cfg(feature = "svm-media")]
mod media;
#[cfg(not(feature = "svm-media"))]
use super::modules;
use core::{
    arch::{asm, global_asm, x86_64::__cpuid},
    fmt::Write,
    slice,
};

global_asm!(include_str!("monitor/enter.S"), options(att_syntax));
unsafe extern "C" {
    fn svm_enter(vmcb: usize, regs: *mut u64);
}

const M: usize = 1 << 20;
const MEDIA: bool = cfg!(feature = "svm-media");
const CONTROL: usize = if MEDIA { 384 * M } else { 96 * M };
const CTL_BYTES: usize = 0xc000;
const RAM: usize = if MEDIA { 512 * M } else { 128 * M };
const LIMIT: usize = if MEDIA { 1472 * M } else { 256 * M };
const START: usize = 0x100000;
const EXIT: usize = 0x70;
const INFO1: usize = 0x78;
const INFO2: usize = 0x80;
const RIP: usize = 0x578;
const RAX: usize = 0x5f8;
const VMRUN: u64 = 1 << 32;
const IOIO: u64 = 1 << 27;
const SHUTDOWN: u64 = 1 << 31;
const HLT: u64 = 1 << 24;

fn msr(id: u32) -> u64 {
    let (lo, hi): (u32, u32);
    // SAFETY: only called on the checked TCG AMD SVM model at CPL 0.
    unsafe { asm!("rdmsr", in("ecx") id, out("eax") lo, out("edx") hi) };
    (hi as u64) << 32 | lo as u64
}
fn set_msr(id: u32, value: u64) {
    // SAFETY: only EFER and the reserved aligned host-save page are used.
    unsafe { asm!("wrmsr", in("ecx") id, in("eax") value as u32, in("edx") (value>>32) as u32) };
}
fn model() -> bool {
    let sig = __cpuid(0x40000000);
    let ext = __cpuid(0x80000001);
    let svm = __cpuid(0x8000000a);
    line!(
        "SVM_CAPS signature={:08x}.{:08x}.{:08x} svm={} npt={} asids={}",
        sig.ebx,
        sig.ecx,
        sig.edx,
        ext.ecx >> 2 & 1,
        svm.edx & 1,
        svm.ebx
    );
    core::arch::x86_64::__cpuid_count(7, 0).ecx & (1 << 16) == 0
        && sig.ebx == u32::from_le_bytes(*b"TCGT")
        && sig.ecx == u32::from_le_bytes(*b"CGTC")
        && sig.edx == u32::from_le_bytes(*b"GTCG")
        && ext.ecx & 4 != 0
        && svm.edx & 1 != 0
        && svm.ebx > 1
}
fn put<const N: usize>(dst: &mut [u8], p: usize, v: [u8; N]) {
    dst[p..p + N].copy_from_slice(&v);
}
fn qword(dst: &mut [u8], p: usize, v: u64) {
    put(dst, p, v.to_le_bytes());
}
fn get(src: &[u8], p: usize) -> u64 {
    u64::from_le_bytes(src[p..p + 8].try_into().unwrap())
}
fn dword(dst: &mut [u8], p: usize, v: u32) {
    put(dst, p, v.to_le_bytes());
}

struct Machine {
    ctl: &'static mut [u8],
    regs: [u64; 14],
    control: usize,
    backing: usize,
    asid: u32,
}
impl Machine {
    fn reset(&mut self, entry: usize, linux: bool) {
        self.regs.fill(0);
        let c = &mut self.ctl;
        c.fill(0);
        // AMD64 APM vol. 2, appendix B. SVM control area followed by state.
        qword(
            c,
            0xc,
            VMRUN | SHUTDOWN | IOIO | if linux { 0 } else { HLT },
        );
        let root = self.control + 0x5000;
        qword(c, 0x40, (self.control + 0x2000) as u64);
        c[0x2000..0x5000].fill(0xff);
        if linux {
            // The disposable L0 PIC, PIT and CMOS are lent to this trusted guest.
            // L1 never returns to its normal OS session after entering this mode.
            for port in [
                0x20, 0x21, 0xa0, 0xa1, 0x40, 0x41, 0x42, 0x43, 0x61, 0x70, 0x71,
            ] {
                c[0x2000 + port / 8] &= !(1 << (port % 8));
            }
        }
        dword(c, 0x58, self.asid);
        c[0x5c] = 1; // Flush old ASIDs for each fresh guest.
        qword(c, 0x90, 1);
        qword(c, 0xb0, root as u64);
        qword(c, 0x5000, (root + 4096) as u64 | 7);
        qword(c, 0x6000, (root + 8192) as u64 | 7);
        if MEDIA {
            qword(c, 0x6008, (root + 12288) as u64 | 7);
        }
        for i in 0..LIMIT / (2 * M) {
            qword(c, 0x7000 + i * 8, (self.backing + i * 2 * M) as u64 | 0x87);
        }
        for off in [0x400, 0x410, 0x420, 0x430, 0x440, 0x450] {
            dword(c, off, if off == 0x410 { 0xa9b0010 } else { 0xc930018 });
            dword(c, off + 4, u32::MAX);
        }
        dword(c, 0x464, 31);
        qword(c, 0x468, 0x1000);
        dword(c, 0x484, 0x3ff);
        qword(c, 0x4d0, 0x1500); // EFER.SVME
        qword(c, 0x548, 0x20);
        qword(c, 0x550, 0x2000);
        qword(c, 0x558, 0x80000011); // CR0.PE, ET
        qword(c, 0x560, 0x400);
        qword(c, 0x568, 0xffff0ff0);
        qword(c, 0x570, 2);
        qword(c, RIP, entry as u64);
        qword(c, 0x5d8, 0x80000);
        qword(c, 0x668, 0x0007040600070406);
    }
    fn enter(&mut self) -> u64 {
        // SAFETY: the aligned control pages and private backing were reserved at boot.
        // Firmware, I/O and saved CPU state are limited to this one disposable test.
        unsafe { svm_enter(self.control, self.regs.as_mut_ptr()) };
        self.ctl[0x5c] = 0;
        get(self.ctl, EXIT)
    }
    fn detail(&self) {
        let c = &self.ctl;
        line!(
            "SVM_EXIT code={:#x} rip={:#x} info1={:#x} info2={:#x}",
            get(c, EXIT),
            get(c, RIP),
            get(c, INFO1),
            get(c, INFO2)
        );
    }
    fn tables(ram: &mut [u8]) {
        // Enter long mode with a four-level identity map. Nested tables grant
        // access only to the backing region, leaving a guard above it.
        ram[0x1000..0x6000].fill(0);
        qword(ram, 0x2000, 0x3007);
        qword(ram, 0x3000, 0x4007);
        qword(ram, 0x3008, 0x5007);
        for i in 0..1024 {
            qword(ram, 0x4000 + i * 8, (i * 2 * M) as u64 | 0x83);
        }
        qword(ram, 0x1010, 0x00af9b000000ffff);
        qword(ram, 0x1018, 0x00cf93000000ffff);
    }
    fn probe(&mut self, ram: &mut [u8]) -> bool {
        // L2 sends K, receives a reply, increments it, sends the result and halts.
        Self::tables(ram);
        let code = [
            0xb0, b'K', 0xe6, 0xe9, 0xe4, 0xe9, 0xfe, 0xc0, 0xe6, 0xe9, 0xf4,
        ];
        put(ram, START, code);
        self.reset(START, false);
        for (off, input, value) in [(2, false, b'K'), (4, true, 0x29), (8, false, 0x2a)] {
            if self.enter() != 0x7b {
                self.detail();
                return false;
            }
            let c = &mut self.ctl;
            let info = get(c, INFO1);
            let next = get(c, INFO2);
            if info >> 16 != 0xe9
                || info & 0x7d != 0x10 | input as u64
                || next != (START + off + 2) as u64
            {
                self.detail();
                return false;
            }
            if input {
                qword(c, RAX, value as u64);
            } else if get(c, RAX) as u8 != value {
                return false;
            }
            qword(c, RIP, next);
        }
        if self.enter() != 0x78 || get(self.ctl, RIP) != (START + 10) as u64 {
            self.detail();
            return false;
        }
        line!("SVM_IO_OK exits=4 reply=42 halt=1");
        // A second clean guest touches the first byte above its allocated RAM.
        put(ram, START, [0x8b, 4, 0x25, 0, 0, 0, 0x10, 0xf4]);
        dword(ram, START + 3, LIMIT as u32);
        Self::tables(ram);
        self.reset(START, false);
        if self.enter() != 0x400 || get(self.ctl, INFO2) != LIMIT as u64 {
            self.detail();
            return false;
        }
        line!("SVM_GUARD_OK nested_page_fault={LIMIT:#x}");
        true
    }
}

pub(super) fn run(info: usize) -> bool {
    #[cfg(feature = "direct-media")]
    if info != 0 {
        direct::start(info);
        line!("KW_HANDOFF_REJECT expected=direct-media");
        return false;
    }
    if !model() {
        line!("SVM_UNAVAILABLE require=QEMU-TCG-SVM-NPT-4LEVEL");
        return false;
    }
    #[cfg(not(feature = "svm-media"))]
    let file = modules::executable(info)
        .ok()
        .flatten()
        .map(|m| if m.session_ram { m.file } else { &[] });
    #[cfg(feature = "svm-media")]
    let file = media::payload(info);
    let Some(file) = file else {
        line!("SVM_REJECT module");
        return false;
    };
    if !file.starts_with(b"OSWIZL2") || file.len() < 8 {
        line!("SVM_REJECT ram_or_format");
        return false;
    }
    // SAFETY: each loader checked contiguous boot RAM and placed its module
    // below CONTROL. Both disjoint regions use the supervisor-only NX alias.
    let ctl = unsafe { slice::from_raw_parts_mut((2048 * M + CONTROL) as *mut u8, CTL_BYTES) };
    let ram = unsafe { slice::from_raw_parts_mut((2048 * M + RAM) as *mut u8, LIMIT) };
    set_msr(0xc0000080, msr(0xc0000080) | 1 << 12);
    set_msr(0xc0010117, (CONTROL + 4096) as u64);
    let mut vm = Machine {
        ctl,
        regs: [0; 14],
        control: CONTROL,
        backing: RAM,
        asid: 1,
    };
    if !vm.probe(ram) {
        line!("SVM_PROBE_FAILED");
        return false;
    }
    if file == b"OSWIZL2\0" {
        return true;
    }
    ram[START..START + 16].fill(0);
    Machine::tables(ram);
    #[cfg(not(feature = "svm-media"))]
    if matches!(file[7], 5 | 6) {
        return pair::boot(vm, ram, file);
    }
    linux::boot(&mut vm, ram, file)
}
