# Same statically linked ELF runs on Linux and KernelWiz.
.global _start
.text
_start:
    mov %cs, %ax
    and $3, %eax
    cmp $3, %eax
    jne fail
    mov $39, %eax
    syscall
    test %eax, %eax
    jle fail
    mov $0x1ffff, %eax
    syscall
    cmp $-38, %rax
    jne fail
    mov $1, %eax
    mov $1, %edi
    lea message(%rip), %rsi
    mov $length, %edx
    syscall
    cmp $length, %rax
    jne fail
    xor %edi, %edi
    jmp done
fail:
    mov $41, %edi
done:
    mov $60, %eax
    syscall
    ud2
message: .ascii "LINUX_ELF_OK ring=3 getpid write ENOSYS\n"
.set length, . - message
