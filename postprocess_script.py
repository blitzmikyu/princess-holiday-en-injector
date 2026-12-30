#!/usr/bin/env python3
"""Post-process the patched Princess Holiday script:
1. Apply line-targeted system-area literal substitutions that the normal
   paginating translation builder must not treat as clickwait text
2. Translate Japanese name substrings inside mov $face values (nameplates),
   preserving prefix codes (digits/letters are sprite/position codes)
3. Insert english mode after *define
Usage: python3 postprocess_script.py <infile> <outfile> (XOR-encoded nscript.dat)
"""
import json
import re
import sys
from dataclasses import dataclass

from pathlib import Path
from injectlib import load_script, encode_text

# Sorted longest-first at use time so compounds beat partial overlaps.
NAME_MAP = [
    ('レティシア', 'Leticia'), ('エレノア', 'Eleanor'), ('レノア', 'Eleanor'),
    ('シルフィ', 'Shilphy'), ('レイチェル', 'Rachel'), ('クリフ', 'Cliff'),
    ('ラピス', 'Lapis'), ('ウェン', 'Wen'), ('レティ', 'Lettie'), ('エル', 'Elle'),
    ('フィー', 'Fee'), ('レイ', 'Rae'), ('ピア', 'Pia'),
    ('神官服の女の子', 'Cleric Girl'), ('マントの女の子', 'Cloaked Girl'),
    ('どこかの御令嬢', 'Young Noblewoman'), ('マッシュルーム卿', 'Lord Mushroom'),
    ('マッシュルーム', 'Mushroom'), ('前国王', 'Former King'), ('国王', 'King'),
    ('伝令兵士', 'Messenger'), ('近衛兵', 'Royal Guardsman'),
    ('偉そうな兵士', 'Arrogant Soldier'), ('偉そうな兵', 'Arrogant Soldier'),
    ('牢番の兵士', 'Jail Guard'), ('下っ端兵たち', 'Lowly Soldiers'),
    ('下っ端兵', 'Lowly Soldier'), ('兵士', 'Soldier'), ('上官', 'Officer'),
    ('偉そうな神官', 'Arrogant Cleric'), ('村の神官', 'Village Cleric'),
    ('神（クリフ）', 'God (Cliff)'), ('エレノア母', "Eleanor's Mother"),
    ('師匠', 'Master'), ('子供', 'Child'), ('少女', 'Girl'),
    ('客一同', 'All Customers'), ('客たち', 'Customers'), ('客達', 'Customers'),
    ('扉の外の客', 'Outside'), ('観客', 'Audience'), ('客', 'Customer'),
    ('酔っ払い', 'Drunkard'), ('おばちゃん', 'Auntie'), ('使者', 'Messenger'),
    ('シャドウムーン', 'Shadowmoon'), ('少年', 'Boy'), ('黒服の騎士', 'Black Knight'),
    ('娘', 'Daughter'), ('牛', 'Cow'), ('別の女の声', 'Another Woman'),
    ('女の声', "Woman's Voice"), ('男の声', "Man's Voice"), ('呟き声', 'Murmuring Voice'),
    ('声', 'Voice'), ('中年男', 'Middle-Aged Man'), ('貴族風の男', 'Nobleman'),
    ('男たち', 'Men'), ('男性', 'Man'), ('男', 'Man'), ('女性陣', 'Women'),
    ('女の子', 'Girl'), ('女性', 'Woman'), ('女', 'Woman'),
    ('老婆', 'Old Woman'), ('老人', 'Old Man'), ('店主婦', 'Shopkeeper Wife'),
    ('店主', 'Shopkeeper'), ('商人', 'Merchant'), ('八百屋', 'Greengrocer'),
    ('緑花屋', 'Greengrocer'), ('魚屋', 'Fishmonger'), ('鍛冶屋', 'Blacksmith'),
    ('肉屋', 'Butcher'), ('旧友', 'Old Friend'), ('店員のオヤジ', 'Old Shopkeeper'), ('釣りオヤジ', 'Old Fisherman'),
    ('農夫', 'Farmer'), ('婦人', 'Lady'), ('貴族', 'Nobleman'),
    ('屋台', 'Stall'), ('係官', 'Clerk'), ('通信', 'Transmission'),
    ('戦士達', 'Warriors'), ('黒猫', 'Black Cat'), ('猫', 'Cat'),
    ('全員', 'Everyone'), ('一同', 'All'), ('謎の男', 'Mystery Man'), ('？', '?'),
]

# Literals outside mov $face that are rendered as text sprites or manual backlog
# entries. Values must not contain raw double quotes.
MISC_LITERAL_MAP = [
    ('レティシア：', 'Leticia:'), ('シルフィ：', 'Shilphy:'),
    ('エレノア：', 'Eleanor:'), ('レイチェル：', 'Rachel:'), ('ラピス：', 'Lapis:'),
    (':s#ffffffレティシア', ':s#ffffffLeticia'),
    ('「あ、この曲知ってます。歌っていいですか？」', 'Oh, I know this song. May I sing along?'),
    ('「ああ、構わないよ」', 'Sure, go right ahead.'),
]

@dataclass(frozen=True)
class SysareaRule:
    line_no: int
    source: str
    target: str
    label: str
    quoted: bool = True
    required_prefix: str = ''


BACKLOG_SPRITE_PREFIX = ':s/19,19,-2;#ffffff'

SYSAREA_LABELS = {
    13: 'window-caption',
    47: 'insertmenu-quit',
    198: 'empty-slot-literal',
    730: 'backlog-choice-marker',
    2275: 'real-time-month-separator',
    2282: 'real-time-day-separator',
    2289: 'real-time-hour-separator',
    2296: 'real-time-minute-separator',
    2298: 'route-label-lettie-ed',
    2299: 'route-label-fee-ed',
    2300: 'route-label-elle-ed',
    2301: 'route-label-rae-ed',
    2302: 'route-label-lapis-ed',
    2303: 'route-label-symphonia-arc',
    2304: 'route-label-letties-holiday',
    2307: 'month-label-grape',
    2308: 'month-label-harvest',
    2309: 'month-label-slime',
    2316: 'compatibility-day-close',
}

EXPECTED_SYSAREA_LINES = frozenset(SYSAREA_LABELS)

# batch-0022 renders the backlog annotation as the standalone row "(Choice)";
# the script-side central ruling for this inline marker is lower-case "(choice)".
SYSAREA_TARGET_OVERRIDES = {
    730: '(choice)',
}

# Every proposal row is a complete quoted literal except the backlog marker,
# which is a substring inside the sprite-prefixed literal at line 730.
SYSAREA_UNQUOTED_LINES = {730}
SYSAREA_REQUIRED_PREFIXES = {
    13: 'caption "',
    47: 'insertmenu "',
    198: 'mov $%0,"',
    730: 'mov $112,"' + BACKLOG_SPRITE_PREFIX,
}

# NScripter mid() operates in bytes here. The original empty-slot string starts
# with fullwidth U+FF0D, whose cp932 encoding is exactly two bytes (81 7c), so
# mid ...,0,2 extracts one fullwidth hyphen. The English sentinel starts with
# ASCII hyphens, so the same two-byte mid extracts "--". Both comparison
# literals are two cp932 bytes, preserving the surrounding command structure.
SENTINEL_SOURCE_STRUCTURE = 'mid $0,$%0,0,2:if $0<>"－":spbtn'
SENTINEL_TARGET_STRUCTURE = 'mid $0,$%0,0,2:if $0<>"--":spbtn'
SENTINEL_LINES = range(2414, 2424)


def sysarea_literal_error(value):
    if any(ch in value for ch in ('\r', '\n', '"')):
        return 'contains a newline or double quote'
    try:
        value.encode('cp932')
    except UnicodeEncodeError as exc:
        return f'not cp932-encodable: {exc}'
    return None


def load_sysarea_rules(work_dir, warnings):
    source_path = work_dir / 'batches/sysarea-source-proposal.json'
    translation_path = work_dir / 'batches/batch-0022.json'
    try:
        source_rows = json.loads(source_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        warnings.append(f'SYSAREA DRIFT: cannot load {source_path}: {exc}')
        return []
    try:
        translation_rows = json.loads(translation_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        warnings.append(f'SYSAREA DRIFT: cannot load {translation_path}: {exc}')
        return []
    if not isinstance(source_rows, list):
        warnings.append(f'SYSAREA DRIFT: {source_path} does not contain a JSON list')
        return []
    if not isinstance(translation_rows, list):
        warnings.append(f'SYSAREA DRIFT: {translation_path} does not contain a JSON list')
        return []

    translations = {}
    for row in translation_rows:
        if not isinstance(row, dict):
            warnings.append(f'SYSAREA DRIFT: translation row is not an object: {row!r}')
            continue
        try:
            line_no = int(row.get('line'))
        except (TypeError, ValueError):
            warnings.append(f'SYSAREA DRIFT: translation row has invalid line: {row!r}')
            continue
        target = row.get('en')
        if not isinstance(target, str):
            warnings.append(f'SYSAREA DRIFT: translation L{line_no} target is not a string')
            continue
        if line_no in translations:
            warnings.append(f'SYSAREA DRIFT: duplicate translation row for L{line_no}')
            continue
        translations[line_no] = target

    rules = []
    seen_lines = set()
    source_lines = set()
    for row in source_rows:
        if not isinstance(row, dict):
            warnings.append(f'SYSAREA DRIFT: source row is not an object: {row!r}')
            continue
        try:
            line_no = int(row.get('line_start'))
            line_end = int(row.get('line_end'))
        except (TypeError, ValueError):
            warnings.append(f'SYSAREA DRIFT: source row has invalid line span: {row!r}')
            continue
        source_lines.add(line_no)
        if line_end != line_no:
            warnings.append(f'SYSAREA DRIFT: L{line_no} is not a single-line row (end={line_end})')
            continue
        if line_no in seen_lines:
            warnings.append(f'SYSAREA DRIFT: duplicate source row for L{line_no}')
            continue
        seen_lines.add(line_no)
        source = row.get('source')
        if not isinstance(source, str):
            warnings.append(f'SYSAREA DRIFT: source L{line_no} is not a string')
            continue
        if line_no not in translations:
            warnings.append(f'SYSAREA DRIFT: no batch-0022 translation for L{line_no}')
            continue
        target = SYSAREA_TARGET_OVERRIDES.get(line_no, translations[line_no])
        source_error = sysarea_literal_error(source)
        target_error = sysarea_literal_error(target)
        if source_error or target_error:
            if source_error:
                warnings.append(f'SYSAREA DRIFT: source L{line_no} {source_error}')
            if target_error:
                warnings.append(f'SYSAREA DRIFT: target L{line_no} {target_error}')
            continue
        rules.append(SysareaRule(
            line_no=line_no,
            source=source,
            target=target,
            label=SYSAREA_LABELS.get(line_no, 'literal'),
            quoted=line_no not in SYSAREA_UNQUOTED_LINES,
            required_prefix=SYSAREA_REQUIRED_PREFIXES.get(line_no, ''),
        ))

    missing_source_lines = sorted(EXPECTED_SYSAREA_LINES - source_lines)
    extra_source_lines = sorted(source_lines - EXPECTED_SYSAREA_LINES)
    if missing_source_lines:
        warnings.append(f'SYSAREA DRIFT: source proposal is missing expected lines {missing_source_lines}')
    if extra_source_lines:
        warnings.append(f'SYSAREA DRIFT: source proposal has unexpected lines {extra_source_lines}')
    unused = sorted(set(translations) - source_lines)
    if unused:
        warnings.append(f'SYSAREA DRIFT: batch-0022 has translations without source rows at lines {unused}')
    return sorted(rules, key=lambda rule: rule.line_no)


def english_insertion_offset(lines):
    """Return the line shift caused by english lines already after *define."""
    for index, line in enumerate(lines):
        if line.strip() != '*define':
            continue
        offset = 0
        pos = index + 1
        while pos < len(lines) and lines[pos].strip() == 'english':
            offset += 1
            pos += 1
        return offset
    return 0


def sysarea_tokens(rule):
    if rule.quoted:
        return '"' + rule.source + '"', '"' + rule.target + '"'
    return rule.source, rule.target


def apply_sysarea_rule(lines, rule, line_offset, warnings):
    result = {
        'line': rule.line_no,
        'label': rule.label,
        'status': 'not-run',
        'count': 0,
        'verified': False,
    }
    adjusted_line = rule.line_no + line_offset
    index = adjusted_line - 1
    if index < 0 or index >= len(lines):
        warnings.append(
            f'SYSAREA DRIFT: L{rule.line_no} {rule.label} is outside the script '
            f'(adjusted line {adjusted_line}, script lines {len(lines)})'
        )
        result['status'] = 'out-of-range'
        return result

    line = lines[index]
    if rule.required_prefix and not line.startswith(rule.required_prefix):
        warnings.append(
            f'SYSAREA DRIFT: L{rule.line_no} {rule.label} expected prefix '
            f'{rule.required_prefix!r}; line left unchanged: {line!r}'
        )
        result['status'] = 'prefix-missing'
        return result

    old_token, new_token = sysarea_tokens(rule)
    if old_token in line:
        updated = line.replace(old_token, new_token, 1)
        lines[index] = updated
        result['count'] = 1
        problems = []
        if old_token in updated:
            problems.append('source literal still present after substitution')
        if new_token not in updated:
            problems.append('target literal absent after substitution')
        if problems:
            warnings.append(
                f'SYSAREA DRIFT: L{rule.line_no} {rule.label} post-check failed: '
                f'{"; ".join(problems)}; line is now {updated!r}'
            )
            result['status'] = 'applied-unverified'
        else:
            result['status'] = 'applied'
            result['verified'] = True
    elif new_token in line:
        result['status'] = 'already-applied'
        result['verified'] = True
    else:
        warnings.append(
            f'SYSAREA DRIFT: L{rule.line_no} {rule.label} expected source literal '
            f'{rule.source!r} was not found and target {rule.target!r} is absent; '
            f'line left unchanged: {line!r}'
        )
        result['status'] = 'missing-source'
    return result


def apply_sentinel_comparisons(lines, line_offset, warnings):
    results = []
    for base_line in SENTINEL_LINES:
        result = {
            'line': base_line,
            'label': 'empty-slot-sentinel-comparison',
            'status': 'not-run',
            'count': 0,
            'verified': False,
        }
        adjusted_line = base_line + line_offset
        index = adjusted_line - 1
        if index < 0 or index >= len(lines):
            warnings.append(
                f'SYSAREA DRIFT: sentinel comparison L{base_line} is outside the script '
                f'(adjusted line {adjusted_line}, script lines {len(lines)})'
            )
            result['status'] = 'out-of-range'
            results.append(result)
            continue
        line = lines[index]
        if SENTINEL_SOURCE_STRUCTURE in line:
            updated = line.replace(SENTINEL_SOURCE_STRUCTURE, SENTINEL_TARGET_STRUCTURE, 1)
            lines[index] = updated
            result['count'] = 1
            if SENTINEL_SOURCE_STRUCTURE in updated or SENTINEL_TARGET_STRUCTURE not in updated:
                warnings.append(
                    f'SYSAREA DRIFT: sentinel comparison L{base_line} post-check failed; '
                    f'line is now {updated!r}'
                )
                result['status'] = 'applied-unverified'
            else:
                result['status'] = 'applied'
                result['verified'] = True
        elif SENTINEL_TARGET_STRUCTURE in line:
            result['status'] = 'already-applied'
            result['verified'] = True
        else:
            warnings.append(
                f'SYSAREA DRIFT: sentinel comparison L{base_line} expected two-byte '
                f'fullwidth hyphen comparison was not found and the "--" target is absent; '
                f'line left unchanged: {line!r}'
            )
            result['status'] = 'missing-source'
        results.append(result)
    return results


def patch_sysarea_literals(lines):
    """Apply system-area substitutions before english-mode insertion.

    The input at this point normally has build_patches line numbering, which is
    identical to the original script below the story area. When rerun on an
    already postprocessed script, compensate for the english line inserted
    after *define so the same rules still land on the same logical lines.
    """
    lines = list(lines)
    warnings = []
    work_dir = Path(__file__).resolve().parent
    rules = load_sysarea_rules(work_dir, warnings)
    line_offset = english_insertion_offset(lines)
    results = [apply_sysarea_rule(lines, rule, line_offset, warnings) for rule in rules]
    results.extend(apply_sentinel_comparisons(lines, line_offset, warnings))
    return lines, results, warnings, line_offset


def patch_names(lines):
    count = 0
    out = []
    ordered_map = sorted(NAME_MAP, key=lambda item: len(item[0]), reverse=True)
    fullwidth_ascii = {ord(chr(0xff10 + i)): str(i) for i in range(10)}
    fullwidth_ascii.update({ord(chr(0xff21 + i)): chr(ord('A') + i) for i in range(26)})
    fullwidth_ascii.update({ord(chr(0xff41 + i)): chr(ord('a') + i) for i in range(26)})
    for line in lines:
        if 'mov $face' in line and '"' in line:
            newline = line
            for jp, en in ordered_map:
                if jp in newline:
                    newline = newline.replace(jp, en)
            newline = newline.translate(fullwidth_ascii)
            newline = re.sub(r'(?<=[a-z])([A-Z])("\s*)$', lambda m: ' ' + m.group(1) + m.group(2), newline)
            if newline != line:
                count += 1
                line = newline
        out.append(line)
    return out, count


def patch_misc_literals(lines):
    count = 0
    out = []
    for line in lines:
        newline = line
        for jp, en in MISC_LITERAL_MAP:
            if jp in newline:
                newline = newline.replace(jp, en)
        if newline != line:
            count += 1
        out.append(newline)
    return out, count

def insert_english_mode(lines):
    out = []
    done = False
    for index, line in enumerate(lines):
        out.append(line)
        if not done and line.strip() == '*define':
            # Fresh builder output has a blank line after *define. A rerun on
            # postprocessed output already has english here; do not insert a
            # duplicate line or shift every subsequent line number again.
            if index + 1 >= len(lines) or lines[index + 1].strip() != 'english':
                out.append('english')
            done = True
    return out, done

def main():
    lines = load_script(Path(sys.argv[1])).splitlines()
    lines, sysarea_results, sysarea_warnings, sysarea_offset = patch_sysarea_literals(lines)
    lines, nc = patch_names(lines)
    lines, mc = patch_misc_literals(lines)
    lines, em = insert_english_mode(lines)
    print('english mode inserted:', em)
    Path(sys.argv[2]).write_bytes(encode_text('\n'.join(lines) + '\n'))
    print(f'names patched: {nc}')
    print(f'misc literals patched: {mc}')

    applied_count = sum(result['count'] for result in sysarea_results)
    already_count = sum(1 for result in sysarea_results if result['status'] == 'already-applied')
    verified_count = sum(1 for result in sysarea_results if result['verified'])
    print(f'sysarea line offset: {sysarea_offset}')
    print(
        f'sysarea substitutions: applied={applied_count} '
        f'already-applied={already_count} verified={verified_count}/{len(sysarea_results)}'
    )
    for result in sysarea_results:
        print(
            f"sysarea L{result['line']} {result['label']}: {result['status']}; "
            f"substitutions={result['count']}; verified={result['verified']}"
        )
    if sysarea_warnings:
        print(f'SYSAREA WARNINGS ({len(sysarea_warnings)}):')
        for warning in sysarea_warnings:
            print('WARNING:', warning)
    else:
        print('sysarea warnings: none')

if __name__ == '__main__':
    main()
