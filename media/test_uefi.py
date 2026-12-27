"""Only declare a desktop handoff if the monitor and real desktop both resume."""
import unittest
import boot


class DesktopProbeTests(unittest.TestCase):
    def test_require_exact_handoff(self):
        before = boot.MARKERS.index("KWL_MAPPED ShellWiz Desktop")
        lines = boot.MARKERS[:before] + boot.HANDOFF + boot.MARKERS[before:]
        boot.verify(lines, True)
        for marker in boot.HANDOFF:
            with self.subTest(marker=marker):
                with self.assertRaises(RuntimeError):
                    boot.verify([x for x in lines if x != marker], True)
        with self.assertRaises(RuntimeError):
            boot.verify(boot.MARKERS + boot.HANDOFF, True)
        with self.assertRaises(RuntimeError):
            boot.verify(lines + ["KW_OVMF_RESET"], True)
        with self.assertRaises(RuntimeError):
            boot.verify(lines[:-1], True)

    def test_no_external_preview_in_discovery_lab(self):
        with self.assertRaises(ValueError):
            boot.run(None, setup=(None, None), probe=True)
