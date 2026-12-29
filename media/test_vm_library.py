"""Exercise the VM library with a synthetic optical image, never a guest."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_disc
from test_disc import SECTOR, entry
import vm_library as lib


class LibraryTests(unittest.TestCase):
    def setUp(self):
        disc = test_disc.DiscTest()
        disc.setUp()
        self.addCleanup(disc.doCleanups)
        self.root = disc.root / "private library"
        self.path = disc.iso.with_name("OsWiz (VM) & Tools.iso")
        with lib.Disc(disc.iso) as cd:
            self.meta = cd.meta
        del self.meta["files"]["windows/answer.img"]
        self.meta["windows"].update(index=1, profile="tiny11")
        self.image = bytearray(disc.iso.read_bytes())
        self.publish()
        pins = dict(OSWIZ_BASE_SHA256="b"*64, OSWIZ_HELPER_SHA256="c"*64, OSWIZ_TOOLS_SHA256="d"*64)
        env = patch.dict(os.environ, pins)
        env.start()
        self.addCleanup(env.stop)

    def publish(self):
        data = json.dumps(self.meta).encode()
        key = (entry(b"BOOT", 18, flags=2) + entry(b"WINDOWS", 20, flags=2)
               + entry(b"MANIFEST.JSON;1", 21, len(data)))
        for n, value in [(17, key), (21, data)]:
            self.image[n*SECTOR:(n+1)*SECTOR] = value.ljust(SECTOR, b"\0")
        self.path.write_bytes(self.image)
        self.key = hashlib.sha256(self.image).hexdigest()

    def register(self):
        return lib.record_product(self.root, self.path, self.key)

    def import_picker(self):
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.filedialog.askopenfilename.return_value = str(self.path)
        tk.simpledialog.askstring.return_value = " " + self.key.upper() + " "
        self.enterContext(patch.dict(sys.modules, tkinter=tk))
        launch = self.enterContext(patch.object(lib.subprocess, "Popen"))
        window = lib.picker(Mock(), self.root)
        action = next(c.kwargs["command"] for c in tk.ttk.Button.call_args_list
                      if c.kwargs.get("text") == "Open existing combined ISO…")
        return tk, window, action, launch

    def test_import_from_empty_picker_verifies_selects_and_never_launches(self):
        tk, window, action, launch = self.import_picker()
        menu = tk.ttk.Combobox.return_value
        menu.current.assert_not_called()
        with patch.object(lib, "record_product", wraps=lib.record_product) as register:
            action()
            action()  # Ignore another request until the UI processes verification.
            self.finish_import(window)
            register.assert_called_once_with(self.root, self.path, self.key.upper())
        item, = lib.entries(self.root)
        self.assertEqual(item.image, str(self.path))
        self.assertEqual(item.iso, self.key)
        menu.current.assert_any_call(0)
        menu.configure.assert_called_with(values=[item.label()])
        record = self.root / (self.key + ".json")
        before = record.stat().st_mtime_ns
        action()
        self.finish_import(window)
        self.assertEqual(list(self.root.iterdir()), [record])
        self.assertEqual(record.stat().st_mtime_ns, before)
        menu.configure.assert_called_with(values=[item.label()])
        tk.messagebox.showerror.assert_not_called()
        launch.assert_not_called()

    def finish_import(self, window):
        # Drive only the Tk timer callbacks. The worker reads a synthetic ISO.
        import time
        deadline = time.monotonic() + 5
        while window.after.called:
            callback = window.after.call_args.args[1]
            window.after.reset_mock()
            callback()
            self.assertLess(time.monotonic(), deadline)
            if window.after.called:
                time.sleep(.005)

    def test_import_cancel_and_wrong_pin_keep_empty_picker_usable(self):
        tk, window, action, launch = self.import_picker()
        tk.filedialog.askopenfilename.side_effect = ["", str(self.path), str(self.path), str(self.path)]
        tk.simpledialog.askstring.side_effect = [None, "0"*64, self.key]
        action()
        tk.simpledialog.askstring.assert_not_called()
        action()
        window.after.assert_not_called()
        action()
        self.finish_import(window)
        self.assertIn("SHA-256 mismatch", tk.messagebox.showerror.call_args.args[1])
        self.assertFalse(self.root.exists())
        action()
        self.finish_import(window)
        self.assertEqual(lib.entries(self.root)[0].iso, self.key)
        launch.assert_not_called()

    def test_import_preserves_original_registration_and_selection_on_conflict(self):
        item = self.register()
        tk, window, action, launch = self.import_picker()
        other = self.path.with_name("another.iso")
        other.write_bytes(self.image)
        tk.filedialog.askopenfilename.return_value = str(other)
        action()
        self.finish_import(window)
        self.assertIn("already registered", tk.messagebox.showerror.call_args.args[1])
        tk.ttk.Combobox.return_value.configure.assert_not_called()
        self.assertEqual(lib.entries(self.root), [item])
        launch.assert_not_called()

    def test_import_refuses_corrupt_payload_even_with_matching_outer_hash(self):
        self.meta["files"]["windows/setup.iso"]["sha256"] = "0"*64
        self.publish()
        with self.assertRaisesRegex(ValueError, "Unexpected digest for windows/setup.iso"):
            lib.import_product(self.root, self.path, self.key)
        self.assertFalse(self.root.exists())

    def test_build_and_first_launch_use_pinned_optical_media(self):
        self.assertEqual(lib.entries(self.root), [])
        with patch.object(lib.subprocess, "Popen") as process:
            item = self.register()
            self.assertEqual(item, self.register())
            self.assertEqual(lib.entries(self.root), [item])
            cmd = lib.command(self.root, self.key)
            self.assertIn("--deploy-new", cmd)
            self.assertNotIn("--resume", cmd)
            self.assertIn(str(self.path), cmd)
            self.assertIn(self.key, cmd)
            self.assertIn(self.meta["files"]["windows/setup.iso"]["sha256"], cmd)
            self.assertEqual(cmd[cmd.index("--helper-sha256")+1], "c"*64)
            self.assertFalse(item.state(self.root).exists())
            for kwargs in (dict(apps=True), dict(mac=True)):
                with self.assertRaises(ValueError):
                    lib.command(self.root, self.key, **kwargs)
            process.assert_not_called()

    def test_intel_record_is_separate_and_launch_is_diskless(self):
        lib.library(self.root, create=True)
        item = lib.Build(str(self.path), self.key, "d"*64, None, "f"*64)
        record = self.root / (self.key + ".intel.json")
        lib.setup_state._write(record, json.dumps(vars(item)).encode())
        self.assertEqual(lib.entries(self.root), [item])
        self.assertIn("Intel EFI", item.label())
        for both in (True, False):
            cmd = lib.intel_command(self.root, self.key, windows=both)
            self.assertEqual(Path(cmd[3]).name, "intel_preview.py")
            self.assertEqual("--with-windows" in cmd, both)
            self.assertEqual(cmd[cmd.index("--intel-sha256")+1], item.intel)
            self.assertEqual(cmd[cmd.index("--dvd-sha256")+1], item.dvd)
            self.assertEqual(cmd[cmd.index("--iso-sha256")+1], self.key)
            self.assertNotIn("--state", cmd)
            self.assertNotIn("--control", cmd)
        with patch.dict(os.environ, OSWIZ_HANDOFF_SHA256="4"*64, OSWIZ_INSTALLER_ONLY_SHA256=""):
            cmd = lib.intel_command(self.root, self.key, windows=True, linux_guests=True)
            self.assertIn("--linux-guests", cmd)
            for flag in ("--desktop-iso", "--with-windows", "--state", "--ovmf"):
                self.assertNotIn(flag, cmd)
            with self.assertRaises(ValueError):
                lib.intel_command(self.root, self.key, linux_guests=True)
            with patch.dict(os.environ, OSWIZ_INSTALLER_ONLY_SHA256=self.key):
                cmd = lib.intel_command(self.root, self.key, windows=True, linux_guests=True)
                self.assertEqual(cmd[cmd.index("--desktop-sha256")+1], "4"*64)
                self.assertIn("--desktop-iso", cmd)
        self.assertEqual(list(self.root.iterdir()), [record])
        with self.assertRaises(ValueError):
            lib.Build(item.image, item.iso, item.dvd, "e"*64, item.intel)
        lib.setup_state._write(self.root / (self.key + ".json"), b"{}")
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            lib.entries(self.root)

    def test_fresh_install_reuses_only_verified_media_and_never_any_saved_state(self):
        lib.library(self.root, create=True)
        item = lib.Build(str(self.path), self.key, "d"*64, None, "f"*64)
        lib.setup_state._write(self.root / (self.key + ".intel.json"), json.dumps(vars(item)).encode())
        with patch.dict(os.environ, {"OSWIZ_HANDOFF_SHA256": "e"*64}), \
                patch.object(lib, "preview_state", side_effect=AssertionError("unexpected preview lookup")), \
                patch.object(lib.Build, "saved", side_effect=AssertionError("unexpected saved VM lookup")):
            cmd = lib.fresh_command(self.root, item.iso)
            self.assertIn("--install-in-ram", cmd)
            self.assertIn("--desktop-iso", cmd)
            self.assertEqual(cmd[cmd.index("--desktop-sha256")+1], "e"*64)
            for flag, pin in (("iso", item.iso), ("dvd", item.dvd), ("helper", "c"*64), ("tools", "d"*64)):
                self.assertEqual(cmd[cmd.index("--"+flag+"-sha256")+1], pin)
            self.assertNotIn("--state", cmd)
            self.assertNotIn("--resume", cmd)
            self.assertNotIn("--prepare", cmd)
            with patch.object(lib, "Disc") as disc:
                disc.return_value.__enter__.return_value.meta = {"fresh_media": "tiny11-ram-v1"}
                self.assertEqual(lib.fresh_command(self.root, item.iso), cmd)
                disc.return_value.__enter__.return_value.meta = {"fresh_media": "tiny11-ram-v2"}
                self.assertEqual(lib.fresh_command(self.root, item.iso), cmd[:-4])

    def test_no_intel_disc_no_test(self):
        self.register()
        with self.assertRaisesRegex(ValueError, "Intel EFI"):
            lib.fresh_command(self.root, self.key)
        with self.assertRaisesRegex(ValueError, "Intel EFI"):
            lib.intel_command(self.root, self.key)

    def test_checked_packer_handoff_and_replacement(self):
        with patch.object(lib.Disc, "verify_image", side_effect=AssertionError("duplicate read")):
            item = lib.record_product(self.root, self.path, self.key, verified_manifest=self.meta)
            with self.assertRaisesRegex(ValueError, "differs"):
                lib.record_product(self.root, self.path, self.key, verified_manifest={})
        self.assertEqual(item.iso, self.key)
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            lib.command(self.root, self.key)

    def test_preview_prepares_independently_then_reuses_only_lab_state(self):
        item = self.register()
        lib.setup_state._mkdir(item.state(self.root))  # Even an incomplete install is unrelated.
        state = self.root / ("Preview-" + self.key + "-" + "d"*64)
        advanced = lib.KIT / "Advanced"
        driver = advanced / "Deployment"
        expected = [sys.executable, "-B", "-u", str(lib.KIT / "media/windows/app_preview.py"),
                    "--preview", "--state", str(state), "--iso", str(lib.KIT / "OsWiz.iso"),
                    "--iso-sha256", "b"*64, "--install-sha256", self.key,
                    "--dvd-sha256", item.dvd, "--ovmf", str(lib.KIT / "firmware"),
                    "--tools", str(advanced / "OsWiz-Tools.iso"), "--tools-sha256", "d"*64]
        self.assertEqual(lib.preview_command(self.root, self.key.upper()), expected + [
            "--prepare", "--source", str(self.path), "--helper", str(driver / "STAGE.EXE"),
            "--helper-sha256", "c"*64, "--driver", str(driver)])
        self.assertFalse(state.exists())
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "unavailable"):
            lib.preview_command(self.root, self.key)
        lib.setup_state._mkdir(state)
        with self.assertRaisesRegex(ValueError, "Incomplete preview"):
            lib.preview_command(self.root, self.key)
        lib.setup_state._write(state / "state.json", b"fixture")
        with patch.dict(os.environ, OSWIZ_HELPER_SHA256=""):
            self.assertEqual(lib.preview_command(self.root, self.key), expected)

    def test_side_by_side_builder_uses_its_own_launchers_and_shared_kit_assets(self):
        self.register()
        media = lib.KIT / "versioned-media"
        with patch.object(lib, "MEDIA", media):
            cmd = lib.preview_command(self.root, self.key)
        self.assertEqual(Path(cmd[3]), media / "windows/app_preview.py")
        self.assertEqual(Path(cmd[cmd.index("--iso") + 1]), lib.KIT / "OsWiz.iso")
        self.assertEqual(Path(cmd[cmd.index("--ovmf") + 1]), lib.KIT / "firmware")

    def test_legacy_preview_reuse_is_bound_to_the_tools_disc(self):
        self.register()
        legacy = self.root / ("Preview-" + self.key)
        lib.setup_state._mkdir(legacy)
        marker = legacy / "state.json"
        with self.assertRaisesRegex(ValueError, "Incomplete preview"):
            lib.preview_command(self.root, self.key)
        data = json.dumps(dict(iso_sha256=self.key, audit_preview_tools_sha256="d"*64)).encode()
        lib.setup_state._write(marker, data)
        old = lib.preview_command(self.root, self.key)
        self.assertIn(str(legacy), old)
        self.assertNotIn("--prepare", old)
        with patch.dict(os.environ, OSWIZ_TOOLS_SHA256="f"*64):
            new = lib.preview_command(self.root, self.key)
        self.assertIn("--prepare", new)
        self.assertIn(str(legacy) + "-" + "f"*64, new)
        self.assertEqual(marker.read_bytes(), data)
        self.assertEqual(lib.preview_command(self.root, self.key), old)

    def test_legacy_preview_refuses_unrelated_or_unpinned_records(self):
        self.register()
        legacy = self.root / ("Preview-" + self.key)
        lib.setup_state._mkdir(legacy)
        marker = legacy / "state.json"
        for data in ({"iso_sha256": "a"*64, "audit_preview_tools_sha256": "d"*64},
                     {"iso_sha256": self.key},
                     {"iso_sha256": self.key, "audit_preview_tools_sha256": 42}):
            with self.subTest(data=data):
                raw = json.dumps(data).encode()
                lib.setup_state._write(marker, raw)
                try:
                    with self.assertRaises(ValueError):
                        lib.preview_command(self.root, self.key)
                    self.assertEqual(marker.read_bytes(), raw)
                finally:
                    marker.unlink()

    def test_preview_rejects_reparse_points(self):
        self.register()
        state = self.root / ("Preview-" + self.key + "-" + "d"*64)
        marker = state / "state.json"
        original = Path.lstat
        def reparse(path):
            info = original(path)
            if path == target:
                return Mock(st_mode=info.st_mode, st_size=info.st_size,
                            st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return info
        for target in (self.path, state, marker):
            if target == state:
                lib.setup_state._mkdir(state)
            if target == marker:
                lib.setup_state._write(marker, b"fixture")
            with self.subTest(target=target), patch.object(Path, "lstat", reparse):
                with self.assertRaisesRegex(ValueError, "reparse"):
                    lib.preview_command(self.root, self.key)

    def test_picker_confirms_first_preparation_only(self):
        self.register()
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        confirm = tk.messagebox.askyesno
        confirm.side_effect = [False, True]
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch:
            lib.picker(Mock(), self.root)
            preview = next(call.kwargs["command"] for call in tk.ttk.Button.call_args_list
                           if call.kwargs.get("text") == "Preview Windows apps")
            preview()
            launch.assert_not_called()
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            launch.return_value.poll.return_value = launch.return_value.returncode = 0
            preview()
            launch.assert_called_once_with(lib.preview_command(self.root, self.key))
            state = self.root / ("Preview-" + self.key + "-" + "d"*64)
            lib.setup_state._mkdir(state)
            lib.setup_state._write(state / "state.json", b"fixture")
            preview()
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(launch.call_count, 2)
            launch.assert_called_with(lib.preview_command(self.root, self.key))

    def test_on_demand_picker_requires_desktop_kit_and_confirms_before_launch(self):
        self.register()
        label = "ShellWiz · Windows on demand"
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        confirm = tk.messagebox.askyesno
        confirm.side_effect = [False, True]
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.dict(os.environ, OSWIZ_ON_DEMAND="0"):
            lib.picker(Mock(), self.root)
            self.assertFalse(any(c.kwargs.get("text") == label for c in tk.ttk.Button.call_args_list))
            os.environ["OSWIZ_ON_DEMAND"] = "1"
            lib.picker(Mock(), self.root)
            desktop = next(c.kwargs["command"] for c in tk.ttk.Button.call_args_list
                           if c.kwargs.get("text") == label)
            desktop()
            launch.assert_not_called()
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            self.assertIn("64 GiB", confirm.call_args.args[1])
            self.assertIn("choose a Windows app", confirm.call_args.args[1])
            launch.return_value.poll.side_effect = [None, 0, 0]
            launch.return_value.returncode = 0
            desktop()
            desktop()
            cmd = lib.preview_command(self.root, self.key, on_demand=True)
            launch.assert_called_once_with(cmd)
            self.assertIn("--prepare", cmd)
            self.assertIn("--on-demand", cmd)
            self.assertNotIn("--mac-apps", cmd)
            tk.Toplevel.return_value.after.call_args.args[1]()
            state = Path(cmd[cmd.index("--state") + 1])
            lib.setup_state._mkdir(state)
            lib.setup_state._write(state / "state.json", b"fixture")
            desktop()
            self.assertEqual(confirm.call_count, 2)
            self.assertEqual(launch.call_count, 2)
            self.assertNotIn("--prepare", launch.call_args.args[0])
            self.assertIn("--on-demand", launch.call_args.args[0])

    def test_mac_only_viewer_needs_no_windows_build(self):
        self.assertEqual(lib.mac_only_command(), [
            sys.executable, "-B", "-u", str(lib.KIT / "media/windows/mac_apps.py"),
            "--iso", str(lib.KIT / "OsWiz.iso"), "--iso-sha256", "b"*64,
            "--mac-apps", "--inside-oswiz"])
        tk, parent, button = Mock(), Mock(), Mock()
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib, "connect_mac") as connect:
            connect.return_value = None
            lib.view_mac_only(parent, button)
            connect.assert_called_once_with(parent, lib.mac_only_command(), apps=True, buttons=False)
            button.state.assert_not_called()
            connect.return_value = vm = Mock()
            vm.poll.side_effect = [None, 0]
            vm.returncode = 0
            lib.view_mac_only(parent, button)
            button.state.assert_called_once_with(["disabled"])
            parent.after.call_args.args[1]()
            button.state.assert_called_with(["!disabled"])
            tk.messagebox.showerror.assert_not_called()

    def test_button_prompt_is_separate_and_defaults_to_no(self):
        from macos.transport import control, receive
        tk, parent = Mock(), Mock()
        cmd = lib.mac_only_command()
        with patch.dict(sys.modules, tkinter=tk), patch.object(control, "start_viewer") as active, \
                patch.object(receive, "start_viewer") as passive:
            tk.messagebox.askyesno.return_value = False
            self.assertIsNone(lib.connect_mac(parent, cmd, apps=True, buttons=True))
            self.assertEqual(tk.messagebox.askyesno.call_args.kwargs["default"], "no")
            tk.simpledialog.askstring.assert_not_called()
            with self.assertRaises(ValueError):
                lib.connect_mac(parent, cmd, apps=False, buttons=True)
            active.assert_not_called()
            passive.assert_not_called()
            tk.messagebox.askyesno.return_value = True
            tk.simpledialog.askstring.side_effect = ["mac", "2"*32, "mac", "1"*32]
            lib.connect_mac(parent, cmd, apps=True, buttons=True)
            active.assert_called_once_with(cmd, "mac", "2"*32)
            self.assertEqual(tk.simpledialog.askstring.call_args.kwargs["show"], "*")
            lib.connect_mac(parent, cmd, apps=True)
            passive.assert_called_once_with(cmd, "mac", "1"*32)
            self.assertEqual(tk.messagebox.askyesno.call_count, 2)

    def test_preview_cli_allows_only_a_window_feed(self):
        self.register()
        argv = ["vm_library.py", "--library", str(self.root), "--preview-apps", self.key]
        with patch.object(lib.subprocess, "call", return_value=0) as call, patch("sys.stderr"):
            for extra in (["--mac-console"], ["--temporary"], ["--iso-sha256", self.key],
                          ["--boot", self.key], ["--apps", self.key], ["--list"], ["--register", str(self.path)]):
                with self.subTest(extra=extra), patch.object(sys, "argv", argv + extra):
                    with self.assertRaises(SystemExit) as error:
                        lib.main()
                    self.assertEqual(error.exception.code, 2)
            call.assert_not_called()
            with patch.object(sys, "argv", argv), self.assertRaises(SystemExit) as result:
                lib.main()
            self.assertEqual(result.exception.code, 0)
            call.assert_called_once_with(lib.preview_command(self.root, self.key))
            with patch.object(sys, "argv", argv + ["--mac"]), self.assertRaises(SystemExit) as result:
                lib.main()
            self.assertEqual(result.exception.code, 0)
            cmd = lib.preview_command(self.root, self.key, mac=True)
            call.assert_called_with(cmd)
            self.assertIn("--mac-apps", cmd)
            self.assertIn("--inside-oswiz", cmd)
            self.assertNotIn("--mac-console", cmd)

    def test_standalone_picker_never_boots_a_guest_by_itself(self):
        argv = ["vm_library.py", "--library", str(self.root), "--picker"]
        tk = Mock()
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib, "picker") as picker, \
                patch.object(lib.subprocess, "call") as call, patch.object(sys, "argv", argv):
            lib.main()
            app = tk.Tk.return_value
            app.withdraw.assert_called_once()
            picker.assert_called_once_with(app, self.root, standalone=True)
            app.wait_window.assert_called_once_with(picker.return_value)
            app.destroy.assert_called_once()
            call.assert_not_called()

    def test_on_demand_cli_only_with_preview_and_optional_mac(self):
        self.register()
        argv = ["vm_library.py", "--library", str(self.root), "--on-demand"]
        preview = ["--preview-apps", self.key]
        with patch.object(lib.subprocess, "call", return_value=0) as call, patch("sys.stderr"), \
                patch.dict(os.environ, OSWIZ_ON_DEMAND="0"):
            for mode in ([], ["--list"], ["--apps", self.key], ["--boot", self.key],
                         ["--register", str(self.path), "--iso-sha256", self.key],
                         ["--test-intel", self.key], preview + ["--temporary"],
                         preview + ["--mac-console"], preview + ["--with-windows"]):
                with self.subTest(mode=mode), patch.object(sys, "argv", argv + mode):
                    with self.assertRaises(SystemExit) as result:
                        lib.main()
                    self.assertEqual(result.exception.code, 2)
            call.assert_not_called()
            for extra in ([], ["--mac"]):
                with patch.object(sys, "argv", argv + preview + extra), self.assertRaises(SystemExit) as result:
                    lib.main()
                self.assertEqual(result.exception.code, 0)
                cmd = call.call_args.args[0].copy()
                cmd.remove("--on-demand")
                self.assertEqual(cmd, lib.preview_command(self.root, self.key, mac=bool(extra)))

    def test_fast_and_warm_options_stay_in_the_lab(self):
        self.register()
        for kwargs in (dict(fast=True), dict(warm=True), dict(prepare_warm=True),
                       dict(preload=True), dict(fast=True, preload=True),
                       dict(fast=True, preload=True, on_demand=True),
                       dict(fast=True, preload=True, prepare_warm=True),
                       dict(on_demand=True, fast=True, mac=True, prepare_warm=True)):
            with self.assertRaises(ValueError):
                lib.preview_command(self.root, self.key, **kwargs)
        options = dict(on_demand=True, fast=True)
        cmd = lib.preview_command(self.root, self.key, **options)
        self.assertIn("--fast", cmd)
        self.assertIn("--prepare", cmd)
        with self.assertRaises(ValueError):
            lib.preview_command(self.root, self.key, warm=True, **options)
        with self.assertRaises(ValueError):
            lib.preview_command(self.root, self.key, prepare_warm=True, **options)

    def test_handoff_has_its_own_pin_and_reuses_only_an_exact_preview(self):
        self.register()
        flags = dict(handoff=True, on_demand=True, auto_warm=True, mac=True)
        with patch.dict(os.environ, OSWIZ_HANDOFF_SHA256=""):
            with self.assertRaisesRegex(ValueError, "HANDOFF"):
                lib.preview_command(self.root, self.key, **flags)
        with patch.dict(os.environ, OSWIZ_HANDOFF_SHA256="4"*64):
            cmd = lib.preview_command(self.root, self.key, **flags)
            self.assertIn("--prepare", cmd)
            self.assertIn("--handoff", cmd)
            self.assertIn("--mac-apps", cmd)
            self.assertNotIn("--fast", cmd)
            self.assertEqual(cmd[cmd.index("--iso-sha256")+1], "4"*64)
            self.assertEqual(cmd[cmd.index("--install-sha256")+1], self.key)
            self.assertEqual(Path(cmd[cmd.index("--iso")+1]), lib.KIT / "Advanced/KernelWiz-Handoff.iso")
            for choices in (dict(fast=True), dict(prepare_warm=True), dict(on_demand=False)):
                with self.assertRaises(ValueError):
                    lib.preview_command(self.root, self.key, **(flags | choices))
            ready = self.root / ("Ready-Preview-" + self.key + "-" + "d"*64)
            lib.setup_state._mkdir(ready)
            lib.setup_state._write(ready / "state.json", b"fixture")
            cmd = lib.preview_command(self.root, self.key, **flags)
            self.assertEqual(cmd[cmd.index("--state")+1], str(ready))
            self.assertNotIn("--prepare", cmd)

    def test_combined_picker_confirms_first_boot_from_one_image_and_never_uses_ssh(self):
        lib.library(self.root, create=True)
        build = lib.Build(str(self.path), self.key, "d"*64, None, "e"*64)
        lib.setup_state._write(self.root / (self.key + ".intel.json"), json.dumps(vars(build)).encode())
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        confirm = tk.messagebox.askyesno
        confirm.side_effect = [False, True]
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.object(lib, "connect_mac") as remote, patch.dict(
                    os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_HANDOFF_SHA256="4"*64):
            lib.picker(Mock(), self.root)
            chosen = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                          if b.kwargs.get("text") == "Sierra + Windows apps")
            chosen()
            self.assertIn("64 GiB", confirm.call_args.args[1])
            self.assertIn("Sierra", confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            launch.assert_not_called()
            launch.return_value.poll.return_value = None
            chosen()
            chosen()
            self.assertEqual(launch.call_count, 1)
            remote.assert_not_called()
            cmd = launch.call_args.args[0]
            for flag in ("--on-demand", "--handoff", "--prepare"):
                self.assertIn(flag, cmd)
            for flag in ("--preload", "--mac-apps", "--fast"):
                self.assertNotIn(flag, cmd)
            for flag in ("--recovery-iso", "--source"):
                self.assertEqual(cmd[cmd.index(flag)+1], str(self.path))
            for flag in ("--recovery-sha256", "--install-sha256"):
                self.assertEqual(cmd[cmd.index(flag)+1], self.key)
            self.assertFalse(Path(cmd[cmd.index("--state")+1]).exists())

    def test_linux_app_picker_never_prepares_or_starts_without_confirmation(self):
        build = self.register()
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.dict(os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_LINUX_APPS="1",
                           OSWIZ_HANDOFF_SHA256="4"*64, OSWIZ_LOCAL_DISPLAY="1"):
            lib.picker(Mock(), self.root)
            chosen = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                          if b.kwargs.get("text") == "Run prepared Windows apps inside Linux")
            chosen()
            launch.assert_not_called()
            tk.messagebox.showerror.assert_called_once()
            opts = dict(handoff=True, preload=True, linux_apps=True)
            for flags in ({"mac": True, "intel_recovery": self.key}, {"handoff": False}, {"preload": False},
                          {"on_demand": True}, {"fast": True}):
                with self.assertRaises(ValueError):
                    lib.preview_command(self.root, self.key, **(opts | flags))
            state = lib.preview_state(self.root, build, "d"*64)
            self.assertFalse(state.exists())
            lib.setup_state._mkdir(state)
            lib.setup_state._write(state / "state.json", b"fixture")
            confirm = tk.messagebox.askyesno
            confirm.side_effect = [False, True]
            chosen()
            launch.assert_not_called()
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            launch.return_value.poll.return_value = None
            chosen()
            chosen()
            launch.assert_called_once()
            cmd = launch.call_args.args[0]
            for flag in ("--linux-apps", "--handoff", "--preload", "--local-display", str(state)):
                self.assertIn(flag, cmd)
            self.assertNotIn("--local-display", lib.preview_command(self.root, self.key, **opts))
            with patch.dict(os.environ, OSWIZ_LOCAL_MAC_DISPLAY="0"), self.assertRaisesRegex(ValueError, "Local VGA"):
                lib.preview_command(self.root, self.key, **opts, local_display=True, mac=True)
            for flag in ("--on-demand", "--prepare", "--mac-apps"):
                self.assertNotIn(flag, cmd)

    def test_sierra_picker_requires_explicit_choice_of_matching_ready_disk(self):
        original = self.register()
        selected = lib.Build(str(self.path), "7"*64, original.dvd, None, "8"*64)
        lib.setup_state._write(self.root / (selected.iso+".intel.json"), json.dumps(vars(selected)).encode())
        builds = [selected, original]
        tools = "d"*64
        ready = self.root / f"Ready-Preview-{original.iso}-{tools}"
        lib.setup_state._mkdir(ready)
        marker = ready / "state.json"
        pins = dict(version=1, iso_sha256=original.iso, dvd_sha256=original.dvd,
                    audit_preview_tools_sha256=tools)
        def choices():
            return lib.compatible_previews(self.root, builds, selected)
        self.assertEqual(choices(), [])
        lib.setup_state._write(marker, b"{}")
        for key in pins:
            marker.write_bytes(json.dumps(pins | {key:"0"*64}).encode())
            self.assertEqual(choices(), [])
        marker.write_bytes(json.dumps(pins).encode())
        self.assertEqual(choices(), [original])
        self.assertEqual(lib.compatible_previews(self.root, builds, original), [])
        other = lib.Build(selected.image, selected.iso, "0"*64, None, selected.intel)
        self.assertEqual(lib.compatible_previews(self.root, builds, other), [])
        tk, menu, source = Mock(), Mock(), Mock()
        tk.ttk.Combobox.side_effect = [menu, source]
        menu.current.return_value = source.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.object(lib, "entries", return_value=builds), \
                patch.dict(os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_LINUX_APPS="1",
                           OSWIZ_HANDOFF_SHA256="4"*64, OSWIZ_LOCAL_DISPLAY="1"):
            lib.picker(Mock(), self.root)
            source.current.assert_called_once_with(0)
            start = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                         if b.kwargs.get("text") == "Run prepared Windows apps inside Linux")
            start()
            launch.assert_not_called()
            tk.messagebox.askyesno.assert_not_called()
            source.current.return_value = 1
            tk.messagebox.askyesno.side_effect = [False, True]
            start()
            launch.assert_not_called()
            self.assertIn(original.iso[:12], tk.messagebox.askyesno.call_args.args[1])
            self.assertIn(selected.iso[:12], tk.messagebox.askyesno.call_args.args[1])
            launch.return_value.poll.return_value = None
            start()
            launch.assert_called_once()
            cmd = launch.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--state")+1], str(ready))
            self.assertEqual(cmd[cmd.index("--install-sha256")+1], original.iso)
            self.assertEqual(cmd[cmd.index("--recovery-sha256")+1], selected.iso)
            self.assertIn("--local-display", cmd)
            self.assertNotIn("--prepare", cmd)
            self.assertFalse(selected.state(self.root).exists())
            self.assertEqual(json.loads(marker.read_bytes()), pins)

    def test_guestwiz_mac_picker_uses_companion_instead_of_local_recovery(self):
        lib.library(self.root, create=True)
        build = lib.Build(str(self.path), self.key, "d"*64, None, "e"*64)
        lib.setup_state._write(self.root / (self.key + ".intel.json"), json.dumps(vars(build)).encode())
        state = lib.preview_state(self.root, build, "d"*64)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.object(lib, "connect_mac", return_value=None) as remote, \
                patch.dict(os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_LINUX_APPS="1",
                           OSWIZ_HANDOFF_SHA256="4"*64, OSWIZ_LOCAL_DISPLAY="1", OSWIZ_LOCAL_MAC_DISPLAY="1"):
            lib.picker(Mock(), self.root)
            action = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                          if b.kwargs.get("text") == "Windows in Linux + Mac windows…")
            tk.messagebox.askyesno.side_effect = [False, True]
            action()
            remote.assert_not_called()
            action()
            remote.assert_called_once()
            self.assertEqual(remote.call_args.kwargs, {"apps": True, "buttons": False})
            cmd = remote.call_args.args[1]
            for flag in ("--linux-apps", "--handoff", "--preload", "--mac-apps", "--inside-oswiz", str(state)):
                self.assertIn(flag, cmd)
            self.assertIn("--local-display", cmd)
            with patch.dict(os.environ, OSWIZ_LOCAL_MAC_DISPLAY="0"):
                tk.messagebox.askyesno.side_effect = [True]
                action()
                self.assertEqual(remote.call_count, 2)
                self.assertNotIn("--local-display", remote.call_args.args[1])
            for flag in ("--recovery-iso", "--intel-sha256", "--prepare", "--mac-buttons"):
                self.assertNotIn(flag, cmd)
            launch.assert_not_called()

    @unittest.skipIf(os.name == "nt" and sys.version_info < (3, 12), "Windows button pipes need Python 3.12")
    def test_local_mac_buttons_require_both_pc_prompts_and_private_offer(self):
        from macos.transport import control, receive

        build = self.register()
        state = lib.preview_state(self.root, build, "d"*64)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0

        def variable(*, master, value):
            var = Mock(get=Mock(return_value=value))
            var.set.side_effect = lambda value: setattr(var.get, "return_value", value)
            return var

        tk.BooleanVar.side_effect = variable
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.object(receive, "start_viewer", return_value=None) as passive, \
                patch.dict(os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_LINUX_APPS="1",
                           OSWIZ_HANDOFF_SHA256="4"*64, OSWIZ_LOCAL_DISPLAY="1", OSWIZ_LOCAL_MAC_DISPLAY="1"):
            lib.picker(Mock(), self.root)
            action = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                          if b.kwargs.get("text") == "Windows in Linux + Mac windows…")
            buttons = next(c.kwargs["variable"] for c in tk.ttk.Checkbutton.call_args_list
                           if "Request Mac button access" in c.kwargs["text"])
            self.assertFalse(buttons.get())
            buttons.set(True)
            with patch.dict(os.environ, OSWIZ_LOCAL_MAC_DISPLAY="0"):
                action()
            self.assertFalse(buttons.get())
            tk.messagebox.showerror.assert_called_once()
            tk.messagebox.askyesno.assert_not_called()

            for answers in ([False], [True, False]):
                buttons.set(True)
                tk.messagebox.askyesno.side_effect = answers
                action()
                self.assertFalse(buttons.get())
                self.assertEqual(tk.messagebox.askyesno.call_args.kwargs["default"], "no")
            tk.simpledialog.askstring.assert_not_called()
            launch.assert_not_called()
            passive.assert_not_called()

            # A cancelled button request cannot carry over to an ordinary offer.
            tk.messagebox.askyesno.side_effect = [True]
            tk.simpledialog.askstring.side_effect = ["mac-lab", "1"*32]
            action()
            passive.assert_called_once()
            self.assertIn("view only", tk.messagebox.askyesno.call_args.args[1])
            launch.assert_not_called()

            # A bad button offer must not retry using the ordinary viewer.
            buttons.set(True)
            tk.messagebox.askyesno.side_effect = [True, True]
            tk.simpledialog.askstring.side_effect = ["mac-lab", "invalid"]
            action()
            self.assertFalse(buttons.get())
            launch.assert_not_called()
            passive.assert_called_once()

            buttons.set(True)
            tk.messagebox.askyesno.side_effect = [True, True]
            tk.simpledialog.askstring.side_effect = ["mac-lab", "2"*32]
            read, write = os.pipe()
            with os.fdopen(read, "rb") as source, os.fdopen(write, "wb") as target:
                launch.return_value.stdin = target
                action()
                self.assertFalse(buttons.get())
                launch.assert_called_once()
                self.assertTrue(target.closed)
                self.assertEqual(control.read_request(source), (control.command("mac-lab"), "2"*32))
            self.assertIn("1080p", tk.messagebox.askyesno.call_args_list[-2].args[1])
            self.assertIn("Mac must also approve", tk.messagebox.askyesno.call_args.args[1])
            expected = lib.preview_command(self.root, build.iso, handoff=True, preload=True,
                                           linux_apps=True, mac=True, local_display=True)
            launch.assert_called_once_with([*expected, "--mac-buttons"], stdin=lib.subprocess.PIPE)
            passive.assert_called_once()

    def test_linux_guest_picker_confirms_without_creating_a_disk(self):
        lib.library(self.root, create=True)
        build = lib.Build(str(self.path), self.key, "d"*64, None, "e"*64)
        lib.setup_state._write(self.root / (self.key + ".intel.json"), json.dumps(vars(build)).encode())
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        confirm = tk.messagebox.askyesno
        confirm.side_effect = [False, True]
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.dict(os.environ, OSWIZ_HANDOFF_PREVIEW="1", OSWIZ_LINUX_GUESTS="1",
                           OSWIZ_LOCAL_DISPLAY="1"):
            lib.picker(Mock(), self.root)
            self.assertIn("requires Sierra recovery", tk.StringVar.return_value.set.call_args.args[0])
            chosen = next(b.kwargs["command"] for b in tk.ttk.Button.call_args_list
                          if b.kwargs.get("text") == "Boot both in Linux")
            chosen()
            self.assertIn("8 GiB", confirm.call_args.args[1])
            self.assertEqual(confirm.call_args.kwargs["default"], "no")
            launch.assert_not_called()
            launch.return_value.poll.return_value = None
            chosen()
            chosen()
            launch.assert_called_once()
            cmd = launch.call_args.args[0]
            self.assertIn("--linux-guests", cmd)
            self.assertIn("--local-display", cmd)
            with self.assertRaisesRegex(ValueError, "GuestWiz"):
                lib.intel_command(self.root, self.key, windows=True, local_display=True)
            self.assertNotIn("--state", cmd)
            self.assertFalse(build.state(self.root).exists())

    def test_local_recovery_keeps_original_disk_identity_and_dvd(self):
        build = self.register()
        flags = dict(handoff=True, preload=True, intel_recovery="f"*64)
        source = lib.Build(str(self.path), "f"*64, build.dvd, None, "e"*64)
        record = self.root / (source.iso + ".intel.json")
        lib.setup_state._write(record, json.dumps(vars(source)).encode())
        with patch.dict(os.environ, OSWIZ_HANDOFF_SHA256="4"*64):
            with self.assertRaisesRegex(ValueError, "prepared"):
                lib.preview_command(self.root, self.key, **flags)
            with self.assertRaisesRegex(ValueError, "same combined"):
                lib.preview_command(self.root, self.key, handoff=True, on_demand=True, intel_recovery=source.iso)
            state = lib.preview_state(self.root, build, "d"*64)
            lib.setup_state._mkdir(state)
            lib.setup_state._write(state / "state.json", b"fixture")
            cmd = lib.preview_command(self.root, self.key, **flags)
            for key, pin in (("state", str(state)), ("install-sha256", self.key),
                             ("recovery-sha256", source.iso), ("intel-sha256", source.intel),
                             ("dvd-sha256", build.dvd), ("iso-sha256", "4"*64)):
                self.assertEqual(cmd[cmd.index("--" + key)+1], pin)
            self.assertNotIn("--boot-standalone", cmd)
            with patch.dict(os.environ, OSWIZ_INSTALLER_ONLY_SHA256=source.iso):
                self.assertIn("--boot-standalone", lib.preview_command(self.root, self.key, **flags))
            with patch.dict(os.environ, OSWIZ_INSTALLER_ONLY_SHA256=build.iso):
                self.assertNotIn("--boot-standalone", lib.preview_command(self.root, self.key, **flags))
            for extra in (dict(mac=True), dict(handoff=False, fast=True), dict(intel_recovery=self.key)):
                with self.assertRaises(ValueError):
                    lib.preview_command(self.root, self.key, **(flags | extra))
            different = lib.Build(str(self.path), source.iso, "1"*64, None, source.intel)
            with patch.object(lib, "read", side_effect=[build, different]), self.assertRaisesRegex(
                    ValueError, "same Tiny11"):
                lib.preview_command(self.root, self.key, **flags)

    def test_fast_cli_optional_mac_and_prepared_disk(self):
        self.register()
        argv = ["vm_library.py", "--library", str(self.root), "--preview-apps", self.key, "--fast"]
        state = self.root / ("Preview-" + self.key + "-" + "d"*64)
        ready = state.with_name("Ready-" + state.name)
        for folder in (state, ready):
            lib.setup_state._mkdir(folder)
            lib.setup_state._write(folder / "state.json", b"fixture")
        with patch.object(lib.subprocess, "call", return_value=0) as call, patch("sys.stderr"):
            for flags in (["--mac"], ["--on-demand", "--mac-console"],
                          ["--on-demand", "--preload"], ["--preload", "--prepare-warm"],
                          ["--on-demand", "--prepare-warm", "--mac"]):
                with patch.object(sys, "argv", argv + flags), self.assertRaises(SystemExit) as result:
                    lib.main()
                self.assertEqual(result.exception.code, 2)
            call.assert_not_called()
            for flags in ([], ["--warm"], ["--warm", "--mac"]):
                with patch.object(sys, "argv", argv + ["--preload"] + flags), self.assertRaises(SystemExit) as result:
                    lib.main()
                self.assertEqual(result.exception.code, 0)
                cmd = call.call_args.args[0]
                self.assertIn(str(ready if "--warm" in flags else state), cmd)
                self.assertIn("--preload", cmd)
                self.assertIn("--fast", cmd)
                self.assertNotIn("--on-demand", cmd)
                self.assertNotIn("--prepare", cmd)
                self.assertEqual("--mac-apps" in cmd, "--mac" in flags)
            for flags in ([], ["--mac"], ["--warm"], ["--warm", "--mac"], ["--prepare-warm"]):
                with patch.object(sys, "argv", argv + ["--on-demand"] + flags), self.assertRaises(SystemExit) as result:
                    lib.main()
                self.assertEqual(result.exception.code, 0)
                cmd = call.call_args.args[0]
                self.assertIn(str(ready if "--warm" in flags else state), cmd)
                self.assertIn("--fast", cmd)
                self.assertIn("--on-demand", cmd)
                self.assertEqual("--mac-apps" in cmd, "--mac" in flags)
                self.assertEqual("--inside-oswiz" in cmd, "--mac" in flags)
                self.assertEqual("--prepare-warm" in cmd, "--prepare-warm" in flags)

    def test_fast_picker_is_optional_and_preserves_mac_consent(self):
        self.register()
        tk = Mock()
        tk.ttk.Combobox.return_value.current.return_value = 0
        tk.BooleanVar.side_effect = lambda **kw: Mock(get=Mock(return_value=kw["value"]))
        with patch.dict(sys.modules, tkinter=tk), patch.object(lib.subprocess, "Popen") as launch, \
                patch.object(lib, "connect_mac") as connect, \
                patch.dict(os.environ, OSWIZ_FAST_PREVIEW="0", OSWIZ_ON_DEMAND="1"):
            lib.picker(Mock(), self.root)
            self.assertFalse(any("WSL2" in c.kwargs["text"] for c in tk.ttk.Checkbutton.call_args_list))
            os.environ["OSWIZ_FAST_PREVIEW"] = "1"
            lib.picker(Mock(), self.root)
            actions = {c.kwargs.get("text"): c.kwargs["command"] for c in tk.ttk.Button.call_args_list}
            variables = {c.kwargs["text"]: c.kwargs["variable"] for c in tk.ttk.Checkbutton.call_args_list}
            gpu = next(v for k, v in variables.items() if "WSL2 GPU" in k)
            buttons = next(v for k, v in variables.items() if "Mac button" in k)
            self.assertFalse(gpu.get())
            preview = actions["Preview Windows apps"]
            both = actions["Windows + Mac apps…"]
            desktop = actions["ShellWiz · Windows on demand"]
            launch.return_value.poll.return_value = launch.return_value.returncode = 0
            tk.messagebox.askyesno.return_value = False
            gpu.get.return_value = True
            both()
            connect.assert_not_called()
            launch.assert_not_called()
            self.assertEqual(tk.messagebox.askyesno.call_args.args[1], lib.ON_DEMAND_NOTICE)
            self.assertEqual(tk.messagebox.askyesno.call_args.kwargs["default"], "no")
            tk.messagebox.askyesno.return_value = True
            connect.return_value = None
            both()
            fast = dict(on_demand=True, fast=True)
            connect.assert_called_once_with(tk.Toplevel.return_value,
                lib.preview_command(self.root, self.key, mac=True, **fast), apps=True, buttons=False)
            launch.assert_not_called()
            preview()
            launch.assert_called_once_with(lib.preview_command(self.root, self.key, **fast))
            ready = self.root / ("Ready-Preview-" + self.key + "-" + "d"*64)
            lib.setup_state._mkdir(ready)
            lib.setup_state._write(ready / "state.json", b"fixture")
            tk.messagebox.askyesno.reset_mock()
            for action in (preview, desktop):
                action()
                launch.assert_called_with(lib.preview_command(self.root, self.key, warm=True, **fast))
            buttons.get.return_value = True
            both()
            connect.assert_called_with(tk.Toplevel.return_value,
                lib.preview_command(self.root, self.key, mac=True, warm=True, **fast), apps=True, buttons=True)
            buttons.set.assert_called_with(False)
            tk.messagebox.askyesno.assert_not_called()
            gpu.get.return_value = False
            preview()
            launch.assert_called_with(lib.preview_command(self.root, self.key))
            desktop()
            launch.assert_called_with(lib.preview_command(self.root, self.key, on_demand=True))
            tk.messagebox.showerror.assert_not_called()

    def test_auto_warm_only_uses_exact_private_ready_marker(self):
        self.register()
        options = dict(on_demand=True, fast=True, auto_warm=True)
        ready = self.root / ("Ready-Preview-" + self.key + "-" + "d"*64)
        for name in (f"Ready-Preview-{self.key}", f"Ready-Preview-{self.key}-" + "e"*64,
                     "Ready-Preview-" + "f"*64 + "-" + "d"*64):
            lib.setup_state._mkdir(self.root / name)
            lib.setup_state._write(self.root / name / "state.json", b"fixture")
        lib.setup_state._mkdir(ready)
        self.assertIn("--prepare", lib.preview_command(self.root, self.key, **options))
        marker = ready / "state.json"
        lib.setup_state._write(marker, b"fixture")
        with patch.object(lib.setup_state, "_private", side_effect=lambda path, directory: path != marker):
            with self.assertRaisesRegex(ValueError, "private"):
                lib.preview_command(self.root, self.key, **options)
        self.assertIn(str(ready), lib.preview_command(self.root, self.key, **options))

    def test_saved_disk_and_tools_do_not_require_installer(self):
        item = self.register()
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            lib.command(self.root, self.key)
        lib.setup_state._write(state / "state.json", b"fixture")
        self.path.unlink()
        for apps in (False, True):
            cmd = lib.command(self.root, self.key, apps=apps)
            self.assertNotIn(str(self.path), cmd)
            self.assertNotIn("--deploy-new", cmd)
            self.assertEqual(cmd[cmd.index("--install-sha256")+1], self.key)
            self.assertEqual(cmd[cmd.index("--iso-sha256")+1], "b"*64)
            self.assertEqual("--disk-only" in cmd, not apps)
            self.assertEqual("--resume" in cmd, not apps)
            self.assertEqual("--tools" in cmd, apps)
            self.assertEqual("--inside-oswiz" in cmd, apps)

    def test_external_mac_windows_are_independent_of_restore_media(self):
        item = self.register()
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        for kwargs, expected in ((dict(mac=True), "--mac-apps"), (dict(mac_console=True), "--mac-console")):
            cmd = lib.command(self.root, self.key, apps=True, **kwargs)
            self.assertNotIn("--temporary", cmd)
            self.assertEqual(lib.command(self.root, self.key, apps=True, temporary=True, **kwargs),
                             cmd + ["--temporary"])
            self.assertIn(expected, cmd)
            self.assertIn("--inside-oswiz", cmd)
            self.assertNotIn("--mac-feed", cmd)
        for options in (dict(mac=True), dict(temporary=True), dict(mac_console=True), dict(apps=True, mac=True, mac_console=True)):
            with self.assertRaises(ValueError):
                lib.command(self.root, self.key, **options)

    def test_mac_feeds_are_explicit_and_separate(self):
        item = self.register()
        path = self.root / (self.key+".json")
        payload = json.loads(path.read_bytes())
        payload["ipsw"] = "a"*64
        path.write_text(json.dumps(payload))
        self.assertNotIn("--mac-feed", lib.command(self.root, self.key))
        self.assertIn("--mac-feed", lib.command(self.root, self.key, mac=True))
        state = item.state(self.root)
        lib.setup_state._mkdir(state)
        lib.setup_state._write(state / "state.json", b"fixture")
        self.assertIn("--mac-apps", lib.command(self.root, self.key, apps=True, mac=True))

    def test_invalid_key_or_record_cannot_select_another_state(self):
        self.register()
        path = self.root / (self.key+".json")
        payload = json.loads(path.read_bytes())
        for key in ("../other", "", None, 1, "z"*64):
            with self.assertRaises(ValueError):
                lib.read(self.root, key)
        for change in (dict(iso="e"*64), dict(dvd="1"), dict(image="../new.iso"),
                       dict(extra_args="--override"), dict(state="other"), dict(image=None)):
            path.write_text(json.dumps({**payload, **change}))
            with self.assertRaises(ValueError):
                lib.command(self.root, self.key)
        path.write_text("x"*(lib.MAX_RECORD+1))
        with self.assertRaises(ValueError):
            lib.read(self.root, self.key)

    def test_bad_image_or_edition_never_registered(self):
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            lib.record_product(self.root, self.path, "0"*64)
        self.meta["windows"]["locale"] = "fr-FR"
        self.publish()
        with self.assertRaisesRegex(ValueError, "English Tiny11"):
            self.register()
        self.assertFalse(self.root.exists())
        with self.assertRaises(ValueError):
            lib.library(Path("relative"), create=True)

    def test_pins_are_trusted_kit_inputs(self):
        self.register()
        with patch.dict(os.environ, OSWIZ_HELPER_SHA256=""):
            with self.assertRaisesRegex(ValueError, "OSWIZ_HELPER_SHA256"):
                lib.command(self.root, self.key)
