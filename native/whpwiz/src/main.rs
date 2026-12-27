//! One pinned boot layout, one guest CPU and a private in-memory serial port.
//! No host devices, filesystems, firmware, network or instruction interpreter.
mod boot;
mod display;
use std::{
    env, fs,
    io::{self, Error, Write},
    ptr,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use windows_sys::Win32::System::{Hypervisor::*, Memory::*};

fn hresult(code: i32, name: &str) -> io::Result<()> {
    if code < 0 {
        Err(Error::other(format!("{name} failed ({code:#010x})")))
    } else {
        Ok(())
    }
}

// The SDK declares WHV_UINT128 with DECLSPEC_ALIGN(16). windows-sys 0.61
// represents its fields but omits that alignment on the enclosing unions.
#[repr(C, align(16))]
struct Aligned<T>(T);
const _: () = assert!(size_of::<WHV_REGISTER_VALUE>() == 16);
const _: () = assert!(size_of::<WHV_RUN_VP_EXIT_CONTEXT>() == 224);

struct Machine {
    handle: WHV_PARTITION_HANDLE,
    memory: *mut u8,
    size: usize,
    mapped: bool,
    cpu: bool,
    display: bool,
}
impl Drop for Machine {
    fn drop(&mut self) {
        // SAFETY: the run loop and its scoped cancellation worker have stopped.
        // Never free a mapping while a live partition could still access it.
        unsafe {
            if self.cpu {
                WHvDeleteVirtualProcessor(self.handle, 0);
            }
            let unmapped = !self.mapped || WHvUnmapGpaRange(self.handle, 0, self.size as u64) >= 0;
            let deleted = WHvDeletePartition(self.handle) >= 0;
            if !self.memory.is_null() && (unmapped || deleted) {
                VirtualFree(self.memory.cast(), 0, MEM_RELEASE);
            }
        }
    }
}
fn value(n: u64) -> WHV_REGISTER_VALUE {
    WHV_REGISTER_VALUE { Reg64: n }
}
fn segment(selector: u16, attributes: u16) -> WHV_REGISTER_VALUE {
    WHV_REGISTER_VALUE {
        Segment: WHV_X64_SEGMENT_REGISTER {
            Base: 0,
            Limit: u32::MAX,
            Selector: selector,
            Anonymous: WHV_X64_SEGMENT_REGISTER_0 {
                Attributes: attributes,
            },
        },
    }
}
impl Machine {
    fn create(kernel: &[u8], app: Option<(&[u8], &str)>) -> io::Result<Self> {
        let mut handle = 0;
        let mut present = 0u32;
        // SAFETY: the WHP capability and processor count both take a DWORD.
        unsafe {
            hresult(
                WHvGetCapability(
                    WHvCapabilityCodeHypervisorPresent,
                    ptr::from_mut(&mut present).cast(),
                    4,
                    ptr::null_mut(),
                ),
                "GetCapability",
            )?;
            if present == 0 {
                return Err(Error::other("Windows hypervisor unavailable"));
            }
            hresult(WHvCreatePartition(&mut handle), "CreatePartition")?;
        }
        let mut vm = Self {
            handle,
            memory: ptr::null_mut(),
            size: boot::memory_size(app),
            mapped: false,
            cpu: false,
            display: app.is_some_and(|(_, cmd)| {
                matches!(cmd.split(' ').next(), Some("x11.tar" | "session.tar"))
            }),
        };
        // SAFETY: allocate zeroed page-aligned RAM. The only Rust slice ends
        // before WHP sees the address. The allocation lives until teardown.
        let entry = unsafe {
            hresult(
                WHvSetPartitionProperty(
                    handle,
                    WHvPartitionPropertyCodeProcessorCount,
                    ptr::from_ref(&1u32).cast(),
                    4,
                ),
                "ProcessorCount",
            )?;
            hresult(WHvSetupPartition(handle), "SetupPartition")?;
            vm.memory = VirtualAlloc(
                ptr::null(),
                vm.size,
                MEM_COMMIT | MEM_RESERVE,
                PAGE_READWRITE,
            )
            .cast();
            if vm.memory.is_null() {
                return Err(Error::last_os_error());
            }
            let entry = boot::load(
                std::slice::from_raw_parts_mut(vm.memory, vm.size),
                kernel,
                app,
            )?;
            hresult(
                WHvMapGpaRange(
                    handle,
                    vm.memory.cast(),
                    0,
                    vm.size as u64,
                    WHvMapGpaRangeFlagRead | WHvMapGpaRangeFlagWrite | WHvMapGpaRangeFlagExecute,
                ),
                "MapGpaRange",
            )?;
            vm.mapped = true;
            hresult(
                WHvCreateVirtualProcessor(handle, 0, 0),
                "CreateVirtualProcessor",
            )?;
            vm.cpu = true;
            entry
        };
        // Flat protected mode. KernelWiz installs its own GDT and enables paging.
        let ds = segment(0x10, 0xc093);
        vm.set(
            [
                WHvX64RegisterCs,
                WHvX64RegisterDs,
                WHvX64RegisterEs,
                WHvX64RegisterSs,
                WHvX64RegisterFs,
                WHvX64RegisterGs,
                WHvX64RegisterCr0,
                WHvX64RegisterRflags,
                WHvX64RegisterRax,
                WHvX64RegisterRbx,
                WHvX64RegisterRip,
            ],
            [
                segment(8, 0xc09b),
                ds,
                ds,
                ds,
                ds,
                ds,
                value(0x31),
                value(2),
                value(0x2badb002),
                value(boot::INFO as u64),
                value(entry),
            ],
        )?;
        Ok(vm)
    }
    fn set<const N: usize>(
        &self,
        names: [WHV_REGISTER_NAME; N],
        values: [WHV_REGISTER_VALUE; N],
    ) -> io::Result<()> {
        let regs = Aligned(values);
        // SAFETY: initialized matching register arrays, one valid stopped VP.
        unsafe {
            hresult(
                WHvSetVirtualProcessorRegisters(
                    self.handle,
                    0,
                    names.as_ptr(),
                    N as u32,
                    regs.0.as_ptr(),
                ),
                "SetRegisters",
            )
        }
    }
    fn run(&self, serial: &mut Serial) -> io::Result<u8> {
        let handle = self.handle;
        let (stop, waiting) = mpsc::channel::<()>();
        thread::scope(|scope| {
            scope.spawn(move || {
                while let Err(mpsc::RecvTimeoutError::Timeout) =
                    waiting.recv_timeout(Duration::from_millis(10))
                {
                    // SAFETY: handle outlives this joined thread. Cancellation is
                    // the only concurrent operation on the running processor.
                    unsafe {
                        WHvCancelRunVirtualProcessor(handle, 0, 0);
                    }
                }
            });
            let result = self.execute(serial);
            drop(stop);
            result
        })
    }
    fn tick(&self) -> io::Result<()> {
        let names = [WHvX64RegisterRflags, WHvRegisterPendingInterruption];
        let mut state = Aligned([WHV_REGISTER_VALUE::default(); 2]);
        // SAFETY: the stopped processor returns two scalar registers by name.
        let enabled = unsafe {
            hresult(
                WHvGetVirtualProcessorRegisters(
                    self.handle,
                    0,
                    names.as_ptr(),
                    2,
                    state.0.as_mut_ptr(),
                ),
                "GetRegisters",
            )?;
            state.0[0].Reg64 & 0x200 != 0 && state.0[1].Reg64 & 1 == 0
        };
        if enabled {
            self.set([WHvRegisterPendingInterruption], [value(1 | (32 << 16))])?;
        }
        Ok(())
    }
    fn execute(&self, serial: &mut Serial) -> io::Result<u8> {
        let mut deadline = Instant::now() + Duration::from_secs(8);
        let boot_time = Instant::now();
        let mut timer = false;
        while Instant::now() < deadline {
            let mut buffer = Aligned(WHV_RUN_VP_EXIT_CONTEXT::default());
            let exit = &mut buffer.0;
            // SAFETY: the VP exists for this entire call. WHP fills one SDK
            // exit context. Only inspect the union member selected by ExitReason.
            unsafe {
                hresult(
                    WHvRunVirtualProcessor(
                        self.handle,
                        0,
                        ptr::from_mut(exit).cast(),
                        size_of::<WHV_RUN_VP_EXIT_CONTEXT>() as u32,
                    ),
                    "RunVirtualProcessor",
                )?;
            }
            let why = exit.ExitReason;
            if why == WHvRunVpExitReasonCanceled {
                if timer {
                    self.tick()?;
                }
                continue;
            }
            let ip = exit.VpContext.Rip;
            if why != WHvRunVpExitReasonX64IoPortAccess {
                return Err(Error::other(format!(
                    "Unexpected WHP exit {why:#x} at {ip:#x}"
                )));
            }
            // SAFETY: this is an I/O exit. The access flags have a raw u32 view.
            let port = unsafe { exit.Anonymous.IoPortAccess };
            let flags = unsafe { port.AccessInfo.AsUINT32 };
            let length = exit.VpContext._bitfield & 15;
            if length == 0 || flags & 0x30 != 0 || exit.VpContext.Cs.Selector & 3 != 0 {
                return Err(Error::other("Unexpected I/O instruction"));
            }
            let next = value(
                ip.checked_add(length.into())
                    .ok_or_else(|| Error::other("Invalid RIP"))?,
            );
            match (port.PortNumber, flags & 15) {
                (0xf4, 9) if matches!(port.Rax as u32, 16 | 17) => {
                    return Ok(((port.Rax as u8) << 1) | 1);
                }
                (0x20 | 0x21 | 0xa0 | 0xa1 | 0x43, 3) => {}
                (0x40, 3) => timer = true,
                (0x504, 9) if self.display => {
                    // Long-lived X clients may legitimately wait for input.
                    // Keep the hang limit on guest CPU time between display exchanges.
                    deadline = Instant::now() + Duration::from_secs(8);
                    let offset = port.Rax as u32 as usize;
                    if offset < 0x800000 || offset + display::SIZE > self.size {
                        return Err(Error::other("Invalid display buffer"));
                    }
                    // SAFETY: the sole vCPU is stopped and the entire transfer
                    // is contained in the allocated guest RAM.
                    let window = unsafe {
                        std::slice::from_raw_parts_mut(self.memory.add(offset), display::SIZE)
                    };
                    if window[..4] == 7u32.to_le_bytes() {
                        let ms = u32::from_le_bytes(window[12..16].try_into().unwrap());
                        thread::sleep(Duration::from_millis(ms.min(10) as u64));
                        window[..4].fill(0);
                    } else if window[..4] == 6u32.to_le_bytes() {
                        let clock = u32::from_le_bytes(window[4..8].try_into().unwrap());
                        let stamp = match clock {
                            0 | 5 => std::time::SystemTime::now()
                                .duration_since(std::time::UNIX_EPOCH)
                                .map_err(Error::other)?,
                            1 | 4 | 6 | 7 => boot_time.elapsed(),
                            _ => return Err(Error::other("Unsupported VM clock")),
                        };
                        window[..4].copy_from_slice(&16i32.to_le_bytes());
                        window[16..24].copy_from_slice(&stamp.as_secs().to_le_bytes());
                        window[24..32]
                            .copy_from_slice(&(stamp.subsec_nanos() as u64).to_le_bytes());
                    } else {
                        display::exchange(
                            window,
                            &mut io::stdin().lock(),
                            &mut io::stdout().lock(),
                        )?;
                    }
                }
                (0x3f8..=0x3fc, 3) => serial.out(port.PortNumber, port.Rax as u8)?,
                (0x3f8 | 0x3fd, 2) => {
                    let byte = serial.input(port.PortNumber)?;
                    self.set(
                        [WHvX64RegisterRax, WHvX64RegisterRip],
                        [value((port.Rax & !255) | u64::from(byte)), next],
                    )?;
                    continue;
                }
                (p, _) => {
                    return Err(Error::other(format!(
                        "Unexpected I/O {p:#x}, flags {flags:#x} at {ip:#x}"
                    )));
                }
            }
            self.set([WHvX64RegisterRip], [next])?;
        }
        Err(Error::other("WHP guest exceeded wall clock limit"))
    }
}
#[derive(Default)]
struct Serial {
    divisor: bool,
    output: Vec<u8>,
    commands: std::vec::IntoIter<u8>,
}
impl Serial {
    fn out(&mut self, port: u16, byte: u8) -> io::Result<()> {
        if port == 0x3fb {
            self.divisor = byte & 0x80 != 0;
        }
        if port == 0x3f8 && !self.divisor {
            if self.output.len() >= 16384 {
                return Err(Error::other("Serial limit exceeded"));
            }
            self.output.push(byte);
        }
        Ok(())
    }
    fn input(&mut self, port: u16) -> io::Result<u8> {
        if port == 0x3fd {
            return Ok(0x60 | u8::from(self.commands.len() != 0));
        }
        self.commands
            .next()
            .ok_or_else(|| Error::other("Empty UART"))
    }
}

fn main() -> io::Result<std::process::ExitCode> {
    let root = env::current_exe()?.parent().unwrap().to_owned();
    let kernel = fs::read(root.join("kernelwiz.bin"))?;
    let request = env::args().skip(1).collect::<Vec<_>>();
    let mut serial = Serial::default();
    let file = match request.first().map(String::as_str) {
        Some("selftest") if request.len() == 1 => {
            serial.commands =
                b"status\nguard\nwin64\ndarwin\nlinux\ninvalid\ntest\nstatus\npoweroff\n"
                    .to_vec()
                    .into_iter();
            None
        }
        Some("linux") if request.len() == 1 => Some("linux.elf"),
        Some("windows") if request.len() == 1 => Some("windows.exe"),
        Some("mac") if request.len() == 1 => Some("macos.macho"),
        Some("busybox") if request.len() >= 2 => Some("busybox"),
        Some("hwz") if request.len() >= 2 => Some("hwz.tar"),
        // Local regression fixture only. The desktop bridge cannot select this.
        Some("package") if request.len() >= 2 => Some("program.tar"),
        Some("display") => Some("x11.tar"),
        Some("session") => Some("session.tar"),
        _ => {
            return Err(Error::other(
                "Usage: whpwiz selftest | linux | windows | mac | busybox APPLET ARGS | hwz ARGS | package ARGS | display ARGS | session ARGS",
            ));
        }
    };
    let data = file.map(|name| fs::read(root.join(name))).transpose()?;
    let mut cmd = file.unwrap_or("").to_string();
    for arg in request.iter().skip(1) {
        cmd.push(' ');
        cmd.push_str(arg);
    }
    let vm = Machine::create(&kernel, data.as_deref().map(|bytes| (bytes, cmd.as_str())))?;
    let result = vm.run(&mut serial);
    if vm.display {
        io::stderr().write_all(&serial.output)?;
    } else {
        io::stdout().write_all(&serial.output)?;
    }
    Ok(result?.into())
}
