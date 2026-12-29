"""Synthetic optical mappings. The optional QEMU check never starts a guest."""
from contextlib import ExitStack
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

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

    def request(self, command, **args):
        if command == "qom-get":
            return self.qom[args["path"]][args["property"]]
        return self.responses[command]

    def prepared(self):
        import direct_desktop

        disk, tools, variables = [self.path.with_name(name) for name in
                                  ("state.raw", "tools.iso", "vars.fd")]
        for path, size in zip((disk, tools, variables), (8192, 65536, 540672)):
            path.write_bytes(bytes(size))
        # Supply only the size expected by app_views; launch tests use the real
        # tiny disk and change the expected size locally, without a sparse file.
        state = Mock(resumed=True, variables=variables)
        state.disk.stat.return_value.st_size = 64 << 30
        state.disk.absolute.return_value = disk
        return direct_desktop.app_views(state, tools, dvd=0)

    def app_graph(self, args):
        cd, nodes = self.graph()
        self.qom = {cd["qdev"]: {"type": "ide-cd"}}
        for i in range(3):
            config = json.loads(args[i * 4 + 1])
            serial = config["node-name"]
            name = config["file"]["filename"]
            size = Path(name).stat().st_size
            parent = f"/machine/peripheral-anon/device[{i}]"
            qdev = parent + "/virtio-backend"
            self.qom[parent] = {"type": "virtio-blk-pci", "addr": (11 + i) << 3}
            self.qom[qdev] = {"type": "virtio-blk-device", "serial": serial}
            child = {"node-name": f"file{i}", "file": name, "drv": "file", "ro": True,
                     "backing_file_depth": 0, "children": [],
                     "image": {"filename": name, "format": "file", "virtual-size": size}}
            raw = deepcopy(child)
            raw["node-name"] = serial
            raw["drv"] = raw["image"]["format"] = "raw"
            raw["children"] = [{"child": "file", "node-name": child["node-name"]}]
            nodes.extend((raw, child))
            self.responses["query-block"].append({"device": "", "qdev": qdev, "removable": False,
                                                  "inserted": deepcopy(raw)})
        return self.responses["query-block"], nodes

    def test_prepared_checks(self):
        args = self.prepared()
        self.app_graph(args)
        with self.assertRaises(ValueError):  # Production requires the full state.
            check_drive(self, self.path, 8192, self.runs, app_views=args)
        with patch("preview_drive.STATE_BYTES", 8192):
            check_drive(self, self.path, 8192, self.runs, app_views=args)
            with self.assertRaises(ValueError):
                check_drive(self, self.path, 8192, self.runs)
            for wrong in ([], args[:-1], tuple(args), args + args, args[:1] + [
                    args[1].replace('"raw"', '"raw", "offset": 512')] + args[2:],
                    args[:3] + [args[3].replace("0xb", "0xc")] + args[4:]):
                with self.assertRaises(ValueError):
                    check_drive(self, self.path, 8192, self.runs, app_views=wrong)
            for mutate in (
                    lambda d, n: d.pop(),
                    lambda d, n: d[-1].update(qdev=d[-2]["qdev"]),
                    lambda d, n: self.qom[d[-1]["qdev"]].update(serial="wrong"),
                    lambda d, n: self.qom[d[-1]["qdev"].rsplit("/", 1)[0]].update(addr=0),
                    lambda d, n: self.qom[d[0]["qdev"]].update(type="ide-hd"),
                    lambda d, n: d[-1]["inserted"].update(ro=False),
                    lambda d, n: n[-1].update(ro=False),
                    lambda d, n: n[-2].update(offset=512),
                    lambda d, n: n[-2].update(backing_file_depth=1),
                    lambda d, n: n[-3].update(file=str(self.a)),
                    lambda d, n: n[-4]["image"].update({"virtual-size": 4096}),
                    lambda d, n: n[-2]["children"][0].update(child="backing")):
                mutate(*self.app_graph(args))
                with self.subTest(line=mutate.__code__.co_firstlineno), self.assertRaises(ValueError):
                    check_drive(self, self.path, 8192, self.runs, app_views=args)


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
        self.paused(None)
        with patch("preview_drive.STATE_BYTES", 8192):
            self.paused(self.prepared())

    def paused(self, views):
        self.addCleanup(sys.path.__setitem__, slice(None), sys.path.copy())
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from integration.native_windows import Session
        from preview_locks import locked_file

        args = [os.environ["PREVIEW_TEST_QEMU"], "-nodefaults", "-no-user-config",
                "-machine", "q35", "-accel", "tcg", "-S", "-display", "none", "-nic", "none",
                "-monitor", "none", "-qmp", "stdio", "-drive",
                f"media=cdrom,format=vmdk,if=ide,index=2,readonly=on,file={self.path}"]
        with ExitStack() as stack:
            for path in (self.a, self.b, self.path):
                stack.enter_context(locked_file(path))
            if views:
                args.extend(views)
                for data in views[1::4]:
                    stack.enter_context(locked_file(Path(json.loads(data)["file"]["filename"])))
            vm = stack.enter_context(subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW))
            timer = threading.Timer(15, vm.kill)
            timer.start()
            try:
                self.assertIn("QMP", json.loads(vm.stdout.readline()))
                session = Session(vm, None)
                session.request("qmp_capabilities")
                check_drive(session, self.path, 8192, self.runs, app_views=views)
                session.request("quit")
                self.assertEqual(vm.wait(5), 0)
            finally:
                timer.cancel()
                if vm.poll() is None:
                    vm.kill()
