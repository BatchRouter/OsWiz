# Synthetic x86-64 Darwin BSD calls. This is a raw test, not a Mach-O app.
.global _start
.text
_start:
    mov %cs, %ax
    and $3, %eax
    cmp $3, %eax
    jne fail
    mov $0x02000014, %eax
    stc
    syscall
    jc fail
    test %eax, %eax
    jle fail
    mov $0x0200ffff, %eax
    clc
    syscall
    jnc fail
    cmp $78, %rax
    jne fail
    mov $0x02000004, %eax
    mov $1, %edi
    lea message(%rip), %rsi
    mov $length, %edx
    syscall
    jc fail
    cmp $length, %rax
    jne fail
    xor %edi, %edi
    jmp done
fail:
    mov $42, %edi
done:
    mov $0x02000001, %eax
    syscall
    ud2
message: .ascii "DARWIN_ABI_OK ring=3 getpid write ENOSYS carry\n"
.set length, . - message
