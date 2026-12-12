#!/usr/bin/env python3
"""Read-only ADB device sampler for Chinese Xiaomi 6X (wayne).

Strictly read-only: NEVER flashes, writes partitions, formats userdata,
changes properties, or reboots the device.
"""
import argparse
import datetime
import json
import pathlib
import re
import shutil
import subprocess
from typing import Callable, Dict, List, Optional, Tuple

from install_static_wayne import STOCK

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Explicit allowlist of read-only shell commands.
READ_ONLY_PROPS = (
    'ro.product.device',
    'ro.product.model',
    'ro.product.vendor.device',
    'ro.build.fingerprint',
    'ro.build.version.release',
    'ro.boot.hardware',
    'ro.bootmode',
    'ro.boot.slot_suffix',
    'ro.boot.dynamic_partitions',
    'ro.crypto.state',
    'ro.crypto.type',
    'ro.vndk.version',
)

FORBIDDEN_TOKENS = (
    'flash',
    'format',
    'erase',
    'reboot',
    'setprop',
    'rm ',
    'dd ',
    'mkfs',
    'remount',
    'fastboot',
)

KERNEL_CONFIG_KEYS = (
    'CONFIG_EROFS_FS',
    'CONFIG_FS_ENCRYPTION',
    'CONFIG_CRYPTO_DEV_QCOM_ICE',
    'CONFIG_DM_DEFAULT_KEY',
    'CONFIG_ANDROID_BINDER_IPC',
    'CONFIG_SECURITY_SELINUX',
    'CONFIG_OVERLAY_FS',
)


def find_adb(explicit: Optional[str] = None) -> str:
    """Locate adb binary from explicit argument, PATH, or sibling platform-tools."""
    if explicit:
        path = pathlib.Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f'Specified adb not found: {explicit}')
        return str(path)
    in_path = shutil.which('adb')
    if in_path:
        return in_path
    sibling = ROOT.parent / 'platform-tools' / 'adb.exe'
    if sibling.is_file():
        return str(sibling)
    sibling_unix = ROOT.parent / 'platform-tools' / 'adb'
    if sibling_unix.is_file():
        return str(sibling_unix)
    raise FileNotFoundError('adb not found in PATH or ../platform-tools')


def assert_read_only_argv(argv: List[str]) -> None:
    """Fail-closed guard ensuring no flashing or mutating command is ever issued."""
    joined = ' '.join(argv).lower()
    for token in FORBIDDEN_TOKENS:
        if token in joined:
            raise ValueError(f'Blocked non-read-only command token: {token!r}')


def redact_sensitive(text: str) -> str:
    """Redact serial numbers and obvious hardware identifiers from captured text."""
    text = re.sub(
        r'(androidboot\.serialno=)([^\s]+)',
        r'\1<REDACTED>',
        text,
    )
    text = re.sub(
        r'(androidboot\.wifimacaddr=)([^\s]+)',
        r'\1<REDACTED>',
        text,
    )
    text = re.sub(
        r'(androidboot\.btmacaddr=)([^\s]+)',
        r'\1<REDACTED>',
        text,
    )
    return text


def parse_fstab_userdata(fstab_text: str) -> Dict[str, object]:
    """Extract userdata mount/encryption flags from vendor fstab.qcom."""
    entries = []
    for raw in fstab_text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if len(parts) >= 5 and parts[1] == '/data':
            fs_mgr_flags = parts[4]
            entries.append({
                'src': parts[0],
                'mnt_point': parts[1],
                'fs_type': parts[2],
                'mnt_flags': parts[3],
                'fs_mgr_flags': fs_mgr_flags,
                'has_fileencryption': 'fileencryption=' in fs_mgr_flags,
                'has_encryptable': 'encryptable=' in fs_mgr_flags,
                'has_metadata_encryption': 'metadata_encryption' in fs_mgr_flags,
                'has_keydirectory_metadata': 'keydirectory=/metadata' in fs_mgr_flags,
            })
    return {
        'userdata_entries': entries,
        'has_metadata_mount': any(
            len(r.split()) >= 2 and r.split()[1] == '/metadata'
            for r in fstab_text.splitlines()
            if r.strip() and not r.strip().startswith('#')
        ),
    }


def parse_kernel_config(config_text: str) -> Dict[str, Optional[str]]:
    """Summarize key Android/HyperOS kernel config flags from /proc/config.gz."""
    found: Dict[str, Optional[str]] = {k: None for k in KERNEL_CONFIG_KEYS}
    for raw in config_text.splitlines():
        line = raw.strip()
        for key in KERNEL_CONFIG_KEYS:
            if line.startswith(key + '='):
                found[key] = line.split('=', 1)[1]
            elif line == f'# {key} is not set':
                found[key] = 'n'
    return found


def parse_filesystems_has_erofs(filesystems_text: str) -> bool:
    """Return True if /proc/filesystems lists erofs."""
    for line in filesystems_text.splitlines():
        tokens = line.split()
        if tokens and tokens[-1] == 'erofs':
            return True
    return False


class AdbReadOnlyRunner:
    """Thin wrapper around adb shell that enforces read-only commands."""

    def __init__(self, adb_path: str, serial: Optional[str] = None):
        self.adb_path = adb_path
        self.serial = serial

    def shell(self, *shell_args: str, timeout: int = 15) -> Tuple[int, str, str]:
        argv = [self.adb_path]
        if self.serial:
            argv.extend(['-s', self.serial])
        argv.append('shell')
        argv.extend(shell_args)
        assert_read_only_argv(argv)
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def collect_sample(
    runner: Callable[..., Tuple[int, str, str]],
    *,
    redact: bool = True,
    include_logcat: bool = False,
) -> Dict[str, object]:
    """Collect read-only device state and compute static-wayne compatibility signals."""

    def clean(value: str) -> str:
        return redact_sensitive(value) if redact else value

    props: Dict[str, str] = {}
    for prop in READ_ONLY_PROPS:
        rc, out, _ = runner('getprop', prop)
        props[prop] = clean(out) if rc == 0 else ''

    rc_uid, uid_out, _ = runner('id', '-u')
    is_root = rc_uid == 0 and uid_out.strip() == '0'

    def read_text_file(path: str) -> Optional[str]:
        rc, out, _ = runner('cat', path)
        if rc != 0 or not out:
            return None
        return clean(out)

    proc_version = read_text_file('/proc/version')
    proc_cmdline = read_text_file('/proc/cmdline')
    proc_filesystems = read_text_file('/proc/filesystems')
    proc_mounts = read_text_file('/proc/mounts')
    vendor_fstab = read_text_file('/vendor/etc/fstab.qcom')
    vendor_sepolicy_vers = read_text_file('/vendor/etc/selinux/plat_sepolicy_vers.txt')

    rc_ls, by_name_ls, _ = runner('ls', '-l', '/dev/block/bootdevice/by-name')
    if rc_ls != 0 or not by_name_ls:
        rc_ls, by_name_ls, _ = runner('ls', '-l', '/dev/block/by-name')
    by_name_listing = clean(by_name_ls) if rc_ls == 0 and by_name_ls else None

    # Optional kernel config summary if /proc/config.gz is readable
    rc_cfg, cfg_out, _ = runner('zcat', '/proc/config.gz')
    kernel_config_summary = (
        parse_kernel_config(cfg_out) if rc_cfg == 0 and cfg_out else None
    )

    # Physical partition byte sizes (only if root/recovery allows blockdev)
    partitions: Dict[str, Dict[str, object]] = {}
    for part, expected_bytes in STOCK.items():
        rc_link, node, _ = runner('readlink', '-f', f'/dev/block/bootdevice/by-name/{part}')
        node_path = node if rc_link == 0 and node.startswith('/dev/block/') else None
        actual_bytes: Optional[int] = None
        if is_root and node_path:
            rc_sz, sz_out, _ = runner('blockdev', '--getsize64', node_path)
            if rc_sz == 0 and sz_out.isdigit():
                actual_bytes = int(sz_out)
        partitions[part] = {
            'node': node_path,
            'reference_stock_bytes': expected_bytes,
            'actual_bytes': actual_bytes,
            'matches_stock_reference': (
                actual_bytes == expected_bytes if actual_bytes is not None else None
            ),
        }

    logcat_excerpt: Optional[str] = None
    if include_logcat:
        rc_log, log_out, _ = runner('logcat', '-b', 'all', '-d', '-s', 'vold', 'fs_mgr', 'init')
        if rc_log == 0 and log_out:
            lines = log_out.splitlines()[-200:]
            logcat_excerpt = clean('\n'.join(lines))

    fstab_analysis = parse_fstab_userdata(vendor_fstab) if vendor_fstab else None
    erofs_supported_runtime = (
        parse_filesystems_has_erofs(proc_filesystems) if proc_filesystems else None
    )

    device_name = props.get('ro.product.device', '')
    slot_suffix = props.get('ro.boot.slot_suffix', '')
    dynamic_flag = props.get('ro.boot.dynamic_partitions', '')

    assessment = {
        'is_wayne': device_name == 'wayne',
        'is_non_ab': slot_suffix == '',
        'is_static_layout_prop': dynamic_flag.lower() != 'true',
        'erofs_in_proc_filesystems': erofs_supported_runtime,
        'vendor_sepolicy_version': vendor_sepolicy_vers.strip() if vendor_sepolicy_vers else None,
        'matches_reference_sepolicy_202404': (
            vendor_sepolicy_vers.strip() == '202404' if vendor_sepolicy_vers else None
        ),
        'all_stock_partition_sizes_verified': all(
            p['matches_stock_reference'] is True for p in partitions.values()
        ),
        'root_shell_available': is_root,
    }

    return {
        'schema': 'wayne.readonly-device-sample.v1',
        'sampled_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'read_only': True,
        'flashing_performed': False,
        'redacted': redact,
        'props': props,
        'proc_version': proc_version,
        'proc_cmdline': proc_cmdline,
        'erofs_supported_runtime': erofs_supported_runtime,
        'kernel_config_summary': kernel_config_summary,
        'vendor_sepolicy_version': assessment['vendor_sepolicy_version'],
        'vendor_fstab_analysis': fstab_analysis,
        'partitions': partitions,
        'by_name_listing_present': by_name_listing is not None,
        'proc_mounts_present': proc_mounts is not None,
        'logcat_excerpt': logcat_excerpt,
        'assessment': assessment,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', help='Explicit path to adb executable')
    parser.add_argument('--serial', help='ADB device serial (optional if only one device)')
    parser.add_argument(
        '--output',
        type=pathlib.Path,
        default=ROOT / 'research/device-sample/wayne-readonly-sample.json',
        help='Path to write JSON sample report',
    )
    parser.add_argument('--no-redact', action='store_true', help='Do not redact serial/MAC tokens')
    parser.add_argument('--include-logcat', action='store_true', help='Capture last 200 vold/fs_mgr/init logcat lines')
    args = parser.parse_args()

    adb_path = find_adb(args.adb)
    runner = AdbReadOnlyRunner(adb_path, args.serial)
    report = collect_sample(
        runner.shell,
        redact=not args.no_redact,
        include_logcat=args.include_logcat,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({
        'output': str(args.output),
        'read_only': report['read_only'],
        'flashing_performed': report['flashing_performed'],
        'assessment': report['assessment'],
    }, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
