"""Exercise the actual bootloader, kernel and unmodified executable files."""
import argparse
import hashlib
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
    parser.add_argument('--busybox', type=Path, help='Alpine Linux v3.22 x86-64 busybox.static')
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
        assembly = Path(__file__).with_name('memory.S')
        obj = Path(temp) / 'memory.o'
        subprocess.run(['as', '--64', '-o', obj, assembly], check=True)
        subprocess.run(['ld', '-static', '-o', bad, obj], check=True)
        if b'MODULE_OUTPUT 0\r\n\r\nMODULE_DONE 0x100' not in boot([bad], True):
            raise RuntimeError('Unexpected bytes from invalid writev')
        print('Arena isolation, zeroing, permissions and invalid iovec passed')
        reject([str(bad) + ' a' * 16], b'invalid process stack')
        reject([str(bad) + ' ' + 'z' * 256], b'invalid multiboot record')
        bad.write_bytes(b'abc')
        reject([bad], b'invalid multiboot record')
        reject([args.apps / name for _, name, _ in programs], b'invalid multiboot record')
        bad.write_bytes(bytes(2 * 1024 * 1024 + 1))
        reject([bad], b'invalid multiboot record')
        print('Short, multiple and oversized modules refused')
        if args.busybox:
            # Only run the independently pinned binary as a Linux control.
            data = args.busybox.read_bytes()
            if hashlib.sha256(data).hexdigest() != '5493562116f854d59f948e56c16f747a57dd9c8f6382e02015dfb79b0f5f86a9':
                raise RuntimeError('Unexpected busybox-static build')
            app = Path(temp) / 'busybox'
            app.write_bytes(data)
            app.chmod(0o500)
            for cmd in ['cal 12 2026', 'cal 2 2028', 'factor 65535 2027', 'seq 5 5 50',
                        'seq 200', 'expr 124 + 55', 'printf %08d 1234']:
                expected = subprocess.check_output([app, *cmd.split()], cwd=temp, env={},
                                                   stdin=subprocess.DEVNULL, timeout=5)
                output = boot([str(app) + ' ' + cmd], True)
                prefix = f'MODULE_OUTPUT {len(expected)}\r\n'.encode()
                if not output.endswith(prefix + expected + b'\r\nMODULE_DONE 0x100\r\n'):
                    raise RuntimeError((cmd, output))
                if args.reports and cmd == 'factor 65535 2027':
                    if (args.reports / 'module-busybox.txt').read_bytes() != expected:
                        raise RuntimeError('BusyBox TermWiz report mismatch')
                print(f'BusyBox {cmd} matched Linux, {len(expected)} bytes')


if __name__ == '__main__':
    main()
