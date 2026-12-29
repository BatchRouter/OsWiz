"""Check the entitlements actually signed into the two Mac executables."""
from pathlib import Path
import plistlib
import subprocess
import sys
import unittest
from unittest.mock import patch


VIRTUALIZATION = "com.apple.security.virtualization"


def verify_claims(raw, *, host):
    claims = plistlib.loads(raw) if raw else {}
    if host:
        if not isinstance(claims, dict) or set(claims) != {VIRTUALIZATION} or claims[VIRTUALIZATION] is not True:
            raise ValueError("Host must claim exactly the virtualization entitlement")
    elif claims != {}:
        raise ValueError("Guest address helper must be unentitled")


def check_build(directory):
    for binary, host in [("oswiz-mac", True), ("oswiz-guest-ip", False)]:
        result = subprocess.run(
            # Modern codesign prints a human-readable DER summary by default.
            ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", str(directory / binary)],
            check=True, stdout=subprocess.PIPE, timeout=30)
        verify_claims(result.stdout, host=host)


class SignatureTests(unittest.TestCase):
    def test_requests_a_plist_from_both_signatures(self):
        signed = plistlib.dumps({VIRTUALIZATION: True})
        with patch.object(subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout=signed),
                subprocess.CompletedProcess([], 0, stdout=b"")]) as run:
            check_build(Path("bin"))
        self.assertEqual(len(run.call_args_list), 2)
        for call, name in zip(run.call_args_list, ("oswiz-mac", "oswiz-guest-ip")):
            self.assertIn("--xml", call.args[0])
            self.assertEqual(Path(call.args[0][-1]).name, name)
            self.assertTrue(call.kwargs["check"])

    def test_only_the_host_has_a_single_boolean_claim(self):
        signed = plistlib.dumps({VIRTUALIZATION: True})
        verify_claims(signed, host=True)
        with self.assertRaises(ValueError):
            verify_claims(signed, host=False)
        for empty in [b"", plistlib.dumps({})]:
            verify_claims(empty, host=False)
            with self.assertRaises(ValueError):
                verify_claims(empty, host=True)

    def test_unexpected_and_malformed_claims(self):
        for obj in [{VIRTUALIZATION: 1}, {VIRTUALIZATION: "true"}, {VIRTUALIZATION: False},
                    {VIRTUALIZATION: True, "extra": False}, []]:
            for host in (True, False):
                with self.assertRaises(ValueError):
                    verify_claims(plistlib.dumps(obj), host=host)
        for host in (True, False):
            with self.assertRaises(plistlib.InvalidFileException):
                verify_claims(b"invalid", host=host)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--built":
        check_build(Path(sys.argv[2]))
        print("Signed host and guest helper entitlements verified.")
    else:
        unittest.main()
