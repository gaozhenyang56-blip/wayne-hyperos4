#!/usr/bin/env python3
"""Build Xiaomi 6X (wayne) HyperOS 4 v1.9 All-in-One TWRP Flashable ZIP + GitHub split parts.

Combines:
- Firmware images (firmware-update/*) + stock vendor (vendor.new.dat.br / transfer.list / patch.dat)
  + proven 64-bit TWRP update-binary from Hyper.OS.2.0.120.ULKCNXM.zip
- Hardware-verified HyperOS 4 (Android 17 / SDK 37) EROFS system.img (v1.9.2: 80s fast boot,
  daily smoothness, 0.5x animations, Custom Lockscreen, native UICC OMAPI)
- Hardware-verified boot-v1.6-lkgeek-oss-cam-mglru-15w.img (4.19.325-LKGeek-perf, SUSFS 1.5.5,
  OSS camera, MGLRU, 15W charging)
- Companion wayne-hos4-autohide-ksu-module.zip (AutoHide v1.3 WebUI)

Strictly offline packaging and verification: NEVER flashes any device.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import struct
import subprocess
import zipfile

import brotli

# Android libziparchive in TWRP update-binary does NOT support ZIP64 entries (extract_version=45).
# Standard 32-bit ZIP supports unsigned offsets/sizes up to 4 GiB (0xFFFFFFFE).
zipfile.ZIP64_LIMIT = 0xFFFFFFFE

ROOT = pathlib.Path(__file__).resolve().parent.parent
EROFS_MAGIC = 0xE0F5E1E2
STOCK_SYSTEM_LIMIT = 3221225472
STOCK_BOOT_LIMIT = 67108864
PART_SIZE = 1_900_000_000  # 1.90 GB (< GitHub 2 GiB per-asset limit)

UPDATER_SCRIPT = """ui_print(" ");
ui_print("================================================");
ui_print("  Xiaomi 6X (wayne) - HyperOS 4 (Android 17)    ");
ui_print("  Version : v1.9 Slim (Ultra-Debloated)         ");
ui_print("  Donor   : spes OS4.0.0.17.XPACNXM (SDK 37)    ");
ui_print("  Vendor  : HyperOS 2.0.120 (ULKCNXM)           ");
ui_print("  Kernel  : 4.19.325-LKGeek-perf (SUSFS 1.5.5)  ");
ui_print("  Credits : LKDenchin & LKGeek Team             ");
ui_print("================================================");
ui_print(" ");

show_progress(0.150000, 0);
ui_print("Unmounting system/vendor if mounted...");
ifelse(is_mounted("/system"), unmount("/system"));
ifelse(is_mounted("/system_root"), unmount("/system_root"));
ifelse(is_mounted("/vendor"), unmount("/vendor"));

ui_print("Flashing firmware images...");
package_extract_file("firmware-update/mdtpsecapp.mbn", "/dev/block/bootdevice/by-name/mdtpsecapp");
package_extract_file("firmware-update/cmnlib64.mbn", "/dev/block/bootdevice/by-name/cmnlib64");
package_extract_file("firmware-update/NON-HLOS.bin", "/dev/block/bootdevice/by-name/modem");
package_extract_file("firmware-update/cmnlib.mbn", "/dev/block/bootdevice/by-name/cmnlib");
package_extract_file("firmware-update/hyp.mbn", "/dev/block/bootdevice/by-name/hyp");
package_extract_file("firmware-update/BTFM.bin", "/dev/block/bootdevice/by-name/bluetooth");
package_extract_file("firmware-update/tz.mbn", "/dev/block/bootdevice/by-name/tz");
package_extract_file("firmware-update/keymaster64.mbn", "/dev/block/bootdevice/by-name/keymaster");
package_extract_file("firmware-update/pmic.elf", "/dev/block/bootdevice/by-name/pmic");
package_extract_file("firmware-update/abl.elf", "/dev/block/bootdevice/by-name/abl");
package_extract_file("firmware-update/dspso.bin", "/dev/block/bootdevice/by-name/dsp");
package_extract_file("firmware-update/devcfg.mbn", "/dev/block/bootdevice/by-name/devcfg");
package_extract_file("firmware-update/xbl.elf", "/dev/block/bootdevice/by-name/xbl");
package_extract_file("firmware-update/rpm.mbn", "/dev/block/bootdevice/by-name/rpm");
package_extract_file("firmware-update/cmnlib64.mbn", "/dev/block/bootdevice/by-name/cmnlib64bak");
package_extract_file("firmware-update/cmnlib.mbn", "/dev/block/bootdevice/by-name/cmnlibbak");
package_extract_file("firmware-update/hyp.mbn", "/dev/block/bootdevice/by-name/hypbak");
package_extract_file("firmware-update/tz.mbn", "/dev/block/bootdevice/by-name/tzbak");
package_extract_file("firmware-update/keymaster64.mbn", "/dev/block/bootdevice/by-name/keymasterbak");
package_extract_file("firmware-update/pmic.elf", "/dev/block/bootdevice/by-name/pmicbak");
package_extract_file("firmware-update/abl.elf", "/dev/block/bootdevice/by-name/ablbak");
package_extract_file("firmware-update/devcfg.mbn", "/dev/block/bootdevice/by-name/devcfgbak");
package_extract_file("firmware-update/xbl.elf", "/dev/block/bootdevice/by-name/xblbak");
package_extract_file("firmware-update/rpm.mbn", "/dev/block/bootdevice/by-name/rpmbak");

show_progress(0.250000, 0);
ui_print("Flashing vendor partition (HyperOS 2.0.120 baseline)...");
block_image_update("/dev/block/bootdevice/by-name/vendor", package_extract_file("vendor.transfer.list"), "vendor.new.dat.br", "vendor.patch.dat") ||
  abort("E2001: Failed to update vendor image.");

show_progress(0.250000, 0);
ui_print("Flashing HyperOS 4 (Android 17) EROFS system image (part 1/2)...");
block_image_update("/dev/block/bootdevice/by-name/system", package_extract_file("system1.transfer.list"), "system1.new.dat.br", "system1.patch.dat") ||
  abort("E1001: Failed to update system image (part 1).");

show_progress(0.250000, 0);
ui_print("Flashing HyperOS 4 (Android 17) EROFS system image (part 2/2)...");
block_image_update("/dev/block/bootdevice/by-name/system", package_extract_file("system2.transfer.list"), "system2.new.dat.br", "system2.patch.dat") ||
  abort("E1002: Failed to update system image (part 2).");

show_progress(0.100000, 0);
ui_print("Flashing splash, mdtp, and boot (4.19.325-LKGeek-perf + SUSFS 1.5.5)...");
package_extract_file("firmware-update/splash.img", "/dev/block/bootdevice/by-name/splash");
package_extract_file("firmware-update/mdtp.img", "/dev/block/bootdevice/by-name/mdtp");
package_extract_file("boot.img", "/dev/block/bootdevice/by-name/boot") ||
  abort("E3001: Failed to flash boot image.");

ui_print(" ");
ui_print("Done! First boot will run one-time ART odrefresh (~2 min).");
ui_print("Subsequent reboots take ~80 seconds.");
set_progress(1.000000);
"""


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_inputs(
    hos2_zip: pathlib.Path,
    system_img: pathlib.Path,
    boot_img: pathlib.Path,
    autohide_zip: pathlib.Path,
    fsck_erofs: pathlib.Path,
) -> dict:
    for p in (hos2_zip, system_img, boot_img, autohide_zip):
        if not p.is_file():
            raise FileNotFoundError(f'Missing required input: {p}')

    sys_size = system_img.stat().st_size
    if not (0 < sys_size <= STOCK_SYSTEM_LIMIT) or sys_size % 4096 != 0:
        raise ValueError(f'Invalid system.img size: {sys_size}')
    with system_img.open('rb') as f:
        hdr = f.read(4096)
    if struct.unpack_from('<I', hdr, 1024)[0] != EROFS_MAGIC:
        raise ValueError('system.img is not a valid EROFS image')
    if fsck_erofs.is_file():
        print(f'Running fsck.erofs on {system_img.name}...')
        res = subprocess.run([str(fsck_erofs), str(system_img)], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f'fsck.erofs failed:\n{res.stdout}\n{res.stderr}')

    boot_size = boot_img.stat().st_size
    if not (0 < boot_size <= STOCK_BOOT_LIMIT):
        raise ValueError(f'Invalid boot.img size: {boot_size}')
    with boot_img.open('rb') as f:
        bhdr = f.read(64)
    if bhdr[:8] != b'ANDROID!':
        raise ValueError('boot.img missing ANDROID! magic')

    return {
        'system.img': {'size': sys_size, 'sha256': sha256_file(system_img)},
        'boot.img': {'size': boot_size, 'sha256': sha256_file(boot_img), 'source': boot_img.name},
        'autohide.zip': {'size': autohide_zip.stat().st_size, 'sha256': sha256_file(autohide_zip)},
    }


def build_system_new_dat_br_parts(system_img: pathlib.Path, out_dir: pathlib.Path) -> list[tuple[str, str, pathlib.Path, int]]:
    """Split raw 4K-aligned system.img into 2 <2GiB brotli parts + matching version-4 transfer.lists."""
    sys_size = system_img.stat().st_size
    assert sys_size % 4096 == 0, f'system.img size {sys_size} is not 4096-byte aligned'
    total_blocks = sys_size // 4096
    mid_block = total_blocks // 2
    ranges = [(1, 0, mid_block), (2, mid_block, total_blocks)]

    results = []
    full_src_hash = hashlib.sha256()
    full_chk_hash = hashlib.sha256()
    total_chk_bytes = 0

    with system_img.open('rb') as fin:
        for idx, start_blk, end_blk in ranges:
            part_blocks = end_blk - start_blk
            part_bytes = part_blocks * 4096
            out_br = out_dir / f'system{idx}.new.dat.br'

            lines = ['4', str(part_blocks), '0', '0']
            chunk_blocks = 4096
            for s in range(start_blk, end_blk, chunk_blocks):
                e = min(s + chunk_blocks, end_blk)
                lines.append(f'new 2,{s},{e}')
            transfer_list = '\n'.join(lines) + '\n'

            print(f'Compressing system part {idx}/2 (blocks {start_blk}..{end_blk}, {part_bytes:,} bytes) -> {out_br.name}...')
            comp = brotli.Compressor(quality=1)
            remaining = part_bytes
            with out_br.open('wb') as fout:
                while remaining > 0:
                    buf = fin.read(min(4 * 1024 * 1024, remaining))
                    if not buf:
                        raise EOFError('Unexpected EOF reading system.img')
                    remaining -= len(buf)
                    full_src_hash.update(buf)
                    out = comp.process(buf)
                    if out:
                        fout.write(out)
                tail = comp.finish()
                if tail:
                    fout.write(tail)

            br_size = out_br.stat().st_size
            assert br_size < 0x7FFFFFFF, f'{out_br.name} exceeds 2 GiB ({br_size})'
            print(f'  Built {out_br.name}: {br_size:,} bytes ({br_size / (1024**3):.2f} GiB)')

            decomp = brotli.Decompressor()
            chk_part = 0
            with out_br.open('rb') as fchk:
                while True:
                    buf = fchk.read(4 * 1024 * 1024)
                    if not buf:
                        break
                    dec = decomp.process(buf)
                    if dec:
                        full_chk_hash.update(dec)
                        chk_part += len(dec)
            if chk_part != part_bytes:
                raise RuntimeError(f'Brotli part {idx} size mismatch: {chk_part} vs {part_bytes}')
            total_chk_bytes += chk_part
            results.append((f'system{idx}', transfer_list, out_br, br_size))

    if total_chk_bytes != sys_size or full_chk_hash.hexdigest() != full_src_hash.hexdigest():
        raise RuntimeError(f'Brotli full roundtrip mismatch: {total_chk_bytes} vs {sys_size}')
    print(f'  Brotli 2-part integrity OK ({total_chk_bytes:,} bytes, sha256={full_chk_hash.hexdigest()[:16]}...)')
    return results


def split_file(src: pathlib.Path, out_dir: pathlib.Path, part_size: int) -> list[pathlib.Path]:
    parts: list[pathlib.Path] = []
    idx = 1
    with src.open('rb') as fin:
        while True:
            part_path = out_dir / f'{src.name}.{idx:03d}'
            written = 0
            with part_path.open('wb') as fout:
                while written < part_size:
                    buf = fin.read(min(4 * 1024 * 1024, part_size - written))
                    if not buf:
                        break
                    fout.write(buf)
                    written += len(buf)
            if written == 0:
                part_path.unlink(missing_ok=True)
                break
            parts.append(part_path)
            idx += 1
    return parts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hos2-zip', type=pathlib.Path, default=ROOT / 'downloads/Hyper.OS.2.0.120.ULKCNXM.zip')
    parser.add_argument('--system-img', type=pathlib.Path, default=ROOT / 'artifacts/experimental/spes-v1/system.img')
    parser.add_argument('--boot-img', type=pathlib.Path, default=ROOT / 'artifacts/experimental/spes-v1/boot-v1.6-lkgeek-oss-cam-mglru-15w.img')
    parser.add_argument('--autohide-zip', type=pathlib.Path, default=ROOT / 'work/spes/release_v1.7/wayne-hos4-autohide-ksu-module.zip')
    parser.add_argument('--fsck-erofs', type=pathlib.Path, default=ROOT.parent / 'erofs-tools/fsck.erofs.exe')
    parser.add_argument('--out-dir', type=pathlib.Path, default=ROOT / 'artifacts/releases/v1.9-slim')
    parser.add_argument('--zip-name', default='wayne-hyperos4-v1.9-slim-twrp-full.zip')
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    meta = verify_inputs(args.hos2_zip, args.system_img, args.boot_img, args.autohide_zip, args.fsck_erofs)

    out_zip = args.out_dir / args.zip_name
    print(f'Building all-in-one TWRP ZIP: {out_zip}')
    with zipfile.ZipFile(args.hos2_zip, 'r') as zsrc, zipfile.ZipFile(
        out_zip, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=False
    ) as zdst:
        # 1. TWRP update-binary + our HyperOS 4 v1.9 updater-script
        zdst.writestr('META-INF/com/google/android/update-binary', zsrc.read('META-INF/com/google/android/update-binary'))
        zdst.writestr('META-INF/com/google/android/updater-script', UPDATER_SCRIPT.encode('utf-8'))

        # 2. Firmware images from HyperOS 2.0.120
        for info in zsrc.infolist():
            if info.filename.startswith('firmware-update/') and not info.is_dir():
                print(f'  + {info.filename} ({info.file_size:,} bytes)')
                zdst.writestr(info.filename, zsrc.read(info.filename), compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)

        # 3. Vendor (already Brotli-compressed -> STORE directly!)
        for vname in ('vendor.transfer.list', 'vendor.patch.dat', 'vendor.new.dat.br'):
            vinfo = zsrc.getinfo(vname)
            ctype = zipfile.ZIP_STORED if vname.endswith('.br') else zipfile.ZIP_DEFLATED
            print(f'  + {vname} ({vinfo.file_size:,} bytes, comp={ctype})')
            zi = zipfile.ZipInfo(vname)
            zi.compress_type = ctype
            with zsrc.open(vinfo, 'r') as fin, zdst.open(zi, 'w', force_zip64=False) as fout:
                shutil.copyfileobj(fin, fout, 4 * 1024 * 1024)

        # 4. Boot image
        print(f'  + boot.img ({args.boot_img.stat().st_size:,} bytes)')
        zdst.write(args.boot_img, arcname='boot.img', compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)

        # 5. System image as 2x <2GiB block_image_update parts (NO ZIP64 anywhere!)
        sys_parts = build_system_new_dat_br_parts(args.system_img, args.out_dir)
        for prefix, tlist, br_path, br_size in sys_parts:
            zdst.writestr(f'{prefix}.transfer.list', tlist.encode('utf-8'), compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
            zdst.writestr(f'{prefix}.patch.dat', b'', compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)
            print(f'  + {prefix}.new.dat.br ({br_size:,} bytes, STORED, non-ZIP64)...')
            zdst.write(br_path, arcname=f'{prefix}.new.dat.br', compress_type=zipfile.ZIP_STORED)
            br_path.unlink(missing_ok=True)

    zip_size = out_zip.stat().st_size
    zip_sha = sha256_file(out_zip)
    print(f'Built {out_zip.name}: {zip_size:,} bytes ({zip_size / (1024**3):.2f} GiB), sha256={zip_sha}')

    # Quick ZIP central directory + strict non-ZIP64 verification for Android libziparchive
    with zipfile.ZipFile(out_zip, 'r') as zchk:
        names = set(zchk.namelist())
        for req in (
            'META-INF/com/google/android/update-binary',
            'META-INF/com/google/android/updater-script',
            'system1.transfer.list', 'system1.patch.dat', 'system1.new.dat.br',
            'system2.transfer.list', 'system2.patch.dat', 'system2.new.dat.br',
            'boot.img', 'vendor.new.dat.br', 'firmware-update/NON-HLOS.bin',
        ):
            assert req in names, f'Missing {req} in output ZIP'
        for info in zchk.infolist():
            assert info.extract_version <= 20 and not info.extra, (
                f'Unexpected ZIP64/extra on {info.filename}: ver={info.extract_version} extra={info.extra.hex()}'
            )
    print('  Strict non-ZIP64 check PASSED (100% Android libziparchive compatible!)')

    # Copy companion AutoHide module
    out_autohide = args.out_dir / 'wayne-hos4-autohide-ksu-module.zip'
    shutil.copy2(args.autohide_zip, out_autohide)

    # Split into <1.9 GB parts for GitHub Releases
    print(f'Splitting {out_zip.name} into {PART_SIZE:,}-byte parts...')
    parts = split_file(out_zip, args.out_dir, PART_SIZE)
    part_records = []
    for p in parts:
        psha = sha256_file(p)
        part_records.append({'name': p.name, 'size': p.stat().st_size, 'sha256': psha})
        print(f'  Part: {p.name} ({p.stat().st_size:,} bytes) sha256={psha}')

    # Write SHA256SUMS.txt
    sums_lines = [f'{zip_sha}  {out_zip.name}']
    for pr in part_records:
        sums_lines.append(f"{pr['sha256']}  {pr['name']}")
    sums_lines.append(f"{meta['autohide.zip']['sha256']}  {out_autohide.name}")
    (args.out_dir / 'SHA256SUMS.txt').write_text('\n'.join(sums_lines) + '\n', encoding='utf-8')

    # Write build manifest JSON
    manifest = {
        'version': 'v1.9',
        'zip_name': out_zip.name,
        'zip_size': zip_size,
        'zip_sha256': zip_sha,
        'under_4gib': zip_size < 4 * 1024**3,
        'parts': part_records,
        'inputs': meta,
    }
    (args.out_dir / 'release-manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print('ALL DONE:', json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
