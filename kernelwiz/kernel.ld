ENTRY(boot32)
SECTIONS {
  /* Load one contiguous image above the 4 MiB ring-3 code/stack alias.
     The guard probe still reads the protected identity mapping at 1 MiB. */
  . = 0x800000;
  .boot : { KEEP(*(.boot)) }
  .text : { *(.text .text.*) }
  .rodata : { *(.rodata .rodata.*) }
  .data : { *(.data .data.*) *(.got .got.*) }
  .bss (NOLOAD) : ALIGN(4096) { *(.bss .bss.*) *(COMMON) }
  memory_end = .;
  ASSERT(memory_end <= 0x2000000, "kernel exceeds 32 MiB early identity map")
  /DISCARD/ : { *(.eh_frame*) *(.note*) *(.comment*) }
}
