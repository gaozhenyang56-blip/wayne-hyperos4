#!/usr/bin/env python3
"""Offline read-only verifier for an unpacked wayne-hyperos4-spes-v1-direct-upgrade package.

Strictly read-only: NEVER flashes or touches any device.
"""
import argparse
import hashlib
import json
import pathlib
import struct

STOCK = {'system': 3221225472, 'vendor': 2147483648, 'boot': 67108864}
EROFS_MAGIC = 0xE0F5E1E2
EXT4_MAGIC = 0xEF53


def verify_dir(folder: pathlib.Path, manifest_path: pathlib.Path | None = None) -> dict:
    mpath = manifest_path or (folder / 'manifest.json')
    manifest = json.loads(mpath.read_text(encoding='utf-8'))
    if manifest.get('device') != 'wayne' or manifest.get('layout') != 'stock-size-static-non-ab':
        raise ValueError('Manifest does not target static non-A/B wayne')
    checked = {}
    for name, limit in STOCK.items():
        fname = f'{name}.img'
        rec = manifest['images'][fname]
        img = folder / fname
        if not img.is_file():
            raise FileNotFoundError(f'Missing image: {img}')
        size = img.stat().st_size
        if size != rec['size'] or not (0 < size <= limit) or size % 4096 != 0:
            raise ValueError(f'Size/alignment check failed for {fname}')
        with img.open('rb') as f:
            hdr = f.read(4096)
        if name == 'boot' and (hdr[:8] != b'ANDROID!' or struct.unpack_from('<I', hdr, 40)[0] != 0):
            raise ValueError('boot.img must be valid Header v0')
        if name == 'system' and struct.unpack_from('<I', hdr, 1024)[0] != EROFS_MAGIC:
            raise ValueError('system.img must be valid EROFS')
        if name == 'vendor' and struct.unpack_from('<H', hdr, 1080)[0] != EXT4_MAGIC:
            raise ValueError('vendor.img must be valid EXT4')
        with img.open('rb') as f:
            actual_sha = hashlib.file_digest(f, 'sha256').hexdigest()
        if actual_sha != rec['sha256']:
            raise ValueError(f'SHA256 mismatch for {fname}')
        checked[fname] = {'size': size, 'sha256': actual_sha, 'ok': True}
    return {'verified': True, 'read_only': True, 'flashing_performed': False, 'images': checked}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=pathlib.Path, help='Directory containing boot.img, system.img, vendor.img')
    p.add_argument('--manifest', type=pathlib.Path, help='Optional explicit path to manifest.json')
    a = p.parse_args()
    res = verify_dir(a.directory, a.manifest)
    print(json.dumps(res, indent=2))


if __name__ == '__main__':
    main()
