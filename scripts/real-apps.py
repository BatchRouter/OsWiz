#!/usr/bin/env python3
"""Stage pinned upstream Linux x86-64 Wiz files in a private, uninstalled guest tree."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from zipfile import ZipFile

ORG = 'BatchRouter'
# Release tag, resolved commit, asset, SHA-256, checksum manifest and its SHA-256.
RELEASES = {
    "ApiWiz": ("v0.3.0", "2f81b920aa0aa16807d6798e7cf350718b692e3e",
        "apiwiz-linux-x64.deb", "7c56e313405000aee9a7634e4f740f753a731ba41d2d7e1ea073b774bcaf7aa1",
        "SHA256SUMS", "bc231a4f1a9494da23fe5f1821d89dfef31b72715819cfaac2f5e410015f7df7"),
    "BenchWiz": ("v0.4.0", "7108b33ed01c96795566048cddf36c6799ece025",
        "benchwiz-linux-x64.deb", "55296e8d663450c902f489f0f89cf5938ac6b887c5b2d8208f44b2542e8fdafe",
        "SHA256SUMS", "f1106edbb2206fb7000226ec474a001820760e1a47de1112ae02415fb30e3ad5"),
    "CopyWiz": ("v0.5.6", "6c5fd0e009225467cb56a3e86e26a4fb376ffe0b",
        "copywiz-linux-x64.deb", "31b0010401f665a3c4a7fa3fc847bc370901915f07bb8c0c6f64205237f1a071",
        "SHA256SUMS", "23442b643f69c36ae6a4f020f5938480c6e9af468f7d0fa79eb7f4fa29f04051"),
    "DesignWiz": ("v0.7.0", "9b9924658da808278ec98ea620219468a9ae75f4",
        "DesignWiz-gallery-0.7.0.zip", "e1de46a630e01c969c26ebfd6c1b60595ab047626f4be8bed060157b781df93b",
        "SHA256SUMS", "9c14ebdb3a7c316aece134a234881cf9478edbf645b0960691b5cd2e6d12d9eb"),
    "DiskWiz": ("v0.2.0", "6a6692dda8203e5d243b3ac5e11447ce33ed6e40",
        "diskwiz-0.2.0-x86_64-unknown-linux-gnu.tar.gz", "a8637fa0cca157a641989340d1e0ef7b2a9bb22fcd958a9ced6c34854fbce09e",
        "SHA256SUMS", "98228b0870b85201fff39fbfaf69e76ee5fe8c19c260f09fe6086707eacc517f"),
    "DocWiz": ("v0.2.1", "50f77d07b9fc61e8c3bbd49bcebce76ca150fabd",
        "docwiz-v0.2.1.zip", "7b9bc20e707ba638b38a3acf31ed466c1e771f25b496b71115bfb4e5de055fd1",
        "SHA256SUMS", "9d694c016cb53dd2a5df7fa290df16360c3e1fad1e55e84a4b62c943b8a479bc"),
    "ExeWiz": ("v0.5.4", "0a52781da5cf9117393efa2b180d92c860a8dda3",
        "ExeWiz-0.5.4-linux-x64.deb", "ca7c83d20076eeb344cf7a00e4a840c46ba5d165ae32e992a8dd016840888138",
        "SHA256SUMS", "7465a9c48761dbdea5855ac28b211ae0b16827a6d35f24457d1714c8675f4ebc"),
    "GrepWiz": ("v0.3.0", "eb5e504bcdc9e3038780292941c2cbfc080005f9",
        "grepwiz-linux-x64.deb", "c52e207defb8db4aa50179454ba01ede57d6dac447ddfc1d7c10ab7e4fc8c1e1",
        "SHA256SUMS", "32bb8bc5e7be0de9fd9c5c6b007a8544067eb3e5de81885eb218594d16e27dfa"),
    "HashWiz": ("v0.3.0", "1cbe5f515566af383e6fedd6754e772f3cfd8bed",
        "hashwiz-linux-x64.deb", "f2987dcdcbc413986e4c919ad05de6152bea2cb5205dd6c058fae363ae5b5bd4",
        "SHA256SUMS", "1434d119d5e11046468df4c456c2237e7465c363ea1568ce9726a5b1361c244c"),
    "McpWiz": ("v0.5.0", "0236d3042c9afa8996da4474aeffedc196640011",
        "mcpwiz-linux-x64.deb", "fb837b35a2b8114f5e4e213db8d1468f8a22c020b13c530da53085d589c02339",
        "SHA256SUMS", "be0297567e34687381d9b1cf7a9019a8829a30547ccf152b61267fc664a4de90"),
    "SearchWiz": ("v0.4.8", "5f940bee05a652354806d538140dabaaebc48edb",
        "searchwiz-linux-x64.deb", "65caafa4d97db9a34e438a43baabaa127c74ef153b03b2e57f2cbaf3c95ef60a",
        "SHA256SUMS", "5b68bb60d22d0e73d8eb9dd8d24ee89009b7805a1271087db09a5e76d023902c"),
    "SortWiz": ("v0.1.0", "de56d73f58c7e75befe29a152e5ddbe9a524ddd9",
        "sortwiz-linux-x64.deb", "8e658db4ffe4bd1c023b70833f0060c2e1d9d0caab90a3243cc14ab171402417",
        "SHA256SUMS", "08d0c1b64c004a5a9246b7d3b32f798b64dbf700bae17bcb16ec4b7fbf0697a1"),
    "SpaceWiz": ("v0.7.0", "e704c72bcaa7527bc8a8a53b0e2236e28470d1da",
        "spacewiz-linux-x64.deb", "2d5d751465e60fbcff759ba58267ec5ff0ff501f27fe4627dfba5806e88e9370",
        "SHA256SUMS.txt", "5f0e0924d31c3fa9a5250a0abad922bab728f2a6fd898d6b5dc90d4782407bcd"),
    "StartWiz": ("v0.2.19", "aad1c610a801770d24f326c3fe51b01f2f369645",
        "startwiz-linux-x64.AppImage", "c2783bbb7cfc90928923c5c4904711cdfabf036a49d4452653faff4f95e08119",
        "SHA256SUMS", "481756da570b534ed5d4ef46948a7d30807839fce3e90ca42ebe11200435278c"),
    "StoreWiz": ("v0.1.0", "f32e1420d4b2f67be5a2305897117611e146ea4f",
        "storewiz-linux-x64.deb", "f9e881ec46d2fed96ef67f5692da4fcf9757bf0c362eb883ee17a4cc897cfeb8",
        "SHA256SUMS", "c0d91222c4b01e990a3550fb47a1b53e99fe544d2fa26d977cd2518822d3190a"),
    "TaskWiz": ("v0.3.0", "4ab6ae306fc081774c145ce2aa4d9d54ad8b5ba0",
        "taskwiz-linux-x64.deb", "3bc7d0811b41a40c2f0cce0dba1ae595746dda5fceb707eab0c6d400339f4bce",
        "SHA256SUMS", "053674d30dd481545e9646fe4856575c941852056a16b9b840cdaad458642a99"),
    "TermWiz": ("v0.1.1", "4ca47abf0e8a97c4abcf01837185451b9611cf22",
        "termwiz-linux-x64.tar.gz", "6bda090279e8dbb7bd2a12dbe5bb50c88368d3e70fe1218a3998a483ac23af1b",
        "SHA256SUMS", "0cd37fa1194f56eba151091df10674d55e47330333a9b76f01ee797e5298ce8e"),
    "WatchWiz": ("v0.3.0", "7e84a9f79d6ebff300f9ce7d6f1f69fcb5ddea1b",
        "watchwiz-linux-x64.deb", "a7d106fbb4d8e2685dd8863cb3c75d8bfd5582961dafa6a22848df0c34a9ee22",
        "SHA256SUMS", "9f9fd5d6c1371dd0444d85f153def0ef1c26f9620122c5c5ee66cdf79e2f8ec6"),
    "ZipWiz": ("v0.3.12", "a47af7602d38da75e1a52ed1faf72217deb72dfa",
        "zipwiz-linux-x64.deb", "b94cfa98b1aa19ef33f87889524e13d86855657db69ebac7aefd38baf10bee15",
        "SHA256SUMS", "4ebf4910233ce4e0f903b2250de07fe51ce224db36ab3b5e30eb76e52e7945d1"),
}
# GitHub source archives pinned independently for unreleased binaries and missing icons.
SOURCES = {
    "FileWiz": ("df6776f67ea54b67d71fe6551a5d3d351fc6060a",
        "a7f0b368d4aab0dc3cb6ddd0b8987cbaaf149dd3d826f0212259191909a86590"),
    "KeyWiz": ("25b943f3905a1272e9d7da30b2797a85df059ee4",
        "65f7b67a9c5007564862d4a370df670eb66c8f858cff9ea7f7d71fceb7cb1f8b"),
    "BootWiz": ("eaee7fa44a6bc97d76201e578a6c6ed38d900c21",
        "26a1117abbfc278952af8f8ef73ee276716d26fd769700b78565252490506910"),
    "LoginWiz": ("00f88732f8ab80422033a1ea065d16d0e51324d9",
        "06998b270b148ae3fceca9f7bb4208b37cd6729d63cb5bf7d3cabb5bdd83f85f"),
    "TermWiz": ("4ca47abf0e8a97c4abcf01837185451b9611cf22",
        "c29f46ddb5cf0124e8516978935e84906e4100299ea040bda2105b4169b26847"),
    "CopyWiz": ("6c5fd0e009225467cb56a3e86e26a4fb376ffe0b",
        "8da50f9535f5de7270523fd8f67a343af14f884f245e4fd688bb9b3c28bbda1d"),
    "DiskWiz": ("6a6692dda8203e5d243b3ac5e11447ce33ed6e40",
        "3d099d879d011ad577490e8fe32f37a16534953b88d369ece697d09d14f7cb83"),
}


# Programs added from Cargo.lock builds. The lock and greeter are inert files
# here; no authentication policy, init script or login service is activated.
PROGRAMS = {
    "FileWiz": ["filewiz"],
    "KeyWiz": ["keywiz"],
    "BootWiz": ["bootwiz"],
    "LoginWiz": ["wiz-lock", "wiz-greeter"],
}
# Freedesktop metadata only where the published archive omits a launcher.
EXTRA = {
    "CopyWiz": ("copywiz-desktop", "crates/copywiz-desktop/assets/copywiz-64.png"),
    "TermWiz": ("termwiz", "assets/termwiz.svg"),
    "BootWiz": ("bootwiz", "assets/bootwiz.svg"),
    "KeyWiz": ("keywiz", "assets/keywiz.svg"),
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def asset(file, url, sha, download):
    if file.is_symlink() or file.parent.is_symlink():
        raise ValueError(f"Unexpected link for {file.name}")
    if not file.exists():
        if not download:
            raise SystemExit(f"Missing {file.name}. Use --download to populate the cache.")
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=file.parent) as temp:
            payload = Path(temp) / "download"
            with urllib.request.urlopen(url, timeout=90) as response, payload.open("wb") as target:
                shutil.copyfileobj(response, target)
            if digest(payload) != sha:
                raise ValueError(f"{file.name} differs from reviewed release")
            payload.replace(file)
    if digest(file) != sha:
        raise ValueError(f"Bad digest for {file.name}")
    return file


def verify_release(root, name, download):
    tag, _, filename, sha, sums, sum_sha = RELEASES[name]
    folder = root / "cache" / f"{name}-{tag}"
    upstream = f"https://github.com/{ORG}/{name}/releases/download/{tag}"
    manifest = asset(folder / sums, f"{upstream}/{sums}", sum_sha, download)
    if not any(row.split() in ([sha, filename], [sha, "*" + filename])
               for row in manifest.read_text().splitlines()):
        raise ValueError(f"{name} checksum list disagrees with the pinned asset")
    return asset(folder / filename, f"{upstream}/{filename}", sha, download)


def source(root, name, download, revision=None):
    rev, sha = revision or SOURCES[name]
    archive = asset(root / "cache" / f"{name}-{rev}.tar.gz",
                    f"https://codeload.github.com/{ORG}/{name}/tar.gz/{rev}", sha, download)
    dest = root / ("updates" if revision else "src") / name
    # Always extract fresh to avoid accidentally building edited files.
    with tarfile.open(archive, "r:gz") as src:
        for entry in src:
            if not entry.isdir() and not entry.isfile():
                raise ValueError(f"Unexpected member {entry.name}")
            if entry.isfile():
                rel = Path(entry.name).relative_to(f"{name}-{rev}")
                copy(src.extractfile(entry), dest / rel, bool(entry.mode & 0o111))
    return dest


def copy(stream, path, executable=False):
    if ".." in path.parts or path.is_symlink() or path.parent.resolve() != path.parent:
        raise ValueError(f"Invalid staged file {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with stream, path.open("xb") as target:
        shutil.copyfileobj(stream, target)
    path.chmod(0o755 if executable else 0o644)


def install(source, dest):
    copy(source.open("rb"), dest, source.stat().st_mode & 0o111)


def unpack_deb(file, root):
    # Read only data.tar. Never invoke a maintainer script or install a package.
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", file], stdout=subprocess.PIPE) as deb:
        with tarfile.open(fileobj=deb.stdout, mode="r|") as archive:
            for entry in archive:
                if entry.isdir():
                    continue
                path = Path(entry.name)
                if path.parts[:1] != ("usr",) or ".." in path.parts:
                    raise ValueError(f"Unexpected Debian package member {entry.name}")
                if path.suffix in (".a", ".h"):
                    continue
                dest = root / path
                if entry.isfile():
                    copy(archive.extractfile(entry), dest, bool(entry.mode & 0o111))
                elif entry.issym() and not Path(entry.linkname).is_absolute():
                    target = (dest.parent / entry.linkname).resolve(strict=True)
                    if not target.is_relative_to(root / "usr") or not target.is_file():
                        raise ValueError(f"Invalid package link {entry.name}")
                    dest.symlink_to(entry.linkname)
                else:
                    raise ValueError(f"Unsupported member {entry.name}")
        deb.stdout.read()
        if deb.wait() != 0:
            raise RuntimeError(f"Cannot extract {file.name}")


def unpack_tar(file, usr, name):
    with tarfile.open(file, "r:gz") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            path = Path(entry.name)
            if path.is_absolute() or ".." in path.parts or not entry.isfile():
                raise ValueError(f"Unexpected member {entry.name}")
            if entry.name in ("diskwiz", "dwz", "termwiz"):
                dest = usr / "bin" / path
            elif path.suffix == ".desktop":
                dest = usr / "share/applications" / path
            else:
                dest = usr / "share/doc" / name.lower() / path
            copy(archive.extractfile(entry), dest, dest.parent == usr / "bin")


def unpack_setup(file, usr):
    # Use the SquashFS tools directly. The AppImage runtime, setup actions,
    # and bundled fallback system libraries never run during staging.
    offset = file.read_bytes().rindex(b"hsqs")
    with tempfile.TemporaryDirectory(dir=usr.parent) as tmp:
        app = Path(tmp) / "app"
        subprocess.run(["unsquashfs", "-quiet", "-no-progress", "-processors", "2",
                        "-offset", str(offset), "-dest", app, file], check=True)
        for file in app.rglob("*"):
            if file.is_symlink() or not file.is_file():
                continue
            rel = file.relative_to(app)
            if file.name in ("startwiz", "startwiz-setup"):
                install(file, usr / "bin" / file.name)
            elif file.suffix == ".desktop":
                install(file, usr / "share/applications" / file.name)
            elif file.suffix == ".png":
                install(file, usr / "share/pixmaps" / file.name)
            elif rel.parts[:2] == ("usr", "bin"):
                install(file, usr / "share/doc/startwiz" / rel.relative_to("usr/bin"))


def unpack_site(file, usr, name):
    with ZipFile(file) as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            rel = Path(item.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Invalid site file {rel}")
            copy(archive.open(item), usr / "share/doc" / name.lower() / rel)


def launcher(usr, src, name):
    command, icon = EXTRA[name]
    ident = name.lower()
    install(src / icon, usr / "share/pixmaps" / (ident + Path(icon).suffix))
    entry = usr / f"share/applications/{ident}.desktop"
    entry.write_text(f"[Desktop Entry]\nType=Application\nName={name}\nExec={command}\n"
                     f"Icon={ident}\nTerminal=false\nCategories=Utility;\n")


def stage_release(root, files, inputs, dev=None):
    usr = root / "usr"
    (usr / "share/applications").mkdir(parents=True)
    for name, file in files.items():
        if file.suffix == ".deb":
            unpack_deb(file, root)
        elif file.suffix == ".zip":
            unpack_site(file, usr, name)
        elif file.suffix == ".AppImage":
            unpack_setup(file, usr)
        else:
            unpack_tar(file, usr, name)
        if name in EXTRA and name in inputs:
            launcher(usr, inputs[name], name)
        if name == "DiskWiz":
            install(inputs[name] / "docs/assets/diskwiz.svg", usr / "share/pixmaps/diskwiz.svg")
            desktop = next((usr / "share/applications").glob("*diskwiz.desktop"))
            desktop.write_text(desktop.read_text().replace(
                "Exec=diskwiz\n", "Exec=diskwiz\nIcon=diskwiz\n"
            ))
        version = f"dev run {dev[name]['run']}" if dev and name in dev else RELEASES[name][0]
        print(f"Staged {name} {version}", flush=True)


def target_dir(root):
    return Path(os.environ.get("WIZ_CARGO_TARGET", root / "target")).resolve()


def stage_source(root, name, src):
    usr = root / "usr"
    for binary in PROGRAMS[name]:
        install(target_dir(root) / "debug" / binary, usr / "bin" / binary)
    for notice in ("LICENSE", "NOTICE", "README.md", "Cargo.lock"):
        install(src / notice, usr / "share/doc" / name.lower() / notice)
    if name in EXTRA:
        launcher(usr, src, name)
    elif name == "FileWiz":
        for entry in ("filewiz.desktop", "filewiz-view.desktop"):
            install(src / "packaging/linux" / entry, usr / "share/applications" / entry)
        install(src / "assets/filewiz.svg", usr / "share/pixmaps/filewiz.svg")
    print(f"Staged {name} {SOURCES[name][0][:12]}", flush=True)


def inventory(root, dev=None):
    usr = root / "usr"
    desktop = usr / "share/applications"
    wanted = RELEASES.keys() - {"DesignWiz", "DocWiz"}
    found = set()
    for name, executables in PROGRAMS.items():
        if (root / "src" / name).exists() or (dev and name in dev):
            for binary in executables:
                if not (usr / "bin" / binary).is_file():
                    raise ValueError(f"Missing build output {binary}")
            if name != "LoginWiz":
                wanted.add(name)
    # Validate direct commands and artwork before writing the manifest.
    for file in sorted(desktop.glob("*.desktop")):
        fields = dict(line.split("=", 1) for line in file.read_text().splitlines() if "=" in line)
        icon = fields.get("Icon")
        if not icon or not any(p.is_file() for folder in ("icons", "pixmaps")
                               for p in (usr / "share" / folder).rglob(icon + ".*")):
            raise ValueError(f"{file.name} lacks an icon")
        exe = Path(fields["Exec"].split()[0])
        target = root / exe.relative_to("/") if exe.is_absolute() else usr / "bin" / exe
        if not target.is_file() or not target.stat().st_mode & 0o111:
            raise ValueError(f"{file.name} cannot launch {exe}")
        with target.open("rb") as f:
            elf = f.read(20)
        if elf[:6] != b"\x7fELF\x02\x01" or elf[18:20] != b"\x3e\x00":
            raise ValueError(f"{exe} needs an x86-64 ELF")
        found.add(fields["Name"])
        print(f"{fields['Name']:<14} {fields['Exec']}")
    if not wanted <= found:
        raise ValueError(f"Missing launchers for {sorted(wanted - found)}")
    for page in ("docwiz/site/index.html", "designwiz/index.html"):
        if not (usr / "share/doc" / page).is_file():
            raise ValueError(f"Missing upstream website {page}")
    index = usr / "share/doc/oswiz-suite"
    index.mkdir(parents=True, exist_ok=True)
    records = []
    for name, (tag, rev, filename, sha, _, _) in RELEASES.items():
        if dev and name in dev:
            row = dev[name]
            tag, rev, filename, sha = f"dev-{row['run']}", row["sha"], row["deb"], row["digest"]
        records.append(f"{name}\t{tag}\t{rev}\t{filename}\t{sha}")
    for name in sorted((dev or {}).keys() - RELEASES.keys()):
        row = dev[name]
        records.append(f"{name}\tdev-{row['run']}\t{row['sha']}\t{row['deb']}\t{row['digest']}")
    records += [f"{name}\tsource\t{rev}\t{name}-{rev}.tar.gz\t{sha}"
                for name, (rev, sha) in SOURCES.items()
                if (root / "src" / name).is_dir()]
    if dev:
        for name, (rev, sha) in DEV_SOURCE.items():
            records.append(f"{name}\tdev-source\t{rev}\t{name}-{rev}.tar.gz\t{sha}")
        records.append(f"ExeWiz\tdev-{EXE['run']}\t{EXE['sha']}\t{EXE['file']}\t{EXE['digest']}")
    (index / "sources.tsv").write_text("Project\tRevision\tCommit\tArtifact\tSHA256\n"
                                       + "\n".join(records) + "\n")
    with (index / "SHA256SUMS").open("w") as out:
        for path in sorted(usr.rglob("*")):
            if path.is_file() and path != index / "SHA256SUMS":
                print(digest(path), " " + str(path.relative_to(root)), file=out)


def build(root, name, src, offline, binaries=None):
    env = dict(os.environ, CARGO_TARGET_DIR=str(target_dir(root)), CARGO_BUILD_JOBS="3",
               CARGO_PROFILE_DEV_DEBUG="0", CARGO_PROFILE_DEV_INCREMENTAL="false",
               CARGO_PROFILE_DEV_STRIP="symbols")
    if name == "LoginWiz":
        # A local linker search directory also works with runtime-only .so.0 packages.
        link = root / "link"
        link.mkdir(exist_ok=True)
        for lib in ("libpam", "libxkbcommon"):
            filename = lib + ".so.0"
            location = subprocess.check_output(["cc", "-print-file-name=" + filename],
                                               text=True).strip()
            if not Path(location).is_absolute() or not Path(location).is_file():
                raise RuntimeError(f"Missing linker library {filename}")
            dest = link / (lib + ".so")
            if not dest.exists():
                dest.symlink_to(Path(location).resolve())
        env["LIBRARY_PATH"] = str(link)
        # On the reference WSL host the xkbcommon development metadata
        # was unpacked into a private directory. Normal pkg-config paths work too.
        if os.environ.get("WIZ_XKB_PKG_CONFIG"):
            env["PKG_CONFIG_PATH"] = os.environ["WIZ_XKB_PKG_CONFIG"]
    args = ["cargo", "build", "--locked", "--jobs", "3"]
    if offline:
        args.append("--offline")
    for binary in binaries or PROGRAMS[name]:
        args.extend(["--bin", binary])
    subprocess.run(args, cwd=src, env=env, check=True)


def development_package(root, folder, name, pin, download):
    """Verify both the upstream Actions archive and the inner package."""
    archive = folder / name / "art.zip"
    if not archive.is_file() and download:
        archive.parent.mkdir(parents=True, exist_ok=True)
        url = f"repos/{ORG}/{name}/actions/artifacts/{pin['artifact']}/zip"
        with tempfile.NamedTemporaryFile(dir=archive.parent, delete=False) as tmp:
            try:
                subprocess.run(["gh", "api", url], check=True, stdout=tmp)
                tmp.close()
                if digest(Path(tmp.name)) != pin["archive_sha256"]:
                    raise ValueError(f"{name} download digest mismatch")
                Path(tmp.name).replace(archive)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
    if digest(archive) != pin["archive_sha256"]:
        raise ValueError(f"{name} Actions archive digest mismatch")
    file = root / (name + (".tar.gz" if "file" in pin else ".deb"))
    with ZipFile(archive) as z:
        copy(z.open(pin.get("file") or pin["deb"]), file)
    if digest(file) != pin["digest"]:
        raise ValueError(f"{name} package digest mismatch")
    return file


DEV_SOURCE = {
    "StartWiz": ("d630e7680bd1a440325404b215a4e1733ca77b62",
        "d52450f5dfc76d17397bed01a5abfb7689fbb5834ae20619217595438e2c7c6a"),
    "DiskWiz": ("d839cc48066c8c38e0076405107115b2b46a886e",
        "fbf34135b30c620847bccee15d73f4e8e895cedbc89744c1c6852dcf063a05b7"),
}
EXE = dict(sha="619c6f6aa6d267d695544a79821accb81a48a611", run=52106465661,
           artifact=17975780379, file="ExeWiz-0.5.4-linux-x64.tar.gz",
           archive_sha256="03dd67e4c117a565e4c61a703b151f593349192c0f1a06bbcba5a04bbb97b80a",
           digest="e2538a711ce9aade8a06a6cfbc97efaee5c5038f2cd9d6345f53781f387bea1f")


def updated_tools(root, cache, download):
    """Keep package launchers but replace their programs with reviewed development builds."""
    usr = root / "usr"
    for name, pin in DEV_SOURCE.items():
        src = source(root, name, download, pin)
        jobs = ([("terminal", "startwiz"), ("desktop", "startwiz-setup")]
                if name == "StartWiz" else [(".", "diskwiz-desktop"), (".", "dwz")])
        notices = usr / "share/doc" / name.lower() / "dev"
        for folder, binary in jobs:
            build(root, name, src / folder, not download, [binary])
            dest = usr / "bin" / ("diskwiz" if binary == "diskwiz-desktop" else binary)
            if dest.is_symlink() or not dest.is_file():
                raise ValueError(f"Expected regular executable {dest.name}")
            dest.unlink()
            install(target_dir(root) / "debug" / binary, dest)
            install(src / folder / "Cargo.lock", notices / (binary + ".lock"))
        for item in ("LICENSE", "NOTICE", "README.md"):
            if (src / item).is_file():
                install(src / item, notices / item)

    package = development_package(root, cache, "ExeWiz", EXE, download)
    with tarfile.open(package, "r:gz") as archive:
        for member in archive:
            if not member.isfile() or Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                raise ValueError("Unexpected ExeWiz archive entry")
            executable = member.name in ("ExeWiz", "ewiz")
            if executable:
                dest = usr / "lib/exewiz" / member.name
                dest.unlink()
            else:
                dest = usr / "share/doc/exewiz/dev" / member.name
            copy(archive.extractfile(member), dest, executable)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="new, private staging directory")
    parser.add_argument("--download", action="store_true",
                        help="allow GitHub package, source and locked Cargo dependency downloads")
    parser.add_argument("--only-releases", action="store_true",
                        help="stage package assets without compiling the extra programs")
    parser.add_argument("--dev-packages", type=Path,
                        help="use pinned CI archives in this cache for selected Linux packages")
    args = parser.parse_args()
    root = args.out.resolve()
    if os.geteuid() == 0:
        parser.error("use an ordinary user and a new private staging directory")
    if root.exists() and any(p.name != "cache" for p in root.iterdir()):
        parser.error("--out must be new or contain only a verified download cache")
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    if (root / "cache").is_symlink():
        parser.error("use a regular cache directory")
    dev = {}
    if args.dev_packages:
        if args.only_releases:
            parser.error("--only-releases cannot be combined with --dev-packages")
        dev = json.loads(Path(__file__).with_name("wiz-dev.json").read_text())
        if not dev.keys() <= RELEASES.keys() | {"FileWiz", "KeyWiz"}:
            raise ValueError("Unrecognized development project")

    def package(name):
        if name in dev:
            return development_package(root, args.dev_packages, name, dev[name], args.download)
        return verify_release(root, name, args.download)

    with ThreadPoolExecutor(4) as workers:
        projects = [*RELEASES, *sorted(dev.keys() - RELEASES.keys())]
        packages = dict(zip(projects, workers.map(package, projects)))
    selected = SOURCES.keys() - PROGRAMS.keys() if args.only_releases else SOURCES.keys() - (dev.keys() & PROGRAMS.keys())
    # The TermWiz DEB includes its own launcher and artwork. Only the
    # release tarball needs the additional assets from the source archive.
    if "TermWiz" in dev:
        selected.discard("TermWiz")
    inputs = {name: source(root, name, args.download) for name in sorted(selected)}
    stage_release(root, packages, inputs, dev)
    if not args.only_releases:
        for name in PROGRAMS:
            if name in dev:
                continue
            build(root, name, inputs[name], not args.download)
            stage_source(root, name, inputs[name])
    if dev:
        updated_tools(root, args.dev_packages, args.download)
    inventory(root, dev)


if __name__ == "__main__":
    main()
