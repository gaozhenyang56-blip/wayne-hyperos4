#!/usr/bin/env python3
"""Build wayne static Header v0 boot.img from current HyperOS 2.0.120 boot + spes A17 init.

Key adaptations for direct upgrade with EROFS system + stock ext4 vendor:
1. Preserves exact 4.19.325-LKGeek-perf kernel and Header v0 layout (page_size=4096).
2. Structurally patches /firmware/android/fstab/system `type` property inside appended
   DTBs from "ext4\\0" (5 bytes, 8-byte aligned) to "erofs\\0" (6 bytes, 8-byte aligned),
   leaving /firmware/android/fstab/vendor as "ext4\\0".
3. Replaces first-stage `init` in the gzipped cpio ramdisk with spes Android 17 `init`.
"""
import argparse
import gzip
import hashlib
import json
import pathlib
import re
import struct
import zipfile
from typing import List, Tuple

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9
BOOT_LIMIT_BYTES = 67108864  # 64 MiB


def _align(val: int, boundary: int) -> int:
    return ((val + boundary - 1) // boundary) * boundary


def patch_dtb_system_fstab_to_erofs(dtb: bytes) -> Tuple[bytes, int]:
    """Structurally patch /firmware/android/fstab/system type='ext4' -> 'erofs' in an FDT."""
    magic, totalsize, off_dt_struct, off_dt_strings = struct.unpack_from('>4I', dtb, 0)
    if magic != FDT_MAGIC or totalsize > len(dtb):
        raise ValueError('Invalid FDT header')
    out = bytearray(dtb)
    pos = off_dt_struct
    stack: List[str] = []
    patched_count = 0

    while pos < len(out):
        token = struct.unpack_from('>I', out, pos)[0]
        pos += 4
        if token == FDT_BEGIN_NODE:
            end = out.index(b'\x00', pos)
            name = out[pos:end].decode('ascii', errors='replace')
            stack.append(name)
            pos = _align(end + 1, 4)
        elif token == FDT_END_NODE:
            if stack:
                stack.pop()
        elif token == FDT_PROP:
            prop_len, nameoff = struct.unpack_from('>II', out, pos)
            val_off = pos + 8
            s_end = out.index(b'\x00', off_dt_strings + nameoff)
            prop_name = out[off_dt_strings + nameoff : s_end].decode('ascii', errors='replace')
            node_path = '/' + '/'.join(p for p in stack if p)
            if node_path == '/firmware/android/fstab/system' and prop_name == 'type':
                cur_val = bytes(out[val_off : val_off + prop_len])
                if cur_val == b'ext4\x00':
                    # Both len=5 and len=6 occupy 8 bytes when 4-byte aligned -> zero offset shift!
                    struct.pack_into('>I', out, pos, 6)
                    out[val_off : val_off + 8] = b'erofs\x00\x00\x00'
                    patched_count += 1
                elif cur_val == b'erofs\x00':
                    patched_count += 1
                else:
                    raise ValueError(f'Unexpected /firmware/android/fstab/system type: {cur_val!r}')
            elif node_path == '/firmware/android/fstab/system' and prop_name == 'mnt_flags':
                cur_val = bytes(out[val_off : val_off + prop_len])
                if b'barrier=' in cur_val:
                    # Replace ext4-only 'ro,barrier=1\0' with EROFS-valid 'ro\0' + trailing FDT_NOPs
                    # so total struct block length and every FDT header offset stay byte-for-byte identical.
                    orig_aligned = _align(prop_len, 4)
                    new_val = b'ro\x00'
                    new_aligned = _align(len(new_val), 4)
                    if new_aligned > orig_aligned:
                        raise ValueError('Replacement mnt_flags exceeds original aligned length')
                    struct.pack_into('>I', out, pos, len(new_val))
                    out[val_off : val_off + new_aligned] = new_val.ljust(new_aligned, b'\x00')
                    nop_count = (orig_aligned - new_aligned) // 4
                    for i in range(nop_count):
                        struct.pack_into('>I', out, val_off + new_aligned + i * 4, FDT_NOP)
                    pos = val_off + orig_aligned
                    continue
            elif node_path == '/firmware/android/fstab/vendor' and prop_name == 'type':
                cur_val = bytes(out[val_off : val_off + prop_len])
                if cur_val != b'ext4\x00':
                    raise ValueError(f'Expected vendor fstab type ext4, got {cur_val!r}')
            pos = _align(val_off + prop_len, 4)
        elif token == FDT_NOP:
            continue
        elif token == FDT_END:
            break
        else:
            raise ValueError(f'Unknown FDT token {token} at offset {pos - 4}')

    return bytes(out), patched_count


def patch_kernel_appended_dtbs(kernel_blob: bytes) -> Tuple[bytes, int]:
    """Locate and patch all appended DTBs inside a kernel+DTB blob."""
    out = bytearray(kernel_blob)
    patched_dtbs = 0
    for m in re.finditer(rb'\xd0\x0d\xfe\xed', kernel_blob):
        off = m.start()
        if off + 40 > len(kernel_blob):
            continue
        totalsize = struct.unpack_from('>I', kernel_blob, off + 4)[0]
        if 1024 < totalsize < 2_000_000 and off + totalsize <= len(kernel_blob):
            dtb_bytes = kernel_blob[off : off + totalsize]
            if b'fstab' in dtb_bytes:
                new_dtb, count = patch_dtb_system_fstab_to_erofs(dtb_bytes)
                if len(new_dtb) != totalsize:
                    raise ValueError('DTB size unexpectedly changed')
                out[off : off + totalsize] = new_dtb
                if count > 0:
                    patched_dtbs += 1
    if patched_dtbs == 0:
        raise ValueError('No appended DTB with /firmware/android/fstab/system was patched')
    return bytes(out), patched_dtbs


def replace_ramdisk_init(ramdisk_gz: bytes, new_init_bytes: bytes) -> bytes:
    """Replace `init` entry in a gzipped newc cpio ramdisk."""
    cpio = gzip.decompress(ramdisk_gz)
    pos = 0
    out = bytearray()
    replaced = False

    while pos + 110 <= len(cpio) and cpio[pos : pos + 6] == b'070701':
        fields = [int(cpio[pos + 6 + i * 8 : pos + 14 + i * 8], 16) for i in range(13)]
        ino, mode, uid, gid, nlink, mtime, filesize, devmaj, devmin, rdevmaj, rdevmin, namesize, check = fields
        name_bytes = cpio[pos + 110 : pos + 110 + namesize]
        name = name_bytes[:-1].decode('utf-8', errors='replace')
        data_start = _align(pos + 110 + namesize, 4)
        data = cpio[data_start : data_start + filesize]
        next_pos = _align(data_start + filesize, 4)

        if name == 'init':
            data = new_init_bytes
            filesize = len(new_init_bytes)
            mode = 0o100755
            replaced = True

        header = (
            b'070701'
            + f'{ino:08x}{mode:08x}{uid:08x}{gid:08x}{nlink:08x}{mtime:08x}'
              f'{filesize:08x}{devmaj:08x}{devmin:08x}{rdevmaj:08x}{rdevmin:08x}'
              f'{namesize:08x}{check:08x}'.encode('ascii')
        )
        out.extend(header)
        out.extend(name_bytes)
        while len(out) % 4:
            out.append(0)
        out.extend(data)
        while len(out) % 4:
            out.append(0)

        pos = next_pos
        if name == 'TRAILER!!!':
            break

    if not replaced:
        raise ValueError('Did not find `init` entry in source ramdisk')
    return gzip.compress(bytes(out), compresslevel=9, mtime=0)


def build_boot_v0(
    source_boot: bytes,
    new_init_bytes: bytes,
    override_kernel: bytes | None = None,
    enforcing: bool = False,
) -> Tuple[bytes, dict]:
    """Rebuild Header v0 boot.img with EROFS system DTB patch and new A17 first-stage init."""
    if b'Switching root' not in new_init_bytes:
        raise ValueError(
            f'Provided init ({len(new_init_bytes)} bytes) lacks first-stage "Switching root" logic; '
            'pass spes ramdisk first_stage_init (3.2 MB), not system/bin/init!'
        )
    magic, k_sz, k_addr, r_sz, r_addr, s_sz, s_addr, tags_addr, page_sz, hdr_ver, os_ver = struct.unpack_from(
        '<8s10I', source_boot, 0
    )
    if magic != b'ANDROID!' or hdr_ver != 0 or page_sz != 4096 or s_sz != 0:
        raise ValueError(f'Unsupported source boot header: magic={magic} ver={hdr_ver} page={page_sz} second={s_sz}')

    k_off = page_sz
    k_blob = override_kernel if override_kernel is not None else source_boot[k_off : k_off + k_sz]
    r_off = k_off + _align(k_sz, page_sz)
    r_blob = source_boot[r_off : r_off + r_sz]

    patched_kernel, patched_dtbs = patch_kernel_appended_dtbs(k_blob)
    patched_ramdisk = replace_ramdisk_init(r_blob, new_init_bytes)

    header = bytearray(source_boot[:page_sz])
    struct.pack_into('<I', header, 8, len(patched_kernel))
    struct.pack_into('<I', header, 16, len(patched_ramdisk))
    # Set Android 17.0.0 / 2026-08 os_version (0x220001a8) at header offset 0x2c (44)
    # so Qualcomm SDM660 keymaster-3-0 TA configure() matches system/build.prop natively.
    struct.pack_into('<I', header, 44, 0x220001A8)
    if enforcing:
        raw_cmd = bytes(header[64:576]).split(b'\x00', 1)[0].decode('utf-8', errors='replace')
        cleaned_tokens = [tok for tok in raw_cmd.split() if tok != 'androidboot.selinux=permissive']
        new_cmd = ' '.join(cleaned_tokens).encode('ascii')
        if len(new_cmd) >= 512:
            raise ValueError('Rebuilt cmdline exceeds 511 bytes')
        header[64:576] = new_cmd.ljust(512, b'\x00')

    # Recompute Android boot v0 SHA1 id (offset 576..608, 32 bytes; first 20 bytes = SHA1)
    sha1 = hashlib.sha1()
    sha1.update(patched_kernel)
    sha1.update(struct.pack('<I', len(patched_kernel)))
    sha1.update(patched_ramdisk)
    sha1.update(struct.pack('<I', len(patched_ramdisk)))
    sha1.update(b'')
    sha1.update(struct.pack('<I', 0))
    header[576:608] = sha1.digest() + b'\x00' * 12

    out = bytearray(header)
    out.extend(patched_kernel)
    out.extend(b'\x00' * (_align(len(patched_kernel), page_sz) - len(patched_kernel)))
    out.extend(patched_ramdisk)
    out.extend(b'\x00' * (_align(len(patched_ramdisk), page_sz) - len(patched_ramdisk)))

    if len(out) > BOOT_LIMIT_BYTES:
        raise ValueError(f'Rebuilt boot.img ({len(out)} bytes) exceeds 64 MiB limit')

    report = {
        'header_version': 0,
        'page_size': page_sz,
        'original_kernel_size': k_sz,
        'patched_kernel_size': len(patched_kernel),
        'patched_dtbs_count': patched_dtbs,
        'system_early_mount_fs': 'erofs',
        'vendor_early_mount_fs': 'ext4',
        'original_ramdisk_size': r_sz,
        'patched_ramdisk_size': len(patched_ramdisk),
        'new_init_size': len(new_init_bytes),
        'new_init_sha256': hashlib.sha256(new_init_bytes).hexdigest(),
        'output_size': len(out),
        'output_sha256': hashlib.sha256(out).hexdigest(),
        'within_64mib_limit': len(out) <= BOOT_LIMIT_BYTES,
        'hardware_tested': False,
    }
    return bytes(out), report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-zip', type=pathlib.Path, required=True, help='Current HyperOS 2.0.120 ZIP containing boot.img')
    parser.add_argument('--spes-init', type=pathlib.Path, required=True, help='Extracted spes Android 17 system/bin/init binary')
    parser.add_argument('--kernel-image', type=pathlib.Path, help='Optional replacement Image.gz-dtb (e.g. EROFS-enabled LKGeek 4.19.325)')
    parser.add_argument('--enforcing', action='store_true', help='Strip androidboot.selinux=permissive from boot cmdline')
    parser.add_argument('--output', type=pathlib.Path, required=True, help='Output boot.img path')
    args = parser.parse_args()

    with zipfile.ZipFile(args.source_zip) as zf:
        source_boot = zf.read('boot.img')
    new_init = args.spes_init.read_bytes()
    override_kernel = args.kernel_image.read_bytes() if args.kernel_image else None
    out_boot, report = build_boot_v0(source_boot, new_init, override_kernel=override_kernel, enforcing=args.enforcing)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(out_boot)
    args.output.with_suffix('.img.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
