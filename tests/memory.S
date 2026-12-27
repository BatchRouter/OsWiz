# Static Linux validation executable. Returns nonzero on any unexpected result.
.text
.global _start
_start:
    # Timer IRET must be able to reload both selectors after SYSRET.
    mov $39, %eax
    syscall
    mov %ss, %ax
    cmp $0x1b, %ax
    jne fail
    mov %cs, %ax
    cmp $0x23, %ax
    jne fail
    # Reserve one inaccessible page, then enable read/write access.
    mov $9, %eax
    xor %edi, %edi
    mov $4096, %esi
    xor %edx, %edx
    mov $0x22, %r10d
    mov $-1, %r8
    xor %r9d, %r9d
    syscall
    test %rax, %rax
    js fail
    mov %rax, %r12
    mov %rax, %rdi
    mov $10, %eax
    mov $3, %edx
    syscall
    test %rax, %rax
    jnz fail
    cmpq $0, (%r12)
    jne fail
    movq $42, (%r12)
    # This arena can never become executable.
    mov $10, %eax
    mov $7, %edx
    syscall
    test %rax, %rax
    jns fail
    cmpq $42, (%r12)
    jne fail
    # mprotect must reject the text, stack and crossing the arena boundary.
    mov $10, %eax
    mov $0x401000, %edi
    mov $3, %edx
    syscall
    test %rax, %rax
    jns fail
    mov $10, %eax
    mov $0x5ff000, %edi
    syscall
    test %rax, %rax
    jns fail
    mov $10, %eax
    mov $0x5ed000, %edi
    mov $8192, %esi
    syscall
    test %rax, %rax
    jns fail
    # Unmap and verify that the kernel can no longer read the bytes.
    mov $11, %eax
    mov %r12, %rdi
    mov $4096, %esi
    syscall
    test %rax, %rax
    jnz fail
    mov $1, %eax
    mov $1, %edi
    mov %r12, %rsi
    mov $8, %edx
    syscall
    cmp $-14, %rax
    jne fail
    # A new anonymous allocation must be zeroed on reuse.
    mov $9, %eax
    xor %edi, %edi
    mov $4096, %esi
    mov $3, %edx
    syscall
    cmp %r12, %rax
    jne fail
    cmpq $0, (%rax)
    jne fail
    # A partial invalid iovec must not appear in the report.
    movq $65, (%rax)
    pushq $1
    pushq $0
    pushq $1
    push %rax
    mov $20, %eax
    mov $1, %edi
    mov %rsp, %rsi
    mov $2, %edx
    syscall
    cmp $-14, %rax
    jne fail
    xor %edi, %edi
    jmp done
fail:
    mov $1, %edi
done:
    mov $231, %eax
    syscall
    ud2
.section .note.GNU-stack,"",@progbits
