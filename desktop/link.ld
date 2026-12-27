ENTRY(_start)
SECTIONS {
  . = 0x4000000;
  .entry : { KEEP(*(.entry)) }
  .text : { *(.text .text.*) }
  ASSERT(. <= 0x4200000, "shell code exceeds RX region")
  . = 0x4200000;
  .rodata : { *(.rodata .rodata.*) }
  ASSERT(. <= 0x4c00000, "shell assets exceed read-only region")
  . = 0x4c00000;
  .data : { *(.data .data.*) *(.got .got.*) }
  .bss (NOLOAD) : ALIGN(4096) { *(.bss .bss.*) *(COMMON) }
  ASSERT(. <= 0x5000000, "shell exceeds its initial mapping")
  /DISCARD/ : { *(.eh_frame*) *(.note*) *(.comment*) }
}
