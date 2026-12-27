"""Build a nonbootable answer volume for a fresh, isolated QEMU Windows guest."""
import argparse
from pathlib import Path
import re
import struct
from xml.etree import ElementTree as ET


def answer(index=1, locale="en-US", slim=True):
    if not 1 <= index <= 65535 or not re.fullmatch("[a-z]{2}-[A-Z]{2}", locale):
        raise ValueError("use a positive image index and a locale like en-US")
    wcm = "http://schemas.microsoft.com/WMIConfig/2002/State"
    ET.register_namespace("wcm", wcm)
    root = ET.Element("unattend", xmlns="urn:schemas-microsoft-com:unattend")

    def component(settings, name):
        return ET.SubElement(settings, "component", name="Microsoft-Windows-" + name,
                             processorArchitecture="amd64", publicKeyToken="31bf3856ad364e35",
                             language="neutral", versionScope="nonSxS")

    def fields(parent, **values):
        for name, value in values.items():
            ET.SubElement(parent, name).text = str(value)

    def item(parent, name, **values):
        node = ET.SubElement(parent, name, {"{%s}action" % wcm: "add"})
        fields(node, **values)
        return node

    pe = ET.SubElement(root, "settings", {"pass": "windowsPE"})
    intl = component(pe, "International-Core-WinPE")
    fields(ET.SubElement(intl, "SetupUILanguage"), UILanguage=locale)
    fields(intl, InputLocale=locale, SystemLocale=locale, UILanguage=locale, UserLocale=locale)
    setup = component(pe, "Setup")
    disks = ET.SubElement(setup, "DiskConfiguration")
    disk = item(disks, "Disk", DiskID=0, WillWipeDisk="false")
    create = ET.SubElement(disk, "CreatePartitions")
    # Recovery goes first so Windows can extend to fill the rest of the disk.
    item(create, "CreatePartition", Order=1, Type="Primary", Size=1536)
    item(create, "CreatePartition", Order=2, Type="EFI", Size=300)
    item(create, "CreatePartition", Order=3, Type="MSR", Size=16)
    item(create, "CreatePartition", Order=4, Type="Primary", Extend="true")
    modify = ET.SubElement(disk, "ModifyPartitions")
    item(modify, "ModifyPartition", Order=1, PartitionID=1, Format="NTFS",
         Label="Recovery", TypeID="DE94BBA4-06D1-4D40-A16A-BFD50179D6AC")
    item(modify, "ModifyPartition", Order=2, PartitionID=2, Format="FAT32", Label="System")
    item(modify, "ModifyPartition", Order=3, PartitionID=4, Format="NTFS", Label="Windows")
    fields(disks, WillShowUI="OnError")
    image = ET.SubElement(ET.SubElement(setup, "ImageInstall"), "OSImage")
    item(ET.SubElement(image, "InstallFrom"), "MetaData", Key="/IMAGE/INDEX", Value=index)
    fields(ET.SubElement(image, "InstallTo"), DiskID=0, PartitionID=4)
    fields(image, WillShowUI="OnError")
    if slim:
        spec = ET.SubElement(root, "settings", {"pass": "specialize"})
        sync = ET.SubElement(component(spec, "Deployment"), "RunSynchronous")
        # No script file or execution policy changes. Scope is new profiles only.
        command = (
            'powershell.exe -NoProfile -NonInteractive -Command "'
            r"$log = $env:windir + '\Panther\OsWiz-apps.log'; "
            "$apps = 'Microsoft.BingNews','Microsoft.BingWeather',"
            "'Microsoft.MicrosoftSolitaireCollection','Clipchamp.Clipchamp'; "
            "try { 'Checking provisioned apps' | Out-File $log; "
            "Get-AppxProvisionedPackage -Online -ErrorAction Stop | "
            "Where-Object { $apps -contains $_.DisplayName } | ForEach-Object { "
            "try { Remove-AppxProvisionedPackage -Online -PackageName $_.PackageName "
            "-ErrorAction Stop | Out-Null; $_.PackageName | Out-File $log -Append } "
            "catch { $_ | Out-File $log -Append } }; 'Finished' | Out-File $log -Append } "
            'catch { $_ | Out-File $log -Append }; exit 0"'
        )
        item(sync, "RunSynchronousCommand", Order=1, Path=command, WillReboot="Never")
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def volume(xml):
    """One file on a standard 1.44 MiB FAT12 superfloppy with a VFAT long name."""
    sectors = (len(xml) + 511) // 512
    if not 1 <= sectors <= 2880 - 33:
        raise ValueError("invalid answer size")
    buf = bytearray(2880 * 512)
    struct.pack_into("<3s8sHBHBHHBHHHII3BI11s8s", buf, 0,
                     b"\xeb\x3c\x90", b"MSDOS5.0", 512, 1, 1, 2, 224, 2880,
                     0xf0, 9, 18, 2, 0, 0, 0, 0, 0x29, 0x4f53575a, b"OSWIZ      ", b"FAT12   ")
    buf[62:64] = b"\xcd\x18"
    buf[510:512] = b"\x55\xaa"
    fat = bytearray(9 * 512)
    fat[:3] = b"\xf0\xff\xff"
    for cluster in range(2, 2 + sectors):
        value = 0xfff if cluster == sectors + 1 else cluster + 1
        pos = cluster * 3 // 2
        value <<= 4 * (cluster % 2)
        fat[pos] |= value & 255
        fat[pos + 1] |= value >> 8
    buf[512:19 * 512] = fat * 2
    short = b"AUTOUN~1XML"
    checksum = 0
    for byte in short:
        checksum = (((checksum >> 1) | (checksum << 7)) + byte) & 255
    name = "Autounattend.xml\0".encode("utf-16le").ljust(52, b"\xff")
    offset = 19 * 512
    for seq in (2, 1):
        block = name[(seq - 1) * 26:seq * 26]
        struct.pack_into("<B10sBBB12sH4s", buf, offset, 0x42 if seq == 2 else 1,
                         block[:10], 15, 0, checksum, block[10:22], 0, block[22:])
        offset += 32
    struct.pack_into("<11sB12xHHI", buf, offset, short, 0x20, 0x5821, 2, len(xml))
    buf[33 * 512:33 * 512 + len(xml)] = xml
    return buf


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image-index", type=int, default=1)
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--stock", action="store_true")
    args = parser.parse_args()
    data = volume(answer(args.image_index, args.locale, not args.stock))
    with args.output.open("xb") as stream:
        stream.write(data)
