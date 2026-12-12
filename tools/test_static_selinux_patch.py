#!/usr/bin/env python3
"""Offline unit tests for SELinux neverallow analyzer and surgical CIL patcher."""
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import analyze_selinux_neverallow as analyzer
import patch_static_selinux as patcher

ROOT = pathlib.Path(__file__).resolve().parent.parent


class SelinuxAnalysisAndPatchTests(unittest.TestCase):
    def test_analyze_real_compiler_log(self):
        log_path = ROOT / 'research/wayne-os4-policy/compiler.log'
        report = analyzer.analyze_file(log_path)
        summary = report['summary']
        self.assertEqual(summary['total_conflicts'], 25)
        self.assertEqual(summary['counts_by_category']['vendor_overprivilege_allow'], 6)
        self.assertEqual(summary['counts_by_category']['stale_vendor_neverallow_vs_new_platform'], 8)
        self.assertEqual(summary['counts_by_category']['platform_self_conflict_via_mapping'], 11)
        # Every single vendor_overprivilege_allow rule in compiler.log must be covered by the patcher
        covered = set(patcher.VENDOR_SEPOLICY_EXACT_REMOVALS) | set(patcher.PLAT_PUB_VERSIONED_EXACT_REMOVALS)
        for rule in summary['vendor_overprivilege_allow_rules']:
            self.assertIn(rule, covered, f'Uncovered vendor overprivilege allow: {rule}')
        # Every stale 202404 vendor neverallow must also be covered
        for rule in summary['stale_vendor_neverallow_rules']:
            self.assertIn(rule, covered, f'Uncovered stale vendor neverallow: {rule}')

    def test_patch_is_exact_and_idempotent(self):
        sample_vendor_cil = '\n'.join([
            '(type hal_power_default)',
            '(allow system_server_202404 self (capability (sys_module)))',
            '(allow hal_power_default sysfs (file (read open)))',
            '(allow hal_power_default debugfs_wlan (file (ioctl read getattr lock map open watch watch_reads)))',
            '(typeattributeset vendor_property_type (virtual_face_prop))',
        ]) + '\n'
        patched, removed = patcher.patch_cil_text(
            sample_vendor_cil,
            patcher.VENDOR_SEPOLICY_EXACT_REMOVALS,
            strip_dual_property_bindings=True,
        )
        self.assertEqual(len(removed), 3)
        self.assertIn('(allow hal_power_default sysfs (file (read open)))', patched)
        self.assertNotIn('sys_module', patched)
        self.assertNotIn('debugfs_wlan', patched)
        self.assertNotIn('virtual_face_prop', patched)

        # Second pass must be a no-op (idempotent)
        patched_twice, removed_twice = patcher.patch_cil_text(
            patched,
            patcher.VENDOR_SEPOLICY_EXACT_REMOVALS,
            strip_dual_property_bindings=True,
        )
        self.assertEqual(patched, patched_twice)
        self.assertEqual(removed_twice, [])

    def test_refuses_wrong_vendor_sepolicy_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            vendor_root = pathlib.Path(tmp)
            selinux_dir = vendor_root / 'etc/selinux'
            selinux_dir.mkdir(parents=True)
            (selinux_dir / 'plat_sepolicy_vers.txt').write_text('28.0\n', encoding='utf-8')
            (selinux_dir / 'vendor_sepolicy.cil').write_text('', encoding='utf-8')
            (selinux_dir / 'plat_pub_versioned.cil').write_text('', encoding='utf-8')
            with self.assertRaises(ValueError):
                patcher.patch_vendor_selinux_dir(vendor_root, dry_run=True)

    def test_dry_run_does_not_modify_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            vendor_root = pathlib.Path(tmp)
            selinux_dir = vendor_root / 'etc/selinux'
            selinux_dir.mkdir(parents=True)
            (selinux_dir / 'plat_sepolicy_vers.txt').write_text('202404\n', encoding='utf-8')
            orig = '(allow system_server_202404 self (capability (sys_module)))\n(type keep_me)\n'
            (selinux_dir / 'vendor_sepolicy.cil').write_text(orig, encoding='utf-8')
            (selinux_dir / 'plat_pub_versioned.cil').write_text('(type keep_pub)\n', encoding='utf-8')

            report = patcher.patch_vendor_selinux_dir(vendor_root, dry_run=True)
            self.assertEqual(report['total_removed_rules'], 1)
            self.assertFalse(report['strict_neverallow_verified'])
            self.assertEqual((selinux_dir / 'vendor_sepolicy.cil').read_text(encoding='utf-8'), orig)

            # Real run modifies only the matched line
            applied = patcher.patch_vendor_selinux_dir(vendor_root, dry_run=False)
            self.assertEqual(applied['total_removed_rules'], 1)
            self.assertEqual(
                (selinux_dir / 'vendor_sepolicy.cil').read_text(encoding='utf-8'),
                '(type keep_me)\n',
            )


if __name__ == '__main__':
    unittest.main()
