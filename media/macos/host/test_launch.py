"""Run the Bash launcher against synthetic tools, files and a private terminal."""
import hashlib
import os
from pathlib import Path
import pty
import subprocess
import tempfile
import unittest

LAUNCHER = Path(__file__).resolve().with_name("launch.sh")
SHA = hashlib.sha256(b"synthetic restore").hexdigest()

# These files replace platform probes, compiler, signing and VM operations.
# The launcher still runs the actual build.sh, argument handling and prompts.
# Bash 3.2 needs explicit exits after failed conditional commands in the mocks.
TOOL = r"""#!/bin/bash
set -eu
case ${0##*/} in
    uname) if [[ $1 == -s ]]; then echo Darwin; else echo arm64; fi ;;
    sw_vers) echo 14.6 ;;
    xcode-select|codesign) exit 0 ;;
    stat) echo 700 ;;
    ditto)
        [[ $FAIL != archive && $1 == -c && $2 == -k && $3 == --keepParent ]] || exit 7
        [[ -s $4/Contents/MacOS/WindowSample && -s $4/Contents/Info.plist ]] || exit 7
        echo sample > "$5" ;;
    xcrun)
        if [[ $3 == --show-sdk-version ]]; then echo "$SDK"; exit 0; fi
        if [[ $* == *" InstallerVideo.swift "* ]]; then
            if [[ $SDK == 14.0 ]]; then
                [[ $* != *MAC_INSTALLER_VIDEO* && $* != *ScreenCaptureKit* ]] || exit 7
            else
                [[ $* == *MAC_INSTALLER_VIDEO* && $* == *ScreenCaptureKit* ]] || exit 7
            fi
        fi
        while [[ $1 != -o ]]; do shift; done
        cp "$0" "$2"
        chmod +x "$2" ;;
    oswiz-import)
        echo import >> "$LOG"
        [[ $1 == "$ISO" && $2 == "$VM.ipsw" && $3 == --sha256 && $4 == "$SHA" ]] || exit 7
        [[ $FAIL != import ]] || exit 7
        printf 'synthetic restore' > "$2" ;;
    oswiz-mac)
        echo "$1" >> "$LOG"
        [[ $1 != "$FAIL" ]] || exit 3
        case $1 in
            capabilities) [[ $# == 1 ]] ;;
            inspect)
                [[ $# == 2 && $2 == "$IMAGE" && -s $2 ]] || exit 7
                if [[ $FAIL == swap ]]; then echo changed > "$2"; fi
                if [[ $FAIL == relink ]]; then mv "$2" "$2.saved"; ln -s "$2.saved" "$2"; fi ;;
            install)
                [[ $# == 3 && $2 == "$IMAGE" && $3 == "$VM" ]] || exit 7
                mkdir "$3"
                [[ $FAIL != partial ]] || exit 4
                echo ok > "$3/Installed.plist" ;;
            check) [[ $# == 2 && $2 == "$VM" && -f $2/Installed.plist ]] ;;
            boot)
                [[ $2 == "$VM" && -f $2/Installed.plist ]] || exit 7
                if grep -qx install "$LOG"; then
                    [[ $OSWIZ_MAC_FIRST_BOOT == 1 ]] || exit 7
                else
                    [[ $OSWIZ_MAC_FIRST_BOOT == 0 ]] || exit 7
                fi
                tools="${0%/*}/OsWiz Tools"
                if [[ ${3:-} == --guest-tools ]]; then
                    [[ $# == 3 && -x "$tools/oswiz-guest-ip" && -x "$tools/oswiz-windows" ]] || exit 7
                    [[ -s "$tools/WindowSample.zip" ]] || exit 7
                    shopt -s dotglob
                    files=("$tools"/*)
                    [[ ${#files[@]} == 3 ]] || exit 7
                    echo tools >> "$LOG"
                elif [[ $# == 3 ]]; then
                    [[ ! -e $tools ]] || exit 7
                    case "$3" in
                        --recovery) echo recovery >> "$LOG" ;;
                        --app-windows) echo windows >> "$LOG" ;;
                        --app-buttons) echo buttons >> "$LOG" ;;
                        *) exit 5 ;;
                    esac
                else
                    [[ $# == 2 && ! -e $tools ]] || exit 7
                fi ;;
            *) exit 5 ;;
        esac ;;
    *) exit 6 ;;
esac
"""


@unittest.skipIf(os.geteuid() == 0, "Launcher requires an unprivileged user")
class LaunchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.iso = self.root / "private media.iso"
        self.iso.write_bytes(b"fixture")
        self.vm = self.root / "Mac $(touch injected).vm"
        self.cache = Path(str(self.vm) + ".ipsw")
        self.original = self.root / "Original $(touch injected).IPSW"
        self.log = self.root / "log"
        for name in ("uname", "sw_vers", "xcode-select", "codesign", "stat", "xcrun", "ditto"):
            program = self.root / name
            program.write_text(TOOL)
            program.chmod(0o700)

    def launch(self, *args, answers="", expected="", success=False, fail="", tty=True, sdk="14.4"):
        self.log.write_text("")
        env = dict(PATH=f"{self.root}:/usr/bin:/bin", HOME=str(self.root), TMPDIR=str(self.root),
                   ISO=str(self.iso), VM=str(self.vm), LOG=str(self.log), SHA=SHA, FAIL=fail, SDK=sdk,
                   IMAGE=str(self.original if args[0] == "setup-ipsw" else self.cache))
        # Source the trusted script so only this test process has the mock PATH.
        argv = ["/bin/bash", "-c", 'source "$1"; shift; launch_main "$@"',
                "mock-launch", str(LAUNCHER), *args]
        master, slave = pty.openpty()
        try:
            if answers:
                os.write(master, answers.encode())
            result = subprocess.run(argv, env=env, cwd=self.root, stdin=slave if tty else subprocess.DEVNULL,
                                    capture_output=True, timeout=15, text=True)
        finally:
            os.close(slave)
            os.close(master)
        detail = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, detail)
        self.assertEqual(self.log.read_text().split(), expected.split(), detail)
        self.assertFalse((self.root / "injected").exists())
        self.assertEqual(list(self.root.glob("oswiz-launch.*")), [], detail)

    def test_setup_and_existing_vm(self):
        self.launch("setup", self.vm, self.iso, SHA.upper(), answers="INSTALL\nBOOT\n",
                    expected="capabilities import inspect install check boot", success=True)
        self.launch("setup", self.vm, self.iso, SHA)
        self.iso.unlink()
        self.cache.unlink()
        self.launch("boot", self.vm, expected="capabilities check boot", success=True, tty=False, sdk="14.0")
        self.launch("boot", self.vm, "--recovery", expected="capabilities check boot recovery", success=True)
        self.launch("boot", self.vm, "--unexpected")
        self.launch("boot", self.vm, fail="check", expected="capabilities check")

    def test_direct_ipsw_in_place(self):
        self.original.write_bytes(b"synthetic restore")
        self.original.chmod(0o400)
        before = self.original.stat()
        setup = ("setup-ipsw", self.vm, self.original, SHA.upper())
        self.launch(*setup, answers="\n", expected="capabilities inspect")
        self.assertFalse(self.vm.exists())
        self.assertFalse(self.cache.exists())
        self.launch(*setup, answers="INSTALL\nBOOT\n",
                    expected="capabilities inspect install check boot", success=True)
        self.launch(*setup)
        self.assertFalse(self.cache.exists())
        self.assertEqual(self.original.read_bytes(), b"synthetic restore")
        self.assertEqual(before.st_ino, self.original.stat().st_ino)
        self.assertEqual(before.st_mtime_ns, self.original.stat().st_mtime_ns)

    def test_direct_ipsw_with_guest_tools(self):
        self.original.write_bytes(b"synthetic restore")
        self.cache.write_bytes(b"unrelated cache")
        setup = ("setup-ipsw", self.vm, self.original, SHA, "--guest-tools")
        self.launch(*setup, fail="archive", expected="capabilities")
        self.launch(*setup, answers="INSTALL\nBOOT\n",
                    expected="capabilities inspect install check boot tools", success=True)
        self.assertEqual(self.cache.read_bytes(), b"unrelated cache")
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_direct_ipsw_preflight(self):
        setup = ("setup-ipsw", self.vm, self.original)
        self.launch(*setup, SHA)
        self.original.write_bytes(b"synthetic restore")
        self.launch(*setup)
        self.launch(*setup, SHA, "--recovery")
        self.launch(*setup, SHA, tty=False)
        self.launch(*setup, "bad")
        self.launch(*setup, "0" * 64, expected="capabilities")
        self.launch(*setup, SHA, fail="capabilities", expected="capabilities")
        self.launch(*setup, SHA, fail="inspect", expected="capabilities inspect")
        self.launch("setup-ipsw", self.vm, self.iso, SHA)
        self.launch("setup-ipsw", self.vm, self.original.name, SHA)
        self.launch("setup-ipsw", self.original, self.original, SHA)
        self.cache.symlink_to(self.original)
        self.launch("setup-ipsw", self.vm, self.cache, SHA)
        self.vm.symlink_to(self.original)
        self.launch(*setup, SHA)
        self.assertEqual(self.original.read_bytes(), b"synthetic restore")

    def test_direct_ipsw_recheck_after_inspection(self):
        setup = ("setup-ipsw", self.vm, self.original, SHA)
        for failure in ("swap", "relink"):
            self.original.write_bytes(b"synthetic restore")
            self.launch(*setup, answers="INSTALL\nBOOT\n", fail=failure, expected="capabilities inspect")
            self.assertFalse(self.vm.exists())
            self.assertFalse(self.cache.exists())
        self.assertTrue(self.original.is_symlink())
        self.assertEqual(self.original.read_bytes(), b"synthetic restore")

    def test_guest_tools(self):
        self.vm.mkdir()
        (self.vm / "Installed.plist").write_text("ok")
        self.launch("boot", self.vm, "--guest-tools", expected="capabilities check boot tools", success=True)
        self.launch("boot", self.vm, "--guest-tools", fail="archive", expected="capabilities")
        self.launch("boot", self.vm, "--guest-tools", "--recovery")
        self.launch("boot", self.vm, "--guest-tools", self.root)
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_explicit_app_socket(self):
        self.launch("setup", self.vm, self.iso, SHA, "--app-windows")
        self.launch("resume", self.vm, SHA, "--app-buttons")
        self.vm.mkdir()
        (self.vm / "Installed.plist").write_text("ok")
        self.launch("boot", self.vm, "--app-buttons", "--guest-tools")
        self.launch("boot", self.vm, "--app-windows", "--recovery")
        for mode in ("windows", "buttons"):
            self.launch("boot", self.vm, "--app-" + mode, expected="capabilities check boot " + mode, success=True)
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_setup_with_guest_tools(self):
        setup = ("setup", self.vm, self.iso, SHA)
        self.launch(*setup, "--recovery")
        self.launch(*setup, "--guest-tools", self.root)
        self.launch(*setup, "--guest-tools", fail="archive", expected="capabilities")
        self.assertFalse(self.cache.exists())
        self.assertFalse(self.vm.exists())
        self.launch(*setup, "--guest-tools", answers="INSTALL\nBOOT\n",
                    expected="capabilities import inspect install check boot tools", success=True)
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_resume_with_guest_tools(self):
        self.cache.write_bytes(b"synthetic restore")
        self.launch("resume", self.vm, SHA, "--recovery")
        self.launch("resume", self.vm, SHA, "--guest-tools", answers="INSTALL\nBOOT\n",
                    expected="capabilities inspect install check boot tools", success=True)

    def test_cancel_first_boot_with_guest_tools(self):
        self.launch("setup", self.vm, self.iso, SHA, "--guest-tools", answers="INSTALL\n\n",
                    expected="capabilities import inspect install check")
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_cancel_rehash_resume(self):
        self.launch("setup", self.vm, self.iso, SHA, answers="\n", expected="capabilities import inspect")
        self.assertFalse(self.vm.exists())
        self.launch("setup", self.vm, self.iso, SHA)
        self.iso.unlink()
        self.launch("resume", self.vm, "0" * 64, expected="capabilities")
        self.launch("resume", self.vm, SHA, answers="INSTALL\n\n", expected="capabilities inspect install check")
        self.assertTrue((self.vm / "Installed.plist").is_file())
        self.launch("resume", self.vm, SHA)
        self.launch("boot", self.vm, expected="capabilities check boot", success=True)

    def test_failure_retains_partial_bundle(self):
        self.launch("setup", self.vm, self.iso, SHA, answers="INSTALL\nBOOT\n", fail="partial",
                    expected="capabilities import inspect install")
        self.launch("resume", self.vm, SHA)
        self.launch("boot", self.vm)
        self.assertTrue(self.vm.is_dir())
        self.assertTrue(self.cache.is_file())

    def test_change_after_inspect(self):
        self.launch("setup", self.vm, self.iso, SHA, answers="INSTALL\nBOOT\n", fail="swap",
                    expected="capabilities import inspect")
        self.assertFalse(self.vm.exists())
        self.assertEqual(self.cache.read_bytes(), b"changed\n")

    def test_stop_before_install(self):
        self.launch("setup", self.vm, self.iso, SHA, tty=False)
        self.launch("setup", self.vm, self.iso, "bad")
        self.launch("setup", self.vm, self.iso, SHA, fail="capabilities", expected="capabilities")
        self.launch("setup", self.vm, self.iso, SHA, fail="import", expected="capabilities import")
        self.launch("setup", self.vm, self.iso, SHA, fail="inspect", expected="capabilities import inspect")
        self.assertFalse(self.vm.exists())

    def test_reject_links(self):
        self.vm.symlink_to(self.root, target_is_directory=True)
        self.launch("boot", self.vm)
        self.launch("setup", self.vm, self.iso, SHA)
        self.vm.unlink()
        self.cache.symlink_to(self.iso)
        self.launch("resume", self.vm, SHA)
        self.launch("setup", self.vm, self.iso, SHA)


if __name__ == "__main__":
    unittest.main()
