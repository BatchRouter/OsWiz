"""Build a tiny FAT16 El Torito disc and check its EFI file by reading it back."""
import hashlib
import io
import pycdlib
from pathlib import Path
from struct import pack_into, unpack_from

if not __debug__:
    raise RuntimeError("Enable Python assertions for boot image validation")
app = Path("BOOTX64.EFI").read_bytes()
assert app[:2] == b"MZ"
pe = unpack_from("<I", app, 60)[0]
assert app[pe:pe+6] == b"PE\0\0\x64\x86" and unpack_from("<H", app, pe+92)[0] == 10
sectors = 8192
fat = bytearray(sectors * 512)
pack_into("<3s8sHBHBHHBHHHIIBBBI11s8s", fat, 0,
          b"\xeb\x3c\x90", b"OSWIZ   ", 512, 1, 1, 2, 512, sectors, 0xf8,
          32, 32, 64, 0, 0, 0x80, 0, 0x29, 79, b"OSWIZTEST  ", b"FAT16   ")
fat[510:512] = b"\x55\xaa"
n = (len(app)+511)//512
assert 0 < n <= sectors - 99
for offset in (512, 33 * 512):
    chain = [0xfff8, 0xffff, 0xffff, 0xffff, *range(5, 4+n), 0xffff]
    pack_into(f"<{len(chain)}H", fat, offset, *chain)

def entry(lba, index, name, cluster, size=0):
    assert len(name)==11
    pack_into("<11sB10xHHHI", fat, lba*512+index*32, name,
              32 if size else 16, 0, 33, cluster, size)
entry(65,0,b"EFI        ",2)
for lba, parent, cluster in [(97,0,2),(98,2,3)]:
    entry(lba,0,b".          ",cluster)
    entry(lba,1,b"..         ",parent)
entry(97,2,b"BOOT       ",3)
entry(98,2,b"BOOTX64 EFI",4,len(app))
fat[99*512:99*512+len(app)] = app
iso = pycdlib.PyCdlib()
iso.new(vol_ident="OSWIZ_EFI_TEST")
iso.add_fp(io.BytesIO(fat),len(fat),iso_path="/EFI.IMG;1")
iso.add_eltorito("/EFI.IMG;1",boot_load_size=sectors,platform_id=0xef,efi=True,media_name="noemul")
with Path("Test.iso").open("xb") as target:
    iso.write_fp(target)
iso.close()
raw=Path("Test.iso").read_bytes()
pvd=raw[16*2048:17*2048]
br=raw[17*2048:18*2048]
assert pvd[:7]==b"\x01CD001\x01" and br[:7]==b"\x00CD001\x01"
assert unpack_from("<I",pvd,80)[0]*2048==len(raw)==unpack_from(">I",pvd,84)[0]*2048
cat=unpack_from("<I",br,71)[0]
b=raw[cat*2048:(cat+1)*2048]
assert b[:2]==b"\x01\xef" and b[30:34]==b"\x55\xaa\x88\x00"
assert sum(unpack_from("<16H",b))%65536==0
count,start=unpack_from("<HI",b,38)
assert count==sectors and start*2048+count*512<=len(raw)
disk=raw[start*2048:start*2048+count*512]
assert disk==fat and disk[512:33*512]==disk[33*512:65*512]
lba=65
for name in (b"EFI        ",b"BOOT       ",b"BOOTX64 EFI"):
    pos=next(i for i in range(lba*512,(lba+1)*512,32) if disk[i:i+11]==name)
    cl,size=unpack_from("<HI",disk,pos+26)
    lba=95+cl
data=b""
while 2<=cl<0xfff8:
    data+=disk[(95+cl)*512:(96+cl)*512]
    assert len(data)<=size+511
    cl=unpack_from("<H",disk,512+cl*2)[0]
assert data[:size]==app and cl==65535
for phrase in ("OsWiz EFI test","Synthetic media"):
    assert phrase.encode("utf-16le") in app
print(len(raw),hashlib.sha256(raw).hexdigest(),"PVD",pvd[40:72],"catalog",cat,"start",start,"sectors",count,"EFI bytes",size)
