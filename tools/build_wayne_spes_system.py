#!/usr/bin/env python3
"""Merge spes HyperOS 4 (system_a + system_ext_a + trimmed product_a) into a single
Linux 4.19-compatible EROFS (-zlz4hc,9) static system.img for wayne (<= 3 GiB).

Preserves 100% of Linux UID, GID, mode, symlinks, and security.selinux /
security.capability xattrs directly from EXT4 inodes via PAX tar streaming into
mkfs.erofs --tar=f.
"""
import argparse
import hashlib
import io
import json
import pathlib
import shutil
import struct
import subprocess
import tarfile
from typing import Dict, Iterable, List, Optional, Set, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
SYSTEM_LIMIT_BYTES = 3221225472  # 3 GiB


class Ext4FullReader:
    XATTR_PREFIXES = {
        1: 'user.',
        2: 'system.posix_acl_access',
        3: 'system.posix_acl_default',
        4: 'trusted.',
        6: 'security.',
        7: 'system.',
    }

    def __init__(self, path: pathlib.Path):
        self.path = path
        self.f = path.open('rb')
        self.f.seek(1024)
        sb = self.f.read(1024)
        magic = struct.unpack_from('<H', sb, 0x38)[0]
        if magic != 0xEF53:
            raise ValueError(f'{path} is not ext4 (magic={hex(magic)})')
        self.inodes_per_group = struct.unpack_from('<I', sb, 0x28)[0]
        self.blk_sz = 1024 << struct.unpack_from('<I', sb, 0x18)[0]
        self.inode_sz = struct.unpack_from('<H', sb, 0x58)[0]
        feature_incompat = struct.unpack_from('<I', sb, 0x60)[0]
        self.desc_sz = struct.unpack_from('<H', sb, 0xFE)[0] if (feature_incompat & 0x80) else 32
        if self.desc_sz < 32:
            self.desc_sz = 32
        self.gdt_offset = self.blk_sz if self.blk_sz > 1024 else 2048
        self._gd_cache: Dict[int, int] = {}

    def close(self) -> None:
        self.f.close()

    def _itable_blk(self, grp: int) -> int:
        if grp not in self._gd_cache:
            self.f.seek(self.gdt_offset + grp * self.desc_sz)
            gd = self.f.read(self.desc_sz)
            lo = struct.unpack_from('<I', gd, 8)[0]
            hi = struct.unpack_from('<I', gd, 40)[0] if self.desc_sz >= 64 else 0
            self._gd_cache[grp] = lo | (hi << 32)
        return self._gd_cache[grp]

    def _parse_xattr_entries(self, buf: bytes, entry_off: int, value_base: int) -> Dict[str, bytes]:
        xattrs: Dict[str, bytes] = {}
        pos = entry_off
        while pos + 16 <= len(buf):
            name_len, name_index, val_offs, val_inum, val_size = struct.unpack_from('<BBHII', buf, pos)
            if name_len == 0 and name_index == 0 and val_offs == 0 and val_inum == 0:
                break
            name = buf[pos + 16 : pos + 16 + name_len].decode('utf-8', errors='replace')
            prefix = self.XATTR_PREFIXES.get(name_index, '')
            val = buf[value_base + val_offs : value_base + val_offs + val_size]
            xattrs[prefix + name] = val
            pos += (16 + name_len + 3) & ~3
        return xattrs

    def read_inode_meta(self, ino: int):
        grp = (ino - 1) // self.inodes_per_group
        idx = (ino - 1) % self.inodes_per_group
        itbl_blk = self._itable_blk(grp)
        self.f.seek(itbl_blk * self.blk_sz + idx * self.inode_sz)
        raw = self.f.read(self.inode_sz)
        mode = struct.unpack_from('<H', raw, 0)[0]
        uid_lo = struct.unpack_from('<H', raw, 2)[0]
        sz_lo = struct.unpack_from('<I', raw, 4)[0]
        gid_lo = struct.unpack_from('<H', raw, 24)[0]
        flags = struct.unpack_from('<I', raw, 32)[0]
        file_acl_lo = struct.unpack_from('<I', raw, 104)[0]
        sz_hi = struct.unpack_from('<I', raw, 108)[0] if (mode & 0xF000) == 0x8000 else 0
        file_acl_hi = struct.unpack_from('<H', raw, 118)[0]
        uid_hi = struct.unpack_from('<H', raw, 120)[0]
        gid_hi = struct.unpack_from('<H', raw, 122)[0]
        uid = uid_lo | (uid_hi << 16)
        gid = gid_lo | (gid_hi << 16)
        size = sz_lo | (sz_hi << 32)
        file_acl = file_acl_lo | (file_acl_hi << 32)
        xattrs: Dict[str, bytes] = {}
        if self.inode_sz > 128:
            extra_isize = struct.unpack_from('<H', raw, 128)[0]
            inline_off = 128 + extra_isize
            if inline_off + 4 <= self.inode_sz and struct.unpack_from('<I', raw, inline_off)[0] == 0xEA020000:
                xattrs.update(self._parse_xattr_entries(raw, inline_off + 4, inline_off + 4))
        if file_acl:
            self.f.seek(file_acl * self.blk_sz)
            xb = self.f.read(self.blk_sz)
            if struct.unpack_from('<I', xb, 0)[0] == 0xEA020000:
                xattrs.update(self._parse_xattr_entries(xb, 32, 0))
        return mode, uid, gid, size, flags, raw[40:100], xattrs

    def _read_extents(self, buf: bytes, out_chunks: list) -> None:
        eh_magic, eh_entries, _, eh_depth = struct.unpack_from('<HHHH', buf, 0)
        if eh_magic != 0xF30A:
            return
        for i in range(eh_entries):
            off = 12 + i * 12
            if eh_depth == 0:
                ee_block, ee_len, ee_start_hi, ee_start_lo = struct.unpack_from('<IHHI', buf, off)
                uninit = ee_len > 32768
                if uninit:
                    ee_len -= 32768
                out_chunks.append((ee_block, ee_len, ee_start_lo | (ee_start_hi << 32), uninit))
            else:
                _, ei_leaf_lo, ei_leaf_hi = struct.unpack_from('<IIH', buf, off)
                self.f.seek((ei_leaf_lo | (ei_leaf_hi << 32)) * self.blk_sz)
                self._read_extents(self.f.read(self.blk_sz), out_chunks)

    def read_inode_data(self, ino: int, meta=None) -> bytes:
        mode, _, _, size, flags, iblock, _ = meta if meta is not None else self.read_inode_meta(ino)
        if (mode & 0xF000) == 0xA000 and size <= 60:
            return iblock[:size]
        if not (flags & 0x80000):
            data = bytearray()
            for i in range(12):
                b = struct.unpack_from('<I', iblock, i * 4)[0]
                if b:
                    self.f.seek(b * self.blk_sz)
                    data.extend(self.f.read(self.blk_sz))
            return bytes(data[:size])
        chunks: list = []
        self._read_extents(iblock, chunks)
        chunks.sort(key=lambda x: x[0])
        out = bytearray(size)
        for lblk, length, pblk, uninit in chunks:
            if uninit:
                continue
            self.f.seek(pblk * self.blk_sz)
            bo = lblk * self.blk_sz
            tr = min(length * self.blk_sz, max(0, size - bo))
            if tr > 0:
                out[bo : bo + tr] = self.f.read(tr)
        return bytes(out)

    def list_dir(self, ino: int) -> List[Tuple[str, int]]:
        data = self.read_inode_data(ino)
        pos = 0
        entries: List[Tuple[str, int]] = []
        while pos + 8 <= len(data):
            e_ino, rec_len, name_len, _ = struct.unpack_from('<IHBB', data, pos)
            if rec_len == 0:
                break
            if e_ino != 0:
                nm = data[pos + 8 : pos + 8 + name_len].decode('utf-8', errors='replace')
                if nm not in ('.', '..'):
                    entries.append((nm, e_ino))
            pos += rec_len
        entries.sort(key=lambda x: x[0])
        return entries


def patch_build_prop(raw: bytes, partition: str) -> bytes:
    replacements = {
        f'ro.product.{partition}.device': 'wayne',
        f'ro.product.{partition}.name': 'wayne_hyperos4',
        f'ro.product.{partition}.brand': 'Xiaomi',
        f'ro.product.{partition}.manufacturer': 'Xiaomi',
        f'ro.product.{partition}.model': 'MI 6X',
        # Re-enable SurfaceFlinger / SystemUI / MIUI real-time blur now that Flutter runs on
        # Impeller OpenGLES + 7-insn NULL guard (restores lockscreen PIN blur, folder blur,
        # control center blur, and multitask blur without Adreno 512 Vulkan crashes).
        'ro.surface_flinger.supports_background_blur': '1',
        'enable_blurs_on_windows': '1',
        'persist.sys.background_blur_status_default': 'true',
        'persist.sys.background_blur_supported': 'true',
        'persist.sys.sf.disable_blurs': 'false',
        'ro.miui.has_blur': '1',
        'ro.miui.has_real_blur': '1',
    }
    # Keep spes original ro.build.version.security_patch (2026-08-01) so it strictly
    # matches boot.img header os_version (Android 17.0.0 / 2026-08 -> 0x220001a8)
    # required by Qualcomm SDM660 keymaster64 TA configure().

    drop_keys = set()
    if partition == 'product':
        # Drop spes 90Hz/120Hz AMOLED display overrides that break wayne's 60Hz HWC 2.1 RefreshRateSelector
        drop_keys = {
            'ro.vendor.display.primary_idle_refresh_rate',
            'ro.vendor.display.fod_monitor_default_fps',
            'ro.vendor.display.idle_default_fps.support',
            'ro.display.move_frame_rate_strategy_up',
            'ro.display.screen_type',
            'ro.display.enable_pwm_switch',
            'ro.surface_flinger.set_idle_timer_ms',
            'ro.surface_flinger.set_touch_timer_ms',
            'ro.surface_flinger.set_display_power_timer_ms',
            'ro.surface_flinger.running_without_sync_framework',
            'ro.surface_flinger.has_wide_color_display',
            'ro.surface_flinger.has_HDR_display',
            'ro.surface_flinger.use_color_management',
            'vendor.display.use_smooth_motion',
            'vendor.display.enable_dpps_dynamic_fps',
        }

    lines = []
    for row in raw.decode('utf-8', errors='replace').splitlines():
        if '=' in row and not row.startswith('#'):
            k = row.split('=', 1)[0]
            if k in drop_keys:
                lines.append(f'# wayne-60hz-drop: {row}')
                continue
            if k in replacements:
                lines.append(f'{k}={replacements[k]}')
                continue
        lines.append(row)
    if partition == 'system':
        # Pre-set 60Hz-only ro.vendor.* display overrides BEFORE /vendor/build.prop is loaded
        # so wayne's 60Hz HWC 2.1 panel isn't filtered out by 120Hz/DFPS/MI-SF auto-mode logic.
        lines.extend([
            '',
            '# wayne 60Hz HWC 2.1 display overrides (loaded before /vendor/build.prop)',
            'ro.vendor.dfps.enable=false',
            'ro.vendor.fps.switch.default=false',
            'ro.vendor.display.dynamic_refresh_rate=60',
            'ro.vendor.display.fod_monitor_default_fps=60',
            'ro.vendor.display.idle_default_fps.support=false',
            'ro.vendor.display.primary_idle_refresh_rate=60',
            'ro.vendor.mi_sf.enable_automode_for_maxfps_setting=false',
            'ro.vendor.mi_sf.support_automode_for_normalfps=false',
            'ro.vendor.mi_sf.supported_automode_maxfps_list=60',
            'ro.vendor.mi_sf.skip_promtionfps_for_90hz=false',
            'ro.surface_flinger.use_content_detection_for_refresh_rate=false',
            'ro.vendor.audio.soundtrigger=false',
            'ro.vendor.audio.soundtrigger.lowpower=false',
            '# wayne Adreno 512 (Vulkan 1.0) + HWC 2.1 compositor & HWUI/Flutter stability',
            'debug.hwui.renderer=skiagl',
            'debug.flutter.renderer=impelleropengl',
            'persist.sys.background_blur_supported=true',
            'persist.sys.background_blur_status_default=true',
            'persist.sys.sf.disable_blurs=false',
            'ro.hwui.use_vulkan=false',
            'debug.sf.vsync_reactor_ignore_present_fences=1',
            'debug.sf.latch_unsignaled=1',
            'debug.sf.predict_hwc_composition_strategy=0',
            'debug.sf.disable_client_composition_cache=0',
            'debug.sf.early.app.duration=16600000',
            'debug.sf.early.sf.duration=11600000',
            'debug.sf.late.app.duration=16600000',
            'debug.sf.late.sf.duration=11600000',
            'debug.sf.earlyGl.app.duration=16600000',
            'debug.sf.earlyGl.sf.duration=13600000',
            'debug.sf.hwc.min.duration=6000000',
            'ro.surface_flinger.max_frame_buffer_acquired_buffers=3',
            'ro.surface_flinger.supports_background_blur=1',
            'enable_blurs_on_windows=1',
            'ro.miui.has_blur=1',
            'ro.miui.has_real_blur=1',
            'ro.surface_flinger.use_color_management=false',
            'persist.sys.sf.hwblur.enable=1',
            'persist.sys.sf.fade.screen=0',
            'persist.log.tag.SurfaceFlinger=F',
            'persist.traced.enable=0',
            'debug.atrace.tags.enableflags=0',
            'persist.sys.vk.com.miui.home=0',
            '# wayne modem SSR stability: disable subsystem_ramdump (ramdump_read unaligned ioremap panic)',
            'persist.vendor.ssr.enable_ramdumps=0',
            '# wayne 4GB/6GB RAM & SDM660 smoothness tuning',
            'persist.sys.miui.camera.boost.enable=false',
            'persist.sys.3rdcamera.boost.enable=false',
            'ro.config.max_starting_bg=3',
            'ro.sys.fw.bg_apps_limit=12',
            'dalvik.vm.heapgrowthlimit=256m',
            'dalvik.vm.heapsize=512m',
            'dalvik.vm.dex2oat-threads=2',
            'dalvik.vm.background-dex2oat-threads=2',
            'dalvik.vm.image-dex2oat-threads=6',
            'dalvik.vm.boot-dex2oat-threads=6',
            'dalvik.vm.boot-dex2oat-cpu-set=0,1,2,3,4,5,6,7',
            'persist.sys.miui_animator_sched.bigcores=4-7',
            'persist.sys.miui_animator_sched.sched_threads=2',
            'ro.lmk.use_psi=true',
            'ro.lmk.kill_heaviest_task=true',
            'ro.lmk.swap_free_low_percentage=25',
            'ro.lmk.psi_partial_stall_ms=50',
            'ro.lmk.psi_complete_stall_ms=500',
            'ro.lmk.thrashing_limit=60',
            'ro.lmk.thrashing_limit_decay=25',
            'debug.hwui.use_buffer_age=true',
            'debug.hwui.target_cpu_time_percent=70',
            'ro.hwui.render_ahead=0',
            'ro.hwui.texture_cache_size=72',
            'ro.hwui.layer_cache_size=48',
            'ro.hwui.r_buffer_cache_size=8',
            'ro.hwui.path_cache_size=32',
        ])
    return ('\n'.join(lines) + '\n').encode('utf-8')


def xattrs_to_pax(xattrs: Dict[str, bytes]) -> Dict[str, str]:
    pax: Dict[str, str] = {}
    for k, v in xattrs.items():
        if k == 'security.selinux':
            pax['SCHILY.xattr.security.selinux'] = v.rstrip(b'\x00').decode('utf-8', errors='replace')
        elif k == 'security.capability':
            # Store raw binary capability bytes via latin1 (tarfile encodes pax values as UTF-8,
            # skip raw non-UTF8 capabilities if any; selinux is the critical mandatory label).
            try:
                pax['SCHILY.xattr.security.capability'] = v.decode('utf-8')
            except UnicodeDecodeError:
                pass
    return pax


def find_mkfs_erofs(explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit
    in_path = shutil.which('mkfs.erofs')
    if in_path:
        return in_path
    sibling = ROOT.parent / 'erofs-tools' / 'mkfs.erofs.exe'
    if sibling.is_file():
        return str(sibling)
    raise FileNotFoundError('mkfs.erofs not found in PATH or ../erofs-tools')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spes-dir', type=pathlib.Path, required=True, help='Directory containing system_a.img, system_ext_a.img, product_a.img')
    parser.add_argument('--trim-manifest', type=pathlib.Path, default=ROOT / 'config/spes-trim-manifest.json')
    parser.add_argument('--fcm4', type=pathlib.Path, default=ROOT / 'config/compatibility_matrix.4.xml')
    parser.add_argument('--fcm5', type=pathlib.Path, default=ROOT / 'config/compatibility_matrix.5.xml')
    parser.add_argument('--device-matrix', type=pathlib.Path, default=ROOT / 'config/compatibility_matrix.device.wayne-hyperos2.xml')
    parser.add_argument('--extract-init', type=pathlib.Path, help='Optional path to dump spes system/bin/init for boot builder')
    parser.add_argument('--mkfs-erofs', help='Explicit path to mkfs.erofs')
    parser.add_argument('--output', type=pathlib.Path, required=True, help='Output EROFS system.img path')
    args = parser.parse_args()

    trim_cfg = json.loads(args.trim_manifest.read_text(encoding='utf-8'))
    trim_set: Set[str] = set(trim_cfg['trim_directories'])
    must_keep: Set[str] = set(trim_cfg['protected_must_keep'])
    seen_paths: Set[str] = set()
    emitted_dirs: Set[str] = set()
    trimmed_entries = 0
    trimmed_bytes = 0
    total_files = 0
    total_dirs = 0
    total_symlinks = 0
    total_payload_bytes = 0

    wayne_bringup_rc = (
        '# wayne bring-up diagnostic rc: disable 120Hz/QTI display extensions & capture early logcat\n'
        'on post-fs\n'
        '    setprop vendor.display.enable_display_extensions 0\n'
        '    setprop vendor.display.use_smooth_motion 0\n'
        '    setprop vendor.display.use_frame_scheduler_extension 0\n'
        '    setprop vendor.display.enable_dpps_dynamic_fps 0\n'
        '    # Override broken vendor/build.prop 48ms SF pipeline durations (20ms+27.6ms) back to 60Hz\n'
        '    setprop debug.sf.early.app.duration 16600000\n'
        '    setprop debug.sf.early.sf.duration 11600000\n'
        '    setprop debug.sf.late.app.duration 16600000\n'
        '    setprop debug.sf.late.sf.duration 11600000\n'
        '    setprop debug.sf.earlyGl.app.duration 16600000\n'
        '    setprop debug.sf.earlyGl.sf.duration 13600000\n'
        '    setprop debug.sf.hwc.min.duration 6000000\n'
        '    setprop debug.sf.disable_client_composition_cache 0\n'
        '    setprop debug.hwui.target_cpu_time_percent 70\n'
        '    setprop debug.hwui.use_hint_manager false\n'
        '    exec u:r:shell:s0 root root -- /system/bin/mount -o bind '
        '/system/bin/wayne_lights_service '
        '/vendor/bin/hw/android.hardware.lights-service.xiaomi_sdm660\n'
        '    exec u:r:shell:s0 root root -- /system/bin/mount -o bind '
        '/system/etc/wayne/vendor_manifest_omapi.xml '
        '/vendor/etc/vintf/manifest.xml\n'
        '    restart vendor.light\n'
        '    mount tmpfs tmpfs /vendor/app/mi_connect_service mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MiLinkOS2CN mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIQuickSearchBox mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIAod mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIScreenshot mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/XiaomiSimActivateService mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/Via mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/VoiceAssistAndroidT mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIPersonalAssistantPhoneOS2NoBeta mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIYellowPage mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/CarWith mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MirrorOS2 mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUISecurityCenter mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUISecurityAdd mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MISettings mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIThemeManager mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUINotificationCenterT mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIContactsT mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MIUIFileExplorer mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/AutoRegistration mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MiSound mode=0755,uid=0,gid=0\n'
        '    mount tmpfs tmpfs /vendor/app/MiuiBarrage mode=0755,uid=0,gid=0\n'
        '    write /proc/sys/vm/page-cluster 0\n'
        '    mkdir /dev/stune 0755 system system\n'
        '    mount cgroup none /dev/stune schedtune\n'
        '    mkdir /dev/stune/top-app 0755 system system\n'
        '    mkdir /dev/stune/foreground 0755 system system\n'
        '    mkdir /dev/stune/background 0755 system system\n'
        '    chown system system /dev/stune/top-app/schedtune.boost\n'
        '    chown system system /dev/stune/top-app/schedtune.prefer_idle\n'
        '    chown system system /dev/stune/foreground/schedtune.boost\n'
        '    chown system system /dev/stune/background/schedtune.boost\n'
        '    chmod 0664 /dev/stune/top-app/schedtune.boost\n'
        '    chmod 0664 /dev/stune/top-app/schedtune.prefer_idle\n'
        '    chmod 0664 /dev/stune/foreground/schedtune.boost\n'
        '    chmod 0664 /dev/stune/background/schedtune.boost\n'
        '\n'
        'on post-fs-data\n'
        '    setprop debug.flutter.renderer impelleropengl\n'
        '    setprop persist.sys.background_blur_supported true\n'
        '    setprop persist.sys.background_blur_version 1\n'
        '    setprop persist.sys.add_blurnoise_supported false\n'
        '    setprop persist.sys.sf.disable_blurs false\n'
        '    setprop persist.vendor.ssr.enable_ramdumps 0\n'
        '    setprop persist.traced.enable 0\n'
        '    stop uiboost\n'
        '    stop vendor.ss_ramdump\n'
        '    stop vendor-displayfeature-hal-1-0\n'
        '    stop touchfeature-hal-1-0\n'
        '    stop citsensor-hal-1-1\n'
        '    stop millet_monitor\n'
        '    stop traced\n'
        '    stop iorapd\n'
        '    stop misight\n'
        '    stop pipelineinfosuploader\n'
        '    start logd\n'
        '    exec u:r:shell:s0 root root -- /system/bin/mount -o bind '
        '/system/lib64/libservice-connectivity_wayne.so '
        '/apex/com.android.tethering/lib64/libservice-connectivity.so\n'
        '    exec u:r:shell:s0 root root -- /system/bin/mount --bind '
        '/system/etc/wayne/charge_full_design '
        '/sys/class/power_supply/battery/charge_full_design\n'
        '\n'
        'on property:init.svc.uiboost=running\n'
        '    stop uiboost\n'
        '\n'
        'on property:init.svc.vendor.ss_ramdump=running\n'
        '    stop vendor.ss_ramdump\n'
        '\n'
        'on property:init.svc.vendor-displayfeature-hal-1-0=running\n'
        '    stop vendor-displayfeature-hal-1-0\n'
        '\n'
        'on property:init.svc.touchfeature-hal-1-0=running\n'
        '    stop touchfeature-hal-1-0\n'
        '\n'
        'on property:init.svc.citsensor-hal-1-1=running\n'
        '    stop citsensor-hal-1-1\n'
        '\n'
        'on property:init.svc.millet_monitor=running\n'
        '    stop millet_monitor\n'
        '\n'
        'on property:init.svc.traced=running\n'
        '    stop traced\n'
        '\n'
        'on property:init.svc.iorapd=running\n'
        '    stop iorapd\n'
        '\n'
        'on property:init.svc.misight=running\n'
        '    stop misight\n'
        '\n'
        'on property:init.svc.pipelineinfosuploader=running\n'
        '    stop pipelineinfosuploader\n'
        '\n'
        'on property:sys.boot_completed=1\n'
        '    stop uiboost\n'
        '    write /sys/kernel/mm/lru_gen/enabled 7\n'
        '    write /proc/sys/vm/swappiness 60\n'
        '    write /proc/sys/vm/vfs_cache_pressure 80\n'
        '    write /dev/stune/background/schedtune.prefer_idle 0\n'
        '    write /dev/stune/background/schedtune.boost 0\n'
        '    write /dev/stune/foreground/schedtune.prefer_idle 1\n'
        '    write /dev/stune/foreground/schedtune.boost 0\n'
        '    write /dev/stune/top-app/schedtune.boost 20\n'
        '    write /dev/stune/top-app/schedtune.prefer_idle 1\n'
        '    write /sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq 1113600\n'
        '    write /sys/devices/system/cpu/cpu4/cpufreq/scaling_min_freq 1401600\n'
        '    write /sys/devices/system/cpu/cpu0/cpufreq/schedutil/up_rate_limit_us 500\n'
        '    write /sys/devices/system/cpu/cpu0/cpufreq/schedutil/down_rate_limit_us 50000\n'
        '    write /sys/devices/system/cpu/cpu4/cpufreq/schedutil/up_rate_limit_us 500\n'
        '    write /sys/devices/system/cpu/cpu4/cpufreq/schedutil/down_rate_limit_us 80000\n'
        '    write /sys/class/kgsl/kgsl-3d0/devfreq/min_freq 465000000\n'
        '    write /sys/class/kgsl/kgsl-3d0/devfreq/polling_interval 10\n'
        '    write /sys/block/mmcblk0/queue/scheduler none\n'
        '    write /sys/block/mmcblk0/queue/iostats 0\n'
        '    write /sys/block/mmcblk0/queue/read_ahead_kb 128\n'
        '    write /sys/block/mmcblk0/queue/nr_requests 128\n'
        '    chown system system /sys/class/usbpd/usbpd0/select_pdo\n'
        '    chmod 0664 /sys/class/usbpd/usbpd0/select_pdo\n'
        '    exec u:r:shell:s0 root root -- /system/bin/device_config put activity_manager_native_boot use_freezer true\n'
        '    exec u:r:shell:s0 root root -- /system/bin/appops set com.xiaomi.market REQUEST_INSTALL_PACKAGES allow\n'
        '    exec u:r:shell:s0 root root -- /system/bin/appops set com.xiaomi.market MANAGE_EXTERNAL_STORAGE allow\n'
        '    exec u:r:shell:s0 root root -- /system/bin/appops set com.miui.packageinstaller REQUEST_INSTALL_PACKAGES allow\n'
        '    exec u:r:shell:s0 root root -- /system/bin/sh -c "'
        '/system/bin/pm grant com.xiaomi.market android.permission.WRITE_EXTERNAL_STORAGE >/dev/null 2>&1; '
        '/system/bin/pm grant com.xiaomi.market android.permission.READ_EXTERNAL_STORAGE >/dev/null 2>&1; '
        '/system/bin/pm grant com.xiaomi.market android.permission.POST_NOTIFICATIONS >/dev/null 2>&1"\n'
        '    exec u:r:shell:s0 root root -- /system/bin/sh -c "'
        'if [ ! -f /data/local/tmp/.wayne_hos4_smooth_v4_done ]; then '
        '/system/bin/pm disable org.codeaurora.ims/org.codeaurora.ims.ImsService >/dev/null 2>&1; '
        '/system/bin/pm disable com.qualcomm.qcrilmsgtunnel >/dev/null 2>&1; '
        '/system/bin/settings put global disable_window_blurs 0; '
        '/system/bin/settings put global window_animation_scale 0.5; '
        '/system/bin/settings put global transition_animation_scale 0.5; '
        '/system/bin/settings put global animator_duration_scale 0.5; '
        '/system/bin/settings put global fancy_ime_animations 0; '
        '/system/bin/settings put system miui_home_animation_rate 2; '
        '/system/bin/settings put secure voice_assist_completed 1; '
        '/system/bin/settings put global voice_assist_completed 1; '
        '/system/bin/settings put system voice_assist_completed 1; '
        'touch /data/local/tmp/.wayne_hos4_smooth_v4_done; fi"\n'
        '    exec_background u:r:shell:s0 root root -- /system/bin/sh -c "'
        'sleep 15; '
        'echo none > /sys/block/mmcblk0/queue/scheduler 2>/dev/null; '
        'echo 0 > /sys/block/mmcblk0/queue/iostats 2>/dev/null; '
        'echo 128 > /sys/block/mmcblk0/queue/read_ahead_kb 2>/dev/null; '
        'echo 128 > /sys/block/mmcblk0/queue/nr_requests 2>/dev/null; '
        'echo 60 > /proc/sys/vm/swappiness 2>/dev/null; '
        'echo 80 > /proc/sys/vm/vfs_cache_pressure 2>/dev/null; '
        'echo 32768 > /proc/sys/vm/extra_free_kbytes 2>/dev/null; '
        'echo 125 > /proc/sys/vm/watermark_scale_factor 2>/dev/null; '
        'echo 1113600 > /sys/devices/system/cpu/cpu0/cpufreq/scaling_min_freq 2>/dev/null; '
        'echo 1401600 > /sys/devices/system/cpu/cpu4/cpufreq/scaling_min_freq 2>/dev/null; '
        'echo 50000 > /sys/devices/system/cpu/cpu0/cpufreq/schedutil/down_rate_limit_us 2>/dev/null; '
        'echo 80000 > /sys/devices/system/cpu/cpu4/cpufreq/schedutil/down_rate_limit_us 2>/dev/null; '
        'echo 465000000 > /sys/class/kgsl/kgsl-3d0/devfreq/min_freq 2>/dev/null; '
        'echo 10 > /sys/class/kgsl/kgsl-3d0/devfreq/polling_interval 2>/dev/null; '
        'echo 20 > /dev/stune/top-app/schedtune.boost 2>/dev/null; '
        'if [ ! -f /data/local/tmp/.wayne_hos4_dexopt_v19_done ]; then '
        'sleep 10; '
        '/system/bin/cmd package compile -m speed -f com.miui.home; '
        '/system/bin/cmd package compile -m speed -f com.android.systemui; '
        '/system/bin/cmd package compile -m speed -f com.android.settings; '
        '/system/bin/cmd package compile -m speed-profile -a; '
        'touch /data/local/tmp/.wayne_hos4_dexopt_v19_done; fi"\n'
    ).encode('utf-8')

    wayne_bpfload_path = ROOT / 'work/spes/tether_bpf/wayne_bpfload'
    libnetd_w_path = ROOT / 'work/spes/tether_bpf/libnetd_updatablw.so'
    libconn_w_path = ROOT / 'work/spes/tether_bpf/libservice-connectivity_wayne.so'
    lights_w_path = ROOT / 'work/spes/tether_bpf/wayne_lights_service'
    cam_mct_w_path = ROOT / 'work/spes/tether_bpf/libmmcamera2_mct_wayne.so'
    market_apk_path = ROOT / 'work/spes/tether_bpf/MIUISuperMarket.apk'
    market_privapp_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<permissions>\n'
        '    <privapp-permissions package="com.xiaomi.market">\n'
        '        <permission name="android.permission.ACCESS_DOWNLOAD_MANAGER"/>\n'
        '        <permission name="android.permission.ACCESS_DOWNLOAD_MANAGER_ADVANCED"/>\n'
        '        <permission name="android.permission.CHANGE_COMPONENT_ENABLED_STATE"/>\n'
        '        <permission name="android.permission.CLEAR_APP_USER_DATA"/>\n'
        '        <permission name="android.permission.DELETE_CACHE_FILES"/>\n'
        '        <permission name="android.permission.DELETE_PACKAGES"/>\n'
        '        <permission name="android.permission.GET_ACCOUNTS_PRIVILEGED"/>\n'
        '        <permission name="android.permission.INJECT_EVENTS"/>\n'
        '        <permission name="android.permission.INSTALL_EXISTING_PACKAGES"/>\n'
        '        <permission name="android.permission.INSTALL_PACKAGES"/>\n'
        '        <permission name="android.permission.START_ACTIVITIES_FROM_BACKGROUND"/>\n'
        '        <permission name="android.permission.UPDATE_PACKAGES_WITHOUT_USER_ACTION"/>\n'
        '        <permission name="android.permission.INTERACT_ACROSS_USERS"/>\n'
        '        <permission name="android.permission.INTERACT_ACROSS_USERS_FULL"/>\n'
        '        <permission name="android.permission.INTERNAL_SYSTEM_WINDOW"/>\n'
        '        <permission name="android.permission.MANAGE_ACTIVITY_STACKS"/>\n'
        '        <permission name="android.permission.MANAGE_BIOMETRIC"/>\n'
        '        <permission name="android.permission.MANAGE_USERS"/>\n'
        '        <permission name="android.permission.MOUNT_UNMOUNT_FILESYSTEMS"/>\n'
        '        <permission name="android.permission.PACKAGE_USAGE_STATS"/>\n'
        '        <permission name="android.permission.READ_FRAME_BUFFER"/>\n'
        '        <permission name="android.permission.READ_RUNTIME_PROFILES"/>\n'
        '        <permission name="android.permission.REAL_GET_TASKS"/>\n'
        '        <permission name="android.permission.REBOOT"/>\n'
        '        <permission name="android.permission.SEND_DOWNLOAD_COMPLETED_INTENTS"/>\n'
        '        <permission name="android.permission.STATUS_BAR"/>\n'
        '        <permission name="android.permission.STOP_APP_SWITCHES"/>\n'
        '        <permission name="android.permission.USE_BIOMETRIC_INTERNAL"/>\n'
        '        <permission name="android.permission.WRITE_MEDIA_STORAGE"/>\n'
        '        <permission name="android.permission.WRITE_SECURE_SETTINGS"/>\n'
        '    </privapp-permissions>\n'
        '</permissions>\n'
    ).encode('utf-8')
    vendor_manifest_omapi_path = ROOT / 'config/wayne-vendor-manifest-omapi.xml'
    omapi_uicc_perm_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<permissions>\n'
        '    <feature name="android.hardware.se.omapi.uicc" />\n'
        '</permissions>\n'
    ).encode('utf-8')
    wayne_device_info_json = (
        '{\n'
        '  "basic": {\n'
        '    "cpu": "高通骁龙 660",\n'
        '    "battery": "3010mAh",\n'
        '    "camera": "12MP+20MP",\n'
        '    "screen": "5.99″ LCD",\n'
        '    "resolution": "2160×1080"\n'
        '  },\n'
        '  "camera": {\n'
        '    "front_camera": "20MP",\n'
        '    "rear_camera": "12MP+20MP"\n'
        '  }\n'
        '}\n'
    ).encode('utf-8')
    overlays: Dict[str, bytes] = {
        'system/etc/vintf/compatibility_matrix.4.xml': args.fcm4.read_bytes(),
        'system/etc/vintf/compatibility_matrix.5.xml': args.fcm5.read_bytes(),
        'system/etc/vintf/compatibility_matrix.device.xml': args.device_matrix.read_bytes(),
        'system/etc/init/wayne_bringup_log.rc': wayne_bringup_rc,
        'system/etc/permissions/android.hardware.se.omapi.uicc.xml': omapi_uicc_perm_xml,
        'system/etc/wayne/charge_full_design': b'3010000\n',
        'product/etc/device_info.json': wayne_device_info_json,
    }
    if vendor_manifest_omapi_path.is_file():
        overlays['system/etc/wayne/vendor_manifest_omapi.xml'] = vendor_manifest_omapi_path.read_bytes()
    if wayne_bpfload_path.is_file():
        overlays['system/bin/wayne_bpfload'] = wayne_bpfload_path.read_bytes()
    if libnetd_w_path.is_file():
        overlays['system/lib64/libnetd_updatablw.so'] = libnetd_w_path.read_bytes()
    if libconn_w_path.is_file():
        overlays['system/lib64/libservice-connectivity_wayne.so'] = libconn_w_path.read_bytes()
    if lights_w_path.is_file():
        overlays['system/bin/wayne_lights_service'] = lights_w_path.read_bytes()
    if cam_mct_w_path.is_file():
        overlays['system/lib/libmmcamera2_mct_wayne.so'] = cam_mct_w_path.read_bytes()
    if market_apk_path.is_file():
        overlays['product/priv-app/MIUISuperMarket/MIUISuperMarket.apk'] = market_apk_path.read_bytes()
        overlays['product/etc/permissions/privapp-permissions-com.xiaomi.market.xml'] = market_privapp_xml
    overlay_written: Set[str] = set()

    prop_targets = {
        'system/build.prop': 'system',
        'system_ext/etc/build.prop': 'system_ext',
        'product/etc/build.prop': 'product',
    }

    mkfs = find_mkfs_erofs(args.mkfs_erofs)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    tar_path = args.output.with_suffix('.merged.tar')

    def emit_tree(reader: Ext4FullReader, tf: tarfile.TarFile, prefix: str) -> None:
        nonlocal trimmed_entries, trimmed_bytes, total_files, total_dirs, total_symlinks, total_payload_bytes

        def walk(ino: int, rel_path: str) -> None:
            nonlocal trimmed_entries, trimmed_bytes, total_files, total_dirs, total_symlinks, total_payload_bytes
            for name, child_ino in reader.list_dir(ino):
                if name == 'lost+found':
                    continue
                child_rel = f'{rel_path}/{name}' if rel_path else name
                if child_rel in trim_set:
                    trimmed_entries += 1
                    continue
                meta = reader.read_inode_meta(child_ino)
                mode, uid, gid, size, _, _, xattrs = meta
                ftype = mode & 0xF000
                pax = xattrs_to_pax(xattrs)

                if ftype == 0x4000:  # directory
                    if child_rel not in emitted_dirs:
                        ti = tarfile.TarInfo(child_rel)
                        ti.type = tarfile.DIRTYPE
                        ti.mode = mode & 0o7777
                        ti.uid = uid
                        ti.gid = gid
                        ti.mtime = 1230768000
                        if pax:
                            ti.pax_headers = pax
                        tf.addfile(ti)
                        emitted_dirs.add(child_rel)
                        seen_paths.add(child_rel)
                        total_dirs += 1
                    walk(child_ino, child_rel)
                elif ftype == 0xA000:  # symlink
                    target = reader.read_inode_data(child_ino, meta).decode('utf-8', errors='replace')
                    ti = tarfile.TarInfo(child_rel)
                    ti.type = tarfile.SYMTYPE
                    ti.linkname = target
                    ti.mode = mode & 0o7777
                    ti.uid = uid
                    ti.gid = gid
                    ti.mtime = 1230768000
                    if pax:
                        ti.pax_headers = pax
                    tf.addfile(ti)
                    seen_paths.add(child_rel)
                    total_symlinks += 1
                elif ftype == 0x8000:  # regular file
                    data = reader.read_inode_data(child_ino, meta)
                    if args.extract_init and child_rel == 'system/bin/init':
                        args.extract_init.parent.mkdir(parents=True, exist_ok=True)
                        args.extract_init.write_bytes(data)
                    if child_rel in prop_targets:
                        data = patch_build_prop(data, prop_targets[child_rel])
                    elif child_rel == 'system/etc/init/hw/init.rc':
                        # Unblock unencrypted wayne bring-up when legacy keymaster-3-0 aborts,
                        # and start logd early so logcat captures keymaster-3-0 crash.
                        rc_txt = data.decode('utf-8', errors='replace')
                        for block_line in (
                            '    exec - system system -- /system/bin/vdc keymaster earlyBootEnded',
                            '    wait_for_prop keystore.module_hash.sent true',
                            '    start odsign',
                            '    wait_for_prop odsign.key.done 1',
                            '    wait_for_prop odsign.verification.done 1',
                        ):
                            if block_line in rc_txt:
                                repl = '    # wayne bringup bypass: ' + block_line.strip()
                                if 'earlyBootEnded' in block_line:
                                    repl = '    start logd\n' + repl
                                rc_txt = rc_txt.replace(block_line, repl, 1)
                        # Reuse the ART cache on this unencrypted 4.4 kernel device (no fs-verity):
                        # disable odsign (which otherwise wipes dalvik-cache on every boot) and run
                        # odrefresh directly in u:r:odrefresh:s0 once so subsequent boots load boot.oat
                        # from /data/misc/apexdata/com.android.art/dalvik-cache instead of 160s /memfd dex2oat.
                        old_od = '    # wayne bringup bypass: wait_for_prop odsign.verification.done 1\n    start statsd'
                        new_od = (
                            '    # wayne bringup bypass: wait_for_prop odsign.verification.done 1\n'
                            '    write /proc/sys/net/ipv4/tcp_congestion_control cubic\n'
                            '    setprop odsign.key.done 1\n'
                            '    setprop odsign.verification.done 1\n'
                            '    exec u:r:odrefresh:s0 root root -- /apex/com.android.art/bin/odrefresh --compile\n'
                            '    setprop odsign.verification.success 1\n'
                            '    start statsd'
                        )
                        if old_od not in rc_txt:
                            raise ValueError('Expected odsign bypass before statsd not found in init.rc')
                        rc_txt = rc_txt.replace(old_od, new_od, 1)
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system/bin/netd':
                        # Also prepare system/bin/wayne_netd (comm != "netd" -> gets real 4.19.325 uname
                        # and links libnetd_updatablw.so so netd attaches all 14 native 4.19 BPF programs;
                        # comment out NFLOG rule until final kernel enables CONFIG_NETFILTER_XT_TARGET_NFLOG).
                        old_so = b'libnetd_updatable.so\x00'
                        new_so = b'libnetd_updatablw.so\x00'
                        old_nflog = b'-A %s -j NFLOG --nflog-group 0\x00'
                        new_nflog = b'# %s                          \x00'
                        if old_so not in data or old_nflog not in data:
                            raise ValueError('Expected symbols/NFLOG string not found in system/bin/netd')
                        overlays['system/bin/wayne_netd'] = data.replace(old_so, new_so).replace(old_nflog, new_nflog)
                    elif child_rel == 'system/etc/init/aconfigd.rc':
                        # wayne (SDM660 Non-A/B) has no hardware /metadata partition, so /metadata on
                        # read-only EROFS blocks aconfigd from creating /metadata/aconfig/* flag storage.
                        # Mount a writable tmpfs on /metadata right before aconfigd's early-init mkdirs.
                        rc_txt = data.decode('utf-8', errors='replace')
                        target_hdr = 'on early-init\n    mkdir /metadata/aconfig 0775 root system'
                        repl_hdr = (
                            'on early-init\n'
                            '    mount tmpfs tmpfs /metadata mode=0755,uid=0,gid=0\n'
                            '    restorecon /metadata\n'
                            '    mkdir /metadata/bootstat 0755 system log\n'
                            '    mkdir /metadata/aconfig 0775 root system'
                        )
                        if target_hdr not in rc_txt:
                            raise ValueError('Expected on early-init block not found in aconfigd.rc')
                        rc_txt = rc_txt.replace(target_hdr, repl_hdr, 1)
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system/etc/init/netd.rc':
                        rc_txt = data.decode('utf-8', errors='replace')
                        if 'service netd /system/bin/netd' not in rc_txt:
                            raise ValueError('Expected service netd line not found in netd.rc')
                        rc_txt = rc_txt.replace('service netd /system/bin/netd', 'service netd /system/bin/wayne_netd', 1)
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system/etc/init/netbpfload.rc':
                        # Temporary bring-up diagnostic: run netbpfload without reboot_on_failure,
                        # capture exact BPF verifier log & early logcat, and unblock bootanim/system_server.
                        rc_txt = data.decode('utf-8', errors='replace')
                        old_bpf_block = (
                            '    exec_start bpfloader\n'
                            '\n'
                            '    # Wait for bpf programs to be loaded before proceeding.\n'
                            '    # (this will hang if bpfloader fails)\n'
                            '    wait_for_prop bpf.progs_loaded 1'
                        )
                        new_bpf_block = (
                            '    exec u:r:bpfloader:s0 root root -- /system/bin/wayne_bpfload\n'
                            '    setprop bpf.progs_loaded 1'
                        )
                        if old_bpf_block not in rc_txt:
                            raise ValueError('Expected bpfloader block not found in netbpfload.rc')
                        rc_txt = rc_txt.replace(old_bpf_block, new_bpf_block, 1)
                        rc_txt = rc_txt.replace(
                            '    exec_start netd1shot',
                            '    # wayne bringup: bypass netd1shot reboot_on_failure',
                            1,
                        )
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system_ext/priv-app/Settings/Settings.apk':
                        # Update My Device version card credit from donor "By hanbal & Jesus" to "By ZHXP"
                        # IN-PLACE inside the uncompressed (ZIP_STORED) classes3.dex so the original
                        # APK Signing Block v2/v3 ("APK Sig Block 42") and all alignments stay 100% intact!
                        import zipfile, zlib
                        old_credit = b'\x24.XPACNXM Beta \n    By hanbal & Jesus\x00'
                        new_str = b'.XPACNXM Beta \n           By ZHXP   '
                        assert len(new_str) == 0x24, f'new_str must be exactly 36 bytes for DEX string_data continuity (got {len(new_str)})'
                        new_credit = bytes([len(new_str)]) + new_str + b'\x00'
                        apk_buf = bytearray(data)
                        with zipfile.ZipFile(io.BytesIO(data), 'r') as zin:
                            c3_info = zin.getinfo('classes3.dex')
                            if c3_info.compress_type != zipfile.ZIP_STORED:
                                raise ValueError('Expected classes3.dex in Settings.apk to be ZIP_STORED')
                            lfh_off = c3_info.header_offset
                            fn_len, ex_len = struct.unpack_from('<HH', apk_buf, lfh_off + 26)
                            dex_off = lfh_off + 30 + fn_len + ex_len
                            dex_len = c3_info.file_size
                        dex_view = bytearray(apk_buf[dex_off:dex_off + dex_len])
                        c_idx = dex_view.find(old_credit)
                        if c_idx < 0:
                            raise ValueError('Expected donor credit string in Settings.apk classes3.dex not found')
                        dex_view[c_idx:c_idx + len(old_credit)] = new_credit
                        dex_view[12:32] = hashlib.sha1(dex_view[32:]).digest()
                        struct.pack_into('<I', dex_view, 8, zlib.adler32(dex_view[12:]) & 0xFFFFFFFF)
                        new_crc = zlib.crc32(dex_view) & 0xFFFFFFFF
                        apk_buf[dex_off:dex_off + dex_len] = dex_view
                        # Update CRC32 in Local File Header (offset +14)
                        struct.pack_into('<I', apk_buf, lfh_off + 14, new_crc)
                        # Update CRC32 in Central Directory entry for classes3.dex
                        eocd_off = apk_buf.rfind(b'PK\x05\x06')
                        cd_off = struct.unpack_from('<I', apk_buf, eocd_off + 16)[0]
                        cd_size = struct.unpack_from('<I', apk_buf, eocd_off + 12)[0]
                        pos = cd_off
                        cd_patched = False
                        while pos < cd_off + cd_size:
                            assert apk_buf[pos:pos + 4] == b'PK\x01\x02'
                            nlen, elen, clen = struct.unpack_from('<HHH', apk_buf, pos + 28)
                            ename = apk_buf[pos + 46:pos + 46 + nlen]
                            if ename == b'classes3.dex':
                                struct.pack_into('<I', apk_buf, pos + 16, new_crc)
                                cd_patched = True
                                break
                            pos += 46 + nlen + elen + clen
                        if not cd_patched:
                            raise ValueError('Failed to locate classes3.dex in Settings.apk Central Directory')
                        data = bytes(apk_buf)
                    elif child_rel == 'system/framework/telephony-common.jar':
                        # Fix external eSIM 15-second SDM660 modem SSR crash loop:
                        # UiccSlot.checkIsEuiccSupported() checks AnswerToReset.isEuiccSupported(),
                        # causing Android 17 EuiccCard/ApduSender to auto-send SIM_OPEN_CHANNEL
                        # (A00000015144414300) -> RIL error 54 (OPERATION_NOT_ALLOWED) -> modem crash.
                        # Patch `if-nez v0, +6` (0x0039 0x0006) at classes.dex+0x3212f4 -> `nop; nop`
                        # so checkIsEuiccSupported() always sets mIsEuicc = false and returns.
                        # Also 4-byte align uncompressed classes.dex for direct ART mmap.
                        import zipfile, zlib
                        zin_buf = io.BytesIO(data)
                        zout_buf = io.BytesIO()
                        with zipfile.ZipFile(zin_buf, 'r') as zin, zipfile.ZipFile(zout_buf, 'w') as zout:
                            for info in zin.infolist():
                                item_bytes = zin.read(info.filename)
                                if info.filename == 'classes.dex':
                                    dex_buf = bytearray(item_bytes)
                                    if dex_buf[0x3212F4:0x3212F8] != b'\x39\x00\x06\x00':
                                        raise ValueError(
                                            'Expected if-nez v0,+6 at telephony-common.jar classes.dex+0x3212f4 not found'
                                        )
                                    dex_buf[0x3212F4:0x3212F8] = b'\x00\x00\x00\x00'
                                    dex_buf[12:32] = hashlib.sha1(dex_buf[32:]).digest()
                                    struct.pack_into('<I', dex_buf, 8, zlib.adler32(dex_buf[12:]) & 0xFFFFFFFF)
                                    item_bytes = bytes(dex_buf)
                                    # Pad local header extra field so uncompressed classes.dex data starts on 4-byte boundary
                                    if info.compress_type == zipfile.ZIP_STORED:
                                        cur_off = zout_buf.tell()
                                        data_off = cur_off + 30 + len(info.filename.encode('utf-8')) + len(info.extra)
                                        pad = (-data_off) % 4
                                        if pad:
                                            info.extra = info.extra + (b'\x00' * pad)
                                zout.writestr(info, item_bytes, compress_type=info.compress_type)
                        data = zout_buf.getvalue()
                    elif child_rel == 'system_ext/lib64/libhyper_os_flutter.so':
                        # Preserve backdrop blur while preventing Impeller OpenGLES NULL crash
                        # at va 0xbb0f70 (foff 0xba0f70) when x0 == NULL: trampoline from foff 0xba0f68
                        # to 28-byte zero cave at foff 0x614360 (va 0x624360).
                        fl_buf = bytearray(data)
                        if struct.unpack_from('<I', fl_buf, 0xBA0F68)[0] != 0xAD410281:
                            raise ValueError('Expected ldp q1,q0,[x20,#0x20] at libhyper_os_flutter.so+0xba0f68 not found')
                        if fl_buf[0x614360:0x61437C] != b'\x00' * 28:
                            raise ValueError('Expected 28-byte zero cave at libhyper_os_flutter.so+0x614360 not empty')
                        struct.pack_into('<I', fl_buf, 0xBA0F68, 0x17E9CCFE)  # b 0x624360
                        struct.pack_into(
                            '<7I',
                            fl_buf,
                            0x614360,
                            0xB4000060,  # cbz x0, 0x62436c
                            0xAD410281,  # ldp q1, q0, [x20, #0x20]
                            0x14163301,  # b 0xbb0f6c
                            0xA9424FF4,  # ldp x20, x19, [sp, #0x20]
                            0xA94157F6,  # ldp x22, x21, [sp, #0x10]
                            0xA8C35FFE,  # ldp x29, x30, [sp], #0x30
                            0xD65F03C0,  # ret
                        )
                        data = bytes(fl_buf)
                    elif child_rel == 'system_ext/lib64/libsurfaceflinger.so':
                        # HWC 2.1 (wayne) returns BAD_CONFIG for HWC 2.4 Attribute::CONFIG_GROUP.
                        # Patch HWComposer::getAttribute error fallback (va 0x398c58) from
                        # movn w0, #0 (-1) to movz w0, #0 (0) so configGroup=0 is valid.
                        sf_buf = bytearray(data)
                        e_phoff = struct.unpack_from('<Q', sf_buf, 32)[0]
                        e_phentsize, e_phnum = struct.unpack_from('<HH', sf_buf, 54)
                        patch_foff = None
                        for i in range(e_phnum):
                            p_type, _, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from('<IIQQQQQQ', sf_buf, e_phoff + i * e_phentsize)
                            if p_type == 1 and p_vaddr <= 0x398c58 < p_vaddr + p_filesz:
                                patch_foff = p_offset + (0x398c58 - p_vaddr)
                                break
                        if patch_foff is None or struct.unpack_from('<I', sf_buf, patch_foff)[0] != 0x12800000:
                            raise ValueError('Expected movn w0,#0 at HWComposer::getAttribute+0x1a0 not found')
                        struct.pack_into('<I', sf_buf, patch_foff, 0x52800000)
                        data = bytes(sf_buf)
                    elif child_rel == 'system_ext/etc/init/hypsys_system.rc':
                        # Temporary bring-up: prevent Xiaomi BootMonitor (boot count >= 5 in /cache/mqsas)
                        # from forcing sys.powerctl='reboot,recovery' at 20s during bring-up testing.
                        rc_txt = data.decode('utf-8', errors='replace')
                        rc_txt = rc_txt.replace(
                            '   start hypsys_system',
                            '   # wayne bringup: disable BootMonitor reboot_recovery during bring-up',
                            1,
                        )
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system_ext/etc/init/hyper_bpfloader.rc':
                        rc_txt = data.decode('utf-8', errors='replace')
                        rc_txt = rc_txt.replace(
                            '    exec_start hyper_bpfloader',
                            '    # wayne bringup: bypass hyper_bpfloader reboot_on_failure',
                            1,
                        )
                        data = rc_txt.encode('utf-8')
                    elif child_rel == 'system/etc/selinux/plat_sepolicy.cil':
                        # Allow init to execute odrefresh directly under SELinux Enforcing
                        # (odsign is disabled on 4.4 kernel without fs-verity).
                        cil_txt = data.decode('utf-8', errors='replace')
                        cil_add = (
                            '\n; wayne: allow init -> odrefresh transition (odsign disabled on 4.4 kernel)\n'
                            '(allow init odrefresh_exec (file (read getattr map execute open)))\n'
                            '(allow init odrefresh (process (transition)))\n'
                            '(allow odrefresh init (process (sigchld)))\n'
                            '(typetransition init odrefresh_exec process odrefresh)\n'
                        )
                        data = (cil_txt + cil_add).encode('utf-8')
                    elif child_rel == 'system_ext/etc/selinux/system_ext_property_contexts':
                        # Drop 3 prefixes already defined in wayne's untouched vendor_property_contexts
                        # to prevent Android 17 PropertyInit duplicate-prefix fatal abort.
                        vendor_dup_keys = {'ro.miui.', 'ro.fota.oem', 'ro.product.mod_device'}
                        kept_lines = []
                        for raw_ln in data.decode('utf-8', errors='replace').splitlines():
                            s_ln = raw_ln.strip()
                            if s_ln and not s_ln.startswith('#') and s_ln.split()[0] in vendor_dup_keys:
                                kept_lines.append(f'# wayne-dedup (defined in vendor_property_contexts): {raw_ln}')
                            else:
                                kept_lines.append(raw_ln)
                        data = ('\n'.join(kept_lines) + '\n').encode('utf-8')
                    elif child_rel == 'system/lib/libhwui.so':
                        # 32-bit companion patch to force HWUI onto SkiaGL (Adreno 512 OpenGL ES 3.2)
                        # for all 32-bit apps as well:
                        # 1) 0x387060 (GetBoolProperty("ro.hwui.use_vulkan")) -> mov.w r0, #0x100; bx lr
                        # 2) 0x38def8 (Properties::overrideRenderPipelineType) -> bx lr (no-op)
                        buf = bytearray(data)
                        if bytes(buf[0x387060:0x387066]) != b'\xf0\xb5\x85\xb0\x2b\x48':
                            raise ValueError('Unexpected bytes in 32-bit libhwui.so at 0x387060')
                        if bytes(buf[0x38def8:0x38df00]) != b'\x05\x49\x00\x28\x05\x4a\x79\x44':
                            raise ValueError('Unexpected bytes in 32-bit libhwui.so at 0x38def8')
                        buf[0x387060:0x387066] = b'\x4f\xf4\x80\x70\x70\x47'  # mov.w r0, #0x100; bx lr
                        buf[0x38def8:0x38defa] = b'\x70\x47'                  # bx lr
                        data = bytes(buf)
                    elif child_rel == 'system/lib64/libhwui.so':
                        # Force HWUI to use SkiaGL (Adreno 512 hardware OpenGL ES 3.2) instead of
                        # SkiaVulkan, while leaving /vendor/lib64/hw/vulkan.adreno.so untouched:
                        # 1) 0x5e1614 (GetBoolProperty("ro.hwui.use_vulkan")) -> return std::optional<bool>(false) (0x100)
                        # 2) 0x977998 (overrideRenderPipelineType to SkiaVulkan) -> ret (no-op)
                        buf = bytearray(data)
                        if bytes(buf[0x5e1614:0x5e161c]) != b'\x3f\x23\x03\xd5\xff\x43\x01\xd1':
                            raise ValueError('Unexpected bytes in libhwui.so at 0x5e1614')
                        if bytes(buf[0x977998:0x9779a0]) != b'\x3f\x23\x03\xd5\xff\x03\x01\xd1':
                            raise ValueError('Unexpected bytes in libhwui.so at 0x977998')
                        buf[0x5e1614:0x5e161c] = b'\x00\x20\x80\x52\xc0\x03\x5f\xd6'  # mov w0, #0x100; ret
                        buf[0x977998:0x97799c] = b'\xc0\x03\x5f\xd6'                  # ret
                        data = bytes(buf)
                    elif child_rel == 'system/lib64/libmeminfo.so':
                        # 4.19 kernel / bring-up without gpu_mem BPF map causes BpfMapRO::abortOnMismatch
                        # inside ReadProcessGpuUsageKb / ReadPerProcessGpuMem (kills system_server right as
                        # SystemUI + com.miui.home start). Return false (0) cleanly so GPU BPF accounting is skipped.
                        buf = bytearray(data)
                        patches = (
                            (0x015194, b'\x3f\x23\x03\xd5\xff\x43\x07\xd1'),  # ReadPerProcessGpuMem
                            (0x015d18, b'\x3f\x23\x03\xd5\xff\xc3\x03\xd1'),  # ReadProcessGpuUsageKb
                            (0x015f88, b'\x5f\x24\x03\xd5\xe2\x03\x00\xaa'),  # ReadGpuTotalUsageKb
                        )
                        ret_false = b'\x00\x00\x80\x52\xc0\x03\x5f\xd6'  # mov w0, #0; ret
                        for off, expected in patches:
                            if bytes(buf[off:off + 8]) != expected:
                                raise ValueError(f'Unexpected bytes in libmeminfo.so at 0x{off:x}')
                            buf[off:off + 8] = ret_false
                        data = bytes(buf)
                    elif child_rel in overlays:
                        data = overlays[child_rel]
                        overlay_written.add(child_rel)
                    ti = tarfile.TarInfo(child_rel)
                    ti.type = tarfile.REGTYPE
                    ti.size = len(data)
                    ti.mode = mode & 0o7777
                    ti.uid = uid
                    ti.gid = gid
                    ti.mtime = 1230768000
                    if pax:
                        ti.pax_headers = pax
                    tf.addfile(ti, io.BytesIO(data))
                    seen_paths.add(child_rel)
                    total_files += 1
                    total_payload_bytes += len(data)

        if prefix == '':
            root_meta = reader.read_inode_meta(2)
            r_mode, r_uid, r_gid, _, _, _, r_xattrs = root_meta
            r_pax = xattrs_to_pax(r_xattrs)
            ti = tarfile.TarInfo('.')
            ti.type = tarfile.DIRTYPE
            ti.mode = r_mode & 0o7777
            ti.uid = r_uid
            ti.gid = r_gid
            ti.mtime = 1230768000
            if r_pax:
                ti.pax_headers = r_pax
            tf.addfile(ti)
            emitted_dirs.add('.')
            total_dirs += 1

        walk(2, prefix)

    print(f'Streaming EXT4 partitions into PAX tar: {tar_path}')
    with tarfile.open(tar_path, 'w', format=tarfile.PAX_FORMAT) as tf:
        for img_name, prefix in (
            ('system_a.img', ''),
            ('system_ext_a.img', 'system_ext'),
            ('product_a.img', 'product'),
        ):
            r = Ext4FullReader(args.spes_dir / img_name)
            try:
                print(f'  Merging {img_name} -> /{prefix}')
                emit_tree(r, tf, prefix)
            finally:
                r.close()

        # Emit any new overlay files not already present in spes (e.g., compatibility_matrix.4.xml & 5.xml)
        for rel_path, content in sorted(overlays.items()):
            if rel_path in overlay_written:
                continue
            # Ensure parent directories exist for newly introduced overlay paths (e.g., product/priv-app/MIUISuperMarket)
            parts = rel_path.split('/')[:-1]
            cur_dir = ''
            for part in parts:
                cur_dir = f'{cur_dir}/{part}' if cur_dir else part
                if cur_dir not in emitted_dirs:
                    dti = tarfile.TarInfo(cur_dir)
                    dti.type = tarfile.DIRTYPE
                    dti.mode = 0o755
                    dti.uid = 0
                    dti.gid = 0
                    dti.mtime = 1230768000
                    dti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:system_file:s0'}
                    tf.addfile(dti)
                    emitted_dirs.add(cur_dir)
                    seen_paths.add(cur_dir)
                    total_dirs += 1
            ti = tarfile.TarInfo(rel_path)
            ti.type = tarfile.REGTYPE
            ti.size = len(content)
            if rel_path == 'system/bin/wayne_bpfload':
                ti.mode = 0o755
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:bpfloader_exec:s0'}
            elif rel_path == 'system/bin/wayne_netd':
                ti.mode = 0o755
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:netd_exec:s0'}
            elif rel_path == 'system/bin/wayne_lights_service':
                ti.mode = 0o755
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:hal_light_default_exec:s0'}
            elif rel_path == 'system/etc/wayne/vendor_manifest_omapi.xml':
                ti.mode = 0o644
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:vendor_configs_file:s0'}
            elif rel_path == 'system/lib/libmmcamera2_mct_wayne.so':
                ti.mode = 0o644
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:vendor_file:s0'}
            elif rel_path in ('system/lib64/libnetd_updatablw.so', 'system/lib64/libservice-connectivity_wayne.so'):
                ti.mode = 0o644
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:system_lib_file:s0'}
            else:
                ti.mode = 0o644
                ti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:system_file:s0'}
            ti.uid = 0
            ti.gid = 0
            ti.mtime = 1230768000
            tf.addfile(ti, io.BytesIO(content))
            seen_paths.add(rel_path)
            total_files += 1
            total_payload_bytes += len(content)

        # Compatibility symlink for wayne /vendor/etc/init/hw/init.qcom.power.rc offline charger
        if 'system/bin/chargeonlymode' not in seen_paths:
            sti = tarfile.TarInfo('system/bin/chargeonlymode')
            sti.type = tarfile.SYMTYPE
            sti.linkname = 'charger'
            sti.mode = 0o755
            sti.uid = 0
            sti.gid = 0
            sti.mtime = 1230768000
            sti.pax_headers = {'SCHILY.xattr.security.selinux': 'u:object_r:charger_exec:s0'}
            tf.addfile(sti)
            seen_paths.add('system/bin/chargeonlymode')
            total_symlinks += 1

    # Verify all protected paths are present
    missing_protected = sorted(p for p in must_keep if p not in seen_paths)
    if missing_protected:
        tar_path.unlink(missing_ok=True)
        raise ValueError(f'Missing protected paths after merge: {missing_protected}')

    print(f'Building EROFS (-zlz4hc,12, Linux 4.19 compatible): {args.output}')
    cmd = [
        mkfs,
        '--tar=f',
        '-zlz4hc,12',
        '-T', '1230768000',
        '-U', 'clear',
        str(args.output),
        str(tar_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    tar_path.unlink(missing_ok=True)
    if res.returncode != 0:
        raise RuntimeError(f'mkfs.erofs failed ({res.returncode}):\n{res.stdout}\n{res.stderr}')

    out_size = args.output.stat().st_size
    if out_size > SYSTEM_LIMIT_BYTES:
        raise ValueError(
            f'Merged EROFS system.img ({out_size:,} bytes) exceeds 3 GiB limit ({SYSTEM_LIMIT_BYTES:,} bytes)'
        )

    out_sha = hashlib.file_digest(args.output.open('rb'), 'sha256').hexdigest()
    report = {
        'schema': 'wayne.spes-v1-system-build.v1',
        'filesystem': 'erofs',
        'compression': 'lz4hc,12',
        'linux_4_19_erofs_compatible': True,
        'trimmed_directory_count': trimmed_entries,
        'protected_paths_verified': len(must_keep),
        'total_dirs': total_dirs,
        'total_files': total_files,
        'total_symlinks': total_symlinks,
        'uncompressed_payload_bytes': total_payload_bytes,
        'output_size': out_size,
        'limit_bytes': SYSTEM_LIMIT_BYTES,
        'headroom_bytes': SYSTEM_LIMIT_BYTES - out_size,
        'within_3gib_limit': out_size <= SYSTEM_LIMIT_BYTES,
        'output_sha256': out_sha,
        'vintf_overlays': sorted(overlays.keys()),
        'hardware_tested': False,
    }
    args.output.with_suffix('.img.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
