# SysV context(vmcb physical address, integer registers, supervisor alias).
# Each guest has its own VMCB, NPT, IO permission map and extended state.
# The HSAVE page belongs to the single outer CPU. VMRUN does not handle
# FS/GS, TR/LDTR, syscall MSRs or the x87/SSE state.
.text
.global svm_context
.type svm_context,@function
svm_context:
    push %rdi
    push %rdx
    sub $8, %rsp
    lea 0xa000(%rdi), %rax
    vmsave %rax
    fxsave64 0xb200(%rdx)
    mov %rdi, %rax
    vmload %rax
    fxrstor64 0xb000(%rdx)
    call svm_enter
    add $8, %rsp
    pop %rdx
    pop %rax
    vmsave %rax
    fxsave64 0xb000(%rdx)
    add $0xa000, %rax
    vmload %rax
    fxrstor64 0xb200(%rdx)
    ret
.size svm_context, .-svm_context
