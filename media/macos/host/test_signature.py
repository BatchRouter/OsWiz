"""Check the entitlements actually signed into the two Mac executables."""
from pathlib import Path
import plistlib
import subprocess
import sys
import unittest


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
            ["/usr/bin/codesign", "-d", "--entitlements", "-", str(directory / binary)],
            check=True, stdout=subprocess.PIPE, timeout=30)
        verify_claims(result.stdout, host=host)
    print("Signed host and guest helper entitlements verified.")


class SignatureTests(unittest.TestCase):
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
    else:
        unittest.main()
