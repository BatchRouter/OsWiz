.text
.global wincheck
wincheck:
    sub $40, %rsp
    mov $1, %ecx
    mov $2, %edx
    mov $3, %r8d
    mov $4, %r9d
    movq $7, 32(%rsp)
    call weighted
    add $40, %rsp
    ret
weighted:
    mov %rcx, 8(%rsp)
    imul $4, %r9d, %eax
    imul $3, %r8d, %r8d
    add %r8d, %eax
    lea (%rax,%rdx,2), %eax
    add 8(%rsp), %eax
    add 40(%rsp), %eax
    ret
