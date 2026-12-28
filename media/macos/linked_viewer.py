"""Connect one approved Mac offer to a VM without coupling their lifetimes."""
import os
import stat
import subprocess
import sys
import threading


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def forward(child, session, output, transfer):
    """The one-use ID travels over stdin. Only validated records reach the guest."""
    try:
        if not stat.S_ISFIFO(os.fstat(output).st_mode):
            raise ValueError("Expected the VM's private pipe")
        if os.name == "nt":
            import msvcrt
            msvcrt.setmode(output, os.O_BINARY)
        child.stdin.write(session.encode("ascii") + b"\n")
        child.stdin.close()
        transfer(child.stdout, output)
        if child.wait(timeout=10):
            raise ConnectionError("SSH or the Mac helper reported a failed session.")
    finally:
        stop(child)


def start(argv, sender, session, transfer):
    """The caller validates the session, SSH alias and requested transport first."""
    ssh = subprocess.Popen(sender, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        vm = subprocess.Popen(argv, stdin=subprocess.PIPE)
    except BaseException:
        with ssh:
            stop(ssh)
        raise

    def pump():
        # Loss of the optional feed must never terminate a writable Windows guest.
        try:
            with vm.stdin, ssh:
                forward(ssh, session, vm.stdin.fileno(), transfer)
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError) as error:
            if vm.poll() is None:
                print("Mac feed ended:", error, file=sys.stderr, flush=True)

    def reap():
        vm.wait()
        stop(ssh)

    threading.Thread(target=pump, name="Mac display feed").start()
    threading.Thread(target=reap, name="Close Mac feed with OsWiz").start()
    return vm
