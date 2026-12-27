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

# Private syscalls for the read-only DOS volume fixture.
.macro dos slot, number, argc
.org \slot
    push %rdi
    push %rsi
    mov %rcx, %rdi
    mov %edx, %esi
.if \argc > 1
    mov %rdx, %rsi
    mov %r8, %rdx
    mov %r9, %r10
.endif
.if \argc >= 5
    mov 56(%rsp), %r8
.endif
.if \argc == 7
    mov 64(%rsp), %r9
    cmpq $0, 72(%rsp)
    je 1f
    xor %r8d, %r8d
1:
.endif
    mov $\number, %eax
    syscall
    pop %rsi
    pop %rdi
    ret
.endm
dos 192, 0x7000, 4
dos 256, 0x7001, 7
dos 320, 0x7002, 5
dos 384, 0x7003, 1
