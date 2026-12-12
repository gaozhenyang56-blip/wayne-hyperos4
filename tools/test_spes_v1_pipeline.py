#!/usr/bin/env python3
"""Offline unit & regression tests for spes-v1 boot DTB patcher and trim manifest."""
import gzip
import json
import pathlib
import struct
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import build_wayne_spes_boot as boot_builder

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _make_synthetic_fdt(system_type: bytes = b'ext4\x00', vendor_type: bytes = b'ext4\x00') -> bytes:
    """Build a minimal valid FDT with /firmware/android/fstab/{system,vendor}."""
    strings = b'type\x00'
    struct_buf = bytearray()

    def begin(name: str):
        struct_buf.extend(struct.pack('>I', 1))
        b = name.encode('ascii') + b'\x00'
        struct_buf.extend(b)
        while len(struct_buf) % 4:
            struct_buf.append(0)

    def prop(nameoff: int, val: bytes):
        struct_buf.extend(struct.pack('>III', 3, len(val), nameoff))
        struct_buf.extend(val)
        while len(struct_buf) % 4:
            struct_buf.append(0)

    def end():
        struct_buf.extend(struct.pack('>I', 2))

    begin('')
    begin('firmware')
    begin('android')
    begin('fstab')
    begin('system')
    prop(0, system_type)
    end()
    begin('vendor')
    prop(0, vendor_type)
    end()
    end()
    end()
    end()
    end()
    struct_buf.extend(struct.pack('>I', 9))  # FDT_END

    off_mem_rsvmap = 40
    mem_rsv = b'\x00' * 16
    off_dt_struct = off_mem_rsvmap + len(mem_rsv)
    off_dt_strings = off_dt_struct + len(struct_buf)
    totalsize = off_dt_strings + len(strings)
    hdr = struct.pack(
        '>10I',
        0xD00DFEED,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        17,
        16,
        0,
        len(strings),
        len(struct_buf),
    )
    return hdr + mem_rsv + bytes(struct_buf) + strings


class SpesV1PipelineTests(unittest.TestCase):
    def test_fdt_patch_changes_only_system_to_erofs_and_keeps_vendor_ext4(self):
        fdt = _make_synthetic_fdt(b'ext4\x00', b'ext4\x00')
        patched, count = boot_builder.patch_dtb_system_fstab_to_erofs(fdt)
        self.assertEqual(count, 1)
        self.assertEqual(len(patched), len(fdt))
        self.assertIn(b'erofs\x00', patched)
        self.assertIn(b'ext4\x00', patched)
        # Idempotent on second pass
        patched2, count2 = boot_builder.patch_dtb_system_fstab_to_erofs(patched)
        self.assertEqual(count2, 1)
        self.assertEqual(patched, patched2)

    def test_fdt_patch_rejects_unexpected_vendor_fs(self):
        fdt = _make_synthetic_fdt(b'ext4\x00', b'f2fs\x00')
        with self.assertRaises(ValueError):
            boot_builder.patch_dtb_system_fstab_to_erofs(fdt)

    def test_replace_ramdisk_init_updates_payload_and_mode(self):
        def make_entry(name: str, data: bytes, mode: int) -> bytes:
            nb = name.encode('ascii') + b'\x00'
            hdr = (
                b'070701'
                + f'{1:08x}{mode:08x}{0:08x}{0:08x}{1:08x}{0:08x}'
                  f'{len(data):08x}{0:08x}{0:08x}{0:08x}{0:08x}{len(nb):08x}{0:08x}'.encode('ascii')
            )
            out = bytearray(hdr + nb)
            while len(out) % 4:
                out.append(0)
            out.extend(data)
            while len(out) % 4:
                out.append(0)
            return bytes(out)

        cpio = make_entry('init', b'old-init', 0o100755) + make_entry('TRAILER!!!', b'', 0)
        gz = gzip.compress(cpio)
        new_gz = boot_builder.replace_ramdisk_init(gz, b'new-android17-init-payload')
        dec = gzip.decompress(new_gz)
        self.assertIn(b'new-android17-init-payload', dec)
        self.assertNotIn(b'old-init', dec)

    def test_trim_manifest_does_not_trim_protected_paths(self):
        cfg = json.loads((ROOT / 'config/spes-trim-manifest.json').read_text(encoding='utf-8'))
        trim = set(cfg['trim_directories'])
        protected = set(cfg['protected_must_keep'])
        for p in protected:
            for t in trim:
                self.assertFalse(
                    p == t or p.startswith(t + '/'),
                    f'Protected path {p} conflicts with trim directory {t}',
                )


if __name__ == '__main__':
    unittest.main()
