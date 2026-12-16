#!/usr/bin/env python3
"""Build Xiaomi 6X (wayne) HyperOS 4 Auto-Hide ReSukiSU/KSU module with native WebUI."""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import zipfile

MODULE_PROP = """id=wayne_hos4_autohide
name=Xiaomi 6X HyperOS 4 Auto-Hide (SUSFS + Prop Clean)
version=v1.0
versionCode=100
author=wayne-hyperos4
description=Auto-configures SUSFS uname/path/log hiding, cleans vendor Lineage/debug props via resetprop, and removes bringup temp leftovers. Supports ReSukiSU/KSU WebUI.
"""

DEFAULT_CONF = """ENABLE_UNAME_SPOOF=1
SPOOF_UNAME="4.19.325-perf-g8f2a1d3c9b4e"
ENABLE_PROP_CLEAN=1
ENABLE_SUSFS_HIDE=1
ENABLE_TMP_CLEAN=1
"""

APPLY_SH = """#!/system/bin/sh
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

    # Delete leftover LineageOS / custom ROM vendor properties
    for key in $("$RESETPROP" | grep -iE '^(ro\\.|persist\\.)?(lineage|cm\\.|los\\.|custom\\.rom)' | cut -d= -f1 | tr -d '[] '); do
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
        for hp in /sdcard/TWRP /data/local/tmp/mount_mask /data/adb/ksu /data/adb/modules; do
            [ -e "$hp" ] && "$SUSFS" add_sus_path "$hp" >/dev/null 2>&1
        done
        "$SUSFS" hide_sus_mnts_for_all_procs 1 >/dev/null 2>&1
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
ui_print "- Installing Xiaomi 6X HyperOS 4 Auto-Hide Module"
ui_print "- Open WebUI inside ReSukiSU Manager to toggle & apply live"
set_perm_recursive "$MODPATH" 0 0 0755 0644
set_perm "$MODPATH/post-fs-data.sh" 0 0 0755
set_perm "$MODPATH/service.sh" 0 0 0755
set_perm "$MODPATH/apply.sh" 0 0 0755
"""

WEBROOT_INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>Xiaomi 6X Auto-Hide</title>
<style>
  :root { --bg:#0f1115; --card:#1a1d24; --fg:#eef1f6; --sub:#9aa3b2; --acc:#4c8dff; --ok:#22c55e; --warn:#f59e0b; }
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
  input[type=checkbox] { width:20px; height:20px; accent-color:var(--acc); }
  input[type=text] { width:100%; margin-top:6px; padding:9px 10px; border-radius:8px; border:1px solid #2e3442; background:#12151b; color:var(--fg); font-size:13px; }
  .btn { width:100%; padding:12px; border:none; border-radius:12px; background:var(--acc); color:#fff; font-size:15px; font-weight:600; margin-top:8px; }
  .btn.sec { background:#2a303e; }
  #log { font-size:12px; color:var(--sub); white-space:pre-wrap; margin-top:8px; }
</style>
</head>
<body>
  <h1>Xiaomi 6X 自动隐藏</h1>
  <div class="sub">HyperOS 4 · ReSukiSU + SUSFS + resetprop（零额外 APK）</div>

  <div class="card">
    <div class="row"><span class="k">SELinux 状态</span><span class="v" id="st_se">读取中...</span></div>
    <div class="row"><span class="k">当前内核版本</span><span class="v" id="st_uname">读取中...</span></div>
    <div class="row"><span class="k">SUSFS 控制工具</span><span class="v" id="st_susfs">读取中...</span></div>
    <div class="row"><span class="k">已清理 Lineage 属性</span><span class="v" id="st_props">-</span></div>
  </div>

  <div class="card">
    <div class="row"><span class="k">伪装内核 uname（隐藏 LKGeek）</span><input type="checkbox" id="c_uname" checked /></div>
    <input type="text" id="t_uname" value="4.19.325-perf-g8f2a1d3c9b4e" />
    <div class="row"><span class="k">清理 Lineage / 解锁态属性</span><input type="checkbox" id="c_prop" checked /></div>
    <div class="row"><span class="k">启用 SUSFS 路径/挂载/日志隐藏</span><input type="checkbox" id="c_susfs" checked /></div>
    <div class="row"><span class="k">开机自动清理 tmp 残留脚本</span><input type="checkbox" id="c_tmp" checked /></div>
  </div>

  <button class="btn" onclick="saveAndApply()">保存并立即应用</button>
  <button class="btn sec" onclick="cleanSdcardLeftovers()">清理 /sdcard/TWRP 等测试残留</button>

  <div class="card" style="margin-top:12px;">
    <div class="row"><span class="k">官方配套模块一键自动下载并刷入</span><span class="v">自动拉取 Latest</span></div>
    <div class="sub" style="margin:6px 0 8px;">自动查询 GitHub Releases 最新版并调用 ReSukiSU <code>ksud module install</code> 刷入（国内无代理可填加速前缀，留空直连）。</div>
    <input type="text" id="t_mirror" placeholder="可选 GitHub 加速前缀，例如 https://ghfast.top/ （留空直连）" />
    <button class="btn" onclick="installAllThree()">一键自动下载并刷入三件套（SUSFS + Zygisk Next + Tricky Store）</button>
    <button class="btn sec" onclick="installLatestRepo('sidex15/susfs4ksu-module','SUSFS4KSU')">单独安装最新 SUSFS4KSU</button>
    <button class="btn sec" onclick="installLatestRepo('Dr-TSNG/ZygiskNext','Zygisk Next')">单独安装最新 Zygisk Next</button>
    <button class="btn sec" onclick="installLatestRepo('5ec1cff/TrickyStore','Tricky Store')">单独安装最新 Tricky Store</button>
    <button class="btn sec" onclick="installLocalModules()">刷入本地 /sdcard/Download/ksu_modules/*.zip</button>
    <input type="text" id="t_url" placeholder="或手动粘贴其他模块 .zip 下载直链（https://...）" />
    <button class="btn sec" onclick="installFromUrl()">下载并安装自定义链接 ZIP</button>
  </div>
  <div id="log"></div>

<script>
let cbId = 0;
function exec(cmd) {
  return new Promise((resolve, reject) => {
    if (typeof ksu === "undefined" || !ksu.exec) {
      return reject("请在 ReSukiSU / KernelSU 管理器内打开 WebUI");
    }
    const name = "_cb_" + (++cbId);
    window[name] = (errno, stdout, stderr) => {
      delete window[name];
      resolve({ errno, stdout: stdout || "", stderr: stderr || "" });
    };
    ksu.exec(cmd, "{}", name);
  });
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
    document.getElementById("log").textContent = String(e);
  }
}

async function saveAndApply() {
  const conf = [
    `ENABLE_UNAME_SPOOF=${document.getElementById("c_uname").checked ? 1 : 0}`,
    `SPOOF_UNAME="${document.getElementById("t_uname").value.replace(/"/g, "")}"`,
    `ENABLE_PROP_CLEAN=${document.getElementById("c_prop").checked ? 1 : 0}`,
    `ENABLE_SUSFS_HIDE=${document.getElementById("c_susfs").checked ? 1 : 0}`,
    `ENABLE_TMP_CLEAN=${document.getElementById("c_tmp").checked ? 1 : 0}`,
  ].join("\\n");
  document.getElementById("log").textContent = "正在应用配置...";
  try {
    const r = await exec(`printf '%s\\n' '${conf}' > /data/adb/wayne_autohide.conf && sh /data/adb/modules/wayne_hos4_autohide/apply.sh`);
    document.getElementById("log").textContent = r.errno === 0 ? "已保存并实时生效！" : ("执行出错: " + r.stderr);
    await refresh();
  } catch (e) {
    document.getElementById("log").textContent = String(e);
  }
}

async function cleanSdcardLeftovers() {
  document.getElementById("log").textContent = "正在清理残留...";
  try {
    await exec("rm -rf /data/local/tmp/mount_mask /sdcard/TWRP /sdcard/Download/advanced 2>/dev/null");
    document.getElementById("log").textContent = "已清理 /data/local/tmp/mount_mask、/sdcard/TWRP 与 /sdcard/Download/advanced。";
  } catch (e) {
    document.getElementById("log").textContent = String(e);
  }
}

async function installLatestRepo(repo, label) {
  const mirror = document.getElementById("t_mirror").value.trim();
  const logEl = document.getElementById("log");
  logEl.textContent = `正在获取 ${label} (${repo}) 最新版本...`;
  try {
    const safeMirror = mirror.replace(/'/g, "");
    const cmd = `KSUD=$(command -v ksud || echo /data/adb/ksud); [ -x /data/adb/ksu/bin/ksud ] && KSUD=/data/adb/ksu/bin/ksud; URL=$(curl -fsSL "https://api.github.com/repos/${repo}/releases/latest" | grep -oE 'https://[^"]+\\.zip' | head -n 1); if [ -z "$URL" ]; then echo "[FAIL] 无法获取 ${label} 最新版本链接（请检查网络/代理）"; exit 1; fi; [ -n '${safeMirror}' ] && DL='${safeMirror}'"$URL" || DL="$URL"; echo "Downloading $DL ..."; TMP=/data/local/tmp/_mod_${repo.replace('/','_')}.zip; rm -f "$TMP"; (curl -fsSL "$DL" -o "$TMP" || wget -qO "$TMP" "$DL") && "$KSUD" module install "$TMP" 2>&1 && rm -f "$TMP" && echo "[OK] ${label} 已安装完成！" || echo "[FAIL] ${label} 下载或安装失败"`;
    const r = await exec(cmd);
    logEl.textContent = (r.stdout + "\\n" + r.stderr).trim();
    return r.errno === 0;
  } catch (e) {
    logEl.textContent = String(e);
    return false;
  }
}

async function installAllThree() {
  const logEl = document.getElementById("log");
  const list = [
    ["sidex15/susfs4ksu-module", "SUSFS4KSU"],
    ["Dr-TSNG/ZygiskNext", "Zygisk Next"],
    ["5ec1cff/TrickyStore", "Tricky Store"],
  ];
  let out = [];
  for (const [repo, label] of list) {
    logEl.textContent = out.join("\\n") + `\\n正在安装 ${label}...`;
    const ok = await installLatestRepo(repo, label);
    out.push((ok ? "✓ " : "✗ ") + label + ": " + logEl.textContent.split("\\n").pop());
  }
  out.push("\\n全部流程结束，请重启手机使模块生效！");
  logEl.textContent = out.join("\\n");
}

async function installLocalModules() {
  const dir = "/sdcard/Download/ksu_modules";
  document.getElementById("log").textContent = "正在扫描 " + dir + " ...";
  try {
    const cmd = `mkdir -p ${dir}; KSUD=$(command -v ksud || echo /data/adb/ksud); [ -x /data/adb/ksu/bin/ksud ] && KSUD=/data/adb/ksu/bin/ksud; cnt=0; for z in ${dir}/*.zip; do [ -f "$z" ] || continue; echo "Installing $z ..."; "$KSUD" module install "$z" 2>&1; cnt=$((cnt+1)); done; [ "$cnt" -eq 0 ] && echo "目录为空：请先将模块 .zip 放到 ${dir}/" || echo "已完成 $cnt 个模块安装，重启后生效！"`;
    const r = await exec(cmd);
    document.getElementById("log").textContent = (r.stdout + "\\n" + r.stderr).trim();
  } catch (e) {
    document.getElementById("log").textContent = String(e);
  }
}

async function installFromUrl() {
  const url = document.getElementById("t_url").value.trim();
  if (!url.startsWith("http")) {
    document.getElementById("log").textContent = "请输入有效的 http/https ZIP 链接";
    return;
  }
  document.getElementById("log").textContent = "正在下载并安装模块...";
  try {
    const safeUrl = url.replace(/'/g, "");
    const cmd = `KSUD=$(command -v ksud || echo /data/adb/ksud); [ -x /data/adb/ksu/bin/ksud ] && KSUD=/data/adb/ksu/bin/ksud; TMP=/data/local/tmp/_dl_mod.zip; rm -f "$TMP"; (curl -fsSL '${safeUrl}' -o "$TMP" || wget -qO "$TMP" '${safeUrl}') && "$KSUD" module install "$TMP" 2>&1 && rm -f "$TMP" && echo "安装成功，重启后生效！" || echo "下载或安装失败（请检查网络/代理）"`;
    const r = await exec(cmd);
    document.getElementById("log").textContent = (r.stdout + "\\n" + r.stderr).trim();
  } catch (e) {
    document.getElementById("log").textContent = String(e);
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
