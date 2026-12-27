# Linux x86-64 read-only boot file contract, run in ring 3.
.section .rodata
path: .asciz "message.txt"
traversal: .asciz "../message.txt"
.text
.global _start
_start:
    sub $256,%rsp
    # No parent traversal, writes, or invalid paths.
    mov $2,%eax
    lea traversal(%rip),%rdi
    xor %esi,%esi
    syscall
    cmp $-2,%rax
    jne fail
    mov $2,%eax
    lea path(%rip),%rdi
    mov $1,%esi
    syscall
    cmp $-30,%rax
    jne fail
    mov $2,%eax
    mov $-1,%rdi
    xor %esi,%esi
    syscall
    cmp $-14,%rax
    jne fail
    # Open a valid name, then read into an RX page. The offset must not move.
    mov $257,%eax
    mov $-100,%rdi
    lea path(%rip),%rsi
    xor %edx,%edx
    syscall
    cmp $3,%rax
    jne fail
    mov %rax,%rdi
    xor %eax,%eax
    mov $5,%edx
    syscall
    cmp $-14,%rax
    jne fail
    # pread64 also leaves the ordinary read position alone.
    mov $17,%eax
    mov %rsp,%rsi
    mov $1,%edx
    mov $1,%r10d
    syscall
    cmp $1,%rax
    jne fail
    cmpb $'e',(%rsp)
    jne fail
    xor %eax,%eax
    mov $5,%edx
    syscall
    cmp $5,%rax
    jne fail
    cmpl $0x6c6c6548,(%rsp)
    jne fail
    cmpb $'o',4(%rsp)
    jne fail
    mov $5,%eax
    syscall
    test %rax,%rax
    jnz fail
    cmpq $21,48(%rsp)
    jne fail
    mov $8,%eax
    mov $-1,%rsi
    mov $2,%edx
    syscall
    cmp $20,%rax
    jne fail
    xor %eax,%eax
    mov %rsp,%rsi
    mov $32,%edx
    syscall
    cmp $1,%rax
    jne fail
    cmpb $10,(%rsp)
    jne fail
    xor %eax,%eax
    syscall
    test %rax,%rax
    jnz fail
    mov $3,%eax
    syscall
    test %rax,%rax
    jnz fail
    xor %eax,%eax
    syscall
    cmp $-9,%rax
    jne fail
    xor %edi,%edi
    jmp done
fail:
    mov $1,%edi
done:
    mov $60,%eax
    syscall
    ud2
