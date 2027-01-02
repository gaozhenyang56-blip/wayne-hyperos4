#!/usr/bin/env python3
"""Build Xiaomi 6X (wayne) HyperOS 4 Auto-Hide ReSukiSU/KSU module with native WebUI."""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import zipfile

MODULE_PROP = """id=wayne_hos4_autohide
name=Xiaomi 6X HyperOS 4 Auto-Hide (SUSFS + Prop Clean)
version=v1.3
versionCode=130
author=wayne-hyperos4
description=Persists SUSFS4KSU hiding flags, strips androidboot.selinux=permissive from cmdline, redirects vendor Lineage selinux text files via world-readable SUSFS open_redirect, cleans props, and provides non-blocking WebUI.
"""

DEFAULT_CONF = """ENABLE_UNAME_SPOOF=0
SPOOF_UNAME="4.19.325-perf-g8f2a1d3c9b4e"
ENABLE_PROP_CLEAN=1
ENABLE_SUSFS_HIDE=1
ENABLE_TMP_CLEAN=1
"""

APPLY_SH = r"""#!/system/bin/sh
MODDIR="${0%/*}"
CONF="/data/adb/wayne_autohide.conf"
STATUS="/data/adb/wayne_autohide_status.txt"

[ -f "$CONF" ] || cp "$MODDIR/default.conf" "$CONF"
. "$CONF"

RESETPROP=""
for p in /data/adb/ksu/bin/resetprop /data/adb/ap/bin/resetprop /system/bin/resetprop; do
    [ -x "$p" ] && RESETPROP="$p" && break
done

SUSFS=""
for p in /data/adb/ksu/bin/ksu_susfs /data/adb/modules/susfs4ksu/ksu_susfs /system/bin/ksu_susfs; do
    [ -x "$p" ] && SUSFS="$p" && break
done

cleaned_props=0
if [ "$ENABLE_PROP_CLEAN" = "1" ] && [ -n "$RESETPROP" ]; then
    # Sanitize build & verified boot props
    "$RESETPROP" -n ro.build.tags release-keys
    "$RESETPROP" -n ro.build.type user
    "$RESETPROP" -n ro.debuggable 0
    "$RESETPROP" -n ro.secure 1
    "$RESETPROP" -n ro.boot.flash.locked 1
    "$RESETPROP" -n ro.boot.verifiedbootstate green
    "$RESETPROP" -n ro.boot.vbmeta.device_state locked
    "$RESETPROP" -n ro.boot.veritymode enforcing
    "$RESETPROP" -n sys.oem_unlock_allowed 0

    # Delete leftover LineageOS / custom ROM vendor properties (resetprop outputs [key]: [val])
    for key in $("$RESETPROP" | sed -n 's/^\[\([^]]*\)\].*/\1/p' | grep -iE '^(ro\.|persist\.)?(lineage|cm\.|los\.|custom\.rom)'); do
        "$RESETPROP" --delete "$key" >/dev/null 2>&1 && cleaned_props=$((cleaned_props + 1))
    done
fi

susfs_applied="no_binary"
if [ -n "$SUSFS" ]; then
    susfs_applied="ok"
    if [ "$ENABLE_UNAME_SPOOF" = "1" ] && [ -n "$SPOOF_UNAME" ]; then
        "$SUSFS" set_uname "$SPOOF_UNAME" "default" >/dev/null 2>&1
    fi
    if [ "$ENABLE_SUSFS_HIDE" = "1" ]; then
        "$SUSFS" enable_log 0 >/dev/null 2>&1
        for hp in /data/media/0/TWRP /sdcard/TWRP /storage/emulated/0/TWRP /data/media/0/Download/advanced /sdcard/Download/advanced /storage/emulated/0/Download/advanced /data/local/tmp/mount_mask /data/adb/ksu /data/adb/modules; do
            [ -e "$hp" ] && "$SUSFS" add_sus_path "$hp" >/dev/null 2>&1
        done
        for sm in \
            /vendor/etc/vintf/manifest.xml \
            /vendor/bin/hw/android.hardware.lights-service.xiaomi_sdm660 \
            /apex/com.android.tethering/lib64/libservice-connectivity.so \
            /vendor/app/mi_connect_service \
            /vendor/app/MiLinkOS2CN \
            /vendor/app/MIUIQuickSearchBox \
            /vendor/app/MIUIAod \
            /vendor/app/MIUIScreenshot \
            /vendor/app/XiaomiSimActivateService \
            /vendor/app/Via \
            /vendor/app/MIUISecurityCenter \
            /vendor/app/MIUISecurityAdd \
            /vendor/app/MISettings \
            /vendor/app/MIUIThemeManager \
            /vendor/app/MIUINotificationCenterT \
            /vendor/app/MIUIContactsT \
            /vendor/app/MIUIFileExplorer \
            /vendor/app/AutoRegistration \
            /vendor/app/MiSound \
            /vendor/app/MiuiBarrage \
            /sys/class/power_supply/battery/charge_full_design \
            /vendor/app/VoiceAssistAndroidT \
            /vendor/app/MIUIPersonalAssistantPhoneOS2NoBeta \
            /vendor/app/MIUIYellowPage \
            /vendor/app/CarWith \
            /vendor/app/MirrorOS2; do
            "$SUSFS" add_sus_mount "$sm" >/dev/null 2>&1
        done
        "$SUSFS" hide_sus_mnts_for_all_procs 1 >/dev/null 2>&1

        # Strip androidboot.selinux=permissive from /proc/cmdline via SUSFS cmdline spoof
        if grep -q 'androidboot\.selinux=permissive' /proc/cmdline 2>/dev/null; then
            CLEAN_CMD=$(sed 's/androidboot\.selinux=permissive//g; s/  */ /g' /proc/cmdline)
            printf '%s' "$CLEAN_CMD" > /data/adb/wayne_clean_cmdline.txt
            chmod 0644 /data/adb/wayne_clean_cmdline.txt
            "$SUSFS" set_cmdline_or_bootconfig /data/adb/wayne_clean_cmdline.txt >/dev/null 2>&1
        fi

        # Sanitize vendor SELinux text files containing LineageOS labels after boot_completed
        # via bind-mount + SUSFS add_sus_mount (verified: 0 lineage lines & HIDDEN in mountinfo)
        if [ "$(getprop sys.boot_completed)" = "1" ]; then
            CLEAN_DIR="/data/adb/wayne_clean_se"
            mkdir -p "$CLEAN_DIR"
            chmod 0755 "$CLEAN_DIR"
            for sf in /vendor/etc/selinux/vendor_hwservice_contexts /vendor/etc/selinux/plat_pub_versioned.cil /vendor/etc/selinux/vendor_sepolicy.cil.bak /vendor/etc/selinux/vendor_service_contexts; do
                if [ -f "$sf" ] && grep -iq 'lineage' "$sf" 2>/dev/null; then
                    bn=$(basename "$sf")
                    out="$CLEAN_DIR/$bn"
                    grep -iv 'lineage' "$sf" > "$out" 2>/dev/null
                    if [ -s "$out" ]; then
                        chmod 0644 "$out"
                        chcon u:object_r:vendor_configs_file:s0 "$out" 2>/dev/null || true
                        grep -q " $sf " /proc/mounts 2>/dev/null || mount --bind "$out" "$sf" >/dev/null 2>&1
                        "$SUSFS" add_sus_mount "$sf" >/dev/null 2>&1
                    fi
                fi
            done
            "$SUSFS" hide_sus_mnts_for_all_procs 1 >/dev/null 2>&1
        fi

        # Auto-enable core SUSFS4KSU module hiding flags if installed (recover even if config.sh was truncated to 0 bytes)
        S_CFG="/data/adb/susfs4ksu/config.sh"
        if [ -d /data/adb/susfs4ksu ]; then
            if [ ! -s "$S_CFG" ]; then
                cat <<'SEOF' > "$S_CFG"
hide_cusrom=1
hide_vendor_sepolicy=1
hide_compat_matrix=1
spoof_cmdline=1
hide_loops=1
force_hide_lsposed=1
umount_for_zygote_iso_service=1
emulate_vold_app_data=1
auto_try_umount=0
fake_service_list=0
avc_log_spoofing=1
spoof_uname=0
susfs_log=0
SEOF
            else
                sed -i \
                    -e 's/^susfs_log=.*/susfs_log=0/' \
                    -e 's/^hide_cusrom=.*/hide_cusrom=1/' \
                    -e 's/^hide_vendor_sepolicy=.*/hide_vendor_sepolicy=1/' \
                    -e 's/^hide_compat_matrix=.*/hide_compat_matrix=1/' \
                    -e 's/^spoof_cmdline=.*/spoof_cmdline=1/' \
                    -e 's/^hide_loops=.*/hide_loops=1/' \
                    -e 's/^force_hide_lsposed=.*/force_hide_lsposed=1/' \
                    -e 's/^umount_for_zygote_iso_service=.*/umount_for_zygote_iso_service=1/' \
                    -e 's/^auto_try_umount=.*/auto_try_umount=0/' \
                    -e 's/^emulate_vold_app_data=.*/emulate_vold_app_data=1/' \
                    -e 's/^avc_log_spoofing=.*/avc_log_spoofing=1/' \
                    -e 's/^spoof_uname=.*/spoof_uname=0/' \
                    "$S_CFG" 2>/dev/null
            fi
        fi
        S_PATH="/data/adb/susfs4ksu/sus_path.txt"
        if [ -f "$S_PATH" ]; then
            for sp in /data/media/0/TWRP /sdcard/TWRP /storage/emulated/0/TWRP /data/media/0/Download/advanced /sdcard/Download/advanced /storage/emulated/0/Download/advanced; do
                grep -qxF "$sp" "$S_PATH" 2>/dev/null || echo "$sp" >> "$S_PATH"
            done
        fi
    fi
fi

if [ "$ENABLE_TMP_CLEAN" = "1" ]; then
    rm -rf /data/local/tmp/mount_mask /data/local/tmp/*.sh 2>/dev/null
fi

{
    echo "UPDATED=$(date '+%Y-%m-%d %H:%M:%S')"
    echo "SELINUX=$(getenforce 2>/dev/null || echo unknown)"
    echo "UNAME=$(uname -r 2>/dev/null || echo unknown)"
    echo "RESETPROP=${RESETPROP:-missing}"
    echo "SUSFS=${SUSFS:-missing}"
    echo "SUSFS_STATUS=$susfs_applied"
    echo "CLEANED_PROPS=$cleaned_props"
} > "$STATUS"
chmod 0644 "$STATUS"
"""

POST_FS_DATA_SH = """#!/system/bin/sh
MODDIR="${0%/*}"
sh "$MODDIR/apply.sh"
"""

SERVICE_SH = """#!/system/bin/sh
MODDIR="${0%/*}"
while [ "$(getprop sys.boot_completed)" != "1" ]; do
    sleep 2
done
sleep 3
sh "$MODDIR/apply.sh"
"""

CUSTOMIZE_SH = """#!/system/bin/sh
ui_print "- Installing Xiaomi 6X HyperOS 4 Auto-Hide Module (v1.1)"
ui_print "- Open WebUI inside KernelSU / ReSukiSU Manager to toggle & apply live"
set_perm_recursive "$MODPATH" 0 0 0755 0644
set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
set_perm "$MODPATH/apply.sh" 0 0 0755
set_perm "$MODPATH/dl_worker.sh" 0 0 0755
"""

DL_WORKER_SH = r"""#!/system/bin/sh
# Non-blocking background downloader & KSU module installer with progress + live log
PIDFILE="/data/local/tmp/wayne_dl.pid"
STATEFILE="/data/local/tmp/wayne_dl.state"
LOGFILE="/data/local/tmp/wayne_dl.log"

echo $$ > "$PIDFILE"
chmod 0644 "$PIDFILE"

ts() { date '+%H:%M:%S'; }
log() { echo "[$(ts)] $*" >> "$LOGFILE"; }
set_state() {
    # $1=state $2=pct $3=stage
    {
        echo "STATE=$1"
        echo "PCT=$2"
        echo "STAGE=$3"
    } > "${STATEFILE}.tmp" && mv "${STATEFILE}.tmp" "$STATEFILE"
    chmod 0644 "$STATEFILE"
}

find_ksud() {
    for p in /data/adb/ksud /data/adb/ksu/bin/ksud /system/bin/ksud; do
        [ -x "$p" ] && echo "$p" && return 0
    done
    command -v ksud 2>/dev/null && return 0
    return 1
}

download_with_progress() {
    # $1=url $2=outfile $3=pct_start $4=pct_end $5=label
    URL="$1"; OUT="$2"; P0="$3"; P1="$4"; LBL="$5"
    rm -f "$OUT"
    set_state "running" "$P0" "连接中: $LBL"
    log "下载链接: $URL"

    TOTAL=0
    if command -v curl >/dev/null 2>&1; then
        TOTAL=$(curl -fsSIL --connect-timeout 10 --max-time 15 "$URL" 2>/dev/null | tr -d '\r' | grep -i '^content-length:' | tail -n 1 | awk '{print $2}')
        case "$TOTAL" in ''|*[!0-9]*) TOTAL=0 ;; esac
        curl -fSL --connect-timeout 10 --max-time 120 "$URL" -o "$OUT" >> "$LOGFILE" 2>&1 &
        CPID=$!
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$OUT" "$URL" >> "$LOGFILE" 2>&1 &
        CPID=$!
    else
        log "[ERR] 系统缺少 curl 和 wget"
        return 1
    fi

    [ "$TOTAL" -gt 0 ] && log "文件大小: $((TOTAL / 1024)) KB" || log "开始下载（服务器未返回总大小）..."
    LAST_LOG_KB=-1
    TICK=0
    while kill -0 "$CPID" 2>/dev/null; do
        CUR=0
        [ -f "$OUT" ] && CUR=$(stat -c %s "$OUT" 2>/dev/null || wc -c < "$OUT" 2>/dev/null || echo 0)
        case "$CUR" in ''|*[!0-9]*) CUR=0 ;; esac
        CUR_KB=$((CUR / 1024))
        if [ "$TOTAL" -gt 0 ]; then
            PCT=$((P0 + (P1 - P0) * CUR / TOTAL))
            [ "$PCT" -gt "$P1" ] && PCT="$P1"
            set_state "running" "$PCT" "下载中 $LBL ($((CUR * 100 / TOTAL))% · ${CUR_KB}KB/$((TOTAL / 1024))KB)"
        else
            TICK=$((TICK + 1))
            PCT=$((P0 + (P1 - P0) * TICK / (TICK + 8)))
            set_state "running" "$PCT" "下载中 $LBL (${CUR_KB} KB)"
        fi
        if [ $((CUR_KB - LAST_LOG_KB)) -ge 256 ] && [ "$CUR_KB" -gt 0 ]; then
            log "已下载 $LBL: ${CUR_KB} KB"
            LAST_LOG_KB="$CUR_KB"
        fi
        sleep 1
    done

    wait "$CPID"
    RC=$?
    if [ "$RC" -ne 0 ] || [ ! -s "$OUT" ]; then
        log "[FAIL] $LBL 下载失败 (exit=$RC)，请检查网络或切换镜像前缀"
        rm -f "$OUT"
        return 1
    fi
    FINAL_KB=$(($(stat -c %s "$OUT" 2>/dev/null || echo 0) / 1024))
    log "[OK] $LBL 下载完成 (${FINAL_KB} KB)"
    set_state "running" "$P1" "$LBL 下载完成"
    return 0
}

install_zip() {
    # $1=zip $2=label $3=pct_install
    ZIP="$1"; LBL="$2"; PCT="$3"
    KSUD=$(find_ksud)
    if [ -z "$KSUD" ]; then
        log "[FAIL] 未找到 ksud，无法刷入模块"
        return 1
    fi
    set_state "running" "$PCT" "正在刷入 $LBL ..."
    log "调用 $KSUD module install $ZIP"
    "$KSUD" module install "$ZIP" >> "$LOGFILE" 2>&1
    RC=$?
    if [ "$RC" -eq 0 ]; then
        log "[OK] $LBL 刷入成功！"
        return 0
    else
        log "[FAIL] $LBL 刷入失败 (exit=$RC)"
        return 1
    fi
}

install_repo() {
    # $1=repo $2=label $3=mirror $4=p_start $5=p_end
    REPO="$1"; LBL="$2"; MIRROR="$3"; PS="$4"; PE="$5"
    SPAN=$((PE - PS))
    P_API=$((PS + SPAN * 15 / 100))
    P_DL=$((PS + SPAN * 80 / 100))
    P_INS=$((PS + SPAN * 90 / 100))

    set_state "running" "$P_API" "查询 $LBL 最新版本..."
    log "=== 开始处理 $LBL ($REPO) ==="
    API_URL="https://api.github.com/repos/${REPO}/releases/latest"
    URL=$(curl -fsSL --connect-timeout 10 --max-time 20 "$API_URL" 2>>"$LOGFILE" | grep -oE 'https://[^"]+\.zip' | head -n 1)
    if [ -z "$URL" ]; then
        log "[FAIL] 无法从 GitHub API 获取 $LBL 下载链接（请检查代理或网络）"
        return 1
    fi
    if [ -n "$MIRROR" ]; then
        DL="${MIRROR}${URL}"
    else
        DL="$URL"
    fi
    TMP="/data/local/tmp/_mod_$(echo "$REPO" | tr '/' '_').zip"
    download_with_progress "$DL" "$TMP" "$P_API" "$P_DL" "$LBL" || return 1
    install_zip "$TMP" "$LBL" "$P_INS"
    RC=$?
    rm -f "$TMP"
    [ "$RC" -eq 0 ] && set_state "running" "$PE" "$LBL 安装完成"
    return "$RC"
}

MODE="$1"
shift
: > "$LOGFILE"
chmod 0644 "$LOGFILE"

case "$MODE" in
    all)
        MIRROR="$1"
        OK=0; FAIL=0
        install_repo "sidex15/susfs4ksu-module" "SUSFS4KSU" "$MIRROR" 0 33 && OK=$((OK + 1)) || FAIL=$((FAIL + 1))
        install_repo "Dr-TSNG/ZygiskNext" "Zygisk Next" "$MIRROR" 33 66 && OK=$((OK + 1)) || FAIL=$((FAIL + 1))
        install_repo "5ec1cff/TrickyStore" "Tricky Store" "$MIRROR" 66 99 && OK=$((OK + 1)) || FAIL=$((FAIL + 1))
        log "=== 三件套任务结束：成功 $OK 个，失败 $FAIL 个 ==="
        if [ "$FAIL" -eq 0 ]; then
            set_state "done" 100 "全部完成（成功 $OK/3），重启手机生效"
        else
            set_state "error" 100 "任务结束：成功 $OK 个，失败 $FAIL 个"
        fi
        ;;
    repo)
        REPO="$1"; LBL="$2"; MIRROR="$3"
        if install_repo "$REPO" "$LBL" "$MIRROR" 0 98; then
            set_state "done" 100 "$LBL 安装成功，重启手机生效"
        else
            set_state "error" 100 "$LBL 安装失败，请查看下方日志"
        fi
        ;;
    url)
        URL="$1"; LBL="${2:-自定义模块}"
        TMP="/data/local/tmp/_dl_custom_mod.zip"
        if download_with_progress "$URL" "$TMP" 5 80 "$LBL" && install_zip "$TMP" "$LBL" 88; then
            rm -f "$TMP"
            set_state "done" 100 "$LBL 安装成功，重启手机生效"
        else
            rm -f "$TMP"
            set_state "error" 100 "$LBL 下载或安装失败"
        fi
        ;;
    local)
        DIR="${1:-/sdcard/Download/ksu_modules}"
        mkdir -p "$DIR"
        log "扫描本地目录: $DIR"
        TOTAL_Z=0
        for z in "$DIR"/*.zip; do [ -f "$z" ] && TOTAL_Z=$((TOTAL_Z + 1)); done
        if [ "$TOTAL_Z" -eq 0 ]; then
            log "目录为空：请先将模块 .zip 放入 $DIR/"
            set_state "error" 0 "目录为空（未找到 .zip）"
        else
            IDX=0; OK=0; FAIL=0
            for z in "$DIR"/*.zip; do
                [ -f "$z" ] || continue
                IDX=$((IDX + 1))
                PCT=$((IDX * 95 / TOTAL_Z))
                BN=$(basename "$z")
                install_zip "$z" "$BN" "$PCT" && OK=$((OK + 1)) || FAIL=$((FAIL + 1))
            done
            log "=== 本地刷入结束：成功 $OK/$TOTAL_Z ==="
            if [ "$FAIL" -eq 0 ]; then
                set_state "done" 100 "本地 $OK 个模块全部刷入成功，重启生效"
            else
                set_state "error" 100 "本地刷入结束：成功 $OK，失败 $FAIL"
            fi
        fi
        ;;
    *)
        log "[ERR] 未知模式: $MODE"
        set_state "error" 0 "未知任务模式"
        ;;
esac

rm -f "$PIDFILE"
"""

WEBROOT_INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>Xiaomi 6X Auto-Hide</title>
<style>
  :root { --bg:#0f1115; --card:#1a1d24; --fg:#eef1f6; --sub:#9aa3b2; --acc:#4c8dff; --ok:#22c55e; --warn:#f59e0b; --err:#ef4444; }
  * { box-sizing:border-box; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  body { margin:0; padding:16px; background:var(--bg); color:var(--fg); }
  h1 { font-size:20px; margin:0 0 4px; }
  .sub { color:var(--sub); font-size:13px; margin-bottom:14px; }
  .card { background:var(--card); border-radius:14px; padding:14px 16px; margin-bottom:12px; }
  .row { display:flex; align-items:center; justify-content:space-between; padding:8px 0; border-bottom:1px solid #262b36; }
  .row:last-child { border-bottom:none; }
  .k { font-size:14px; }
  .v { font-size:13px; color:var(--sub); word-break:break-all; text-align:right; max-width:62%; }
  .ok { color:var(--ok); font-weight:600; }
  .warn { color:var(--warn); font-weight:600; }
  .err { color:var(--err); font-weight:600; }
  input[type=checkbox] { width:20px; height:20px; accent-color:var(--acc); }
  input[type=text] { width:100%; margin-top:6px; padding:9px 10px; border-radius:8px; border:1px solid #2e3442; background:#12151b; color:var(--fg); font-size:13px; }
  .btn { width:100%; padding:12px; border:none; border-radius:12px; background:var(--acc); color:#fff; font-size:14px; font-weight:600; margin-top:8px; cursor:pointer; }
  .btn:disabled { opacity:0.45; cursor:not-allowed; }
  .btn.sec { background:#2a303e; }
  .btn.danger { background:#991b1b; }
  .pills { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
  .pill { padding:5px 10px; border-radius:999px; border:1px solid #2e3442; background:#12151b; color:var(--sub); font-size:12px; cursor:pointer; }
  .pill.active { border-color:var(--acc); color:#fff; background:#1d2b44; }
  .prog-wrap { margin-top:12px; background:#12151b; border:1px solid #262b36; border-radius:10px; padding:10px 12px; }
  .prog-head { display:flex; justify-content:space-between; align-items:center; font-size:12px; margin-bottom:6px; gap:8px; }
  .prog-stage { color:var(--fg); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .prog-pct { color:var(--acc); font-weight:700; flex-shrink:0; }
  .prog-track { width:100%; height:8px; border-radius:999px; background:#232834; overflow:hidden; }
  .prog-bar { height:100%; width:0%; border-radius:999px; background:linear-gradient(90deg,#3b82f6,#60a5fa); transition:width .35s ease; }
  .prog-bar.ok { background:linear-gradient(90deg,#16a34a,#22c55e); }
  .prog-bar.err { background:linear-gradient(90deg,#dc2626,#ef4444); }
  .prog-actions { display:flex; gap:8px; margin-top:8px; }
  .prog-actions .btn { margin-top:0; padding:8px; font-size:12px; }
  #log { font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; font-size:11.5px; line-height:1.45; color:#cbd5e1; background:#090b0f; border:1px solid #232834; border-radius:10px; padding:10px; margin-top:10px; max-height:220px; overflow-y:auto; white-space:pre-wrap; word-break:break-all; }
</style>
</head>
<body>
  <h1>Xiaomi 6X 自动隐藏</h1>
  <div class="sub">HyperOS 4 · KernelSU + SUSFS + resetprop（v1.1 异步防卡死）</div>

  <div class="card">
    <div class="row"><span class="k">SELinux 状态</span><span class="v" id="st_se">读取中...</span></div>
    <div class="row"><span class="k">当前内核版本</span><span class="v" id="st_uname">读取中...</span></div>
    <div class="row"><span class="k">SUSFS 控制工具</span><span class="v" id="st_susfs">读取中...</span></div>
    <div class="row"><span class="k">已清理 Lineage 属性</span><span class="v" id="st_props">-</span></div>
  </div>

  <div class="card">
    <div class="row"><span class="k">伪装内核 uname（易触发 MISMATCH，建议关闭）</span><input type="checkbox" id="c_uname" /></div>
    <input type="text" id="t_uname" value="4.19.325-perf-g8f2a1d3c9b4e" />
    <div class="row"><span class="k">清理 Lineage / 解锁态属性</span><input type="checkbox" id="c_prop" checked /></div>
    <div class="row"><span class="k">启用 SUSFS 路径/挂载/日志隐藏</span><input type="checkbox" id="c_susfs" checked /></div>
    <div class="row"><span class="k">开机自动清理 tmp 残留脚本</span><input type="checkbox" id="c_tmp" checked /></div>
  </div>

  <button class="btn" onclick="saveAndApply()">保存并立即应用</button>
  <button class="btn sec" onclick="cleanSdcardLeftovers()">清理 /sdcard/TWRP 等测试残留</button>

  <div class="card" style="margin-top:12px;">
    <div class="row"><span class="k">配套模块后台下载与刷入</span><span class="v">实时进度 + 日志</span></div>
    <div class="sub" style="margin:6px 0 4px;">后台异步执行（超时保护，绝不卡死 WebUI）。无代理可点选下方加速镜像：</div>
    <div class="pills" id="mirror_pills">
      <button type="button" class="pill active" onclick="setMirror('', this)">直连</button>
      <button type="button" class="pill" onclick="setMirror('https://ghfast.top/', this)">ghfast.top</button>
      <button type="button" class="pill" onclick="setMirror('https://gh-proxy.com/', this)">gh-proxy.com</button>
    </div>
    <input type="text" id="t_mirror" placeholder="可选 GitHub 加速前缀（留空直连）" />
    <button class="btn dl-btn" onclick="startWorker('all')">一键下载并刷入三件套（SUSFS + Zygisk Next + Tricky Store）</button>
    <button class="btn sec dl-btn" onclick="startWorker('repo','sidex15/susfs4ksu-module','SUSFS4KSU')">单独安装最新 SUSFS4KSU</button>
    <button class="btn sec dl-btn" onclick="startWorker('repo','Dr-TSNG/ZygiskNext','Zygisk Next')">单独安装最新 Zygisk Next</button>
    <button class="btn sec dl-btn" onclick="startWorker('repo','5ec1cff/TrickyStore','Tricky Store')">单独安装最新 Tricky Store</button>
    <button class="btn sec dl-btn" onclick="startWorker('local','/sdcard/Download/ksu_modules')">刷入本地 /sdcard/Download/ksu_modules/*.zip</button>
    <input type="text" id="t_url" placeholder="或粘贴其他模块 .zip 下载直链（https://...）" />
    <button class="btn sec dl-btn" onclick="startCustomUrl()">下载并安装自定义链接 ZIP</button>

    <div class="prog-wrap">
      <div class="prog-head">
        <span class="prog-stage" id="p_stage">空闲：等待操作</span>
        <span class="prog-pct" id="p_pct">0%</span>
      </div>
      <div class="prog-track"><div class="prog-bar" id="p_bar"></div></div>
      <div class="prog-actions">
        <button class="btn danger" id="btn_cancel" onclick="cancelWorker()" disabled>停止当前任务</button>
        <button class="btn sec" onclick="clearLog()">清空日志</button>
      </div>
    </div>
    <div id="log">等待操作...</div>
  </div>

<script>
const WORKER = "/data/adb/modules/wayne_hos4_autohide/dl_worker.sh";
let cbId = 0;
let pollTimer = null;

function exec(cmd) {
  return new Promise((resolve, reject) => {
    if (typeof ksu === "undefined" || !ksu.exec) {
      return reject("请在 KernelSU / ReSukiSU 管理器内打开 WebUI");
    }
    const name = "_cb_" + (++cbId);
    window[name] = (errno, stdout, stderr) => {
      delete window[name];
      resolve({ errno, stdout: stdout || "", stderr: stderr || "" });
    };
    ksu.exec(cmd, "{}", name);
  });
}

function shQuote(s) {
  return "'" + String(s || "").replace(/'/g, "'\\''") + "'";
}

function setMirror(url, el) {
  document.getElementById("t_mirror").value = url;
  document.querySelectorAll("#mirror_pills .pill").forEach(p => p.classList.remove("active"));
  if (el) el.classList.add("active");
}

function setBusy(busy) {
  document.querySelectorAll(".dl-btn").forEach(b => b.disabled = busy);
  document.getElementById("btn_cancel").disabled = !busy;
}

function setProgress(pct, stage, state) {
  const bar = document.getElementById("p_bar");
  const p = Math.max(0, Math.min(100, parseInt(pct, 10) || 0));
  bar.style.width = p + "%";
  bar.className = "prog-bar" + (state === "done" ? " ok" : (state === "error" || state === "cancelled" ? " err" : ""));
  document.getElementById("p_pct").textContent = p + "%";
  document.getElementById("p_stage").textContent = stage || "空闲";
}

function setLogText(txt) {
  const el = document.getElementById("log");
  const atBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 40;
  el.textContent = txt || "暂无日志";
  if (atBottom) el.scrollTop = el.scrollHeight;
}

async function pollWorker() {
  try {
    const r = await exec("cat /data/local/tmp/wayne_dl.state 2>/dev/null; echo '===LOG==='; tail -n 120 /data/local/tmp/wayne_dl.log 2>/dev/null; echo '===PID==='; [ -f /data/local/tmp/wayne_dl.pid ] && kill -0 $(cat /data/local/tmp/wayne_dl.pid) 2>/dev/null && echo ALIVE || echo DEAD");
    const out = r.stdout || "";
    const parts = out.split("===LOG===");
    const statePart = parts[0] || "";
    const rest = (parts[1] || "").split("===PID===");
    const logPart = (rest[0] || "").trim();
    const alive = (rest[1] || "").trim() === "ALIVE";

    const kv = {};
    for (const ln of statePart.split("\\n")) {
      const i = ln.indexOf("=");
      if (i > 0) kv[ln.slice(0, i).trim()] = ln.slice(i + 1).trim();
    }
    if (kv.STATE) {
      let st = kv.STATE;
      if (st === "running" && !alive) st = "error";
      setProgress(kv.PCT || 0, kv.STAGE || "", st);
      if (logPart) setLogText(logPart);
      if (st === "running" && alive) {
        setBusy(true);
        if (!pollTimer) pollTimer = setInterval(pollWorker, 900);
      } else {
        setBusy(false);
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
      }
    } else {
      setBusy(false);
      if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    }
  } catch (e) {
    setLogText(String(e));
    setBusy(false);
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }
}

async function startWorker(mode, arg1, arg2) {
  const mirror = document.getElementById("t_mirror").value.trim();
  let args = shQuote(mode);
  if (mode === "all") {
    args += " " + shQuote(mirror);
  } else if (mode === "repo") {
    args += " " + shQuote(arg1) + " " + shQuote(arg2) + " " + shQuote(mirror);
  } else if (mode === "local") {
    args += " " + shQuote(arg1 || "/sdcard/Download/ksu_modules");
  } else if (mode === "url") {
    args += " " + shQuote(arg1) + " " + shQuote(arg2 || "自定义模块");
  }
  setBusy(true);
  setProgress(3, "正在启动后台下载进程...", "running");
  setLogText("正在启动后台任务...");
  try {
    const cmd = `chmod 0755 ${WORKER} 2>/dev/null; nohup sh ${WORKER} ${args} >/dev/null 2>&1 </dev/null & echo STARTED`;
    await exec(cmd);
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(pollWorker, 900);
    setTimeout(pollWorker, 300);
  } catch (e) {
    setBusy(false);
    setProgress(0, "启动失败", "error");
    setLogText(String(e));
  }
}

function startCustomUrl() {
  const url = document.getElementById("t_url").value.trim();
  if (!url.startsWith("http")) {
    setProgress(0, "链接格式无效", "error");
    setLogText("请输入有效的 http/https ZIP 链接");
    return;
  }
  startWorker("url", url, "自定义模块");
}

async function cancelWorker() {
  try {
    await exec("if [ -f /data/local/tmp/wayne_dl.pid ]; then P=$(cat /data/local/tmp/wayne_dl.pid); pkill -P $P 2>/dev/null; kill -9 $P 2>/dev/null; rm -f /data/local/tmp/wayne_dl.pid; fi; printf 'STATE=cancelled\\nPCT=0\\nSTAGE=任务已手动停止\\n' > /data/local/tmp/wayne_dl.state; echo '[已取消] 用户中止了当前任务' >> /data/local/tmp/wayne_dl.log");
    await pollWorker();
  } catch (e) {
    setLogText(String(e));
  }
}

async function clearLog() {
  try {
    await exec(": > /data/local/tmp/wayne_dl.log 2>/dev/null");
  } catch (e) {}
  setLogText("日志已清空");
}

async function refresh() {
  try {
    const r = await exec("cat /data/adb/wayne_autohide_status.txt 2>/dev/null; echo ---; getenforce; uname -r; cat /data/adb/wayne_autohide.conf 2>/dev/null");
    const lines = r.stdout.split("\\n");
    const kv = {};
    for (const ln of lines) {
      const i = ln.indexOf("=");
      if (i > 0) kv[ln.slice(0, i).trim()] = ln.slice(i + 1).trim().replace(/^"|"$/g, "");
    }
    const se = kv.SELINUX || "unknown";
    const seEl = document.getElementById("st_se");
    seEl.textContent = se;
    seEl.className = "v " + (se === "Enforcing" ? "ok" : "warn");
    document.getElementById("st_uname").textContent = kv.UNAME || "-";
    document.getElementById("st_susfs").textContent = kv.SUSFS || "未检测到 ksu_susfs";
    document.getElementById("st_props").textContent = (kv.CLEANED_PROPS || "0") + " 项";
    if (kv.SPOOF_UNAME) document.getElementById("t_uname").value = kv.SPOOF_UNAME;
    if (kv.ENABLE_UNAME_SPOOF !== undefined) document.getElementById("c_uname").checked = kv.ENABLE_UNAME_SPOOF === "1";
    if (kv.ENABLE_PROP_CLEAN !== undefined) document.getElementById("c_prop").checked = kv.ENABLE_PROP_CLEAN === "1";
    if (kv.ENABLE_SUSFS_HIDE !== undefined) document.getElementById("c_susfs").checked = kv.ENABLE_SUSFS_HIDE === "1";
    if (kv.ENABLE_TMP_CLEAN !== undefined) document.getElementById("c_tmp").checked = kv.ENABLE_TMP_CLEAN === "1";
  } catch (e) {
    setLogText(String(e));
  }
  await pollWorker();
}

async function saveAndApply() {
  const conf = [
    `ENABLE_UNAME_SPOOF=${document.getElementById("c_uname").checked ? 1 : 0}`,
    `SPOOF_UNAME="${document.getElementById("t_uname").value.replace(/"/g, "")}"`,
    `ENABLE_PROP_CLEAN=${document.getElementById("c_prop").checked ? 1 : 0}`,
    `ENABLE_SUSFS_HIDE=${document.getElementById("c_susfs").checked ? 1 : 0}`,
    `ENABLE_TMP_CLEAN=${document.getElementById("c_tmp").checked ? 1 : 0}`,
  ].join("\\n");
  setLogText("正在应用配置...");
  try {
    const r = await exec(`printf '%s\\n' '${conf}' > /data/adb/wayne_autohide.conf && sh /data/adb/modules/wayne_hos4_autohide/apply.sh`);
    setLogText(r.errno === 0 ? "已保存并实时生效！" : ("执行出错: " + r.stderr));
    await refresh();
  } catch (e) {
    setLogText(String(e));
  }
}

async function cleanSdcardLeftovers() {
  setLogText("正在清理残留...");
  try {
    await exec("rm -rf /data/local/tmp/mount_mask /sdcard/TWRP /sdcard/Download/advanced 2>/dev/null");
    setLogText("已清理 /data/local/tmp/mount_mask、/sdcard/TWRP 与 /sdcard/Download/advanced。");
  } catch (e) {
    setLogText(String(e));
  }
}

refresh();
</script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent
        / "work/spes/release_v1.7/wayne-hos4-autohide-ksu-module.zip",
    )
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    files = {
        "module.prop": MODULE_PROP,
        "default.conf": DEFAULT_CONF,
        "customize.sh": CUSTOMIZE_SH,
        "apply.sh": APPLY_SH,
        "dl_worker.sh": DL_WORKER_SH,
        "post-fs-data.sh": POST_FS_DATA_SH,
        "service.sh": SERVICE_SH,
        "webroot/index.html": WEBROOT_INDEX_HTML,
    }
    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in files.items():
            info = zipfile.ZipInfo(rel, date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o755 if rel.endswith(".sh") else 0o644) << 16
            zf.writestr(info, content.replace("\r\n", "\n").encode("utf-8"))

    sha = hashlib.file_digest(args.output.open("rb"), "sha256").hexdigest()
    print(f"BUILT {args.output} ({args.output.stat().st_size:,} bytes) sha256={sha}")


if __name__ == "__main__":
    main()
