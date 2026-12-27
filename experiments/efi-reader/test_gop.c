// Host-only ABI and pixel tests. Never call the reader entry or I/O ports.
#include "reader.c"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>

#define text(value) ((void)(value))
#define hex32(value) ((void)(value))
#include "gop.h"
_Alignas(4096) static GopPixel pixels[GOP_W * GOP_H];
static int allocated, installed, fail, external;
static Status EFIAPI alloc(uint32_t type, uint32_t mem, size_t count, uint64_t *addr) {
    assert(!allocated && type==1 && mem==2 && count==768 && *addr==UINT32_MAX);
    *addr=(uintptr_t)pixels;
    allocated=1;
    return 0;
}
static Status EFIAPI release(uint64_t addr,size_t pages) {
    assert(allocated && !installed && addr==(uintptr_t)pixels && pages==768);
    allocated=0;
    return 0;
}
static Status EFIAPI pool(uint32_t mem, size_t n, void **p) {
    assert(mem==2 && n==36);
    *p=malloc(n);
    return *p ? 0 : GOP_ERR(9);
}
static Status EFIAPI locate(const Guid *id,void *reg,void **out) {
    assert(id==&gop_guid && !reg);
    if (!installed && !external) return GOP_ERR(14);
    *out=&gop;
    return 0;
}
static Status EFIAPI lookup(Handle handle,const Guid *id,void **out) {
    assert(handle==&installed && installed);
    *out = id == &gop_guid ? (void *)&gop : (void *)&gop_path;
    return 0;
}
static Status EFIAPI publish(Handle *handle,...) {
    assert(!*handle && !installed && allocated);
    __builtin_ms_va_list args;
    __builtin_ms_va_start(args,handle);
    assert(__builtin_va_arg(args,const Guid *)==&gop_path_guid);
    assert(__builtin_va_arg(args,const void *)==&gop_path);
    assert(__builtin_va_arg(args,const Guid *)==&gop_guid);
    assert(__builtin_va_arg(args,Gop *)==&gop);
    assert(__builtin_va_arg(args,void *)==NULL);
    __builtin_ms_va_end(args);
    if (fail) return GOP_ERR(7);
    *handle=&installed;
    installed=1;
    return 0;
}
static Status EFIAPI unpublish(Handle handle,...) {
    assert(handle==&installed && installed);
    if (fail) return GOP_ERR(7);
    installed=0;
    return 0;
}
int main(void) {
    Boot bs = {0};
    bs.slots0_4[2]=alloc;
    bs.slots0_4[3]=release;
    bs.slots26_39[11]=locate;
    bs.slots26_39[12]=publish;
    bs.slots26_39[13]=unpublish;
    bs.allocate_pool=pool;
    bs.handle_protocol=lookup;
    external=1; assert(install_graphics(&bs) && !allocated && !installed);
    assert(uninstall_graphics(&bs));
    external=0; fail=1; assert(!install_graphics(&bs) && !allocated && !installed);
    fail=0; assert(install_graphics(&bs) && allocated && installed);
    assert(install_graphics(&bs));
    GopInfo *info;
    size_t bytes;
    assert(gop.query(&gop,1,&bytes,&info)==GOP_INVALID);
    assert(!gop.query(&gop,0,&bytes,&info));
    assert(info != &gop_info && bytes==36 && info->width==1024 && info->height==768 && info->format==1 && info->pixels_per_line==1024);
    free(info);
    GopPixel p = {1,2,3,4};
    assert(!gop.blt(&gop,&p,0,9,10,1022,766,2,2,0));
    assert(!memcmp(&pixels[GOP_W*GOP_H-1],&p,4));
    assert(gop.set(&gop,1)==GOP_ERR(3));
    assert(!gop.set(&gop,0) && !pixels[GOP_W*GOP_H-1].red);
    GopPixel a[12]={{0}}, b[12]={{0}};
    for (int i=0;i<12;i++) a[i].blue=i;
    assert(!gop.blt(&gop,a,2,1,1,0,0,3,2,16));
    assert(!gop.blt(&gop,b,1,0,0,1,1,3,2,16));
    assert(b[5].blue==5 && b[11].blue==11 && !b[8].blue);
    assert(!gop.blt(&gop,NULL,3,0,0,1,0,3,2,0));
    assert(pixels[3].blue==7 && pixels[2].blue==6);
    assert(!gop.blt(&gop,NULL,3,1,0,1,1,3,2,0));
    assert(pixels[2*1024+3].blue==11 && pixels[1024+3].blue==7);
    assert(!gop.blt(&gop,NULL,3,1,1,0,0,3,2,0));
    assert(pixels[0].blue==5 && pixels[1024+2].blue==11);
    assert(gop.blt(&gop,a,1,0,0,1,1,3,2,0)==GOP_INVALID);
    assert(gop.blt(&gop,NULL,0,0,0,0,0,1,1,0)==GOP_INVALID);
    assert(gop.blt(&gop,a,2,SIZE_MAX,1,0,0,3,2,16)==GOP_INVALID);
    assert(gop.blt(&gop,a,2,0,SIZE_MAX,0,0,3,2,16)==GOP_INVALID);
    assert(gop.blt(&gop,a,2,0,0,0,0,3,2,SIZE_MAX)==GOP_INVALID);
    assert(gop.blt(&gop,a,2,0,0,1023,767,3,2,0)==GOP_INVALID);
    assert(gop.blt(&gop,a,2,0,0,0,0,3,2,8)==GOP_INVALID);
    assert(gop.blt(&gop,pixels,1,0,0,0,0,3,2,0)==GOP_INVALID);
    assert(gop.blt(&gop,NULL,3,0,0,SIZE_MAX,0,1,1,0)==GOP_INVALID);
    assert(gop.blt(&gop,a,4,0,0,0,0,1,1,0)==GOP_INVALID);
    fail=1; assert(!uninstall_graphics(&bs) && installed && allocated);
    fail=0; assert(uninstall_graphics(&bs) && !allocated && !installed);
    puts("GOP mock tests passed");
}
