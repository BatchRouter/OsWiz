ENTRY(_start)
PHDRS { code PT_LOAD FLAGS(5); }
SECTIONS {
  . = 0x400000;
  .text : { *(.text*) } :code
  ASSERT(SIZEOF(.text) <= 4096, "probe must fit in one page")
}
