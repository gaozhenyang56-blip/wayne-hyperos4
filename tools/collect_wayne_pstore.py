#!/usr/bin/env python3
"""Read-only ADB evidence capture. Never reboot, flash, clear logs or delete pstore."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import shlex
import subprocess
import tarfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--adb', default='adb', help='Path to adb.exe')
    parser.add_argument('--serial', help='Required when more than one ADB device is connected')
    parser.add_argument('--su', action='store_true', help='Use already available su; TWRP normally needs no su')
    parser.add_argument('--output', type=Path, help='New evidence directory (must not exist)')
    args = parser.parse_args()
    devices = subprocess.run([args.adb, 'devices'], capture_output=True, check=True, timeout=15)
    available = {}
    for line in devices.stdout.decode(errors='replace').splitlines()[1:]:
        fields = line.split()
        if len(fields) == 2:
            available[fields[0]] = fields[1]
    if args.serial:
        serial = args.serial
    elif len(available) == 1:
        serial = next(iter(available))
    else:
        parser.error('Connect one ADB device or specify --serial; no device changes were made')
    if available.get(serial) not in ('device', 'recovery'):
        parser.error('Selected device is not ready for ADB; no device changes were made')

    output = args.output or Path('work/spes') / ('pstore_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    output.mkdir(parents=True, exist_ok=False)
    # exec-out preserves binary stdout on Windows. The remote exit status is
    # framed explicitly because exec-out itself does not return that status.
    adb = [args.adb, '-s', serial, 'exec-out']
    # Capture persistent crash data first, before the larger live logs.
    commands = [
        ('pstore-list.txt', 'ls -la /sys/fs/pstore'),
        ('pstore.tar', 'tar -C /sys/fs/pstore -cf - .'),
        ('console-ramoops-0.txt', 'cat /sys/fs/pstore/console-ramoops-0'),
        ('dmesg-ramoops-0.txt', 'cat /sys/fs/pstore/dmesg-ramoops-0'),
        ('last_kmsg.txt', 'cat /proc/last_kmsg'),
        ('pstore-environment.txt', 'cat /proc/mounts; ls -la /sys/bus/platform/drivers/ramoops; getprop ro.boot.bootreason'),
        ('kernel-identity.txt', 'uname -a; cat /proc/version; cat /proc/cmdline'),
        ('getprop.txt', 'getprop'),
        ('dmesg.txt', 'dmesg'),
        ('logcat.txt', 'logcat -b main -b system -b crash -b radio -d -v threadtime -t 3000'),
    ]
    report = {'captured_at_utc': datetime.now(timezone.utc).isoformat(), 'serial': serial, 'su': args.su, 'files': {}}
    valid_pstore = False
    for filename, command in commands:
        # ADB sends one remote shell command; quote the su payload
        # there rather than relying on Windows argv quoting to survive the device shell.
        remote = ('su -c ' + shlex.quote(command)) if args.su else command
        remote = '(' + remote + '); wayne_capture_status=$?; printf "\\nWAYNE_CAPTURE_EXIT=%d\\n" "$wayne_capture_status"'
        argv = adb + [remote]
        try:
            result = subprocess.run(argv, capture_output=True, timeout=30)
            match = re.search(rb'\nWAYNE_CAPTURE_EXIT=(\d+)\r?\n\Z', result.stdout)
            returncode = int(match.group(1)) if match and result.returncode == 0 else -1
            payload = result.stdout[:match.start()] if match else result.stdout
            # exec-out merges remote stderr into stdout. Preserve failed command
            # output as diagnostics, never as a successfully captured crash log.
            data = payload if returncode == 0 else b''
            errors = result.stderr + (payload if returncode != 0 else b'')
            (output / filename).write_bytes(data)
            (output / (filename + '.stderr.txt')).write_bytes(errors)
            entry = {'returncode': returncode, 'adb_returncode': result.returncode, 'bytes': len(data),
                     'sha256': hashlib.sha256(data).hexdigest()}
            if filename == 'pstore.tar' and returncode == 0:
                try:
                    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
                        entry['members'] = [m.name for m in archive.getmembers() if m.isfile()]
                        valid_pstore = bool(entry['members'])
                except tarfile.TarError as exc:
                    entry['archive_error'] = str(exc)
            if filename in ('console-ramoops-0.txt', 'dmesg-ramoops-0.txt'):
                valid_pstore |= returncode == 0 and bool(data.strip())
        except subprocess.TimeoutExpired:
            entry = {'error': 'timeout after 30 seconds'}
        report['files'][filename] = entry
        print(filename, json.dumps(entry, ensure_ascii=True))
        (output / 'capture-report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    report['pstore_captured'] = valid_pstore
    (output / 'capture-report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('Saved:', output.resolve())
    if not valid_pstore:
        raise SystemExit('No nonempty pstore captured. Check stderr files; use recovery ADB or --su with existing root. Do not reboot just to retry.')


if __name__ == '__main__':
    main()
