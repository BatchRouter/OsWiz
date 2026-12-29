"""One compact OsWiz DVD and an existing, enrolled offline Windows preview."""
from contextlib import contextmanager
import hashlib

import direct_desktop
import installed_apps
import intel_preview
from macos.intel_media import INTEL
from preview_locks import locked_file
import setup_host
import setup_state
import vm_library
import whpx


@contextmanager
def prepared(cd, args):
    """The compact disc is already sealed and held by quick_preview.prepare."""
    build = vm_library.read(args.vm_library, args.prepared_apps)
    tools_sha = vm_library.kit_pin("TOOLS")
    # Use the original build identity for enrollment, even when the desktop
    # or the Intel image has changed. Only the exact Tiny11 disc can match.
    _, answer, profile = cd.windows(build.dvd)
    if answer is not None or profile.get("profile") != "tiny11":
        raise ValueError("Prepared apps require a matching Tiny11 disc without setup answers")
    intel = cd.intel(cd.section(INTEL)[1])
    media = (cd, intel, intel_preview.recovery_volume(cd, intel))
    if direct_desktop.recovery_disc(cd, media) != 0:
        raise ValueError("The desktop must support apps and Intel media on its boot DVD")

    kit = vm_library.local(args.app_kit)
    ready = args.vm_library / f"Ready-Preview-{build.iso}-{tools_sha}"
    flash = whpx.uefi.firmware(kit / "firmware", reader="preview")
    split = whpx.uefi.READER_FIRMWARE[0][1]
    with locked_file(kit / "Advanced" / "OsWiz-Tools.iso") as path:
        tools = installed_apps.tools_image(path, tools_sha)
        with setup_state.session(ready, resume=True, read_only_preview=True,
                                 iso_sha256=build.iso, dvd_sha256=build.dvd,
                                 variables=bytes(flash[:split]), code_sha256=hashlib.sha256(flash[split:]).hexdigest(),
                                 preview_tools_sha256=tools_sha) as state:
            cd.unchanged()
            print("Ready lab disk verified. Boot uses automatic temporary Administrator sign-in. "
                  "Windows runs offline inside Linux. All Windows changes are discarded.", flush=True)
            yield (state, tools), media
            cd.unchanged()


def wait_for_apps(desktop):
    print("Choose a Windows app in ShellWiz. Use Shut down Windows before closing QEMU.", flush=True)
    setup_host.wait_shell(desktop)
    lines = desktop.transcript().splitlines()
    if any(line.startswith(("OW_LINUX_MANAGER_FAILED", "OW_LINUX_SESSION_ERROR",
                            "OW_LINUX_CONTROL_ERROR", "OW_LINUX_GUEST_PANIC",
                            "OW_LINUX_APP_VIEWER_INTERRUPTED", "OW_LINUX_APP_LINK_TIMEOUT"))
           or (line.startswith("OW_LINUX_GUEST_STOPPED Apps ") and
               line != "OW_LINUX_GUEST_STOPPED Apps exit status: 0") for line in lines):
        raise RuntimeError("The app preview was interrupted. The prepared disk stayed read-only.")
    if "OW_LINUX_APP_LINKED" not in lines:
        print("The preview ended before the Windows app service connected.", flush=True)
    elif "OW_LINUX_GUEST_STOPPED Apps exit status: 0" not in lines:
        print("Windows shutdown was not confirmed. Temporary changes were discarded.", flush=True)
