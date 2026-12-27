# SysV enter(vmcb_physical, registers). VMRUN handles RAX, RSP and RIP.
# The remaining integer registers survive in the supplied per-guest array.
# No host pointers remain in guest integer registers on entry.
.text
.global svm_enter
.type svm_enter,@function
svm_enter:
    push %rbx
    push %rbp
    push %r12
    push %r13
    push %r14
    push %r15
    push %rsi
    mov %rdi, %rax
    mov 0(%rsi), %rbx
    mov 8(%rsi), %rcx
    mov 16(%rsi), %rdx
    mov 24(%rsi), %rbp
    mov 32(%rsi), %rdi
    mov 40(%rsi), %r8
    mov 48(%rsi), %r9
    mov 56(%rsi), %r10
    mov 64(%rsi), %r11
    mov 72(%rsi), %r12
    mov 80(%rsi), %r13
    mov 88(%rsi), %r14
    mov 96(%rsi), %r15
    mov 104(%rsi), %rsi
    vmrun %rax
    pop %rax
    mov %rbx, 0(%rax)
    mov %rcx, 8(%rax)
    mov %rdx, 16(%rax)
    mov %rbp, 24(%rax)
    mov %rdi, 32(%rax)
    mov %r8, 40(%rax)
    mov %r9, 48(%rax)
    mov %r10, 56(%rax)
    mov %r11, 64(%rax)
    mov %r12, 72(%rax)
    mov %r13, 80(%rax)
    mov %r14, 88(%rax)
    mov %r15, 96(%rax)
    mov %rsi, 104(%rax)
    pop %r15
    pop %r14
    pop %r13
    pop %r12
    pop %rbp
    pop %rbx
    cld
    ret
.size svm_enter, .-svm_enter
