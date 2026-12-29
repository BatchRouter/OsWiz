"""Synthetic optical mappings. The optional QEMU check never starts a guest."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from preview_drive import check_drive, descriptor


class OpticalDrive(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.a = root / "input one.bin"
        self.b = root / "input two.bin"
        self.a.write_bytes(b"a" * 2048 + b"x" * 2048 + b"b" * 2048)
        self.b.write_bytes(b"c" * 4096)
        self.runs = [(self.a, 4096, 2048), (self.b, 0, 4096), (self.a, 0, 2048)]
        self.path = root / "layout.vmdk"
        self.path.write_bytes(descriptor(iter(self.runs)))

    def test_order_and_sector_units(self):
        lines = self.path.read_text("ascii").splitlines()
        self.assertEqual([line for line in lines if line.startswith("RW ")], [
            f'RW 4 FLAT "{self.a.as_posix()}" 8',
            f'RW 8 FLAT "{self.b.as_posix()}" 0',
            f'RW 4 FLAT "{self.a.as_posix()}" 0'])

    def test_split_without_allocating_large_file(self):
        with patch("preview_drive._file_size", return_value=(1 << 30) + 4096):
            data = descriptor([(self.a, 2048, (1 << 30) + 2048)]).decode()
        self.assertIn(f'RW 2097152 FLAT "{self.a.as_posix()}" 4\n'
                      f'RW 4 FLAT "{self.a.as_posix()}" 2097156\n', data)

    def test_reject_invalid_runs(self):
        for runs in ([], [(self.a, 0, 0)], [(self.a, -2048, 2048)], [(self.a, 0, -2048)],
                     [(self.a, 512, 2048)], [(self.a, 0, 512)], [(self.a, 0, 8192)],
                     [(self.a, 4096, 4096)], [(self.a, False, 2048)], [(self.a, 0, 2048.0)]):
            with self.subTest(runs=runs), self.assertRaises(ValueError):
                descriptor(runs)

    def test_reject_unsafe_names(self):
        for path in (Path("relative"), Path("https://example.invalid"), Path("//host/share/disc"),
                     self.a.parent, self.a.parent / ".." / self.a.parent.name / self.a.name,
                     *(self.a.with_name(item) for item in
                       ('a"', 'a\n', 'a:stream', 'é', 'a,ro=off', 'NUL.iso'))):
            with self.subTest(path=path), self.assertRaises(ValueError):
                descriptor([(path, 0, 2048)])

    def graph(self):
        def node(name, path, driver, size):
            return {"node-name": name, "file": str(path), "drv": driver, "ro": True,
                    "backing_file_depth": 0, "children": [],
                    "image": {"filename": str(path), "format": driver, "virtual-size": size}}

        root = node("dvd", self.path, "vmdk", 8192)
        extents = [{"format": "FLAT", "filename": p.as_posix(), "virtual-size": n}
                   for p, _, n in self.runs]
        root["image"]["format-specific"] = {
            "type": "vmdk", "data": {"create-type": "twoGbMaxExtentFlat",
                                      "parent-cid": 0xffffffff, "extents": extents}}
        nodes = [root]
        for i, path in enumerate([self.path, self.a, self.b, self.a]):
            child = "file" if i == 0 else f"extents.{i - 1}"
            root["children"].insert(0, {"child": child, "node-name": str(i)})
            nodes.append(node(str(i), path, "file", (path.stat().st_size + 511) // 512 * 512))
        cd = {"device": "ide2-cd0", "qdev": "/machine/test", "tray_open": False,
              "removable": True, "inserted": deepcopy(root)}
        self.responses = {"query-status": {"status": "prelaunch", "running": False},
                          "query-block": [cd, {"device": "floppy0", "removable": True}],
                          "query-named-block-nodes": nodes}
        return cd, nodes

    def request(self, command):
        return self.responses[command]

    def test_check_drive(self):
        self.graph()
        check_drive(self, self.path, 8192, iter(self.runs))
        with self.assertRaises(ValueError):
            check_drive(self, self.path, 4096, self.runs)
        self.path.write_bytes(self.path.read_bytes().replace(b'" 8\n', b'" 4\n'))
        with self.assertRaises(ValueError):
            check_drive(self, self.path, 8192, self.runs)

    def test_reject_unexpected_storage(self):
        for mutate in (
                lambda cd, nodes: self.responses["query-status"].update(running=True),
                lambda cd, nodes: self.responses["query-block"].append(cd),
                lambda cd, nodes: self.responses["query-block"].append({"device": "disk"}),
                lambda cd, nodes: cd.update(tray_open=True),
                lambda cd, nodes: cd.update(device="ide0-hd0"),
                lambda cd, nodes: cd["inserted"].update(ro=False),
                lambda cd, nodes: nodes[0].update(ro=False),
                lambda cd, nodes: nodes[-1].update(ro=False),
                lambda cd, nodes: nodes[1].update(backing_file_depth=1),
                lambda cd, nodes: nodes[2].update(file=str(self.b)),
                lambda cd, nodes: nodes[0]["children"][0].update(child="unexpected"),
                lambda cd, nodes: nodes.append(dict(nodes[-1], **{"node-name": "extra"})),
                lambda cd, nodes: nodes.pop()):
            mutate(*self.graph())
            with self.subTest(line=mutate.__code__.co_firstlineno), self.assertRaises(ValueError):
                check_drive(self, self.path, 8192, self.runs)

    @unittest.skipUnless(os.name == "nt" and os.getenv("PREVIEW_TEST_QEMU"), "opt-in Windows QEMU")
    def test_paused_q35(self):
        self.addCleanup(sys.path.__setitem__, slice(None), sys.path.copy())
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from integration.native_windows import Session
        from preview_locks import locked_file

        args = [os.environ["PREVIEW_TEST_QEMU"], "-nodefaults", "-no-user-config",
                "-machine", "q35", "-accel", "tcg", "-S", "-display", "none", "-nic", "none",
                "-monitor", "none", "-qmp", "stdio", "-drive",
                f"media=cdrom,format=vmdk,if=ide,index=2,readonly=on,file={self.path}"]
        with locked_file(self.a), locked_file(self.b), locked_file(self.path), \
                subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 creationflags=subprocess.CREATE_NO_WINDOW) as vm:
            timer = threading.Timer(15, vm.kill)
            timer.start()
            try:
                self.assertIn("QMP", json.loads(vm.stdout.readline()))
                session = Session(vm, None)
                session.request("qmp_capabilities")
                check_drive(session, self.path, 8192, self.runs)
                session.request("quit")
                self.assertEqual(vm.wait(5), 0)
            finally:
                timer.cancel()
                if vm.poll() is None:
                    vm.kill()
