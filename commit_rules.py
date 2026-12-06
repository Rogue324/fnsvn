import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request

MARKER = '# FnSVN managed hook v1'
DEFAULT = {
    'minMessageLength': 0,
    'messageRegex': '',
    'maxFileSizeMB': 0,
    'blockedExtensions': [],
    'notificationUrl': '',
}

def load(repo):
    path = Path(repo) / 'hooks' / 'fnsvn-rules.json'
    if not path.exists():
        return dict(DEFAULT)
    data = json.loads(path.read_text('utf-8'))
    return {**DEFAULT, **data}

def normalize_blocked(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        items = re.split(r'[\s,;，；]+', raw)
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError('禁止的文件后缀或目录规则格式无效')
    result = []
    seen = set()
    for item in items:
        if not isinstance(item, str):
            raise ValueError('禁止的文件后缀或目录规则格式无效')
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if len(cleaned) > 64 or any(ord(c) < 32 for c in cleaned) or '/' in cleaned or '\\' in cleaned:
            raise ValueError('禁止的文件后缀或目录规则包含非法字符')
        if cleaned in ('.', '..'):
            raise ValueError('禁止的文件后缀或目录规则无效')
        if cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    if len(result) > 100:
        raise ValueError('禁止的文件后缀或目录规则最多支持 100 项')
    return result

def validate_notification_url(raw_url):
    if not isinstance(raw_url, str):
        raise ValueError('无效的提交规则或通知地址')
    url = raw_url.strip()
    if len(url) > 2048 or any(ord(c) < 32 or c.isspace() for c in url):
        raise ValueError('无效的提交规则或通知地址')
    if url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname:
            raise ValueError('无效的提交规则或通知地址')
    return url

def test_notification(repo_name, raw_url):
    url = validate_notification_url(raw_url)
    if not url:
        raise ValueError('请先填写通知地址')
    payload = json.dumps({
        'repository': repo_name,
        'revision': 0,
        'author': 'fnsvn-test',
        'message': 'FnSVN 测试通知',
        'test': True,
    }, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status = getattr(response, 'status', 200)
            response.read(1024)
            return {'ok': True, 'status': status}
    except Exception as exc:
        raise ValueError('测试通知发送失败：' + str(exc)) from exc

def save(repo, config):
    length = config.get('minMessageLength', 0)
    raw_regex = config.get('messageRegex', '')
    max_size = config.get('maxFileSizeMB', 0)
    raw_blocked = config.get('blockedExtensions', [])
    raw_url = config.get('notificationUrl', '')
    if type(length) is not int or not 0 <= length <= 10000:
        raise ValueError('无效的提交规则或通知地址')
    url = validate_notification_url(raw_url)
    if not isinstance(raw_regex, str) or len(raw_regex) > 500 or any(ord(c) < 32 for c in raw_regex):
        raise ValueError('提交说明正则表达式格式无效')
    regex = raw_regex.strip()
    if regex:
        try:
            re.compile(regex)
        except re.error as exc:
            raise ValueError(f'提交说明正则表达式无效：{exc}') from exc
    if type(max_size) is not int or not 0 <= max_size <= 10240:
        raise ValueError('单文件大小上限须为 0 至 10240 MB 的整数')
    blocked = normalize_blocked(raw_blocked)
    hooks = Path(repo) / 'hooks'
    hooks.mkdir(exist_ok=True)
    # Refuse ambiguous or externally modified installations before touching anything.
    for hook in ('pre-commit', 'post-commit'):
        target = hooks / hook
        original = hooks / (hook + '.fnsvn-original')
        if target.is_symlink() or original.is_symlink():
            raise ValueError('hooks 中存在符号链接，无法安全安装')
        if original.exists() and (not target.is_file() or (MARKER not in target.read_text('utf-8', errors='replace') and target.read_bytes() != original.read_bytes())):
            raise ValueError('已有 FnSVN 原始 hook 备份，无法安全覆盖')
    # Copy the hook runner into the repository so migrations and imports retain it.
    runner = hooks / 'fnsvn-hook.py'
    runner_tmp = hooks / 'fnsvn-hook.py.tmp'
    runner_tmp.write_bytes(Path(__file__).read_bytes())
    os.replace(runner_tmp, runner)
    python = shlex.quote(sys.executable)
    svnlook_path = shutil.which('svnlook') or 'svnlook'
    for hook in ('pre-commit', 'post-commit'):
        target = hooks / hook
        original = hooks / (hook + '.fnsvn-original')
        if target.exists() and MARKER not in target.read_text('utf-8', errors='replace'):
            if not original.exists():
                original_tmp = hooks / (hook + '.fnsvn-original.tmp')
                shutil.copy2(target, original_tmp)
                os.replace(original_tmp, original)
        # Preserve original hook arguments, exit code and stderr. FnSVN rules run only after success.
        script = f'''#!/bin/sh
{MARKER}
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -x "$HERE/{hook}.fnsvn-original" ]; then
  "$HERE/{hook}.fnsvn-original" "$@" || exit $?
fi
export FNSVN_SVNLOOK={shlex.quote(svnlook_path)}
exec {python} "$HERE/fnsvn-hook.py" {hook} "$@"
'''
        wrapper_tmp = hooks / (hook + '.fnsvn-wrapper.tmp')
        wrapper_tmp.write_text(script, encoding='utf-8', newline='\n')
        wrapper_tmp.chmod(0o755)
        os.replace(wrapper_tmp, target)
    temp = hooks / 'fnsvn-rules.json.tmp'
    saved = {
        'minMessageLength': length,
        'messageRegex': regex,
        'maxFileSizeMB': max_size,
        'blockedExtensions': blocked,
        'notificationUrl': url,
    }
    temp.write_text(json.dumps(saved, ensure_ascii=False), encoding='utf-8')
    os.replace(temp, hooks / 'fnsvn-rules.json')
    return load(repo)

def match_blocked(entry_path, blocked):
    segments = [seg.lower() for seg in entry_path.strip('/').split('/') if seg]
    if not segments:
        return None
    filename = segments[-1]
    is_dir = entry_path.endswith('/')
    for rule in blocked:
        if any(seg == rule for seg in segments):
            return rule
        if rule.startswith('.') and not is_dir and filename.endswith(rule):
            return rule
    return None

def parse_changed(output):
    entries = []
    for line in output.splitlines():
        if len(line) < 5:
            continue
        status = line[:2]
        entry_path = line[4:].strip()
        if entry_path:
            entries.append((status, entry_path))
    return entries

def run_hook(kind, repo, revision):
    config = load(repo)
    svnlook = os.environ.get('FNSVN_SVNLOOK') or shutil.which('svnlook') or 'svnlook'
    flag = '-t' if kind == 'pre-commit' else '-r'
    env = dict(os.environ)
    if os.name != 'nt' and env.get('LC_ALL', '') in ('', 'C', 'POSIX'):
        env['LC_ALL'] = 'C.UTF-8'
        env.setdefault('LANG', 'C.UTF-8')
    def get(field, *extra):
        return subprocess.check_output([svnlook, field, flag, revision, repo, *extra], stderr=subprocess.PIPE, env=env).decode('utf-8', errors='replace')
    if kind == 'pre-commit':
        log_msg = get('log').strip()
        if len(log_msg) < config['minMessageLength']:
            print('提交说明至少需要 %s 个字符' % config['minMessageLength'], file=sys.stderr)
            return 1
        regex = config.get('messageRegex', '')
        if regex and not re.search(regex, log_msg):
            print('提交说明不符合格式要求（需匹配正则：%s）' % regex, file=sys.stderr)
            return 1
        max_size_mb = config.get('maxFileSizeMB', 0)
        blocked = config.get('blockedExtensions', [])
        if max_size_mb > 0 or blocked:
            changed = parse_changed(get('changed'))
            limit_bytes = max_size_mb * 1024 * 1024
            for status, entry_path in changed:
                if status[0] not in ('A', 'U'):
                    continue
                if blocked:
                    hit = match_blocked(entry_path, blocked)
                    if hit is not None:
                        print('禁止提交受限文件或目录：%s（命中规则：%s）' % (entry_path, hit), file=sys.stderr)
                        return 1
                if max_size_mb > 0 and not entry_path.endswith('/'):
                    size_bytes = int(get('filesize', entry_path).strip())
                    if size_bytes > limit_bytes:
                        print('文件 %s 大小为 %.2f MB，超过上限 %s MB' % (entry_path, size_bytes / (1024 * 1024), max_size_mb), file=sys.stderr)
                        return 1
    elif config['notificationUrl']:
        payload = json.dumps({'repository': Path(repo).name, 'revision': int(revision), 'author': get('author').strip(), 'message': get('log').strip()}, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(config['notificationUrl'], data=payload, headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                response.read(1024)
        except Exception as exc:
            print('FnSVN notification failed: ' + str(exc), file=sys.stderr)
    return 0

if __name__ == '__main__':
    try:
        sys.exit(run_hook(*sys.argv[1:4]))
    except Exception as exc:
        print('FnSVN hook error: ' + str(exc), file=sys.stderr)
        sys.exit(1)
