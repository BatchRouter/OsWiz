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

    def test_disc_must_be_verified_before_resuming(self):
        before = boot.MARKERS.index("KWL_MAPPED ShellWiz Desktop")
        resume = boot.HANDOFF[-1]
        event = "KW_OPTICAL_OK catalog=22 lba=536 bytes=123 crc32=12345678"
        def trace(items):
            return boot.MARKERS[:before] + boot.HANDOFF[:-1] + items + boot.MARKERS[before:]
        success = trace([event, resume])
        boot.verify(success, True, event)
        with self.assertRaises(RuntimeError):
            boot.verify(success, True)
        for items in ([resume], [event, event, resume], [resume, event],
                      [event[:-1] + "9", resume], ["KW_OPTICAL_REJECT", resume]):
            with self.assertRaises(RuntimeError):
                boot.verify(trace(items), True, event)
