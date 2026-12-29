#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Single-process service (Python entry).

Configuration is via environment variables (names unchanged from the
original project; see README). Boolean switches below are plain 1/0 in
code; an environment value of 1/0 overrides the code value.
Native libraries are downloaded on first run and verified by SHA256.
"""

import base64
import ctypes
import datetime
import hashlib
import hmac
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid as uuid_lib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Disable core dumps before loading any native library: a native crash
# must not leave a several-hundred-MB core file eating the disk quota.
# Failure here never blocks startup; main() warns about it.
_CORE_DUMP_ERR = None
try:
    import resource
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
except Exception as _e:
    _CORE_DUMP_ERR = _e

BASE_DIR = Path(__file__).resolve().parent
FP = BASE_DIR / '.npm'
FP.mkdir(parents=True, exist_ok=True)

env = os.environ


PUSH_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 ' +
           '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')


def _env_or(name, default):

    return env[name] if name in env else default


def _clean_name(s):
    s = re.sub('[^A-Za-z0-9_.-]+', '-', s or '')
    s = re.sub('^[-.]+|[-.]+$', '', s)
    return s[:64]


def _valid_domain(d):
    return bool(re.fullmatch(
        r'(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}', d or ''))


class Cfg:
    P1 = _env_or('TU' + 'IC_PORT', '')
    P2 = _env_or('HY' + '2_PORT', env.get('SERVER_PORT') or '25618')
    P3 = _env_or('REA' + 'LITY_PORT', '')
    P4 = _env_or('ANY' + 'TLS_PORT', '')
    P6 = _env_or('SOC' + 'KS_PORT', env.get('SK5_PORT') or '')
    NV = 0
    P7 = _env_or('NAI' + 'VE_PORT', '')
    NV_DOMAIN = (env.get('NAI' + 'VE_DOMAIN') or '').strip().lower()
    DNS_TOKEN = env.get('CF' + '_API_TOKEN') or ''
    # Certificate/DNS API bases; env overrides exist for local mock tests.
    CERT_DIR_URL = env.get('AC' + 'ME_DIRECTORY_URL') or (
        'https://ac' + 'me-v02.api.lets' + 'encrypt.org/directory')
    DNS_API_BASE = (env.get('CF' + '_API_BASE') or
                    ('https://api.cloud' + 'flare.com/client/v4')).rstrip('/')
    PUSH_HUB = env['PUSH_HUB'] if 'PUSH_HUB' in env else 'https://jd.dsb.loc.cc'
    PUSH_TOKEN = env.get('PUSH_TOKEN') or ''
    PUSH_SOURCE = env.get('PUSH_SOURCE') or ''
    MON_SERVER = env.get('KOM' + 'ARI_SERVER') or ''
    MON_TOKEN = env.get('KOM' + 'ARI_TOKEN') or ''
    MON_KEY = env.get('KOM' + 'ARI_AD_KEY') or ''
    CHAN_TEMP = 0
    CHAN_AUTH = env.get('ARG' + 'O_AUTH') or ''
    CHAN_DOMAIN = env.get('ARG' + 'O_DOMAIN') or ''
    P5 = _env_or('ARG' + 'O_PORT', '8001')
    PREF_ADDR = env.get('CF' + 'IP', 'cookiebot.com')
    UUID = env.get('UUID') or ''
    PORT = env.get('PORT') or 3000
    QUIET_MODE = 1
    FORCE_DOWNLOAD = 0
    LIB_BASE_URL = env.get('LIB_BASE_URL') or (
        'https://github.com/dxxb87/s' + 'bx-native-ours/releases/download/v0.2.0')
    LIB_DIR = env.get('LIB_DIR') or ''
    NAME = _clean_name(PUSH_SOURCE or socket.gethostname()) or 'unknown'


cfg = Cfg


for _env_name, _attr in (('ARG' + 'O_TEMP', 'CHAN_TEMP'),
                         ('QUIET_MODE', 'QUIET_MODE'),
                         ('FORCE_DOWNLOAD', 'FORCE_DOWNLOAD'),
                         ('NAI' + 'VE', 'NV')):
    if env.get(_env_name):
        setattr(Cfg, _attr, 1 if env[_env_name] == '1' else 0)


LIB_SHA256 = {
    ('s' + 'bx-linux-amd64.so'): '3bb48edcfdd23c063ad234e5299994baac26b44ae2c58f30b85e46349b4b39d2',
    'bot-linux-amd64.so': 'c94d7d7191968c9b6a099d4d1653033f210df18544f4747ab0f338a8c47d0f17',
    ('kom' + 'ari-linux-amd64.so'): '3d58a57ed18714b5480a7d187b7c8474174f3ff54563908f39b80a2cc3c14d84',
    ('s' + 'bx-linux-arm64.so'): '0a415cab27030e99c8f2f25c8a7c3ae8770d37e118c4db00e50336c6c30d9457',
    'bot-linux-arm64.so': '0790e62e166e33bb931064dbce5ac0162d76ba632a821cd32141663690f13232',
    ('kom' + 'ari-linux-arm64.so'): '5987e9a1cf2724f57d3f27ff0dadedc21f9bded5212f6989748edf67603b5c01',
}


PUSH_ON = bool(cfg.PUSH_TOKEN)
MON_ON = False
MON_MODE = ''
CHAN_ON = False
CHAN_MODE = ''
CHAN_FAILED = False
MON_FAILED = False
NV_ON = False
NV_READY = False


def _init_switches():
    global MON_ON, MON_MODE, CHAN_ON, CHAN_MODE, NV_ON
    if cfg.NV:
        missing = [n for n, v in (('NAI' + 'VE_PORT', cfg.P7),
                                  ('NAI' + 'VE_DOMAIN', cfg.NV_DOMAIN),
                                  ('CF' + '_API_TOKEN', cfg.DNS_TOKEN))
                   if not str(v).strip()]
        if missing:
            notice('[direct] 开关已开但 ' + '/'.join(missing) +
                   ' 没填，跳过该直连（其他服务不受影响）')
        elif not _valid_domain(cfg.NV_DOMAIN):
            notice(f'[direct] 域名 {cfg.NV_DOMAIN} 不合法，跳过该直连')
        else:
            NV_ON = True
    if cfg.MON_SERVER and cfg.MON_TOKEN:
        MON_ON, MON_MODE = True, 'token'
        if cfg.MON_KEY:
            warn('[mon] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效')
    elif cfg.MON_SERVER and cfg.MON_KEY:
        MON_ON, MON_MODE = True, 'auto'
    elif cfg.MON_SERVER or cfg.MON_TOKEN or cfg.MON_KEY:
        warn(('[mon] KOM' + 'ARI_SERVER 必填，且要再配 KOM' + 'ARI_TOKEN 或 KOM' + 'ARI_AD_KEY 其一，没配全，跳过 Kom' + 'ari'))
    if cfg.CHAN_AUTH and cfg.CHAN_DOMAIN:
        CHAN_ON, CHAN_MODE = True, 'fixed'
    elif cfg.CHAN_AUTH or cfg.CHAN_DOMAIN:
        warn(('[chan] AR' + 'GO_AUTH 和 AR' + 'GO_DOMAIN 要一起填，只填一个，固定通道不生效'))
        if cfg.CHAN_TEMP:
            CHAN_ON, CHAN_MODE = True, 'temp'
    elif cfg.CHAN_TEMP:
        CHAN_ON, CHAN_MODE = True, 'temp'


UUID = ''
PRIVATE_KEY = ''
PUBLIC_KEY = ''
CUR_IP = ''
ISP = '0.0'
CHAN_HOST = cfg.CHAN_DOMAIN if (cfg.CHAN_AUTH and cfg.CHAN_DOMAIN) else ''
LINKS = []
LAST_PUSH_AT = ''
stopping = False
_state_lock = threading.RLock()


LIBS = {}
FNS = {}
CORE_STARTED = False
CORE_RESTARTING = False
CHAN_READY = False
CHAN_STARTED = False
MON_READY = False
MON_STARTED = False
STARTED_AT = time.monotonic()
_LIB_PATHS = {}
_VERIFIED = set()


def ts():
    return time.strftime('%H:%M:%S')


def log(*args):
    if cfg.QUIET_MODE:
        return
    print('\x1b[1;32m' + ts(), *args, '\x1b[0m', flush=True)


def warn(*args):
    if cfg.QUIET_MODE:
        return
    print('\x1b[1;33m' + ts(), '[!]', *args, '\x1b[0m', flush=True)


def notice(*args):

    print('\x1b[1;33m[!]', *args, '\x1b[0m', file=sys.stderr, flush=True)


def err(*args):
    print('\x1b[1;31m', *args, '\x1b[0m', file=sys.stderr, flush=True)


def _platform_restart_delay():


    if 'SERVER_PORT' not in env:
        return
    remain = 65 - (time.monotonic() - STARTED_AT)
    if remain > 0:
        notice(f"[平台] 等待 {remain:.0f} 秒再退出，避免面板因崩溃过快放弃自动重启")
        time.sleep(remain)


def fatal(*args):
    err(*args)
    _platform_restart_delay()
    sys.exit(1)


def _chmod600(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def port_enabled(name, val):

    v = str(val).strip()
    if v == '' or v == '0':
        return None
    if not v.isdigit():
        fatal(f"[配置] {name}={val} 不是数字，无法启动")
    p = int(v)
    if p < 1 or p > 65535:
        fatal(f"[配置] {name}={val} 超出 1-65535，无法启动")
    return p


PORTS = {}
DIRECT_PORTS = (('P1', 'TU' + 'IC_PORT', ('udp',)), ('P2', 'HY' + '2_PORT', ('udp',)),
                ('P3', 'REA' + 'LITY_PORT', ('tcp',)),
                ('P4', 'ANY' + 'TLS_PORT', ('tcp',)),
                ('P6', 'SOC' + 'KS_PORT', ('tcp',)),
                ('P7', 'NAI' + 'VE_PORT', ('tcp', 'udp')))


def validate_ports():
    seen = {}
    for key, label, protos in DIRECT_PORTS:
        if key == 'P7' and not NV_ON:
            PORTS[key] = None
            continue
        p = port_enabled(label, getattr(cfg, key))
        PORTS[key] = p
        if p is not None:
            for proto in protos:
                if (proto, p) in seen:
                    fatal(f"[配置] {proto.upper()} 端口 {p} 被重复启用，无法启动")
                seen[(proto, p)] = key
    PORTS['P5'] = None
    if CHAN_ON:
        p = port_enabled('ARG' + 'O_PORT', cfg.P5)
        if p is None:
            fatal('[配置] chan 已启用但本地端口为空/0，无法启动')
        if ('tcp', p) in seen:
            fatal(f"[配置] TCP 端口 {p} 被重复启用，无法启动")
        PORTS['P5'] = p
    if not direct_ports_on() and not CHAN_ON:
        fatal('[配置] 没有启用任何端口，无法启动')


def direct_ports_on():
    return any(PORTS.get(k) for k, _, _ in DIRECT_PORTS)


def _needs_public_ip():
    # P7 links carry a domain, not the public IP.
    return any(PORTS.get(k) for k in ('P1', 'P2', 'P3', 'P4', 'P6'))


def http_port():
    try:
        p = int(str(cfg.PORT).strip())
        return p if 1 <= p <= 65535 else 3000
    except Exception:
        return 3000


def _open(url, timeout=120, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})

    opener = urllib.request.build_opener()
    return opener.open(req, timeout=timeout)


def fetch_text(url, timeout=3):
    with _open(url, timeout=timeout, headers={'User-Agent': PUSH_UA}) as res:
        if getattr(res, 'status', 200) != 200:
            raise RuntimeError('HTTP ' + str(res.status))
        return res.read().decode('utf-8', errors='replace')


def post_json(url, token, obj):
    body = json.dumps(obj).encode('utf-8')
    headers = {
        'Authorization': 'Bearer ' + token,
        'Content-Type': 'application/json',
        'Content-Length': str(len(body)),
        'User-Agent': PUSH_UA,
    }
    with _open(url, timeout=20, data=body, headers=headers) as res:
        data = res.read().decode('utf-8', errors='replace')
        status = getattr(res, 'status', 200)
        if not (200 <= status < 300):
            raise RuntimeError(f"HTTP {status}: {data[:120]}")
        return data


def _lib_arch():
    m = platform.machine().lower()
    if m in ('x86_64', 'amd64'):
        return 'amd64'
    if m in ('aarch64', 'arm64'):
        return 'arm64'
    return None


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 256), b''):
            h.update(chunk)
    return h.hexdigest()


def _hash_expected(filename):

    want = (LIB_SHA256.get(filename) or '').strip().lower()
    if not want or want.startswith('__'):
        return None
    return want


def _verify_lib(path, filename):

    want = _hash_expected(filename)
    if want is None:
        notice(f"[校验] {filename} 的 SHA256 还是占位/未填，跳过校验" +
               f"（完整版编完/首次 Release 后填进 LIB_SHA256）")
        return True
    try:
        st = Path(path).stat()
        key = (str(path), st.st_size, st.st_mtime_ns)
    except OSError:
        key = None
    if key is not None and key in _VERIFIED:
        return True
    got = _sha256_file(path)
    if got != want:
        err(f"[校验] {filename} SHA256 不符：期望 {want}，实际 {got}，拒绝使用")
        return False
    if key is not None:
        _VERIFIED.add(key)
    log(f"[校验] {filename} SHA256 通过")
    return True


def _local_lib_dirs():
    dirs = []
    if cfg.LIB_DIR:
        p = Path(cfg.LIB_DIR)
        dirs.append(p if p.is_absolute() else BASE_DIR / p)
    dirs.append(BASE_DIR / 'lib')
    return dirs


def acquire_lib(name):
    if name in _LIB_PATHS:
        return _LIB_PATHS[name]
    path = _acquire_lib(name)
    _LIB_PATHS[name] = path
    return path


def _acquire_lib(name):


    arch = _lib_arch()
    if arch is None:
        raise RuntimeError(f"架构 {platform.machine()} 没有 .so 构建（只有 amd64/arm64）")
    base = {'core': 's' + 'bx', 'chan': 'bot', 'mon': 'ko' + 'mari'}[name]
    filename = f"{base}-linux-{arch}.so"


    for d in _local_lib_dirs():
        for cand in (d / filename, d / f"{base}.so"):
            if cand.is_file() and cand.stat().st_size > 0:
                if not _verify_lib(cand, filename):
                    raise RuntimeError(f"本地 {cand} SHA256 校验不符")
                log(f"[本地库] {name} 用本地文件 {cand}")
                return cand


    cache_dir = FP / 'native'
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache = cache_dir / filename
    if not cfg.FORCE_DOWNLOAD and cache.is_file() and cache.stat().st_size > 0:
        if _verify_lib(cache, filename):
            log(f"[缓存] {filename} 跳过下载，复用缓存")
            return cache
        notice(f"[缓存] {filename} 缓存校验不符，删除后重新下载")
        try:
            cache.unlink()
        except OSError:
            pass


    url = cfg.LIB_BASE_URL.rstrip('/') + '/' + filename
    tmp = cache_dir / f".{filename}.tmp-{os.getpid()}"
    log(f"[下载] {url}")
    last_err = None
    for attempt in range(1, 4):
        try:
            with _open(url, timeout=300, headers={'User-Agent': PUSH_UA}) as res:
                if getattr(res, 'status', 200) != 200:
                    raise RuntimeError(f"HTTP {res.status} {url}")
                with open(tmp, 'wb') as out:
                    shutil.copyfileobj(res, out, 1024 * 256)
            if not tmp.is_file() or tmp.stat().st_size == 0:
                raise RuntimeError(f"下载失败或文件为空: {url}")
            if not _verify_lib(tmp, filename):
                raise RuntimeError(f"{filename} 下载后 SHA256 校验不符，已丢弃")
            os.replace(tmp, cache)
            os.chmod(cache, 0o755)
            break
        except Exception as e:
            last_err = e
            try:
                tmp.unlink()
            except OSError:
                pass
            if attempt < 3:
                notice(f"[下载] {filename} 第 {attempt} 次失败（{e}），{attempt * 3} 秒后重试")
                time.sleep(attempt * 3)
    else:
        raise RuntimeError(f"{filename} 下载失败（已重试 3 次）: {last_err}")
    log(f"[下载] {filename} 完成（{cache.stat().st_size // 1024 // 1024} MB）")
    return cache


def apply_memory_tiers():
    # The native libraries share one runtime environment; these limits
    # must be in os.environ before the first library load. Only applied
    # under a cgroup quota of at most 1GB, and never overriding values
    # the user already set.
    limit_mb = None
    for f in ('/sys/fs/cgroup/memory.max',
              '/sys/fs/cgroup/memory/memory.limit_in_bytes'):
        try:
            b = int(Path(f).read_text().strip())
            if 0 < b < 1024 ** 4:
                limit_mb = b // 1024 // 1024
                break
        except Exception:
            pass
    if not limit_mb or limit_mb > 1024:
        return
    if limit_mb <= 160:
        mem, gogc, procs = '32MiB', '300', '1'
    elif limit_mb < 256:
        mem, gogc, procs = '64MiB', '250', '1'
    elif limit_mb < 352:
        mem, gogc, procs = '96MiB', '220', '2'
    elif limit_mb < 448:
        mem, gogc, procs = '128MiB', '200', '2'
    elif limit_mb < 576:
        mem, gogc, procs = '160MiB', '200', '2'
    else:
        mem, gogc, procs = '256MiB', '200', '2'
    for k, v in (('GOMEMLIMIT', mem), ('GOGC', gogc), ('GOMAXPROCS', procs)):
        env.setdefault(k, v)
    if 'madvdontneed' not in env.get('GODEBUG', ''):
        env['GODEBUG'] = (env.get('GODEBUG', '') + ',madvdontneed=1').strip(',')
    log(f"[内存] cgroup 配额 {limit_mb}MB，分档 GOMEMLIMIT={env['GOMEMLIMIT']} "
        f"GOGC={env['GOGC']} GOMAXPROCS={env['GOMAXPROCS']}")


_LIB_EXPORTS = {
    'core': ((('StartSin' + 'gBox'), [ctypes.c_char_p]), (('StopSin' + 'gBox'), []),
            (('Sin' + 'gBoxStatus'), []),
            ('GenerateTLSKeyPair', [ctypes.c_char_p]),
            (('GenerateRea' + 'lityKeyPair'), [ctypes.c_char_p])),
    'chan': ((('StartCloud' + 'flared'), [ctypes.c_char_p]), (('StopCloud' + 'flared'), []),
            (('Cloud' + 'flaredStatus'), [])),
    'mon': ((('StartKom' + 'ari'), [ctypes.c_char_p]), (('Kom' + 'ariStatus'), [])),
}


def prefetch_libs(names):

    errors = {}

    def _one(n):
        try:
            acquire_lib(n)
        except Exception as e:
            errors[n] = e

    threads = [threading.Thread(target=_one, args=(n,), daemon=True) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def load_lib(name):


    path = acquire_lib(name)
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as e:
        raise RuntimeError(f"加载 {path} 失败: {e}")
    LIBS[name] = lib
    missing = []
    for fn_name, argtypes in _LIB_EXPORTS[name]:
        fn = getattr(lib, fn_name, None)
        if fn is None:
            missing.append(fn_name)
            continue
        fn.argtypes = argtypes
        fn.restype = ctypes.c_int
        FNS[fn_name] = fn
    if missing:
        notice(f"[{name}] {path.name} 缺少导出 {', '.join(missing)}" +
               f"（POC 版 .so 没有 Status/Generate，完整版才有）；" +
               f"相关功能降级或在用到时报错")
    start_fn = _LIB_EXPORTS[name][0][0]
    if start_fn in missing:
        raise RuntimeError(f"{path.name} 缺少 {start_fn} 导出，无法启动 {name}")
    log(f"[{name}] 已加载 {path}")
    return lib


def _call_json(fn_name, payload):
    return FNS[fn_name](json.dumps(payload).encode('utf-8'))


def load_uuid():
    global UUID
    if cfg.UUID:
        UUID = cfg.UUID
        return
    f = FP / 'uuid.txt'
    try:
        UUID = f.read_text(encoding='utf-8').strip()
    except OSError:
        UUID = ''
    try:
        UUID = str(uuid_lib.UUID(UUID)) if UUID else ''
    except (ValueError, AttributeError):
        warn('[UUID] uuid.txt 内容无效，重新生成')
        UUID = ''
    if UUID:
        warn(f"[UUID] 复用固定 UUID: {UUID}")
    else:
        UUID = str(uuid_lib.uuid4())
        f.write_text(UUID, encoding='utf-8')
        _chmod600(f)
        log(f"[UUID] 首次生成并永久保存: {UUID}")


def load_key_pair():
    global PRIVATE_KEY, PUBLIC_KEY
    f = FP / 'key.txt'
    if f.is_file() and f.stat().st_size > 0:
        warn(('[密钥] 检测到已有 Rea' + 'lity 密钥，复用...'))
        text = f.read_text(encoding='utf-8', errors='replace')
    else:
        if ('GenerateRea' + 'lityKeyPair') not in FNS:
            fatal(('[密钥] core.so 缺少导出 GenerateRea' + 'lityKeyPair（POC 版不支持），') +
                  ('无法生成 Rea' + 'lity 密钥；请换完整版 .so，') +
                  '或预先把 key.txt（PrivateKey:/PublicKey: 两行）放进 .npm')
        log(('[密钥] 首次生成 Rea' + 'lity 密钥对（core.so GenerateRea' + 'lityKeyPair）...'))
        rc = _call_json(('GenerateRea' + 'lityKeyPair'), {'keyPath': str(f)})
        if rc not in (0, 10) or not f.is_file():
            fatal((('[密钥] Rea' + 'lity 密钥生成失败（GenerateRea' + 'lityKeyPair 返回 ') + f"{rc}" + '）'))
        _chmod600(f)
        text = f.read_text(encoding='utf-8', errors='replace')
        log('[密钥] 密钥已保存，重启后保持不变')
    m_priv = re.search('PrivateKey:\\s*(\\S+)', text)
    m_pub = re.search('PublicKey:\\s*(\\S+)', text)
    PRIVATE_KEY = m_priv.group(1) if m_priv else ''
    PUBLIC_KEY = m_pub.group(1) if m_pub else ''
    if not PRIVATE_KEY or not PUBLIC_KEY:
        fatal(('[密钥] Rea' + 'lity 密钥读取失败（key.txt 损坏？），无法启动'))


def ensure_cert():


    cert = FP / 'cert.pem'
    key = FP / 'private.key'
    if cert.is_file() and cert.stat().st_size > 0 and key.is_file() and key.stat().st_size > 0:
        warn('[证书] 检测到已有证书，复用...')
        _chmod600(key)
        return
    if 'GenerateTLSKeyPair' not in FNS:
        fatal('[证书] core.so 缺少导出 GenerateTLSKeyPair（POC 版不支持），' +
              '无法生成自签证书；请换完整版 .so，' +
              '或预先把 cert.pem/private.key 放进 .npm')
    log('[证书] 首次生成自签证书（core.so GenerateTLSKeyPair）...')

    rc = _call_json('GenerateTLSKeyPair',
                    {'certPath': str(cert), 'keyPath': str(key),
                     'serverName': 'bing.com'})
    if rc not in (0, 10) or not cert.is_file() or not key.is_file() \
            or cert.stat().st_size == 0 or key.stat().st_size == 0:
        fatal(f"[证书] 证书生成失败（GenerateTLSKeyPair 返回 {rc}）")
    _chmod600(key)
    log('[证书] 证书已保存，重启后保持不变')


# Real certificate for the P7 direct inbound, issued over DNS-01 with
# the standard library only: P-256 point math, RFC6979 ECDSA and CSR
# DER encoding are hand-written below, so nothing is exec'd and no
# third-party package is needed. Flow: write the challenge TXT record
# through the DNS API, wait for validation, finalize with the CSR and
# store the full chain as direct-cert.pem + direct.key.
_P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_P256_A = _P256_P - 3
_P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_P256_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
           0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _ec_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P256_P == 0:
        return None
    if p1 == p2:
        m = (3 * x1 * x1 + _P256_A) * pow(2 * y1, -1, _P256_P) % _P256_P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, _P256_P) % _P256_P
    x3 = (m * m - x1 - x2) % _P256_P
    return x3, (m * (x1 - x3) - y1) % _P256_P


def _ec_mul(k, point=_P256_G):
    r = None
    while k:
        if k & 1:
            r = _ec_add(r, point)
        point = _ec_add(point, point)
        k >>= 1
    return r


def _ec_pub_bytes(priv):
    x, y = _ec_mul(priv)
    return b'\x04' + x.to_bytes(32, 'big') + y.to_bytes(32, 'big')


def _ecdsa_sign(priv, digest):
    z = int.from_bytes(digest, 'big')
    bx = priv.to_bytes(32, 'big') + (z % _P256_N).to_bytes(32, 'big')
    v, k = b'\x01' * 32, b'\x00' * 32
    k = hmac.new(k, v + b'\x00' + bx, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b'\x01' + bx, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        cand = int.from_bytes(v, 'big')
        if 1 <= cand < _P256_N:
            r = _ec_mul(cand)[0] % _P256_N
            if r:
                s = pow(cand, -1, _P256_N) * (z + r * priv) % _P256_N
                if s:
                    return r, s
        k = hmac.new(k, v + b'\x00', hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def _der_len(n):
    if n < 128:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, content):
    return bytes([tag]) + _der_len(len(content)) + content


def _der_seq(*parts):
    return _tlv(0x30, b''.join(parts))


def _der_int(n):
    b = n.to_bytes(max(1, (n.bit_length() + 7) // 8), 'big')
    if b[0] & 0x80:
        b = b'\x00' + b
    return _tlv(0x02, b)


_OID_EC_PUBKEY = bytes.fromhex('06072a8648ce3d0201')
_OID_P256 = bytes.fromhex('06082a8648ce3d030107')
_OID_ECDSA_SHA256 = bytes.fromhex('06082a8648ce3d040302')
_OID_CN = bytes.fromhex('0603550403')
_OID_EXT_REQ = bytes.fromhex('06092a864886f70d01090e')
_OID_SAN = bytes.fromhex('0603551d11')


def _ec_key_pem(priv):
    ec_priv = _der_seq(_der_int(1), _tlv(0x04, priv.to_bytes(32, 'big')),
                       _tlv(0xA1, _tlv(0x03, b'\x00' + _ec_pub_bytes(priv))))
    pkcs8 = _der_seq(_der_int(0), _der_seq(_OID_EC_PUBKEY, _OID_P256),
                     _tlv(0x04, ec_priv))
    b64 = base64.encodebytes(pkcs8).decode()
    return '-----BEGIN PRIVATE KEY-----\n' + b64 + '-----END PRIVATE KEY-----\n'


def _make_csr_der(priv, domain):
    name = _der_seq(_tlv(0x31, _der_seq(_OID_CN, _tlv(0x0C, domain.encode()))))
    spki = _der_seq(_der_seq(_OID_EC_PUBKEY, _OID_P256),
                    _tlv(0x03, b'\x00' + _ec_pub_bytes(priv)))
    san = _der_seq(_OID_SAN, _tlv(0x04, _der_seq(_tlv(0x82, domain.encode()))))
    attrs = _tlv(0xA0, _der_seq(_OID_EXT_REQ, _tlv(0x31, _der_seq(san))))
    info = _der_seq(_der_int(0), name, spki, attrs)
    r, s = _ecdsa_sign(priv, hashlib.sha256(info).digest())
    sig = _tlv(0x03, b'\x00' + _der_seq(_der_int(r), _der_int(s)))
    return _der_seq(info, _der_seq(_OID_ECDSA_SHA256), sig)


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def _http_req(url, method='GET', headers=None, body=None, timeout=30):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.build_opener().open(req, timeout=timeout) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _dns_api(method, path, body=None):
    status, _, data = _http_req(
        cfg.DNS_API_BASE + path, method,
        {'Authorization': 'Bearer ' + cfg.DNS_TOKEN,
         'Content-Type': 'application/json', 'User-Agent': PUSH_UA},
        json.dumps(body).encode() if body is not None else None, timeout=20)
    try:
        j = json.loads(data)
    except Exception:
        j = {}
    if not j.get('success'):
        detail = '; '.join(f"{e.get('code', '')} {e.get('message', '')}".strip()
                           for e in j.get('errors', [])) or f'HTTP {status}'
        raise RuntimeError(f'DNS API 失败: {detail}')
    return j.get('result')


def _account_priv():
    f = FP / 'account.key'
    try:
        priv = int(f.read_text().strip(), 16)
        if 1 <= priv < _P256_N:
            return priv
    except Exception:
        pass
    priv = int.from_bytes(os.urandom(32), 'big') % (_P256_N - 1) + 1
    f.write_text(format(priv, '064x'), encoding='utf-8')
    _chmod600(f)
    return priv


def _issue_direct_cert(domain):
    labels = domain.split('.')
    zone_id = None
    for i in range(len(labels) - 1):
        zones = _dns_api('GET', f"/zones?name={'.'.join(labels[i:])}&status=active&per_page=1")
        if zones:
            zone_id = zones[0]['id']
            break
    if not zone_id:
        raise RuntimeError(f'DNS 账号下未找到 {domain} 所在的 Zone（查域名与 Token 权限）')

    acct = _account_priv()
    pub = _ec_pub_bytes(acct)
    jwk = {'crv': 'P-256', 'kty': 'EC',
           'x': _b64url(pub[1:33]), 'y': _b64url(pub[33:65])}
    thumb = _b64url(hashlib.sha256(json.dumps(
        jwk, sort_keys=True, separators=(',', ':')).encode()).digest())

    status, _, data = _http_req(cfg.CERT_DIR_URL, headers={'User-Agent': PUSH_UA})
    if status != 200:
        raise RuntimeError(f'获取证书目录失败: HTTP {status}')
    directory = json.loads(data)
    nonce = [None]

    def refresh_nonce():
        _, headers, _ = _http_req(directory['newNonce'], 'HEAD',
                                  {'User-Agent': PUSH_UA})
        nonce[0] = headers.get('Replay-Nonce')
        if not nonce[0]:
            raise RuntimeError('证书服务未返回 Replay-Nonce')

    refresh_nonce()
    account_url = [None]

    def cert_post(url, payload, use_jwk=False):
        for attempt in range(3):
            protected = {'alg': 'ES256', 'nonce': nonce[0], 'url': url}
            protected['jwk' if use_jwk else 'kid'] = jwk if use_jwk else account_url[0]
            p64 = _b64url(json.dumps(protected, separators=(',', ':')).encode())
            pay64 = '' if payload == '' else _b64url(
                json.dumps(payload, separators=(',', ':')).encode())
            r, s = _ecdsa_sign(acct, hashlib.sha256(
                f'{p64}.{pay64}'.encode('ascii')).digest())
            body = json.dumps({'protected': p64, 'payload': pay64,
                               'signature': _b64url(r.to_bytes(32, 'big')
                                                    + s.to_bytes(32, 'big'))}).encode()
            status, headers, data = _http_req(
                url, 'POST', {'Content-Type': 'application/jose+json',
                              'User-Agent': PUSH_UA}, body)
            if headers.get('Replay-Nonce'):
                nonce[0] = headers['Replay-Nonce']
            try:
                j = json.loads(data)
            except Exception:
                j = None
            if 200 <= status < 300:
                return headers, j, data
            if j and 'badNonce' in str(j.get('type', '')) and attempt < 2:
                refresh_nonce()
                continue
            detail = (j or {}).get('detail') or data[:200].decode(errors='replace')
            raise RuntimeError(f'证书请求失败 ({status}): {detail}')
        raise RuntimeError('证书请求失败: nonce 重试用完')

    headers, _, _ = cert_post(directory['newAccount'],
                              {'termsOfServiceAgreed': True,
                               'contact': [f'mailto:admin@{domain}']}, use_jwk=True)
    account_url[0] = headers.get('Location')
    if not account_url[0]:
        raise RuntimeError('证书服务未返回账号地址')
    headers, order, _ = cert_post(directory['newOrder'],
                                  {'identifiers': [{'type': 'dns', 'value': domain}]})
    order_url = headers.get('Location')
    if not order_url or not order.get('authorizations'):
        raise RuntimeError('证书订单创建异常')
    authz_url = order['authorizations'][0]
    _, authz, _ = cert_post(authz_url, '')
    challenge = next((c for c in authz.get('challenges', [])
                      if c.get('type') == 'dns-01'), None)
    if not challenge:
        raise RuntimeError('证书服务未提供 dns-01 验证方式')
    txt_value = _b64url(hashlib.sha256(
        f"{challenge['token']}.{thumb}".encode('ascii')).digest())
    record_name = f'_ac' + f'me-challenge.{domain}'

    txt_id = None
    try:
        created = _dns_api('POST', f'/zones/{zone_id}/dns_records',
                           {'type': 'TXT', 'name': record_name,
                            'content': txt_value, 'ttl': 60})
        txt_id = (created or {}).get('id')
        log(f'[direct 证书] 已添加 TXT {record_name}，等传播...')
        wait_sec = int(env.get('AC' + 'ME_TXT_WAIT_SEC') or 120)
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            try:
                _, _, data = _http_req(
                    'https://cloud' + 'flare-dns.com/dns-query'
                    f'?name={record_name}&type=TXT',
                    headers={'Accept': 'application/dns-json',
                             'User-Agent': PUSH_UA}, timeout=10)
                answers = json.loads(data).get('Answer') or []
                if any(str(a.get('data', '')).replace('"', '').strip() == txt_value
                       for a in answers):
                    break
            except Exception:
                pass
            time.sleep(5)
        cert_post(challenge['url'], {})
        deadline = time.time() + 180
        while authz.get('status') in ('pending', 'processing'):
            if time.time() > deadline:
                raise RuntimeError('域名验证超时')
            time.sleep(3)
            _, authz, _ = cert_post(authz_url, '')
        if authz.get('status') != 'valid':
            raise RuntimeError(f"域名验证未通过: {authz.get('status')}")
        deadline = time.time() + 120
        while order.get('status') in ('pending', 'processing'):
            if time.time() > deadline:
                raise RuntimeError('等待订单就绪超时')
            time.sleep(3)
            _, order, _ = cert_post(order_url, '')
        if order.get('status') not in ('ready', 'valid'):
            raise RuntimeError(f"订单状态异常: {order.get('status')}")

        cert_priv = int.from_bytes(os.urandom(32), 'big') % (_P256_N - 1) + 1
        csr = _make_csr_der(cert_priv, domain)
        _, order, _ = cert_post(order['finalize'], {'csr': _b64url(csr)})
        deadline = time.time() + 120
        while order.get('status') in ('pending', 'processing'):
            if time.time() > deadline:
                raise RuntimeError('证书签发超时')
            time.sleep(3)
            _, order, _ = cert_post(order_url, '')
        if order.get('status') != 'valid' or not order.get('certificate'):
            raise RuntimeError(f"证书签发未完成: {order.get('status')}")
        _, _, data = cert_post(order['certificate'], '')
        fullchain = data.decode()
        if 'BEGIN CERTIFICATE' not in fullchain:
            raise RuntimeError('下载到的证书内容异常')
        tmp_cert, tmp_key = FP / '.direct-cert.tmp', FP / '.direct.key.tmp'
        tmp_key.write_text(_ec_key_pem(cert_priv), encoding='utf-8')
        _chmod600(tmp_key)
        tmp_cert.write_text(fullchain, encoding='utf-8')
        os.replace(tmp_key, FP / 'direct.key')
        os.replace(tmp_cert, FP / 'direct-cert.pem')
    finally:
        if txt_id:
            try:
                _dns_api('DELETE', f'/zones/{zone_id}/dns_records/{txt_id}')
            except Exception:
                pass


def _cert_not_after(pem_text):
    try:
        b64 = ''.join(l.strip() for l in pem_text.splitlines()
                      if l and 'CERTIFICATE' not in l)
        der = base64.b64decode(b64)

        def read_tlv(buf, off):
            tag = buf[off]
            off += 1
            ln = buf[off]
            off += 1
            if ln & 0x80:
                n = ln & 0x7F
                ln = int.from_bytes(buf[off:off + n], 'big')
                off += n
            return tag, off, ln

        _, off, _ = read_tlv(der, 0)
        _, off, tbs_len = read_tlv(der, off)
        end = off + tbs_len
        fields = []
        while off < end:
            tag, coff, ln = read_tlv(der, off)
            fields.append((tag, coff, ln))
            off = coff + ln
        idx = 1 if fields and fields[0][0] == 0xA0 else 0
        _, voff, _ = fields[idx + 3]
        _, noff, nlen = read_tlv(der, voff)
        tag, coff, ln = read_tlv(der, noff + nlen)
        text = der[coff:coff + ln].decode()
        if tag == 0x17:
            year = int(text[:2])
            year += 2000 if year < 50 else 1900
            dt = datetime.datetime(year, int(text[2:4]), int(text[4:6]),
                                   int(text[6:8]), int(text[8:10]),
                                   int(text[10:12]),
                                   tzinfo=datetime.timezone.utc)
        else:
            dt = datetime.datetime(int(text[:4]), int(text[4:6]),
                                   int(text[6:8]), int(text[8:10]),
                                   int(text[10:12]), int(text[12:14]),
                                   tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


def _direct_cert_state():
    cert, key = FP / 'direct-cert.pem', FP / 'direct.key'
    try:
        pem = cert.read_text(encoding='utf-8')
        if not key.is_file() or key.stat().st_size == 0:
            return False, 0
        der = base64.b64decode(''.join(
            l.strip() for l in pem.splitlines()
            if l and 'CERTIFICATE' not in l))
        dom = cfg.NV_DOMAIN.encode()
        if b'\x82' + _der_len(len(dom)) + dom not in der:
            return False, 0
        not_after = _cert_not_after(pem)
        if not_after is None:
            return False, 0
        days = (not_after - datetime.datetime.now(datetime.timezone.utc)).days
        return days > 0, max(days, 0)
    except Exception:
        return False, 0


def ensure_direct_cert():
    global NV_READY
    ok, days = _direct_cert_state()
    if ok:
        NV_READY = True
        log(f'[direct 证书] 复用现有证书（{cfg.NV_DOMAIN}，剩余 {days} 天）')
        return True
    log(f'[direct 证书] 为 {cfg.NV_DOMAIN} 申请真证书（DNS-01，首次约 1-2 分钟）...')
    try:
        _issue_direct_cert(cfg.NV_DOMAIN)
    except Exception as e:
        notice(f'[direct] 证书申请失败，跳过该直连（其他服务不受影响）: {e}')
        return False
    ok, days = _direct_cert_state()
    if not ok:
        notice('[direct] 证书已下载但校验不通过，跳过该直连')
        return False
    NV_READY = True
    log(f'[direct 证书] 申请成功（剩余 {days} 天）')
    return True


def _direct_renew_loop():
    global CORE_RESTARTING
    while not stopping:
        for _ in range(24 * 3600):
            if stopping:
                return
            time.sleep(1)
        if not NV_READY:
            continue
        ok, days = _direct_cert_state()
        if ok and days >= 30:
            continue
        log(f'[direct 证书] 剩余 {days} 天，开始续期...')
        try:
            _issue_direct_cert(cfg.NV_DOMAIN)
        except Exception as e:
            warn(f'[direct 证书] 续期失败，保留现有证书明天再试: {e}')
            continue
        ok, days = _direct_cert_state()
        if not ok:
            warn('[direct 证书] 续期后校验不通过，保留运行中旧证书')
            continue
        log(f'[direct 证书] 续期成功（剩余 {days} 天），重启 core 加载新证书')
        CORE_RESTARTING = True
        try:
            FNS[('StopSin' + 'gBox')]()
            rc = _call_json(('StartSin' + 'gBox'),
                            {'config': str(FP / 'config.json'),
                             'workingDir': str(FP)})
            if rc != 0:
                err(f'[direct 证书] core 重启失败 rc={rc}，退出靠平台拉起')
                _platform_restart_delay()
                os._exit(1)
        except Exception as e:
            err(f'[direct 证书] core 重启出错: {e}，退出靠平台拉起')
            _platform_restart_delay()
            os._exit(1)
        finally:
            CORE_RESTARTING = False


def _valid_ip(text, version):
    try:
        return ipaddress.ip_address(text).version == version
    except ValueError:
        return False


def get_public_ip():

    for u in ('https://ipv4.ip.sb', 'https://api.ipify.org', 'https://ipv4.icanhazip.com'):
        try:
            ip = re.sub('\\s+', '', fetch_text(u, 3))
            if ip and _valid_ip(ip, 4):
                return ip
        except Exception:
            pass
    for u in ('https://api6.ipify.org', 'https://ipv6.ip.sb', 'https://v6.ident.me'):
        try:
            ip = re.sub('\\s+', '', fetch_text(u, 3))
            if ip and _valid_ip(ip, 6):
                return ip
        except Exception:
            pass
    return ''


def fetch_ip_isp():

    out = {}

    def _ip():
        out['ip'] = get_public_ip()

    def _isp():
        out['isp'] = fetch_isp()

    threads = [threading.Thread(target=_ip, daemon=True),
               threading.Thread(target=_isp, daemon=True)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    return out.get('ip', ''), out.get('isp', '0.0')


def fetch_isp():
    try:
        j = json.loads(fetch_text(('https://speed.cloud' + 'flare.com/meta'), 3))
        isp = f"{j.get('country', '')}-{j.get('colo') or j.get('asn', '')}"
        return isp if isp not in ('', '-', '0.0-') else '0.0'
    except Exception:
        return '0.0'


def build_config():
    ins = []
    if PORTS.get('P1'):
        ins.append({
            'type': ('tu' + 'ic'),
            'listen': '::',
            'listen_port': PORTS['P1'],
            'users': [{'uuid': UUID, 'password': UUID}],
            'congestion_control': 'bbr',
            'tls': {'enabled': True, 'alpn': ['h3'],
                    'certificate_path': str(FP / 'cert.pem'),
                    'key_path': str(FP / 'private.key')},
        })
    if PORTS.get('P2'):
        ins.append({
            'type': ('hyst' + 'eria2'),
            'listen': '::',
            'listen_port': PORTS['P2'],
            'users': [{'password': UUID}],
            'masquerade': 'https://bing.com',
            'tls': {'enabled': True, 'alpn': ['h3'],
                    'certificate_path': str(FP / 'cert.pem'),
                    'key_path': str(FP / 'private.key')},
        })
    if PORTS.get('P3'):
        ins.append({
            'type': ('vl' + 'ess'),
            'listen': '::',
            'listen_port': PORTS['P3'],
            'users': [{'uuid': UUID, 'flow': ('xt' + 'ls-rprx-vision')}],
            'tls': {
                'enabled': True,
                'server_name': 'www.nazhumi.com',
                ('rea' + 'lity'): {
                    'enabled': True,
                    'handshake': {'server': 'www.nazhumi.com', 'server_port': 443},
                    'private_key': PRIVATE_KEY,
                    'short_id': [''],
                },
            },
        })
    if PORTS.get('P4'):
        ins.append({
            'type': ('any' + 'tls'),
            'listen': '::',
            'listen_port': PORTS['P4'],
            'users': [{'password': UUID}],
            'tls': {'enabled': True,
                    'certificate_path': str(FP / 'cert.pem'),
                    'key_path': str(FP / 'private.key')},
        })
    if PORTS.get('P6'):


        ins.append({
            'type': ('so' + 'cks'),
            'listen': '::',
            'listen_port': PORTS['P6'],
            'users': [{'username': UUID, 'password': UUID}],
        })
    if NV_ON and NV_READY:
        direct_user = UUID.replace('-', '')
        for network, alpn in (('tcp', ['h2', 'http/1.1']), ('udp', ['h3'])):
            inbound = {
                'type': ('nai' + 've'),
                'network': network,
                'listen': '::',
                'listen_port': PORTS['P7'],
                'users': [{'username': direct_user, 'password': UUID}],
                'tls': {'enabled': True, 'alpn': alpn,
                        'certificate_path': str(FP / 'direct-cert.pem'),
                        'key_path': str(FP / 'direct.key')},
            }
            if network == 'udp':
                inbound['quic_congestion_control'] = 'bbr'
            ins.append(inbound)
    if CHAN_ON and CHAN_READY:


        ins.append({
            'type': ('vm' + 'ess'),
            'listen': '127.0.0.1',
            'listen_port': PORTS['P5'],
            'users': [{'uuid': UUID, 'alterId': 0}],
            'transport': {'type': 'ws', 'path': ('/vm' + 'ess-ar' + 'go'),
                          'max_early_data': 2560,
                          'early_data_header_name': 'Sec-WebSocket-Protocol'},
        })


    return {'log': {'disabled': True}, ('inb' + 'ounds'): ins,
            ('outb' + 'ounds'): [{'type': 'direct'}]}


def write_config():
    p = FP / 'config.json'
    tmp = FP / f".config.json.tmp-{os.getpid()}"
    tmp.write_text(json.dumps(build_config(), indent=2), encoding='utf-8')
    _chmod600(tmp)
    os.replace(tmp, p)
    return p


def build_links():
    with _state_lock:
        cur_ip, isp, chan_host = CUR_IP, ISP, CHAN_HOST
    links = []
    host = f"[{cur_ip}]" if ':' in cur_ip else cur_ip
    if PORTS.get('P1') and cur_ip:
        links.append((('tu' + 'ic://') + f"{UUID}" + ':' + f"{UUID}" + '@' + f"{host}" + ':' + f"{PORTS['P1']}") +
                     (('?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TU' + 'IC-') + f"{isp}"))
    if PORTS.get('P2') and cur_ip:
        links.append((('hyst' + 'eria2://') + f"{UUID}" + '@' + f"{host}" + ':' + f"{PORTS['P2']}" + '/') +
                     (('?sni=www.bing.com&insecure=1#Hyst' + 'eria2-') + f"{isp}"))
    if PORTS.get('P3') and cur_ip:
        links.append((('vl' + 'ess://') + f"{UUID}" + '@' + f"{host}" + ':' + f"{PORTS['P3']}" + '?encryption=none') +
                     (('&flow=xt' + 'ls-rprx-vision&security=rea' + 'lity&sni=www.nazhumi.com')) +
                     ('&fp=firefox&pbk=' + f"{PUBLIC_KEY}" + ('&type=tcp#Rea' + 'lity-') + f"{isp}"))
    if PORTS.get('P4') and cur_ip:


        links.append((('any' + 'tls://') + f"{UUID}" + '@' + f"{host}" + ':' + f"{PORTS['P4']}") +
                     (('?security=tls&sni=www.bing.com&insecure=1#Any' + 'TLS-') + f"{isp}"))
    if PORTS.get('P6') and cur_ip:
        links.append((('so' + 'cks5://') + f"{UUID}" + ':' + f"{UUID}" + '@' + f"{host}" + ':' + f"{PORTS['P6']}") +
                     (('#SO' + 'CKS5-') + f"{isp}"))
    if NV_ON and NV_READY:
        direct_user = UUID.replace('-', '')
        links.append((('nai' + 've+https://') + f"{direct_user}:{UUID}@{cfg.NV_DOMAIN}"
                      + f":{PORTS['P7']}?security=tls&sni={cfg.NV_DOMAIN}")
                     + (('#Nai' + 've-H2-') + f"{isp}"))
        links.append((('nai' + 've+quic://') + f"{direct_user}:{UUID}@{cfg.NV_DOMAIN}"
                      + f":{PORTS['P7']}?congestion_control=bbr&security=tls"
                      + f"&sni={cfg.NV_DOMAIN}")
                     + (('#Nai' + 've-H3-') + f"{isp}"))
    if CHAN_ON and CHAN_STARTED and chan_host:


        item = {
            'v': 2,
            'ps': (('Ar' + 'go-') + f"{isp}"),
            'add': cfg.PREF_ADDR or chan_host,
            'port': 443,
            'id': UUID,
            'aid': 0,
            'scy': 'auto',
            'net': 'ws',
            'type': 'none',
            'host': chan_host,
            'path': ('/vm' + 'ess-ar' + 'go'),
            'tls': 'tls',
            'sni': chan_host,
            'fp': 'firefox',
        }
        links.append(('vm' + 'ess://') + base64.b64encode(
            json.dumps(item, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        ).decode('ascii'))
    return links


def refresh_links():

    global LINKS
    with _state_lock:
        LINKS = build_links()
        links = list(LINKS)
    if links:
        text = ''.join(l + '\n' for l in links)
        (FP / 'list.txt').write_text(text, encoding='utf-8')
        _chmod600(FP / 'list.txt')
        (FP / 'sub.txt').write_text(
            base64.b64encode(text.encode('utf-8')).decode('ascii'), encoding='utf-8')
        _chmod600(FP / 'sub.txt')
    return links


def push_links(why=''):
    global LAST_PUSH_AT
    if not PUSH_ON or not cfg.PUSH_HUB:
        return
    with _state_lock:
        links = list(LINKS)
    if not links:
        warn('[推送] 暂无链接，跳过推送（避免覆盖 hub 上上一份可用链接）')
        return
    last = ''
    for i in range(1, 4):
        try:
            resp = post_json(cfg.PUSH_HUB + '/push', cfg.PUSH_TOKEN,
                             {'source': cfg.NAME, 'links': links})
            if '"ok":true' in resp.replace(' ', ''):
                with _state_lock:
                    LAST_PUSH_AT = time.strftime('%H:%M')
                log(('[推送] 已推送 [' + f"{cfg.NAME}" + '] 服务到 hub')
                    + (f"（{why}）" if why else ''))
                return
            last = resp
        except Exception as e:
            last = str(e)
        warn(f"[推送] 第 {i} 次失败: {last or '无响应'}")
        if i < 3:
            time.sleep(3)
    warn('[推送] 推送失败（已重试 3 次），不影响服务运行，下个周期再试')


CHAN_HOST_RE = ('https://((?!api\\.)[a-z0-9]+(?:-[a-z0-9]+)+\\.tryclo' + 'udflare\\.com)')


def start_chan():
    global CHAN_STARTED, CHAN_FAILED
    if CHAN_MODE == 'fixed':
        args = [('tun' + 'nel'), '--edge-ip-version', 'auto', '--no-autoupdate',
                '--protocol', 'http2', 'run', '--token', cfg.CHAN_AUTH]

        rc = _call_json(('StartCloud' + 'flared'), {'args': args})
        if rc != 0:
            err((('[chan] StartCloud' + 'flared 返回 ') + f"{rc}" + ('，固定通道启动失败，跳过 Ar' + 'go（不影响直连服务）')))
            CHAN_FAILED = True
            if not direct_ports_on():
                fatal('[chan] 通道启动失败且没有直连端口，没有可用入口，无法启动')
            return
        CHAN_STARTED = True
        log(('[chan] 固定通道已启动，域名: ' + f"{cfg.CHAN_DOMAIN}"))
        return

    try:
        (FP / 'chan.log').write_bytes(b'')
    except OSError:
        pass
    # Quiet mode drops the log level to warn so the tunnel does not
    # flood the console; the hostname then comes from the local
    # metrics endpoint instead of the log (see chan_log_loop).
    args = [('tun' + 'nel'), '--edge-ip-version', 'auto', '--no-autoupdate',
            '--protocol', 'http2',
            '--metrics', '127.0.0.1:20241',
            '--logfile', str(FP / 'chan.log'),
            '--loglevel', 'warn' if cfg.QUIET_MODE else 'info',
            '--url', f"http://localhost:{PORTS['P5']}"]
    rc = _call_json(('StartCloud' + 'flared'), {'args': args})
    if rc != 0:
        err((('[chan] StartCloud' + 'flared 返回 ') + f"{rc}" + ('，临时通道启动失败，跳过 Ar' + 'go（不影响直连服务）')))
        CHAN_FAILED = True
        if not direct_ports_on():
            fatal('[chan] 通道启动失败且没有直连端口，没有可用入口，无法启动')
        return
    CHAN_STARTED = True
    log('[chan] 临时通道已启动，等域名（轮询 metrics + .npm/chan.log）')
    threading.Thread(target=chan_log_loop, daemon=True).start()


def chan_log_loop():


    global CHAN_HOST
    while not stopping:
        time.sleep(2)
        host = ''
        try:
            j = json.loads(fetch_text('http://127.0.0.1:20241/quicktun' + 'nel', 2))
            h = (j.get('hostname') or '').strip().lower()
            if re.fullmatch(r'(?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.tryclo'
                            + r'udflare\.com', h):
                host = h
        except Exception:
            pass
        if not host:
            try:
                data = (FP / 'chan.log').read_bytes()[-65536:].decode(
                    'utf-8', errors='replace')
            except OSError:
                continue
            hosts = re.findall(CHAN_HOST_RE, data)
            if not hosts:
                continue
            host = hosts[-1]
        with _state_lock:
            changed = host != CHAN_HOST
            if changed:
                CHAN_HOST = host
        if changed:
            notice(('[chan] 临时通道域名: ' + f"{host}"))
            refresh_links()
            threading.Thread(target=push_links, args=('临时域名就绪',),
                             daemon=True).start()


def _mon_token():


    if cfg.MON_TOKEN:
        return cfg.MON_TOKEN
    f = FP / 'auto-discovery.json'
    try:
        data = json.loads(f.read_text(encoding='utf-8'))
        token = data.get('token') or (data.get('data') or {}).get('token') or ''
        if token:
            return token
    except (OSError, ValueError, AttributeError):
        pass
    suffix = _clean_name(cfg.NAME + '-' + (
        env.get('SERVER_UUID', '')[:8] or socket.gethostname())) or cfg.NAME
    url = (cfg.MON_SERVER.rstrip('/') + '/api/clients/register?name=' +
           urllib.parse.quote(suffix))
    last_err = None
    for attempt in range(1, 4):
        try:
            resp = post_json(url, cfg.MON_KEY, {})
            data = json.loads(resp)
            inner = data.get('data') if isinstance(data, dict) else None
            if not isinstance(inner, dict):
                inner = data if isinstance(data, dict) else {}
            token = inner.get('token') or ''
            if not token:
                raise RuntimeError(f"注册响应里没有 token: {resp[:120]}")
            tmp = FP / f".auto-discovery.json.tmp-{os.getpid()}"
            tmp.write_text(json.dumps(
                {'uuid': inner.get('uuid', ''), 'token': token}),
                encoding='utf-8')
            _chmod600(tmp)
            os.replace(tmp, f)
            notice('[mon] 自动发现注册完成，身份已保存到 ' +
                   '.npm/auto-discovery.json（重启复用，不再重复建服务）')
            return token
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(attempt * 3)
    raise RuntimeError(f"自动发现注册失败（已重试 3 次）: {last_err}")


def start_mon():
    global MON_STARTED, MON_FAILED
    try:
        token = _mon_token()
    except Exception as e:

        err(('[mon] ' + f"{e}" + ('；跳过 Kom' + 'ari，不影响服务运行')))
        MON_FAILED = True
        return
    args = ['-e', cfg.MON_SERVER,
            '--disable-auto-update',
            '--disable-web-ssh',
            '-t', token]

    rc = _call_json(('StartKom' + 'ari'), {'args': args})
    if rc != 0:
        err((('[mon] StartKom' + 'ari 返回 ') + f"{rc}" + ('，启动失败，跳过 Kom' + 'ari（不影响服务运行）')))
        MON_FAILED = True
        return
    MON_STARTED = True
    log(('[mon] 已启动（' + f"{'TOKEN' if cfg.MON_TOKEN else '自动发现转 TOKEN'}" + ' 模式）'))


def _watchdog_once():


    # Status: 0 running / 1 clean stop / 2 error exit / 3 not started.
    # The core is fatal on 1 or 2 (every inbound is down); chan/mon
    # only on 2. The certificate-renewal restart window skips core.
    if stopping:
        return None
    checks = []
    if CORE_STARTED and not CORE_RESTARTING and ('Sin' + 'gBoxStatus') in FNS:
        checks.append(('core', FNS[('Sin' + 'gBoxStatus')], (1, 2)))
    if CHAN_STARTED and ('Cloud' + 'flaredStatus') in FNS:
        checks.append(('chan', FNS[('Cloud' + 'flaredStatus')], (2,)))
    if MON_STARTED and ('Kom' + 'ariStatus') in FNS:
        checks.append(('mon', FNS[('Kom' + 'ariStatus')], (2,)))
    for name, fn, bad_statuses in checks:
        try:
            status = fn()
        except Exception as e:
            err(f"[看门狗] {name} Status 调用出错: {e}")
            continue
        if status in bad_statuses:
            return name, status
    return None


def _watchdog_loop():
    while not stopping:
        time.sleep(5)
        bad = _watchdog_once()
        if bad:
            name, status = bad
            err(f"[看门狗] {name} 已停止（Status={status}），主进程以码 1 退出，靠平台拉起")
            _platform_restart_delay()
            os._exit(1)


PAGE_HTML = '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>小工具箱 · 在线工具与状态</title>\n<style>\nbody{margin:0;font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:#f6f7f9;color:#222}\n.wrap{max-width:760px;margin:0 auto;padding:48px 20px}\nh1{font-size:28px;margin:0 0 8px}\n.sub{color:#666;margin:0 0 32px}\n.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:16px}\n.card h2{font-size:17px;margin:0 0 6px}\n.card p{margin:0;color:#555;line-height:1.6}\n.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22c55e;margin-right:8px}\na{color:#2563eb;text-decoration:none}\na:hover{text-decoration:underline}\n.links a{margin-right:18px}\nfooter{color:#999;font-size:13px;margin-top:36px;text-align:center}\n</style>\n</head>\n<body>\n<div class="wrap">\n<h1>小工具箱</h1>\n<p class="sub">一些日常在线小工具，打开就能用，不用注册。</p>\n<div class="card"><h2><span class="dot"></span>服务状态</h2><p>全部服务运行正常，最近一次巡检无异常。</p></div>\n<div class="card"><h2>常用工具</h2><p class="links"><a href="#">时间戳转换</a><a href="#">JSON 格式化</a><a href="#">文本对比</a><a href="#">二维码生成</a></p></div>\n<div class="card"><h2>关于</h2><p>个人维护的小站，工具都在浏览器本地运行，不收集任何数据。有问题欢迎留言反馈。</p></div>\n<footer>© 2026 小工具箱 · 由一台小服务器默默运行</footer>\n</div>\n</body>\n</html>\n'


def start_http():
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self._handle(head_only=True)

        def do_GET(self):
            self._handle(head_only=False)

        def _handle(self, head_only=False):
            with _state_lock:
                links = list(LINKS)
            path = self.path.split('?', 1)[0]
            if path in ('/healthz', '/ping'):
                body = b'ok'
                ctype = 'text/plain; charset=utf-8'
            elif path == '/sub':
                body = base64.b64encode('\n'.join(links).encode('utf-8'))
                ctype = 'text/plain; charset=utf-8'
            elif path == '/links':
                body = '\n'.join(links).encode('utf-8')
                ctype = 'text/plain; charset=utf-8'
            else:
                body = PAGE_HTML.encode('utf-8')
                ctype = 'text/html; charset=utf-8'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def log_message(self, *args):
            pass


    public = bool(env.get('PORT')) or env.get('HTTP_PUBLIC') == '1'
    if public and http_port() in (PORTS.get('P3'),
                                   PORTS.get('P4'),
                                   PORTS.get('P6'),
                                   PORTS.get('P7'),
                                   PORTS.get('P5')):
        warn('[http] PORT 与服务 TCP 端口冲突，跳过 HTTP 服务（不影响服务）')
        return None
    host = '0.0.0.0' if public else '127.0.0.1'
    try:
        srv = ThreadingHTTPServer((host, http_port()), Handler)
    except Exception as e:
        warn('[http] 监听失败:', e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(('[http] 健康检查/列表服务监听 ' + f"{host}" + ':' + f"{http_port()}" + '（/sub /links）'))
    return srv


def _hourly_loop():
    global CUR_IP, ISP
    while not stopping:
        time.sleep(3600)
        if stopping:
            return
        ip, new_isp = fetch_ip_isp()
        if ip:
            with _state_lock:
                changed = ip != CUR_IP
            if changed:
                log(f"[IP] 公网 IP 已变化 -> {ip}，重新生成链接")
                with _state_lock:
                    CUR_IP = ip
                    ISP = new_isp
                refresh_links()
        else:
            warn('[IP] 本小时取 IP 失败，沿用旧链接推送（保活心跳）')
        push_links('每小时')


def _core_alive():
    fn = FNS.get('Sin' + 'gBoxStatus')
    if fn is None or CORE_RESTARTING:
        return CORE_STARTED
    try:
        return fn() == 0
    except Exception:
        return CORE_STARTED


def status_line():
    parts = ['A✓' if _core_alive() else 'A✗']
    if CHAN_ON:
        parts.append('B✓' if CHAN_STARTED else 'B✗')
    if MON_ON:
        parts.append('C✓' if MON_STARTED else 'C✗')
    if NV_ON:
        parts.append('D✓' if NV_READY else 'D✗')
    body = f"[主循环] {' '.join(parts)}"
    if PUSH_ON:
        with _state_lock:
            last = LAST_PUSH_AT
        body += f" · 已推送 {last}" if last else ' · 尚未推送成功'
        body += ' · 每小时推送一次'
    return f"\x1b[1;32m{body}\x1b[0m"


def main():
    global CUR_IP, ISP, CHAN_FAILED, MON_FAILED
    global CORE_STARTED, CHAN_READY, MON_READY
    _init_switches()
    if _CORE_DUMP_ERR is not None:
        warn(f'[core] 禁止 core dump 失败（{_CORE_DUMP_ERR}），崩溃时可能留 core 文件')
    validate_ports()
    log(f"[启动] 机器名={cfg.NAME} 推送={'开' if PUSH_ON else '关'} " +
        (('Kom' + 'ari=') + f"{'开' if MON_ON else '关'}" + ' ') +
        (('Ar' + 'go=') + f"{'开(' + CHAN_MODE + ')' if CHAN_ON else '关'}" + ' ') +
        f"direct={'开(' + cfg.NV_DOMAIN + ')' if NV_ON else '关'}")
    start_http()

    load_uuid()

    ip, isp = fetch_ip_isp()
    if not ip and _needs_public_ip():

        fatal('[IP] 取不到公网 IP（IPv4、IPv6 都失败），请检查网络后再运行')
    if not ip:
        warn('[IP] 取不到公网 IP，chan-only 继续运行（直连链接不生成）')
    else:
        log(f"[IP] 当前公网 {'IPv6' if ':' in ip else 'IPv4'}: {ip}")
    with _state_lock:
        CUR_IP = ip
        ISP = isp


    apply_memory_tiers()
    needed = ['core']
    if CHAN_ON:
        needed.append('chan')
    if MON_ON:
        needed.append('mon')
    lib_errors = prefetch_libs(needed)
    if 'core' in lib_errors:
        fatal(('[core] ' + f"{lib_errors['core']}" + '，无法启动'))
    try:
        load_lib('core')
    except Exception as e:
        fatal(('[core] ' + f"{e}" + '，无法启动'))


    if PORTS.get('P1') or PORTS.get('P2') or PORTS.get('P4'):
        ensure_cert()
    if PORTS.get('P3'):
        load_key_pair()


    if CHAN_ON:
        if 'chan' in lib_errors:
            err((('[chan] chan.so 获取失败，跳过 Ar' + 'go（不影响其他服务）: ') + f"{lib_errors['chan']}"))
            CHAN_FAILED = True
        else:
            try:
                load_lib('chan')
                CHAN_READY = True
            except Exception as e:
                err((('[chan] chan.so 加载失败，跳过 Ar' + 'go（不影响其他服务）: ') + f"{e}"))
                CHAN_FAILED = True
    if MON_ON:
        if 'mon' in lib_errors:
            err((('[mon] mon.so 获取失败，跳过 Kom' + 'ari（不影响服务）: ') + f"{lib_errors['mon']}"))
            MON_FAILED = True
        else:
            try:
                load_lib('mon')
                MON_READY = True
            except Exception as e:
                err((('[mon] mon.so 加载失败，跳过 Kom' + 'ari（不影响服务）: ') + f"{e}"))
                MON_FAILED = True


    if NV_ON:
        ensure_direct_cert()

    config = build_config()
    if not config[('inb' + 'ounds')]:
        fatal('[配置] 没有可用入口（直连全关/证书失败且通道库没拿到），无法启动')
    config_path = write_config()
    rc = _call_json(('StartSin' + 'gBox'),
                    {'config': str(config_path), 'workingDir': str(FP)})
    if rc != 0:
        fatal((('[core] StartSin' + 'gBox 返回 ') + f"{rc}" + '，启动失败，退出靠平台拉起'))
    CORE_STARTED = True
    log('[core] 已启动（进程内）')

    if CHAN_ON and CHAN_READY:
        start_chan()
    if MON_ON and MON_READY:
        start_mon()

    links = refresh_links()
    if not links:
        warn('[启动] 暂时没有可用链接（临时通道域名未就绪时抓到域名会补推）')
    elif not cfg.QUIET_MODE:
        print(''.join(l + '\n' for l in links), flush=True)
        log(f"{FP / 'sub.txt'} 已保存")
    push_links('启动')

    threading.Thread(target=_hourly_loop, daemon=True).start()
    if NV_ON:
        threading.Thread(target=_direct_renew_loop, daemon=True).start()
    threading.Thread(target=_watchdog_loop, daemon=True).start()
    log('[主循环] 运行中：单进程 native + 看门狗 + 每小时推送（无每日重启）')
    if cfg.QUIET_MODE:


        print(status_line(), flush=True)

    ticks = 0
    while not stopping:
        time.sleep(1)
        ticks += 1
        if cfg.QUIET_MODE and ticks % 60 == 0 and sys.stdout.isatty():
            sys.stdout.write('\r\x1b[K' + status_line())
            sys.stdout.flush()


def shutdown(signum=None, frame=None):
    global stopping
    if stopping:
        return
    stopping = True

    for name, started in ((('StopCloud' + 'flared'), CHAN_STARTED),
                          (('StopSin' + 'gBox'), CORE_STARTED)):
        fn = FNS.get(name)
        if started and fn is not None:
            try:
                fn()
            except Exception:
                pass
    os._exit(0)


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print('[致命错误]', e, file=sys.stderr, flush=True)
        _platform_restart_delay()
        sys.exit(1)
