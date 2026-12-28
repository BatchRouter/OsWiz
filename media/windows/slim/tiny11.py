"""Admit a local regular Tiny11 Builder 0.2.0 DVD only with its matching job report."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat

if __package__:
    from . import preflight
else:
    import preflight

# ntdevlabs/tiny11builder winui-v0.2.0. SHA-256 of the sorted ForMode(Tiny11)
# option IDs joined by ASCII spaces and the normalized UnattendBuilder.Create
# result for x64, compact on, prefer local account off. No Microsoft files here.
OPTIONS = "11d780c32daf1988c286eee1f6965300a52eeb0b290770a6d6b2a2d6476cc836"
ANSWER = "eca360c8c2c25a7b1451724ece3dbb1e8cad4dcbf05741e048a98fdaa3ce55d9"


def report_info(report, size):
    if (not isinstance(report, dict) or report.get("SchemaVersion") != 1
            or not isinstance(report.get("Warnings", []), list)):
        raise ValueError("Expected Tiny11 Builder report.json schema 1")
    digest = report.get("Sha256")
    image = report.get("Image")
    options = report.get("SelectedOptions")
    if (not isinstance(digest, str) or not re.fullmatch("[0-9a-fA-F]{64}", digest)
            or report.get("OutputBytes") != size or size <= 0 or size % 2048):
        raise ValueError("Tiny11 output size or digest missing or incorrect")
    if (report.get("Flavor") != "Regular" or report.get("ExpertActions") != []
            or report.get("LegacyInstallerEnabled") is not False
            or report.get("ShrinkBootImage") is not False
            or report.get("Compression") != "Recovery"
            or not isinstance(options, list)
            or not all(isinstance(s, str) and re.fullmatch("[a-z0-9-]+", s) for s in options)
            or hashlib.sha256(" ".join(sorted(options)).encode()).hexdigest() != OPTIONS):
        raise ValueError("Expected the regular Tiny11 preset with Recovery compression")
    if (not isinstance(image, dict) or image.get("Architecture") != "x64"
            or image.get("Installation") != "Client" or not isinstance(image.get("Name"), str)
            or not re.fullmatch(r"10\.0\.\d+(?:\.\d+)?", str(image.get("Version")))):
        raise ValueError("Expected Windows 11 x64 client metadata")
    return digest.lower(), image


def verify(iso, report_path):
    # A report is local consistency evidence, never authority to open a path
    # from JSON or proof the disc came from a trusted source.
    info = report_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 16 << 20:
        raise ValueError("Expected a regular local Tiny11 job report")
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    digest, image = report_info(report, iso.lstat().st_size)
    try:
        from pycdlib.pycdlibexception import PyCdlibException
    except ImportError as exc:
        raise ValueError("Install pycdlib in this Python environment first") from exc
    try:
        result = preflight.inspect(iso, digest, 1, root_answer_sha256=ANSWER)
    except (PyCdlibException, preflight.ET.ParseError) as exc:
        raise ValueError("Unsupported Tiny11 optical layout or image metadata") from exc
    # DISM can return DISPLAYNAME instead of NAME (e.g. LTSC 2024 Eval).
    # Bind this alternate spelling to the same edition ID on both sides.
    edition_id = result.get("edition_id")
    match = result["edition"] == image["Name"]
    if edition_id and image.get("Edition"):
        match = (edition_id == image["Edition"] and
                 (match or (image["Name"] and image["Name"] == result.get("display_name"))))
    if (result["image_count"] != 1 or result["install_file"].casefold() != "/sources/install.esd"
            or not match or image.get("Index", 1) != 1
            or result["build"] != int(image["Version"].split(".")[2])):
        raise ValueError("Tiny11 report and single exported Windows image disagree")
    return {**result, "profile": "tiny11", "bytes": report["OutputBytes"],
            "warnings": report.get("Warnings", [])}


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--iso", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    opts = parser.parse_args()
    try:
        result = verify(opts.iso, opts.report)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
