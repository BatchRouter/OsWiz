.text
.global _start
_start:
    mov (0x4000000), %rax
    ud2
