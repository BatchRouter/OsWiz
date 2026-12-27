# A ring-3 read from a supervisor-only page must fault.
.global _start
.text
_start:
    mov 0x100000, %eax
    mov $43, %edi
    mov $60, %eax
    syscall
    ud2
