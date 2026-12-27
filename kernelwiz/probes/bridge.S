# Small Windows console API for the user-mode service page.
# Each slot is 64 bytes. RCX/RDX/R8/R9 follow the Microsoft x64 ABI.
.text
.global _start
_start:
    # GetStdHandle(STD_OUTPUT_HANDLE)
    xor %eax, %eax
    cmp $-11, %ecx
    sete %al
    ret
.org 64
    # WriteFile. Preserve nonvolatile RDI and RSI across the call.
    push %rdi
    push %rsi
    mov %rcx, %rdi
    mov %rdx, %rsi
    mov %r8d, %edx
    mov $1, %eax
    syscall
    test %r9, %r9
    je status
    mov %eax, (%r9)
status:
    not %eax
    shr $31, %eax
    pop %rsi
    pop %rdi
    ret
.org 128
    # ExitProcess
    mov %ecx, %edi
    mov $60, %eax
    syscall
    ud2
