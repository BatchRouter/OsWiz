"""Expose only the embedded Windows ISO to an explicit, read-only KernelWiz probe."""
import json
import shutil
from pathlib import Path


DVD = "67cec5865eaa037a72ddc633a717a10a2bed50778862267223ddb9c60ef5da68"
LOADER = "7cd32d9c2b3b976b3d4546b18d8f8bbdfc7093d83220729e8b7d624a1fafa2e8"
KERNEL = ("nt", "hpet")
GRAPHICAL = ("board", *KERNEL)
PAIRED = ("load", "start", "manager", "wim", *GRAPHICAL)


def options(parser, manager=False):
    modes = PAIRED if manager else ("load", "start")
    parser.add_argument("--reader", choices=modes, help="Require a matching EFI_LAB profile")
    parser.add_argument("--optical-iso", type=Path, help="Local OsWiz ISO containing windows/setup.iso")
    parser.add_argument("--loader-sha256", help="Trusted digest of the x64 EFI file on that DVD")


def prepare(args, probe, scratch=None):
    reader = getattr(args, "reader", None)
    if scratch is not None and not reader:
        raise ValueError("DVD staging requires a pinned reader profile")
    if reader and not (probe and args.optical_iso and args.loader_sha256
                       and args.loader_sha256.lower() == LOADER):
        raise ValueError("--reader requires the reviewed Windows DVD and loader digest")
    if args.optical_iso is None and args.loader_sha256 is None:
        return [], None
    if not probe or not (args.optical_iso and args.loader_sha256):
        raise ValueError("Pair --optical-iso with --loader-sha256 in a firmware probe")
    from disc import Disc
    from windows.optical import inventory
    with Disc(args.optical_iso, allow_probe=True) as cd:
        region, digest = cd.section("windows/setup.iso")
        if reader:
            if digest != DVD or region.length != 5_112_850_432:
                raise ValueError("Unexpected Windows DVD for this reader lab")
            if scratch is None:
                cd.verify("windows/setup.iso")
            else:
                if shutil.disk_usage(scratch).free < region.length + (256 << 20):
                    raise ValueError("Insufficient temporary storage to stage the Windows DVD")
                staged = scratch / "setup.iso"
                with staged.open("xb") as output:
                    cd.verify("windows/setup.iso", output)
                if staged.stat().st_size != region.length:
                    raise ValueError("Incomplete staged DVD")
        info = inventory(cd.stream, region)
        if region.length % 2048 or info["fat_bytes"] > 1_474_560:
            raise ValueError("DVD exceeds the KernelWiz optical profile")
        if info["sha256"] != args.loader_sha256.lower():
            raise ValueError("Unexpected x64 EFI loader SHA-256")
        cd.unchanged()
        drive = {"driver": "raw", "node-name": "kwdvd", "read-only": True,
                 "offset": region.start, "size": region.length,
                 "file": {"driver": "file", "filename": str(cd.path), "read-only": True}}
        if scratch is not None:
            drive["offset"] = 0
            drive["file"]["filename"] = str(staged)
    expected = ("KW_OPTICAL_OK catalog={catalog_lba} lba={efi_lba} bytes={bytes} crc32={crc32}").format(**info)
    return ["-blockdev", json.dumps(drive, separators=(",", ":")),
            "-device", "ide-cd,drive=kwdvd,bus=ide.1,unit=1",
            "-fw_cfg", "name=opt/oswiz/cdprobe,string=OSWIZDVD"], expected


def reader_events(mode, optical, original, actual):
    """Replace the secure DXE checkpoint with the plain firmware protocol."""
    import re
    if mode not in PAIRED or not optical:
        raise RuntimeError("Missing UEFI lab profile or independent DVD inspection")
    pos = original.index("KW_OVMF_LONG cr3=0x800000") + 1
    end = original.index(optical, pos) + 1
    stop = [line for line in actual if line.startswith("KW_EFI_STOP ")]
    if len(stop) != 1 or not re.fullmatch(r"KW_EFI_STOP reader_reads=[1-9]\d* dvd_reads=[1-9]\d*", stop[0]):
        raise RuntimeError("Missing completed reads on both virtual disks")
    profile = {"load": "KW_EFI_READER dvd=5112850432",
               "start": "KW_EFI_HANDOFF dvd=5112850432",
               "manager": "KW_EFI_MANAGER dvd=5112850432 ram_mib=1024",
               "wim": "KW_EFI_FULL dvd=5112850432 ram_mib=1024",
               "nt": "KW_EFI_NT dvd=5112850432 ram_mib=1024",
               "hpet": "KW_EFI_HPET dvd=5112850432 ram_mib=1024",
               "board": "KW_EFI_BOARD dvd=5112850432 ram_mib=1024"}
    events = [
        optical,
        *(["KW_NT_DMA channel=secondary mode=read-only"] if mode in KERNEL else []),
        profile[mode],
        "KW_OVMF_PLATFORM pci=0x29c0 pic=masked apic=0xfee000f0",
        "KW_OVMF_CONFIG signature=QEMU revision=1 files=0 cpus=1",
        "KW_OVMF_CPU present=0 next_selector=1",
        "KW_OVMF_TPM absent=1",
        "KW_OVMF_ECAM base=0xe0000000 access=private",
        "KW_EFI_SERVICES crc=system,boot,runtime tables=7",
        "EFI_READER_START",
        "EFI_TIME status=0x00000000 year=2026",
        "EFI_READER_HANDLES block=5 fs=3",
        "EFI_READER_OK bytes=1037120 crc32=0x8c0dba77",
        "EFI_IMAGE_LOADED bytes=1298432 type=application",
    ]
    if mode in GRAPHICAL:
        frames = [line for line in actual if line.startswith("EFI_GOP_FB ")]
        if len(frames) != 1:
            raise RuntimeError("Missing or repeated graphical framebuffer")
        fb = re.fullmatch(r"EFI_GOP_FB base=0x([0-9a-f]{16}) bytes=3145728 width=1024 height=768 stride=4096",
                          frames[0])
        if not fb or int(fb[1], 16) % 4096 or not (1 << 20) <= int(fb[1], 16) <= (1021 << 20):
            raise RuntimeError("Invalid graphical buffer in the firmware slot")
        tables = "FACP,APIC,HPET" if mode == "hpet" else "FACP,APIC"
        events[-1:-1] = [
            f"EFI_ACPI_OK rsdp=2 xsdt={tables} linked=FACS,DSDT",
            frames[0], "KW_EFI_VIDEO ramfb=1024x768 format=XR24",
        ]
        events += ["EFI_CALL_START", "KW_EFI_GOP prompt_crc32=8aa9a707",
                   "KW_EFI_TIMER vector=32", "KW_EFI_INPUT com1=space"]
        events += [f"KW_EFI_TRANSFER bytes={i << 27}" for i in range(1, 5)]
        events += ["KW_EFI_WIM lba=10688 bytes=538987776 crc32=8fec27c3 continue=1",
                   "EFI_EXIT_BOOT_SERVICES"]
        if mode in KERNEL:
            events += ["KW_NT_EXIT callback=1", "KW_NT_PCI bridge=8086 config=private",
                       "KW_NT_EXEC image=ntoskrnl.exe cpl=0 device=ioapic",
                       "KW_NT_IOAPIC version=0x20 id=1 pins=24 pin0=masked"]
            if mode == "hpet":
                events += ["KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 continue=hpet",
                           "KW_NT_HPET timer=0 legacy=1 width=32 gsi=2 vector=0xd1",
                           "KW_NT_EDGE timer=0 vector=0xd1 pending=1",
                           "KW_NT_EOI image=ntoskrnl.exe rearmed=1 stop=first-ack"]
            else:
                events.append("KW_NT_CLOCK pm=24bit lapic=decreasing masked=1 stop=timer-disabled")
        else:
            events.append("KW_EFI_EXIT stop=exit-notify")
    elif mode in ("manager", "wim"):
        events += ["EFI_CALL_START", "KW_EFI_COM1 Press any key to boot from CD or DVD",
                   "KW_EFI_TIMER vector=32", "KW_EFI_INPUT com1=space",
                   "KW_EFI_COM1 Loading files..."]
        if mode == "wim":
            events.append("KW_EFI_WIM lba=10688 bytes=538987776 crc32=8fec27c3 stop=file")
        else:
            events.append("KW_EFI_WIM lba=10688 bytes=16777216 stop=prefix")
    elif mode == "start":
        events += ["EFI_CALL_START", "KW_EFI_COM1 Press any key to boot from CD or DVD",
                   "EFI_RETURN status=0x8000000000000012"]
    else:
        events.append("EFI_IMAGE_UNLOADED")
    resume = ["KW_EFI_TSC resumed=1"] if mode in GRAPHICAL else []
    return original[:pos] + events + stop + resume + original[end:]
