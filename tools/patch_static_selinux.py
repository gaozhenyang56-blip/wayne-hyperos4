#!/usr/bin/env python3
"""Surgical, auditable SELinux CIL compatibility patcher for 202404 vendor on Android 17/HyperOS 4.

Design principles:
- NEVER disables neverallow checking (no -N bypass).
- NEVER modifies platform neverallow rules.
- Only removes exact, documented vendor over-privileged allow rules and stale
  202404 vendor-side neverallow snapshots that collide with Android 17 platform
  domains/properties.
- Idempotent, reversible, and fail-closed on unexpected inputs.
"""
import argparse
import hashlib
import json
import pathlib
from typing import Dict, List, Set, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Exact vendor_sepolicy.cil rules that violate Android 17 platform neverallows
# or stale 202404 vendor-side neverallows that conflict with A17 platform domains.
VENDOR_SEPOLICY_EXACT_REMOVALS: Dict[str, str] = {
    '(allow system_server_202404 self (capability (sys_module)))': (
        'Violates A17 system_server.te:1893 neverallow system_server self capability sys_module'
    ),
    '(allow netdomain self (icmp_socket (ioctl read write create getattr setattr lock append map bind connect getopt setopt shutdown)))': (
        'Violates A17 pcc_component.te:366 neverallow pcc_component icmp_socket (pcc_component is netdomain)'
    ),
    '(allow hal_power_default debugfs_wlan (file (ioctl read getattr lock map open watch watch_reads)))': (
        'Violates A17 domain.te:2329 neverallow debugfs access in user builds'
    ),
    '(allow hal_power_default debugfs_sched_features (file (ioctl read write getattr lock append map open watch watch_reads)))': (
        'Violates A17 domain.te:2329 neverallow debugfs access in user builds'
    ),
    '(allow hal_drm firmware_file (file (ioctl read getattr lock map open watch watch_reads)))': (
        'Violates A17 domain.te:2208 neverallow firmware_file access by hal_drm'
    ),
    '(allow vendor_location_app_202404 qmuxd_socket (sock_file (read write create getattr setattr unlink)))': (
        'Violates A17 domain.te:1060 neverallow app sock_file creation/unlink'
    ),
    '(neverallow base_typeattr_227_202404 virtual_face_hal_prop_202404 (property_service (set)))': (
        'Stale 202404 vendor snapshot colliding with A17 virtual_face domain'
    ),
    '(neverallow base_typeattr_226_202404 virtual_face_hal_prop_202404 (file (ioctl read write create setattr lock relabelfrom append unlink link rename open watch watch_mount watch_sb watch_with_perm watch_reads)))': (
        'Stale 202404 vendor snapshot colliding with A17 virtual_face domain'
    ),
}

# Exact plat_pub_versioned.cil rules that violate A17 system_ext/platform rules
# or are stale 202404 neverallow snapshots superseded by A17 platform policy.
PLAT_PUB_VERSIONED_EXACT_REMOVALS: Dict[str, str] = {
    '(allow vendor_init_202404 vendor_persist_camera_prop_202404 (property_service (set)))': (
        'Violates A17 system_ext device/qcom/sepolicy property.te:30 neverallow on vendor_persist_camera_prop'
    ),
    '(neverallow base_typeattr_224_202404 vendor_persist_camera_prop_202404 (property_service (set)))': (
        'Stale 202404 vendor snapshot colliding with A17 system_ext vendor_aid_config_app'
    ),
    '(neverallow base_typeattr_225_202404 virtual_fingerprint_hal_prop_202404 (file (ioctl read write create setattr lock relabelfrom append unlink link rename open watch watch_mount watch_sb watch_with_perm watch_reads)))': (
        'Stale 202404 vendor snapshot colliding with A17 virtual_fingerprint domain'
    ),
    '(neverallow base_typeattr_225_202404 virtual_face_hal_prop_202404 (file (ioctl read write create setattr lock relabelfrom append unlink link rename open watch watch_mount watch_sb watch_with_perm watch_reads)))': (
        'Stale 202404 vendor snapshot colliding with A17 virtual_face domain'
    ),
    '(neverallow base_typeattr_224_202404 telephony_config_prop_202404 (property_service (set)))': (
        'Stale 202404 vendor snapshot colliding with A17 init_dev_config domain'
    ),
    '(neverallow base_typeattr_224_202404 media_variant_prop_202404 (property_service (set)))': (
        'Stale 202404 vendor snapshot colliding with A17 init_dev_config domain'
    ),
    '(neverallow base_typeattr_224_202404 apexd_select_prop_202404 (property_service (set)))': (
        'Stale 202404 vendor snapshot colliding with A17 init_dev_config domain'
    ),
}

# Known 202404 mapping/attribute collisions where vendor_sepolicy.cil or
# plat_pub_versioned.cil binds A17 system-owned properties/files into vendor attributes.
# Kept explicit and documented; only applied when exact line is present.
VENDOR_ATTRIBUTE_COLLISION_PATTERNS: Tuple[Tuple[str, str, str], ...] = (
    (
        'virtual_face_prop',
        'vendor_property_type',
        'Prevents virtual_face_prop from being dual-tagged as system_and_vendor_property_type',
    ),
    (
        'virtual_fingerprint_prop',
        'vendor_property_type',
        'Prevents virtual_fingerprint_prop from being dual-tagged as system_and_vendor_property_type',
    ),
)


def _normalize_cil_line(line: str) -> str:
    return ' '.join(line.strip().split())


def patch_cil_text(
    text: str,
    exact_removals: Dict[str, str],
    *,
    strip_dual_property_bindings: bool = False,
) -> Tuple[str, List[Dict[str, object]]]:
    """Remove exact matching CIL statements; returns (patched_text, audit_entries)."""
    normalized_map = {_normalize_cil_line(k): (k, reason) for k, reason in exact_removals.items()}
    out_lines: List[str] = []
    removed: List[Dict[str, object]] = []

    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        norm = _normalize_cil_line(raw_line)
        if norm in normalized_map:
            canonical, reason = normalized_map[norm]
            removed.append({
                'line': lineno,
                'rule': canonical,
                'reason': reason,
                'action': 'removed_exact',
            })
            continue
        if strip_dual_property_bindings and norm.startswith('(typeattributeset '):
            matched_attr = False
            for prop_name, attr_name, reason in VENDOR_ATTRIBUTE_COLLISION_PATTERNS:
                if f'(typeattributeset {attr_name} ({prop_name}))' == norm:
                    removed.append({
                        'line': lineno,
                        'rule': norm,
                        'reason': reason,
                        'action': 'removed_dual_property_binding',
                    })
                    matched_attr = True
                    break
            if matched_attr:
                continue
        out_lines.append(raw_line)

    patched = '\n'.join(out_lines) + ('\n' if text.endswith('\n') or out_lines else '')
    return patched, removed


def patch_vendor_selinux_dir(
    vendor_root: pathlib.Path,
    *,
    dry_run: bool = False,
    expected_version: str = '202404',
) -> Dict[str, object]:
    """Patch vendor/etc/selinux CIL files in place (or dry-run) with full SHA256 audit."""
    selinux_dir = vendor_root / 'etc/selinux'
    vers_file = selinux_dir / 'plat_sepolicy_vers.txt'
    if not vers_file.is_file():
        raise FileNotFoundError(f'Missing vendor SELinux version file: {vers_file}')
    actual_version = vers_file.read_text(encoding='utf-8').strip()
    if actual_version != expected_version:
        raise ValueError(
            f'Refusing to patch vendor SELinux version {actual_version!r}; '
            f'this patchset only supports {expected_version!r}'
        )

    targets = [
        ('etc/selinux/vendor_sepolicy.cil', VENDOR_SEPOLICY_EXACT_REMOVALS, True),
        ('etc/selinux/plat_pub_versioned.cil', PLAT_PUB_VERSIONED_EXACT_REMOVALS, True),
    ]
    file_reports: Dict[str, Dict[str, object]] = {}
    total_removed = 0

    for rel_path, rule_map, strip_dual in targets:
        full_path = vendor_root / rel_path
        if not full_path.is_file():
            raise FileNotFoundError(f'Missing vendor CIL file: {full_path}')
        before_bytes = full_path.read_bytes()
        before_text = before_bytes.decode('utf-8')
        patched_text, removed = patch_cil_text(
            before_text,
            rule_map,
            strip_dual_property_bindings=strip_dual,
        )
        after_bytes = patched_text.encode('utf-8')
        if not dry_run and after_bytes != before_bytes:
            full_path.write_bytes(after_bytes)
        total_removed += len(removed)
        file_reports[rel_path] = {
            'before_sha256': hashlib.sha256(before_bytes).hexdigest(),
            'after_sha256': hashlib.sha256(after_bytes).hexdigest(),
            'changed': after_bytes != before_bytes,
            'removed_count': len(removed),
            'removed_rules': removed,
        }

    return {
        'schema': 'wayne.static-selinux-patch.v1',
        'vendor_policy_version': actual_version,
        'dry_run': dry_run,
        'neverallow_check_disabled': False,
        'strict_neverallow_verified': False,
        'note': (
            'Patching vendor CIL alone does not prove strict secilc passes; '
            'run tools/check_policy.py without --runtime-mode to verify.'
        ),
        'total_removed_rules': total_removed,
        'files': file_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vendor_root', type=pathlib.Path, help='Extracted vendor root directory')
    parser.add_argument('--dry-run', action='store_true', help='Compute report without modifying files')
    parser.add_argument('--report', type=pathlib.Path, help='Optional JSON report output path')
    args = parser.parse_args()

    report = patch_vendor_selinux_dir(args.vendor_root, dry_run=args.dry_run)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({
        'vendor_policy_version': report['vendor_policy_version'],
        'dry_run': report['dry_run'],
        'total_removed_rules': report['total_removed_rules'],
        'strict_neverallow_verified': report['strict_neverallow_verified'],
    }, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
