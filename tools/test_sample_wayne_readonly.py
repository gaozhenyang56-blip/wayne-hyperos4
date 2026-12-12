#!/usr/bin/env python3
"""Offline unit tests for tools/sample_wayne_readonly.py."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sample_wayne_readonly as sampler


class ReadOnlySamplerTests(unittest.TestCase):
    def test_forbidden_commands_blocked(self):
        for bad in (
            ['adb', 'reboot', 'bootloader'],
            ['fastboot', 'flash', 'boot', 'boot.img'],
            ['adb', 'shell', 'setprop', 'ro.debuggable', '1'],
            ['adb', 'shell', 'dd if=/dev/zero of=/dev/block/mmcblk0p1'],
            ['adb', 'shell', 'mount -o remount,rw /vendor'],
        ):
            with self.assertRaises(ValueError):
                sampler.assert_read_only_argv(bad)

    def test_redaction_strips_serial_and_mac(self):
        raw = 'androidboot.hardware=qcom androidboot.serialno=1234abcd androidboot.wifimacaddr=aa:bb:cc:dd:ee:ff'
        redacted = sampler.redact_sensitive(raw)
        self.assertIn('androidboot.serialno=<REDACTED>', redacted)
        self.assertIn('androidboot.wifimacaddr=<REDACTED>', redacted)
        self.assertNotIn('1234abcd', redacted)
        self.assertNotIn('aa:bb:cc:dd:ee:ff', redacted)

    def test_collect_sample_stock_static_wayne_root(self):
        responses = {
            ('getprop', 'ro.product.device'): (0, 'wayne', ''),
            ('getprop', 'ro.product.model'): (0, 'MI 6X', ''),
            ('getprop', 'ro.product.vendor.device'): (0, 'wayne', ''),
            ('getprop', 'ro.build.fingerprint'): (0, 'Xiaomi/wayne/wayne:9/PKQ1.180904.001/V12.0.2.0:user/release-keys', ''),
            ('getprop', 'ro.build.version.release'): (0, '9', ''),
            ('getprop', 'ro.boot.hardware'): (0, 'qcom', ''),
            ('getprop', 'ro.bootmode'): (0, 'normal', ''),
            ('getprop', 'ro.boot.slot_suffix'): (0, '', ''),
            ('getprop', 'ro.boot.dynamic_partitions'): (0, '', ''),
            ('getprop', 'ro.crypto.state'): (0, 'encrypted', ''),
            ('getprop', 'ro.crypto.type'): (0, 'file', ''),
            ('getprop', 'ro.vndk.version'): (0, '28', ''),
            ('id', '-u'): (0, '0', ''),
            ('cat', '/proc/version'): (0, 'Linux version 4.19.315-wayne', ''),
            ('cat', '/proc/cmdline'): (0, 'androidboot.hardware=qcom androidboot.serialno=SECRET99', ''),
            ('cat', '/proc/filesystems'): (0, 'nodev\tsysfs\n\text4\n\terofs\n', ''),
            ('cat', '/proc/mounts'): (0, '/dev/block/mmcblk0p55 /system ext4 ro 0 0', ''),
            ('cat', '/vendor/etc/fstab.qcom'): (
                0,
                '/dev/block/bootdevice/by-name/userdata /data ext4 noatime,nosuid,nodev wait,check,fileencryption=ice\n',
                '',
            ),
            ('cat', '/vendor/etc/selinux/plat_sepolicy_vers.txt'): (0, '28.0', ''),
            ('ls', '-l', '/dev/block/bootdevice/by-name'): (0, 'lrwxrwxrwx system -> /dev/block/mmcblk0p55', ''),
            ('zcat', '/proc/config.gz'): (0, 'CONFIG_EROFS_FS=y\n# CONFIG_DM_DEFAULT_KEY is not set\nCONFIG_SECURITY_SELINUX=y\n', ''),
            ('readlink', '-f', '/dev/block/bootdevice/by-name/system'): (0, '/dev/block/mmcblk0p55', ''),
            ('readlink', '-f', '/dev/block/bootdevice/by-name/vendor'): (0, '/dev/block/mmcblk0p56', ''),
            ('readlink', '-f', '/dev/block/bootdevice/by-name/boot'): (0, '/dev/block/mmcblk0p51', ''),
            ('blockdev', '--getsize64', '/dev/block/mmcblk0p55'): (0, '3221225472', ''),
            ('blockdev', '--getsize64', '/dev/block/mmcblk0p56'): (0, '2147483648', ''),
            ('blockdev', '--getsize64', '/dev/block/mmcblk0p51'): (0, '67108864', ''),
        }

        def fake_runner(*args, **kwargs):
            return responses.get(args, (1, '', 'not found'))

        report = sampler.collect_sample(fake_runner, redact=True, include_logcat=False)
        self.assertTrue(report['read_only'])
        self.assertFalse(report['flashing_performed'])
        self.assertNotIn('SECRET99', report['proc_cmdline'])
        self.assertTrue(report['assessment']['is_wayne'])
        self.assertTrue(report['assessment']['is_non_ab'])
        self.assertTrue(report['assessment']['is_static_layout_prop'])
        self.assertTrue(report['assessment']['erofs_in_proc_filesystems'])
        self.assertEqual(report['assessment']['vendor_sepolicy_version'], '28.0')
        self.assertFalse(report['assessment']['matches_reference_sepolicy_202404'])
        self.assertTrue(report['assessment']['all_stock_partition_sizes_verified'])
        self.assertEqual(report['kernel_config_summary']['CONFIG_EROFS_FS'], 'y')
        self.assertEqual(report['kernel_config_summary']['CONFIG_DM_DEFAULT_KEY'], 'n')
        self.assertTrue(report['vendor_fstab_analysis']['userdata_entries'][0]['has_fileencryption'])

    def test_non_wayne_and_ab_detected(self):
        def fake_runner(*args, **kwargs):
            mapping = {
                ('getprop', 'ro.product.device'): (0, 'jasmine_sprout', ''),
                ('getprop', 'ro.boot.slot_suffix'): (0, '_a', ''),
                ('getprop', 'ro.boot.dynamic_partitions'): (0, 'true', ''),
                ('id', '-u'): (0, '2000', ''),
            }
            return mapping.get(args, (1, '', ''))

        report = sampler.collect_sample(fake_runner)
        self.assertFalse(report['assessment']['is_wayne'])
        self.assertFalse(report['assessment']['is_non_ab'])
        self.assertFalse(report['assessment']['is_static_layout_prop'])
        self.assertFalse(report['assessment']['all_stock_partition_sizes_verified'])


if __name__ == '__main__':
    unittest.main()
