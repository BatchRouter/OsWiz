"""Generate a private answer USB in memory for a newly created VM with an empty disk only."""
import re
from xml.etree import ElementTree as ET

if __package__:
    from .prepare import answer, volume
else:
    from prepare import answer, volume


LOCALES = ("en-US", "en-GB", "sv-SE", "nb-NO", "da-DK", "fi-FI", "de-DE", "fr-FR")
TIMEZONES = ("UTC", "W. Europe Standard Time", "GMT Standard Time", "Romance Standard Time",
             "FLE Standard Time", "Eastern Standard Time", "Pacific Standard Time")
NS = "urn:schemas-microsoft-com:unattend"


def validate_profile(*, name, locale, timezone, keyboard, media_locale, fresh_blank_vm,
                     tiny11=False, index=1, slim=False):
    """Check user choices and the pinned image settings before creating VM state."""
    if fresh_blank_vm is not True:
        raise ValueError("Setup profiles require a fresh Windows VM with a blank disk")
    if (not isinstance(name, str) or not name or not name.isprintable() or name.strip() != name
            or len(name.encode("utf-16le")) > 512):
        raise ValueError("Enter a printable Windows owner name of at most 256 UTF-16 units")
    if locale not in LOCALES or keyboard not in LOCALES or timezone not in TIMEZONES:
        raise ValueError("Unsupported Windows region, keyboard or time zone")
    if not isinstance(media_locale, str) or not re.fullmatch("[a-z]{2}-[A-Z]{2}", media_locale):
        raise ValueError("Use the selected image's default Windows language")
    if type(index) is not int or not 1 <= index <= 65535 or type(tiny11) is not bool or type(slim) is not bool:
        raise ValueError("Invalid Windows image settings")
    if tiny11 and (index != 1 or slim):
        raise ValueError("Tiny11 requires its single exported image and no second app cleanup")


def profile_volume(*, name, locale, timezone, keyboard, media_locale, fresh_blank_vm,
                   tiny11=False, index=1, slim=False):
    """Return answer.img bytes. The caller must enforce VM isolation and a new blank disk.

    Supply index, media_locale, tiny11 and slim from the checked installation media.
    Name is RegisteredOwner only. Account creation and credentials stay in OOBE.
    """
    validate_profile(name=name, locale=locale, timezone=timezone, keyboard=keyboard,
                     media_locale=media_locale, fresh_blank_vm=fresh_blank_vm,
                     tiny11=tiny11, index=index, slim=slim)
    # Keep the existing non-wiping VM partition layout and edition selection.
    root = ET.fromstring(answer(index, media_locale, slim))
    ET.register_namespace("", NS)
    ns = "{" + NS + "}"
    pe = root.find(f"{ns}settings[@pass='windowsPE']")
    intl = pe.find(f"{ns}component[@name='Microsoft-Windows-International-Core-WinPE']")
    setup = pe.find(f"{ns}component[@name='Microsoft-Windows-Setup']")
    intl.find(ns + "InputLocale").text = keyboard
    intl.find(ns + "SystemLocale").text = locale
    intl.find(ns + "UserLocale").text = locale
    oobe = ET.SubElement(root, ns + "settings", {"pass": "oobeSystem"})
    region = ET.SubElement(oobe, ns + "component", dict(intl.attrib, name="Microsoft-Windows-International-Core"))
    for field in ("InputLocale", "SystemLocale", "UILanguage", "UserLocale"):
        ET.SubElement(region, ns + field).text = intl.findtext(ns + field)
    shell = ET.SubElement(oobe, ns + "component", dict(setup.attrib, name="Microsoft-Windows-Shell-Setup"))
    ET.SubElement(shell, ns + "RegisteredOwner").text = name
    ET.SubElement(shell, ns + "TimeZone").text = timezone
    if tiny11:
        # The writable USB takes priority over the DVD. Preserve the reviewed
        # regular Builder preset, including its interactive account screens.
        image = setup.find(f"{ns}ImageInstall/{ns}OSImage")
        ET.SubElement(image, ns + "Compact").text = "true"
        update = ET.SubElement(setup, ns + "DynamicUpdate")
        ET.SubElement(update, ns + "Enable").text = "false"
        screens = ET.SubElement(shell, ns + "OOBE")
        ET.SubElement(screens, ns + "HideOEMRegistrationScreen").text = "true"
    ET.indent(root)
    return bytes(volume(ET.tostring(root, encoding="utf-8", xml_declaration=True)))
