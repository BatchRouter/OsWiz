# The lab enters with an aligned, empty stack. Reserve shadow space and
# invoke the same Win64 function used as the Windows control's entry point.
.text
.global _start
_start:
    sub $32, %rsp
    call wincheck
    add $32, %rsp
    mov %eax, %edi
    mov $60, %eax
    syscall
    ud2
