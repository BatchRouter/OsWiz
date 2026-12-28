# Linux x86-64 boot protocol. The new identity map covers the entire
# first GiB, including code, stack, boot parameters and decompressor.
.section .text
.code64
.global handoff
handoff:
    cli
    cld
    lea direct_pdpt(%rip), %rax
    or $3, %rax
    mov %rax, direct_pml4(%rip)
    lea direct_pd(%rip), %rax
    or $3, %rax
    mov %rax, direct_pdpt(%rip)
    lea direct_pd(%rip), %rdx
    mov $0x83, %eax
    mov $512, %ecx
1:
    mov %rax, (%rdx)
    add $0x200000, %eax
    add $8, %rdx
    loop 1b
    lea direct_pml4(%rip), %rax
    mov %rax, %cr3
    lgdt direct_ptr(%rip)
    mov $0x18, %eax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %ss
    # rsi holds boot_params. The far return loads __BOOT_CS.
    pushq $0x10
    pushq %rdi
    xor %ebx, %ebx
    xor %ebp, %ebp
    xor %edi, %edi
    lretq

.section .rodata
.balign 8
direct_gdt:
    .quad 0, 0, 0x00af9a000000ffff, 0x00cf92000000ffff
direct_ptr:
    .word 31
    .quad direct_gdt

.section .bss
.balign 4096
direct_pml4: .skip 4096
direct_pdpt: .skip 4096
direct_pd: .skip 4096
