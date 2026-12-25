"""Managed Apache httpd (mod_dav_svn) lifecycle for HTTP Subversion access."""
import hashlib
import logging
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import time

APR1_ITOA64 = "./0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
REQUIRED_MODULES = (
    ("authn_core_module", "mod_authn_core.so"),
    ("authn_file_module", "mod_authn_file.so"),
    ("authz_core_module", "mod_authz_core.so"),
    ("authz_user_module", "mod_authz_user.so"),
    ("auth_basic_module", "mod_auth_basic.so"),
    ("dav_module", "mod_dav.so"),
    ("dav_svn_module", "mod_dav_svn.so"),
    ("authz_svn_module", "mod_authz_svn.so"),
)
MPM_MODULES = (
    ("mpm_event_module", "mod_mpm_event.so"),
    ("mpm_worker_module", "mod_mpm_worker.so"),
    ("mpm_prefork_module", "mod_mpm_prefork.so"),
)
OPTIONAL_MODULES = (
    ("unixd_module", "mod_unixd.so"),
)


def _to64(value, count):
    chars = []
    for _ in range(count):
        chars.append(APR1_ITOA64[value & 0x3F])
        value >>= 6
    return "".join(chars)


def apr1_hash(secret, salt=None):
    """Compute an Apache $apr1$ salted MD5 password hash without external tools."""
    pw = secret.encode("utf-8")
    if salt is None:
        salt = "".join(secrets.choice(APR1_ITOA64) for _ in range(8))
    salt_bytes = salt[:8].encode("ascii")

    ctx = hashlib.md5(pw + b"$apr1$" + salt_bytes)
    final = hashlib.md5(pw + salt_bytes + pw).digest()
    length = len(pw)
    while length > 0:
        ctx.update(final[:min(16, length)])
        length -= 16
    length = len(pw)
    while length:
        ctx.update(b"\x00" if (length & 1) else pw[:1])
        length >>= 1
    digest = ctx.digest()

    for i in range(1000):
        step = hashlib.md5()
        step.update(pw if (i & 1) else digest)
        if i % 3:
            step.update(salt_bytes)
        if i % 7:
            step.update(pw)
        step.update(digest if (i & 1) else pw)
        digest = step.digest()

    encoded = (
        _to64((digest[0] << 16) | (digest[6] << 8) | digest[12], 4)
        + _to64((digest[1] << 16) | (digest[7] << 8) | digest[13], 4)
        + _to64((digest[2] << 16) | (digest[8] << 8) | digest[14], 4)
        + _to64((digest[3] << 16) | (digest[9] << 8) | digest[15], 4)
        + _to64((digest[4] << 16) | (digest[10] << 8) | digest[5], 4)
        + _to64(digest[11], 2)
    )
    return f"$apr1${salt[:8]}${encoded}"


def format_htpasswd(users):
    """Render Apache htpasswd entries for all SVN users."""
    lines = []
    for username, secret in users.items():
        # Deterministic per-user salt derived from username+secret avoids rewriting
        # random hashes on every unrelated sync while still using salted $apr1$.
        salt_digest = hashlib.sha256(f"fnsvn-apr1:{username}:{secret}".encode("utf-8")).digest()
        salt = "".join(APR1_ITOA64[b & 0x3F] for b in salt_digest[:8])
        lines.append(f"{username}:{apr1_hash(secret, salt)}\n")
    return "".join(lines)


def _candidate_module_dirs(apache_bin):
    dirs = []
    env_dir = os.environ.get("FNSVN_APACHE_MODULES", "").strip()
    if env_dir:
        dirs.append(Path(env_dir))
    if apache_bin:
        bin_path = Path(apache_bin).resolve()
        # Bundled fnOS runtime layout: runtime/bin/apache2 -> runtime/root/usr/lib/apache2/modules
        for ancestor in (bin_path.parent.parent, Path(__file__).resolve().parent / "runtime"):
            bundled = ancestor / "root" / "usr" / "lib" / "apache2" / "modules"
            if bundled not in dirs:
                dirs.append(bundled)
    for system_dir in (
        Path("/usr/lib/apache2/modules"),
        Path("/usr/lib64/httpd/modules"),
        Path("/usr/lib/httpd/modules"),
        Path("/usr/libexec/apache2"),
    ):
        if system_dir not in dirs:
            dirs.append(system_dir)
    return dirs


def find_apache():
    """Return dict with apache binary and module paths, or None if unavailable."""
    candidates = []
    env_bin = os.environ.get("FNSVN_APACHE_BIN", "").strip()
    if env_bin:
        candidates.append(env_bin)
    bundled_bin = Path(__file__).resolve().parent / "runtime" / "bin" / "apache2"
    if bundled_bin.is_file():
        candidates.append(str(bundled_bin))
    for name in ("apache2", "httpd"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for fallback in ("/usr/sbin/apache2", "/usr/sbin/httpd"):
        if os.path.isfile(fallback):
            candidates.append(fallback)

    apache_bin = next((c for c in candidates if os.path.isfile(c) and os.access(c, os.X_OK)), None)
    if not apache_bin:
        return None

    for mod_dir in _candidate_module_dirs(apache_bin):
        if not mod_dir.is_dir():
            continue
        mpm = next(((sym, mod_dir / fname) for sym, fname in MPM_MODULES if (mod_dir / fname).is_file()), None)
        if mpm is None:
            continue
        required = [(sym, mod_dir / fname) for sym, fname in REQUIRED_MODULES]
        if not all(path.is_file() for _, path in required):
            continue
        optional = [(sym, mod_dir / fname) for sym, fname in OPTIONAL_MODULES if (mod_dir / fname).is_file()]
        return {
            "bin": apache_bin,
            "modules_dir": mod_dir,
            "modules": [mpm, *optional, *required],
        }
    return None


def available():
    return find_apache() is not None


def _apache_quote(value):
    text = str(value)
    if any(ord(c) < 32 for c in text):
        raise ValueError("Apache configuration path cannot contain control characters")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_config(store, port, apache_info):
    runtime_dir = store.root / "apache"
    empty_dir = runtime_dir / "empty"
    runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    empty_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    lines = [
        f"ServerRoot {_apache_quote(runtime_dir)}",
        "ServerName localhost",
        "ServerTokens Prod",
        "ServerSignature Off",
        f"Listen 0.0.0.0:{int(port)}",
        f"PidFile {_apache_quote(runtime_dir / 'httpd.pid')}",
        f"Mutex {_apache_quote('file:' + str(runtime_dir))}",
        f"ErrorLog {_apache_quote(store.root / 'apache-svn.log')}",
        "LogLevel warn",
        "Timeout 300",
        "KeepAlive On",
        "MaxKeepAliveRequests 100",
        "KeepAliveTimeout 5",
    ]
    for sym, path in apache_info["modules"]:
        lines.append(f"LoadModule {sym} {_apache_quote(path)}")

    mpm_sym = apache_info["modules"][0][0]
    if mpm_sym in ("mpm_event_module", "mpm_worker_module"):
        lines.extend([
            "StartServers 1",
            "MinSpareThreads 4",
            "MaxSpareThreads 16",
            "ThreadsPerChild 16",
            "MaxRequestWorkers 32",
            "MaxConnectionsPerChild 0",
        ])
    else:
        lines.extend([
            "StartServers 2",
            "MinSpareServers 1",
            "MaxSpareServers 4",
            "MaxRequestWorkers 16",
            "MaxConnectionsPerChild 0",
        ])

    lines.extend([
        f"DocumentRoot {_apache_quote(empty_dir)}",
        "<Directory />",
        "    AllowOverride None",
        "    Require all denied",
        "</Directory>",
        "<Location /svn>",
        "    DAV svn",
        f"    SVNParentPath {_apache_quote(store.repos)}",
        "    SVNListParentPath Off",
        "    AuthType Basic",
        '    AuthName "FnSVN"',
        f"    AuthUserFile {_apache_quote(store.root / 'config' / 'htpasswd')}",
        f"    AuthzSVNAccessFile {_apache_quote(store.root / 'config' / 'authz')}",
        "    Require valid-user",
        "</Location>",
        "",
    ])
    return "\n".join(lines)


def start_http_svn(store, port, atomic_fn, env_fn):
    """Start Apache mod_dav_svn strictly on the requested port."""
    apache_info = find_apache()
    if apache_info is None:
        raise RuntimeError("未找到 Apache (apache2) 或 mod_dav_svn 模块，无法启用 HTTP 协议 SVN 服务")

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", port))
        except OSError as exc:
            raise RuntimeError(f"HTTP SVN 端口 {port} 已被占用或不可用：{exc}") from exc

    conf_path = store.root / "config" / "apache-svn.conf"
    atomic_fn(conf_path, render_config(store, port, apache_info))
    pid_path = store.root / "apache" / "httpd.pid"
    pid_path.unlink(missing_ok=True)
    log_path = store.root / "apache-svn.log"
    log_path.write_bytes(b"")

    child = None
    try:
        with (store.root / "apache-svn-stderr.log").open("w+b") as stderr_log:
            child = subprocess.Popen(
                [apache_info["bin"], "-f", str(conf_path), "-DFOREGROUND"],
                stderr=stderr_log,
                stdout=subprocess.DEVNULL,
                env=env_fn(),
            )
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and child.poll() is None:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.3) as conn:
                        conn.settimeout(1.0)
                        conn.sendall(b"OPTIONS /svn HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                        head = conn.recv(64)
                    if head.startswith(b"HTTP/"):
                        time.sleep(0.05)
                        if child.poll() is None:
                            logging.info("apache2 HTTP SVN ready on 0.0.0.0:%s; repositories: %s", port, store.repos)
                            return child, port
                except OSError:
                    pass
                time.sleep(0.05)
            stop_http_svn(child)
            stderr_log.seek(0)
            stderr_detail = stderr_log.read().decode("utf-8", "replace").strip()
            file_detail = log_path.read_text("utf-8", "replace").strip() if log_path.is_file() else ""
            detail = stderr_detail or file_detail or "Apache HTTP SVN 未在规定时间内响应"
        raise RuntimeError(f"HTTP SVN 启动失败（端口 {port}）：{detail}")
    except BaseException:
        stop_http_svn(child)
        raise


def stop_http_svn(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
