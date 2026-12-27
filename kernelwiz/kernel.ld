ENTRY(boot32)
SECTIONS {
  . = 0x100000;
  .boot : { KEEP(*(.boot)) }
  .text : { *(.text .text.*) }
  .rodata : { *(.rodata .rodata.*) }
  .data : { *(.data .data.*) *(.got .got.*) }
  .bss (NOLOAD) : ALIGN(4096) { *(.bss .bss.*) *(COMMON) }
  memory_end = .;
  ASSERT(memory_end <= 0x200000, "kernel exceeds early identity map")
  /DISCARD/ : { *(.eh_frame*) *(.note*) *(.comment*) }
}
