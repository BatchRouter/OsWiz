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
    # Supervisor-only 2 MiB pages for the first 64 MiB. The user area
    # at 4 MiB overrides the corresponding huge page with a sparse table.
    xor %ecx, %ecx
    mov $0x83, %eax
map_ram:
    mov %eax, pd(,%ecx,8)
    add $0x200000, %eax
    inc %ecx
    cmp $32, %ecx
    jne map_ram
    # Reserve supervisor aliases for the dynamic image backing store.
    # Only a loader reporting sufficient RAM can activate this range.
    # 64..96 MiB can hold the tail of a large boot archive. A built-in
    # desktop replaces those aliases only when no external module exists.
    mov $32, %ecx
    mov $0x04000083, %eax
map_dynamic_ram:
    mov %eax, pd(,%ecx,8)
    movl $0x80000000, pd+4(,%ecx,8)
    add $0x200000, %eax
    inc %ecx
    cmp ${pie_start}, %ecx
    jne map_dynamic_ram
    # Supervisor-only NX window at 2..4 GiB over physical 0..2 GiB.
    # Secondary process slots are accessible through this window only after
    # verifying the boot loader supplied enough RAM. No user bit in PDPT.
    mov $process_pd, %eax
    or $3, %eax
    mov %eax, pdpt+16
    add $4096, %eax
    mov %eax, pdpt+24
    xor %ecx, %ecx
    mov $0x83, %eax
map_process_ram:
    mov %eax, process_pd(,%ecx,8)
    movl $0x80000000, process_pd+4(,%ecx,8)
    add $0x200000, %eax
    inc %ecx
    cmp $1024, %ecx
    jne map_process_ram
    # A supervisor-only aperture at 1 GiB for the VGA PCI BAR.
    mov $video_pd, %eax
    or $3, %eax
    mov %eax, pdpt+8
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
    or $0x620, %eax   # PAE, OSFXSR and OSXMMEXCPT
    mov %eax, %cr4
    mov $pml4, %eax
    mov %eax, %cr3
    mov $0xc0000080, %ecx
    rdmsr
    or $0x901, %eax   # long mode, NX and SYSCALL
    wrmsr
    mov %cr0, %eax
    and $-13, %eax   # clear EM and TS
    or $0x80010003, %eax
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
    # Install gates for synchronous CPU exceptions from child tasks.
    lea user_trap(%rip), %rax
    lea idt(%rip), %rdi
    mov $32, %ecx
trap_gate:
    mov %ax, (%rdi)
    movw $8, 2(%rdi)
    movb $0x8e, 5(%rdi)
    mov %eax, %edx
    shr $16, %edx
    mov %dx, 6(%rdi)
    add $16, %rdi
    loop trap_gate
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
    # SYSRET adds 8 for SS and 16 for CS. Include RPL 3 in the base
    # so timer IRET can reload 0x1b and 0x23 even on CPUs preserving RPL.
    mov $0x00130008, %edx
    xor %eax, %eax
    wrmsr
    inc %ecx                # LSTAR
    xor %edx, %edx
    lea syscall_entry(%rip), %rax
    wrmsr
    mov $0xc0000084, %ecx   # clear TF, IF, DF and AC on entry
    mov $0x40700, %eax
    wrmsr
    mov %ebx, %edi   # Multiboot information pointer, preserved since boot32
    call kmain
    ud2

# The Rust driver supplies the aligned 32-bit physical BAR. Map two
# supervisor-only, non-executable 2 MiB pages at 1 GiB as uncached MMIO.
.global map_video
map_video:
    or $0x9b, %edi
    bts $63, %rdi
    mov %rdi, video_pd(%rip)
    add $0x200000, %rdi
    mov %rdi, video_pd+8(%rip)
    invlpg (0x40000000)
    invlpg (0x40200000)
    ret

# ShellWiz has its own 24 MiB of RAM above the kernel's identity map.
# First copy into RW/NX memory. seal_shell then applies desktop/link.ld
# permissions before the first instruction runs in user mode.
.global activate_shell
activate_shell:
    mov $32, %ecx
    mov $0x02000087, %eax
map_shell_page:
    bts $63, %rax
    mov %rax, pd(,%rcx,8)
    add $0x200000, %rax
    inc %ecx
    cmp $44, %ecx
    jne map_shell_page
    mov %cr3, %rax
    mov %rax, %cr3
    ret

# Virtual 64..66 MiB RX, 66..76 MiB R/NX, 76..88 MiB RW/NX.
.global seal_shell
seal_shell:
    mov $32, %ecx
    btrq $63, pd+256(%rip)
seal_shell_page:
    andq $-3, pd(,%rcx,8)
    inc %ecx
    cmp $38, %ecx
    jne seal_shell_page
    mov %cr3, %rax
    mov %rax, %cr3
    ret

.global enter_shell
enter_shell:
    mov $0x4000000, %edi
    mov $0x5800000, %esi
    sub $8, %rsp
    call enter_task
    add $8, %rsp
    # Remove the shell mapping before any subsequent probes can run.
    mov $32, %ecx
unmap_shell_page:
    movq $0, pd(,%rcx,8)
    inc %ecx
    cmp $44, %ecx
    jne unmap_shell_page
    mov %cr3, %rcx
    mov %rcx, %cr3
    ret

# A child runs synchronously under a suspended shell syscall. Its page table
# contains the image, private stack and optional Windows service page only.
# rdi=entry rsi=stack rdx=1 for 4 GiB Mach-O, 2 for 512 MiB Linux PIE.
.global enter_child
enter_child:
    pushq tss+4(%rip)
    mov pd+256(%rip), %r11
    mov %r11, saved_shell_page(%rip)
    mov $32, %ecx
hide_shell:
    andq $-5, pd(,%rcx,8)
    inc %ecx
    cmp $44, %ecx
    jne hide_shell
    movq $0, pd+16(%rip)
    lea child_pt(%rip), %rax
    or $7, %rax
    cmp $2, %rdx
    je pie_child
    test %rdx, %rdx
    jnz high_child
    mov %rax, pd+16(%rip)
    jmp child_ready
pie_child:
    mov ${pie_start}, %ecx
pie_table:
    mov %rax, pd(,%rcx,8)
    add $4096, %rax
    inc %ecx
    cmp ${pie_end}, %ecx
    jne pie_table
    jmp child_ready
high_child:
    mov %rax, high_pd(%rip)
    lea high_pd(%rip), %rax
    or $7, %rax
    mov %rax, pdpt+32(%rip)
child_ready:
    mov %cr3, %rax
    mov %rax, %cr3
    # Kernel and shell use integer registers. Give each child a clean
    # x87/SSE environment and restore the caller even on fault or timeout.
    fxsave64 saved_fx(%rip)
    fxrstor64 initial_fx(%rip)
    mov $0xc0000100, %ecx
    rdmsr
    mov %eax, saved_fs(%rip)
    mov %edx, saved_fs+4(%rip)
    xor %eax, %eax
    xor %edx, %edx
    wrmsr
    movq $100, child_ticks(%rip)
    call enter_task
    movq $0, child_ticks(%rip)
    mov %rax, %rdi
    mov $0xc0000100, %ecx
    mov saved_fs(%rip), %eax
    mov saved_fs+4(%rip), %edx
    wrmsr
    mov %rdi, %rax
    fxrstor64 saved_fx(%rip)
    popq tss+4(%rip)
    testq $4, saved_shell_page(%rip)
    jz clear_pie
    mov $32, %ecx
restore_shell:
    orq $4, pd(,%rcx,8)
    inc %ecx
    cmp $44, %ecx
    jne restore_shell
clear_pie:
    mov ${pie_start}, %ecx
drop_pie:
    movq $0, pd(,%rcx,8)
    inc %ecx
    cmp ${pie_end}, %ecx
    jne drop_pie
    movq $0, pdpt+32(%rip)
    lea pt(%rip), %rcx
    or $7, %rcx
    mov %rcx, pd+16(%rip)
    mov %cr3, %rcx
    mov %rcx, %cr3
    ret

# One CPU, one synchronous user task. Save the kernel continuation in RSP0.
.global enter_user
enter_user:
    mov $0x400000, %edi
    mov $0x403000, %esi
enter_task:
    push %rbx
    push %rbp
    push %r12
    push %r13
    push %r14
    push %r15
    sub $8, %rsp
    mov %rsp, tss+4(%rip)
    pushq $0x1b
    push %rsi
    pushq $0x202
    pushq $0x23
    push %rdi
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
    incq ticks(%rip)
    cmpq $0, child_ticks(%rip)
    je timer_done
    subq $1, child_ticks(%rip)
    jnz timer_done
    mov $0x402, %eax
    jmp leave_user
timer_done:
    pop %rax
    iretq

user_trap:
    cld
    cmpq $0, child_ticks(%rip)
    je bad_fault
    mov $0x401, %eax
    jmp leave_user
page_fault:
    cld
    # Accept only a user read of the precise supervisor page in the probe.
    cmpq $0x23, 16(%rsp)
    jne bad_fault
    cmpq $0, child_ticks(%rip)
    je probe_fault
    mov $0x400, %eax
    jmp leave_user
probe_fault:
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
.balign 16
initial_fx:
    .word 0x037f
    .zero 22
    .long 0x1f80
    .zero 484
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
.global pd
pd: .skip 4096
process_pd: .skip 8192
video_pd: .skip 4096
pt: .skip 4096
high_pd: .skip 4096
.global child_pt, child_ram, ticks
child_pt: .skip {pt_bytes}
child_ram: .skip 2097152
ticks: .skip 8
.global child_ticks
child_ticks: .skip 8
.balign 16
idt: .skip 14*16
gate14: .skip 16
.skip (32-15)*16
gate32: .skip 16
.skip (256-33)*16
.balign 4096
.global user_page, user_stack
user_page: .skip 4096
user_stack: .skip 4096
tss: .skip 104
saved_user_sp: .skip 8
saved_shell_page: .skip 8
saved_fs: .skip 8
.balign 16
saved_fx: .skip 512
.balign 16
.skip 1572864
stack_top:
