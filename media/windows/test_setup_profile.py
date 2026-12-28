"""Synthetic VM answer images only. No installer, disk or hypervisor access."""
import struct
import unittest
from xml.etree import ElementTree as ET

if __package__:
    from . import setup_profile as profile
else:
    import setup_profile as profile


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.opts = dict(name="Zoë & Jo <guest>", locale="sv-SE", keyboard="de-DE",
                         timezone="W. Europe Standard Time", media_locale="en-US",
                         fresh_disposable=True)

    def xml(self, **changes):
        fat = profile.profile_volume(**{**self.opts, **changes})
        self.assertIsInstance(fat, bytes)
        self.assertEqual(len(fat), 1474560)
        self.assertEqual(fat[19 * 512 + 64:19 * 512 + 75], b"AUTOUN~1XML")
        start, length = struct.unpack_from("<HI", fat, 19 * 512 + 90)
        self.assertEqual(start, 2)
        root = ET.fromstring(fat[33 * 512:33 * 512 + length])
        for el in root.iter():
            self.assertTrue(el.tag.startswith("{" + profile.NS + "}"))
            el.tag = el.tag.split("}")[-1]
        return root

    def test_tiny11_single_edition_and_manual_oobe(self):
        root = self.xml(tiny11=True)
        self.assertEqual([x.get("pass") for x in root], ["windowsPE", "oobeSystem"])
        self.assertEqual(root.findtext(".//OSImage/Compact"), "true")
        self.assertEqual(root.findtext(".//DynamicUpdate/Enable"), "false")
        self.assertEqual(root.findtext(".//MetaData/Key"), "/IMAGE/INDEX")
        self.assertEqual(root.findtext(".//MetaData/Value"), "1")
        self.assertEqual(root.findtext(".//OSImage/WillShowUI"), "OnError")
        self.assertEqual(root.findtext(".//OOBE/HideOEMRegistrationScreen"), "true")
        self.assertEqual(root.findtext(".//WillWipeDisk"), "false")
        self.assertEqual([x.text for x in root.iter("DiskID")], ["0", "0"])
        self.assertEqual(root.findtext(".//InstallTo/PartitionID"), "4")
        for tag in ("UserAccounts", "AutoLogon", "Password", "ProductKey", "AcceptEula",
                    "HideOnlineAccountScreens", "HideEULAPage", "RunSynchronous", "FirstLogonCommands"):
            self.assertIsNone(root.find(".//" + tag))

    def test_separate_media_language_region_and_keyboard(self):
        root = self.xml(index=2)
        self.assertEqual(root.findtext(".//SetupUILanguage/UILanguage"), "en-US")
        for key, value in (("UILanguage", "en-US"), ("InputLocale", "de-DE"),
                           ("SystemLocale", "sv-SE"), ("UserLocale", "sv-SE")):
            self.assertEqual([e.text for e in root.findall(".//component/" + key)], [value, value])
        self.assertEqual(root.findtext(".//RegisteredOwner"), self.opts["name"])
        self.assertEqual(root.findtext(".//TimeZone"), self.opts["timezone"])
        self.assertEqual(root.findtext(".//MetaData/Value"), "2")
        for tag in ("Compact", "DynamicUpdate", "OOBE", "RunSynchronous"):
            self.assertIsNone(root.find(".//" + tag))
        self.assertIsNotNone(self.xml(slim=True).find(".//RunSynchronous"))

    def test_supported_choices(self):
        for locale in profile.LOCALES:
            profile.validate_profile(**{**self.opts, "locale": locale, "keyboard": locale})
        for zone in profile.TIMEZONES:
            profile.validate_profile(**{**self.opts, "timezone": zone})

    def test_invalid_profiles_do_not_create_answer(self):
        for overrides in (dict(name=""), dict(name=" guest"), dict(name="a\x00b"), dict(name="a" * 257),
                          dict(locale="xx-YY"), dict(keyboard="en-US;fr-FR"), dict(timezone="Europe/Paris"),
                          dict(fresh_disposable=False), dict(fresh_disposable=1), dict(media_locale="auto"),
                          dict(index=0), dict(index=True), dict(index=65536), dict(slim="no"),
                          dict(tiny11=1), dict(tiny11=True, slim=True), dict(tiny11=True, index=2)):
            with self.subTest(overrides), self.assertRaises(ValueError):
                profile.profile_volume(**{**self.opts, **overrides})
