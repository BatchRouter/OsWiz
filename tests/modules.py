"""Exercise the actual bootloader, kernel and unmodified executable files."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps'))
import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'qemu', 'apps', 'reports'):
        parser.add_argument('--' + name, type=Path, required=name != 'reports')
    args = parser.parse_args()

    def boot(files, success):
        result = subprocess.run([
            args.qemu, '-no-user-config', '-nodefaults', '-no-reboot',
            '-display', 'none', '-serial', 'stdio', '-monitor', 'none',
            '-nic', 'none', '-m', '64', '-smp', '1', '-accel', 'tcg',
            '-cpu', 'Nehalem', '-device', 'isa-debug-exit,iobase=0xf4,iosize=4',
            '-kernel', args.kernel, '-initrd', ','.join(map(str, files)),
        ], stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
        if result.returncode != (33 if success else 35):
            raise RuntimeError((files, result.returncode, result.stdout, result.stderr))
        return result.stdout

    def reject(files, reason):
        output = boot(files, False)
        if b'MODULE_START' in output or not output.endswith(b'MODULE_REJECT ' + reason + b'\r\n'):
            raise RuntimeError(output)

    programs = [('Linux', 'linux.elf', check.prime_report),
                ('Windows', 'windows.exe', check.temperature_report),
                ('Mac', 'macos.macho', check.calendar_report)]
    with tempfile.TemporaryDirectory() as temp:
        bad = Path(temp) / 'bad'
        for kind, name, reference in programs:
            path = args.apps / name
            expected = ('\n'.join(reference()) + '\n').encode('ascii')
            prefix = (f'\r\nMODULE_START {kind} size={path.stat().st_size} ring=3\r\n'
                      f"APP_EXIT kind={kind} pid=6 result=0x100 bytes={len(expected)}\r\n"
                      f'MODULE_OUTPUT {len(expected)}\r\n').encode('ascii')
            output = boot([path], True)
            if not output.endswith(prefix + expected + b'\r\nMODULE_DONE 0x100\r\n'):
                raise RuntimeError(output)
            if args.reports:
                saved = args.reports / f'module-{kind.lower()}.txt'
                if saved.read_bytes() != expected:
                    raise RuntimeError(f'ShellWiz session report mismatch for {name}')
            bad.write_bytes(path.read_bytes()[:32])
            reject([bad], b'unsupported executable')
            print(f'{name} passed, {len(expected)} bytes, truncated file refused')
        bad.write_bytes(b'abc')
        reject([bad], b'invalid multiboot record')
        reject([args.apps / name for _, name, _ in programs], b'invalid multiboot record')
        bad.write_bytes(bytes(2 * 1024 * 1024 + 1))
        reject([bad], b'invalid multiboot record')
        print('Short, multiple and oversized modules refused')


if __name__ == '__main__':
    main()
