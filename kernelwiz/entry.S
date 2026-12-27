# QEMU's Multiboot v1 loader reads the flat binary, with BSS zero-filled.
.section .boot,"ax"
.code32
.balign 4
header:
.long 0x1badb002, 0x10003, -(0x1badb002 + 0x10003)
.long header, header, 0, memory_end, boot32

.global boot32
boot32:
    cli
    cld
    cmp $0x2badb002, %eax
    jne stop32
    lgdt gdt_ptr
    mov $pdpt, %eax
    or $7, %eax
    mov %eax, pml4
    mov $pd, %eax
    or $7, %eax
    mov %eax, pdpt
    # Supervisor-only 2 MiB identity mapping for the kernel.
    movl $0x83, pd
    mov $pt, %eax
    or $7, %eax
    mov %eax, pd+16
    # A user RX page, a gap, then a user RW/NX page.
    mov $user_page, %eax
    or $5, %eax
    mov %eax, pt
    mov $user_stack, %eax
    or $7, %eax
    mov %eax, pt+16
    movl $0x80000000, pt+20
    mov %cr4, %eax
    or $0x20, %eax
    mov %eax, %cr4
    mov $pml4, %eax
    mov %eax, %cr3
    mov $0xc0000080, %ecx
    rdmsr
    or $0x901, %eax   # long mode, NX and SYSCALL
    wrmsr
    mov %cr0, %eax
    or $0x80010001, %eax
    mov %eax, %cr0
    ljmp $8, $long_mode
stop32:
    hlt
    jmp stop32

.code64
long_mode:
    mov $16, %eax
    mov %ax, %ds
    mov %ax, %es
    mov %ax, %ss
    lea stack_top(%rip), %rsp
    # TSS.RSP0 supplies the kernel stack for the ring-3 fault test.
    lea tss(%rip), %rax
    mov %ax, gdt_tss+2(%rip)
    shr $16, %rax
    mov %al, gdt_tss+4(%rip)
    mov %ah, gdt_tss+7(%rip)
    movw $104, tss+102(%rip)
    mov $40, %eax
    ltr %ax
    lea page_fault(%rip), %rax
    mov %ax, gate14(%rip)
    movw $8, gate14+2(%rip)
    movb $0x8e, gate14+5(%rip)
    shr $16, %rax
    mov %ax, gate14+6(%rip)
    lea timer_tick(%rip), %rax
    mov %ax, gate32(%rip)
    movw $8, gate32+2(%rip)
    movb $0x8e, gate32+5(%rip)
    shr $16, %rax
    mov %ax, gate32+6(%rip)
    lidt idt_ptr(%rip)
    mov $0xc0000081, %ecx   # STAR
    mov $0x00100008, %edx
    xor %eax, %eax
    wrmsr
    inc %ecx                # LSTAR
    xor %edx, %edx
    lea syscall_entry(%rip), %rax
    wrmsr
    mov $0xc0000084, %ecx   # clear TF, IF, DF and AC on entry
    mov $0x40700, %eax
    wrmsr
    call kmain
    ud2

# One CPU, one synchronous user probe. Save the kernel continuation in RSP0.
.global enter_user
enter_user:
    push %rbx
    push %rbp
    push %r12
    push %r13
    push %r14
    push %r15
    sub $8, %rsp
    mov %rsp, tss+4(%rip)
    pushq $0x1b
    pushq $0x403000
    pushq $2
    pushq $0x23
    pushq $0x400000
    xor %eax, %eax
    xor %ebx, %ebx
    xor %ecx, %ecx
    xor %edx, %edx
    xor %edi, %edi
    xor %esi, %esi
    xor %ebp, %ebp
    xor %r8d, %r8d
    xor %r9d, %r9d
    xor %r10d, %r10d
    xor %r11d, %r11d
    xor %r12d, %r12d
    xor %r13d, %r13d
    xor %r14d, %r14d
    xor %r15d, %r15d
    iretq

syscall_entry:
    mov %rsp, saved_user_sp(%rip)
    mov tss+4(%rip), %rsp
    push saved_user_sp(%rip)
    push %rbx
    push %rbp
    push %r15
    push %r14
    push %r13
    push %r12
    push %r10
    push %r9
    push %r8
    push %r11
    push %rcx
    push %rdx
    push %rsi
    push %rdi
    push %rax
    mov %rsp, %rdi
    call dispatch
    test %rax, %rax
    jnz leave_user
    pop %rax
    pop %rdi
    pop %rsi
    pop %rdx
    pop %rcx
    pop %r11
    pop %r8
    pop %r9
    pop %r10
    pop %r12
    pop %r13
    pop %r14
    pop %r15
    pop %rbp
    pop %rbx
    pop %rsp
    sysretq

timer_tick:
    push %rax
    mov $0x20, %al
    out %al, $0x20
    pop %rax
    iretq

page_fault:
    cld
    # Accept only a user read of the precise supervisor page in the probe.
    cmpq $0x23, 16(%rsp)
    jne bad_fault
    cmpq $5, (%rsp)
    jne bad_fault
    mov %cr2, %rax
    cmp $0x100000, %rax
    jne bad_fault
    mov $0x200, %eax
leave_user:
    mov tss+4(%rip), %rsp
    add $8, %rsp
    pop %r15
    pop %r14
    pop %r13
    pop %r12
    pop %rbp
    pop %rbx
    ret
bad_fault:
    mov $0x11, %eax
    out %eax, $0xf4
    cli
    hlt
    jmp bad_fault

.section .data
.balign 8
gdt:
    .quad 0, 0x00af9a000000ffff, 0x00cf92000000ffff
    .quad 0x00cff2000000ffff, 0x00affa000000ffff
gdt_tss:
    .quad 0x0000890000000067, 0
gdt_ptr:
    .word gdt_ptr - gdt - 1
    .long gdt
idt_ptr:
    .word 4095
    .quad idt

.section .bss
.balign 4096
pml4: .skip 4096
pdpt: .skip 4096
pd: .skip 4096
pt: .skip 4096
idt: .skip 14*16
gate14: .skip 16
.skip (32-15)*16
gate32: .skip 16
.skip (256-33)*16
.global user_page, user_stack
user_page: .skip 4096
user_stack: .skip 4096
tss: .skip 104
saved_user_sp: .skip 8
.balign 16
.skip 65536
stack_top:
