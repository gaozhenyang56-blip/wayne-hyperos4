#!/usr/bin/env python3
"""Parse and classify secilc neverallow failures from compiler.log."""
import argparse
import hashlib
import json
import pathlib
import re
from typing import Dict, List

ROOT = pathlib.Path(__file__).resolve().parent.parent

HEADER_RE = re.compile(r'^neverallow check failed at ([^:\s]+):(\d+)(?: from (.+))?$')
ALLOW_RE = re.compile(r'^\s+allow at ([^:\s]+):(\d+)(?: from (.+))?$')


def _partition_side(path_str: str) -> str:
    norm = path_str.replace('\\', '/')
    if '/vendor/' in norm or norm.startswith('vendor/') or 'vendor_sepolicy.cil' in norm or 'plat_pub_versioned.cil' in norm:
        return 'vendor'
    if '/system_ext/' in norm or 'system_ext_sepolicy.cil' in norm:
        return 'system_ext'
    if '/product/' in norm or 'product_sepolicy.cil' in norm:
        return 'product'
    return 'platform'


def parse_compiler_log(log_text: str) -> List[Dict[str, object]]:
    """Parse secilc stderr/stdout into structured neverallow conflict blocks."""
    lines = log_text.splitlines()
    conflicts: List[Dict[str, object]] = []
    i = 0
    while i < len(lines):
        m = HEADER_RE.match(lines[i])
        if not m:
            i += 1
            continue
        na_file, na_line, na_source = m.group(1), int(m.group(2)), m.group(3)
        na_rule = lines[i + 1].strip() if i + 1 < len(lines) else ''
        i += 2
        allows: List[Dict[str, object]] = []
        while i < len(lines):
            if HEADER_RE.match(lines[i]) or lines[i].startswith('Failed to '):
                break
            if lines[i].strip() == '<root>':
                i += 1
                continue
            am = ALLOW_RE.match(lines[i])
            if am:
                allow_file, allow_line, allow_source = am.group(1), int(am.group(2)), am.group(3)
                allow_rule = lines[i + 1].strip() if i + 1 < len(lines) else ''
                allows.append({
                    'file': allow_file,
                    'line': allow_line,
                    'source': allow_source,
                    'side': _partition_side(allow_file),
                    'rule': allow_rule,
                })
                i += 2
                continue
            i += 1

        na_side = _partition_side(na_file)
        allow_sides = {a['side'] for a in allows}
        if na_side != 'vendor' and allow_sides == {'vendor'}:
            category = 'vendor_overprivilege_allow'
        elif na_side == 'vendor' and 'vendor' not in allow_sides:
            category = 'stale_vendor_neverallow_vs_new_platform'
        elif na_side != 'vendor' and 'vendor' not in allow_sides:
            category = 'platform_self_conflict_via_mapping'
        else:
            category = 'mixed_conflict'

        conflicts.append({
            'category': category,
            'neverallow': {
                'file': na_file,
                'line': na_line,
                'source': na_source,
                'side': na_side,
                'rule': na_rule,
            },
            'allows': allows,
        })
    return conflicts


def summarize_conflicts(conflicts: List[Dict[str, object]]) -> Dict[str, object]:
    """Compute counts and actionable remediation breakdown."""
    counts: Dict[str, int] = {}
    vendor_overpriv_rules: List[str] = []
    stale_vendor_neverallows: List[str] = []
    mapping_conflicts: List[str] = []

    for item in conflicts:
        cat = str(item['category'])
        counts[cat] = counts.get(cat, 0) + 1
        if cat == 'vendor_overprivilege_allow':
            for a in item['allows']:
                rule = str(a['rule'])
                if rule not in vendor_overpriv_rules:
                    vendor_overpriv_rules.append(rule)
        elif cat == 'stale_vendor_neverallow_vs_new_platform':
            rule = str(item['neverallow']['rule'])
            if rule not in stale_vendor_neverallows:
                stale_vendor_neverallows.append(rule)
        elif cat == 'platform_self_conflict_via_mapping':
            rule = str(item['neverallow']['rule'])
            if rule not in mapping_conflicts:
                mapping_conflicts.append(rule)

    return {
        'total_conflicts': len(conflicts),
        'counts_by_category': counts,
        'vendor_overprivilege_allow_rules': vendor_overpriv_rules,
        'stale_vendor_neverallow_rules': stale_vendor_neverallows,
        'platform_mapping_conflict_neverallows': mapping_conflicts,
    }


def analyze_file(log_path: pathlib.Path) -> Dict[str, object]:
    raw = log_path.read_bytes()
    text = raw.decode('utf-8', errors='replace')
    conflicts = parse_compiler_log(text)
    summary = summarize_conflicts(conflicts)
    return {
        'schema': 'wayne.selinux-neverallow-analysis.v1',
        'source_log': str(log_path),
        'source_sha256': hashlib.sha256(raw).hexdigest(),
        'summary': summary,
        'conflicts': conflicts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--log',
        type=pathlib.Path,
        default=ROOT / 'research/wayne-os4-policy/compiler.log',
        help='Path to secilc compiler.log',
    )
    parser.add_argument(
        '--output',
        type=pathlib.Path,
        default=ROOT / 'research/wayne-os4-policy/neverallow-analysis.json',
        help='Path to write structured JSON analysis',
    )
    args = parser.parse_args()
    report = analyze_file(args.log)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps(report['summary'], indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
