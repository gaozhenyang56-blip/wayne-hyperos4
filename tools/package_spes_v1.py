#!/usr/bin/env python3
"""Package wayne HyperOS 4 (spes donor + current HyperOS 2.0.120 baseline) v1 experimental release.

Strictly offline packaging and verification: NEVER flashes any device.
"""
import argparse
import hashlib
import json
import pathlib
import struct
import subprocess
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
STOCK = {'system': 3221225472, 'vendor': 2147483648, 'boot': 67108864}
EROFS_MAGIC = 0xE0F5E1E2
EXT4_MAGIC = 0xEF53
RELEASE_NAME = 'wayne-hyperos4-spes-v1-direct-upgrade'
PART_LIMIT = 1_900_000_000  # 1.9 GB per split part for GitHub Release compatibility


def sha256_file(path: pathlib.Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_built_images(img_dir: pathlib.Path, fsck_erofs: pathlib.Path | None = None) -> dict:
    """Verify magic headers, 4K alignment, size limits, and EROFS integrity."""
    records = {}
    for name, limit in STOCK.items():
        path = img_dir / f'{name}.img'
        if not path.is_file():
            raise FileNotFoundError(f'Missing built image: {path}')
        size = path.stat().st_size
        if not (0 < size <= limit):
            raise ValueError(f'{path.name} size {size:,} exceeds static limit {limit:,}')
        if size % 4096 != 0:
            raise ValueError(f'{path.name} size {size:,} is not 4096-byte aligned')

        with path.open('rb') as f:
            header = f.read(4096)

        if name == 'boot':
            if header[:8] != b'ANDROID!':
                raise ValueError('boot.img missing ANDROID! magic')
            hdr_ver = struct.unpack_from('<I', header, 40)[0]
            if hdr_ver != 0:
                raise ValueError(f'Expected Header v0 boot.img for wayne direct-upgrade, got v{hdr_ver}')
            fs_type = 'android-boot-v0'
        elif name == 'system':
            if struct.unpack_from('<I', header, 1024)[0] != EROFS_MAGIC:
                raise ValueError('system.img is not a valid EROFS image')
            if fsck_erofs and fsck_erofs.is_file():
                res = subprocess.run([str(fsck_erofs), str(path)], capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError(f'fsck.erofs failed on system.img:\n{res.stdout}\n{res.stderr}')
            fs_type = 'erofs-lz4hc'
        elif name == 'vendor':
            if struct.unpack_from('<H', header, 1080)[0] != EXT4_MAGIC:
                raise ValueError('vendor.img is not a valid EXT4 image')
            fs_type = 'ext4-stock-preserved'
        else:
            raise ValueError(f'Unexpected partition: {name}')

        records[f'{name}.img'] = {
            'partition': name,
            'filesystem': fs_type,
            'size': size,
            'limit_bytes': limit,
            'headroom_bytes': limit - size,
            'sha256': sha256_file(path),
        }
    return records


INSTALL_TXT_TEMPLATE = """小米 6X (wayne) HyperOS 4 第一版实验包（基于 spes 供体 + 当前 HyperOS 2.0.120 静态直升基线）
================================================================================

【重要声明】
1. 本包为离线构建的第一版实验产物（未真机实测），请务必在任何操作前完整备份用户数据及原厂 boot/system/vendor 分区。
2. 分区布局：严格保持国行小米 6X 原厂静态 Non-A/B 分区（system <= 3 GiB，vendor <= 2 GiB，boot <= 64 MiB），不改 GPT、不转动态分区、不格式化 userdata。
3. 镜像构成：
   - system.img：spes HyperOS 4 (Android 17 / SDK 37, OS4.0.0.17.XPACNXM) 合并精简 EROFS (lz4hc,9)，保留完整 UID/GID/权限/SELinux xattr，注入原厂 FCM 4 + 设备矩阵及 33.0 SELinux mapping。
   - vendor.img：完整保留自你当前 Hyper.OS.2.0.120.ULKCNXM（ext4，33.0 SELinux，target-level=4，/data 无加密 fstab.qcom 原样保留）。
   - boot.img：保留你当前 4.19.325-LKGeek-perf 内核与 Header v0 结构，仅将 DTB 中 /firmware/android/fstab/system 挂载类型由 ext4 精准改为 erofs（vendor 维持 ext4），并更新 ramdisk first-stage init 为 Android 17 init。
4. 跨大版本提示：由 Android 13 (HyperOS 2.0) 跨 4 个大版本直接升级至 Android 17 (HyperOS 4.0) 存在框架数据库迁移风险；首次开机请做好日志收集与回退准备。

【校验与合并步骤】
1. 核对所有分卷与 SHA256SUMS 一致；
2. 合并分卷为单个 ZIP 后解压（Windows PowerShell 示例）：
   cmd /c copy /b wayne-hyperos4-spes-v1-direct-upgrade.zip.001+wayne-hyperos4-spes-v1-direct-upgrade.zip.002 wayne-hyperos4-spes-v1-direct-upgrade.zip
3. 解压后可先离线校验镜像完整性（默认只校验，绝不刷机）：
   python tools/verify_spes_v1_package.py <解压目录>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--images-dir', type=pathlib.Path, default=ROOT / 'artifacts/experimental/spes-v1')
    parser.add_argument('--release-dir', type=pathlib.Path, default=ROOT / 'artifacts/releases/spes-v1')
    parser.add_argument('--fsck-erofs', type=pathlib.Path, default=ROOT.parent / 'erofs-tools/fsck.erofs.exe')
    args = parser.parse_args()

    records = verify_built_images(args.images_dir, args.fsck_erofs)
    boot_report = json.loads((args.images_dir / 'boot.img.json').read_text(encoding='utf-8'))
    sys_report = json.loads((args.images_dir / 'system.img.json').read_text(encoding='utf-8'))

    manifest = {
        'schema': 'wayne.spes-v1-direct-upgrade-manifest.v1',
        'name': RELEASE_NAME,
        'device': 'wayne',
        'layout': 'stock-size-static-non-ab',
        'direct_upgrade_from': {
            'file': 'Hyper.OS.2.0.120.ULKCNXM.zip',
            'sha256': '962485d2c9a7c78246d66c62b5773e8c9b299b269b23a3393299ea1c64b14b73',
            'vendor_sepolicy_version': '33.0',
            'vendor_vintf_target_level': 4,
            'userdata_encryption': 'none (unencrypted fstab.qcom preserved)',
        },
        'donor': {
            'file': 'hos4.0.0.17.wpacnxm_a17_spes.zip',
            'sha256': 'cec53dad779dc1e4c4477f24da00408a209a1d1d70fcbae25f1639b8f7e907c2',
            'android_release': '17',
            'sdk': '37',
            'mi_os_version': 'OS4.0.0.17.XPACNXM',
        },
        'images': records,
        'boot_adaptation': {
            'header_version': boot_report['header_version'],
            'patched_dtbs_count': boot_report['patched_dtbs_count'],
            'system_early_mount_fs': boot_report['system_early_mount_fs'],
            'vendor_early_mount_fs': boot_report['vendor_early_mount_fs'],
        },
        'system_adaptation': {
            'filesystem': sys_report['filesystem'],
            'compression': sys_report['compression'],
            'trimmed_directory_count': sys_report['trimmed_directory_count'],
            'total_files': sys_report['total_files'],
            'vintf_overlays': sys_report['vintf_overlays'],
        },
        'partition_table_changed': False,
        'userdata_formatted': False,
        'hardware_tested': False,
        'strict_33_0_selinux_compiled': False,
    }

    args.release_dir.mkdir(parents=True, exist_ok=True)
    stage_dir = args.release_dir / 'stage'
    stage_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = stage_dir / 'manifest.json'
    install_txt_path = stage_dir / 'INSTALL.txt'
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    install_txt_path.write_text(INSTALL_TXT_TEMPLATE, encoding='utf-8')

    # Build combined ZIP (STORED for already-compressed EROFS/boot, DEFLATED for ext4 vendor/text)
    full_zip = args.release_dir / f'{RELEASE_NAME}.zip'
    print(f'Creating release archive: {full_zip}')
    with zipfile.ZipFile(full_zip, 'w', allowZip64=True) as zf:
        zf.write(manifest_path, f'{RELEASE_NAME}/manifest.json', compress_type=zipfile.ZIP_DEFLATED)
        zf.write(install_txt_path, f'{RELEASE_NAME}/INSTALL.txt', compress_type=zipfile.ZIP_DEFLATED)
        zf.write(args.images_dir / 'boot.img', f'{RELEASE_NAME}/boot.img', compress_type=zipfile.ZIP_STORED)
        zf.write(args.images_dir / 'system.img', f'{RELEASE_NAME}/system.img', compress_type=zipfile.ZIP_STORED)
        zf.write(args.images_dir / 'vendor.img', f'{RELEASE_NAME}/vendor.img', compress_type=zipfile.ZIP_DEFLATED, compresslevel=1)

    # Verify ZIP integrity (CRC readback of all entries)
    print('Verifying ZIP CRC readback ...')
    with zipfile.ZipFile(full_zip, 'r') as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f'Corrupt ZIP entry detected: {bad}')

    # Split ZIP into <= 1.9 GB parts for easy sharing / GitHub Releases
    for old in args.release_dir.glob(f'{RELEASE_NAME}.zip.*'):
        old.unlink()
    parts = []
    with full_zip.open('rb') as src:
        idx = 1
        while True:
            part_path = args.release_dir / f'{RELEASE_NAME}.zip.{idx:03d}'
            written = 0
            h = hashlib.sha256()
            with part_path.open('wb') as dst:
                while written < PART_LIMIT:
                    chunk = src.read(min(8 * 1024 * 1024, PART_LIMIT - written))
                    if not chunk:
                        break
                    dst.write(chunk)
                    h.update(chunk)
                    written += len(chunk)
            if written == 0:
                part_path.unlink(missing_ok=True)
                break
            parts.append({'name': part_path.name, 'size': written, 'sha256': h.hexdigest()})
            idx += 1

    # Remove monolithic full_zip after splitting to save disk space (parts can be recombined cleanly)
    full_zip_size = full_zip.stat().st_size
    full_zip.unlink()

    sha_lines = [f"{p['sha256']}  {p['name']}" for p in parts]
    sha_lines.append(f"{sha256_file(manifest_path)}  manifest.json")
    sha_lines.append(f"{sha256_file(install_txt_path)}  INSTALL.txt")
    (args.release_dir / 'SHA256SUMS').write_text('\n'.join(sha_lines) + '\n', encoding='utf-8')

    summary = {
        'schema': 'wayne.spes-v1-release-summary.v1',
        'release_name': RELEASE_NAME,
        'full_zip_bytes': full_zip_size,
        'parts': parts,
        'images': records,
        'crc_readback_verified': True,
        'hardware_tested': False,
    }
    out_summary = ROOT / 'artifacts/spes-v1-candidate-package.json'
    out_summary.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
