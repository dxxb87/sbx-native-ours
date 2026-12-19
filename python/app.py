#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sbx-native-ours / python/app.py — 单进程 native 版节点脚本（Python 入口）

单进程说明：
  sing-box / cloudflared / Komari Agent 不再是子进程，而是自己编译的
  Go 包装库 sbx.so / bot.so / komari.so，用 ctypes 加载进本 Python
  主进程里跑（Go goroutine）。全程不 exec 任何外部命令：证书、Reality
  密钥也调 sbx.so 的 Generate 函数生成。代价是任一库 native 崩溃会带走
  整个主进程，靠平台把主进程拉起恢复（看门狗发现组件错误退出时主动
  以非零码退出，就是这个模型）。Komari 没有进程内 Stop，停它等于停
  整个主进程，信号退出时直接退。

与子进程版（singbox-py/app.py）的差异：
  - Argo 入站是 VMess+WS（path /vmess-argo），不是 VLESS+WS；
    VMess 链接 path 不带 ?ed=2560（sing-box 服务端按全路径精确匹配，
    带查询串会 404，早数据走 Sec-WebSocket-Protocol 头）。
  - 新增 AnyTLS 直连入站（ANYTLS_PORT，默认关）。
  - 新增 SOCKS5 直连入站（SOCKS_PORT，默认关）：TCP 明文代理，
    用户名/密码都用 UUID，链接 socks5://UUID:UUID@地址:端口。
  - 没有 sshx、没有每日 05:00 全量重启；子进程保活拉起改为看门狗
    poll Status，错误退出（Status=2）主进程 os._exit(1) 靠平台拉起。
  - 下载对象从 sing-box/cloudflared/komari 二进制变成三个 .so，
    按架构拼文件名、缓存到 .npm/native/、SHA256 钉校验（见下）。
  - 配置口径、cf-node-hub 推送、直连链接格式、安静模式与子进程版一致。

.so 来源与校验：
  文件名 sbx-linux-<arch>.so / bot-linux-<arch>.so /
  komari-linux-<arch>.so（x86_64→amd64，aarch64→arm64，其余架构
  没有构建，直接报错）。获取顺序：LIB_DIR 里有就用本地的，其次脚本
  同目录 lib/，再其次 .npm/native/ 缓存，都没有才从 LIB_BASE_URL 下载。
  LIB_BASE_URL 默认指向本仓库 v0.1.0 Release，可用环境变量覆盖。
  SHA256 写死在下面 LIB_SHA256 里（v0.1.0 Release 的 SHA256SUMS 值，
  amd64/arm64 六个齐全）；本地文件、缓存、
  新下载都校验，不符的下载直接丢弃、缓存不符自动重下。
  FORCE_DOWNLOAD=1 只忽略 .npm/native/ 缓存强制重下，不影响 LIB_DIR /
  lib/ 的本地文件（本地优先是排障/离线部署的口子）。

配置（环境变量同名同义；布尔开关在配置段直接改光数字 1/0，
环境变量填了 1/0 时听环境变量的，没填才看代码，同子进程版）：
  TUIC_PORT      TUIC 端口，空/0 = 不开
  HY2_PORT       Hysteria2 端口，默认 25618，空/0 = 不开
  REALITY_PORT   VLESS Reality 端口，空/0 = 不开
  ANYTLS_PORT    AnyTLS 端口，空/0 = 不开（默认关）
  SOCKS_PORT     SOCKS5 端口（别名 SK5_PORT），空/0 = 不开（默认关）。
                 TCP 明文、用户名/密码均为 UUID；可与 HY2/TUIC 的
                 UDP 端口同号共用（平台须同时转发 TCP+UDP），
                 不能与 Reality/AnyTLS/Argo 的 TCP 端口重号
  PUSH_HUB       cf-node-hub 地址，默认 https://jd.dsb.loc.cc
  PUSH_TOKEN     面板 token，填了才推送（启动 + 每小时 + 域名变化时）
  PUSH_SOURCE    本机在面板里的名字，空 = 主机名清理后使用
  KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY
                 其一才跑探针，都填 TOKEN 优先
  KOMARI_TOKEN / KOMARI_AD_KEY
  ARGO_TEMP      1 = 临时隧道（随机 *.trycloudflare.com，每次重启变）
  ARGO_AUTH      固定隧道 token（和 ARGO_DOMAIN 都填 = 固定隧道，优先固定）
  ARGO_DOMAIN    固定隧道域名（后台指到 http://localhost:8001）
  ARGO_PORT      Argo 本地 VMess+WS 入站端口，默认 8001，只听 127.0.0.1
  CFIP           Argo 优选地址：默认 cookiebot.com，只套 Argo 链接的
                 地址处，sni/host 保持隧道域名；显式填空 = 不用优选
  UUID           不填自动生成并存 .npm/uuid.txt 持久化
  PORT           平台 HTTP 端口，默认 3000：/ 伪装页面（兼健康检查）、
                 /sub base64 订阅、/links 明文链接
  QUIET_MODE     1 = 安静模式（默认）：一行 [主循环] 状态（TTY 每分钟
                 原地刷新，非 TTY 只打一次，防管道写满卡死），致命错误
                 和校验警告始终打印；0 = 完整日志 + list.txt/sub.txt 落盘
  FORCE_DOWNLOAD 1 = 忽略 .npm/native/ 缓存、强制重新下载 .so（排障用）
  LIB_BASE_URL   .so 下载基址（默认 v0.1.0 Release）
  LIB_DIR        本地 .so 目录，填了优先用本地、不下载
                 （相对路径按脚本所在目录解析）

数据目录 .npm：uuid / Reality 密钥 / 证书 / config.json / argo.log /
native/ 三个 .so 缓存 / Komari 自动发现身份都在里面，尽量让它持久化，
清掉等于换新机器（Komari 会重复注册）。

注意 PaaS 限制：TUIC / HY2 / AnyTLS 是 UDP/TCP 直连入站，多数
Node/Python PaaS 不给入站端口，在那种平台上实际只能用 Argo；
VPS / 容器上则全协议可用。三个 .so 合计约 82MB，磁盘/流量要考虑。
"""
import base64
import ctypes
import hashlib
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

BASE_DIR = Path(__file__).resolve().parent
FP = BASE_DIR / ".npm"
FP.mkdir(parents=True, exist_ok=True)

env = os.environ

# 浏览器 UA：cf-node-hub 在 Cloudflare 后面，urllib 默认 UA 会被
# Browser Integrity Check 拦（error 1010），推送和下载都带这个
PUSH_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def _env_or(name, default):
    # 变量未设置才用默认；显式设为空字符串 = 用户主动关掉/留空
    return env[name] if name in env else default


def _clean_name(s):
    s = re.sub(r"[^A-Za-z0-9_.-]+", "-", s or "")
    s = re.sub(r"^[-.]+|[-.]+$", "", s)
    return s[:64]


class Cfg:
    TUIC_PORT = _env_or("TUIC_PORT", "")
    # Pterodactyl/Solare 注入 SERVER_PORT（分配的主端口）；没手动设 HY2_PORT
    # 时优先用它，否则默认端口没被平台转发，链接推上去也连不上
    HY2_PORT = _env_or("HY2_PORT", env.get("SERVER_PORT") or "25618")
    REALITY_PORT = _env_or("REALITY_PORT", "")
    ANYTLS_PORT = _env_or("ANYTLS_PORT", "")
    SOCKS_PORT = _env_or("SOCKS_PORT", env.get("SK5_PORT") or "")
    PUSH_HUB = env["PUSH_HUB"] if "PUSH_HUB" in env else "https://jd.dsb.loc.cc"
    PUSH_TOKEN = env.get("PUSH_TOKEN") or ""
    PUSH_SOURCE = env.get("PUSH_SOURCE") or ""  # 本机在面板里的名字，空 = 主机名清理
    KOMARI_SERVER = env.get("KOMARI_SERVER") or ""
    KOMARI_TOKEN = env.get("KOMARI_TOKEN") or ""
    KOMARI_AD_KEY = env.get("KOMARI_AD_KEY") or ""
    ARGO_TEMP = 0    # 1 = 开临时隧道，0 = 关
    ARGO_AUTH = env.get("ARGO_AUTH") or ""
    ARGO_DOMAIN = env.get("ARGO_DOMAIN") or ""
    ARGO_PORT = _env_or("ARGO_PORT", "8001")
    CFIP = env.get("CFIP", "cookiebot.com")  # 显式填空 = 不用优选，只套 Argo 链接地址
    UUID = env.get("UUID") or ""
    PORT = env.get("PORT") or 3000
    QUIET_MODE = 1   # 1 = 安静模式，0 = 日志模式
    FORCE_DOWNLOAD = 0  # 1 = 强制重新下载 .so，0 = 用缓存
    # 默认 v0.1.0 Release，环境变量可覆盖
    LIB_BASE_URL = env.get("LIB_BASE_URL") or "https://github.com/dxxb87/sbx-native-ours/releases/download/v0.1.0"
    LIB_DIR = env.get("LIB_DIR") or ""  # 本地 .so 目录，填了优先用本地不下载
    NAME = _clean_name(PUSH_SOURCE or socket.gethostname()) or "unknown"


cfg = Cfg

# 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for _k in ("ARGO_TEMP", "QUIET_MODE", "FORCE_DOWNLOAD"):
    if env.get(_k):
        setattr(Cfg, _k, 1 if env[_k] == "1" else 0)

# .so 的 SHA256 钉校验：v0.1.0 Release 的 SHA256SUMS 值，六个齐全
LIB_SHA256 = {
    "sbx-linux-amd64.so": "29bdf6bcf480dacc45378b18749ca5e2bb804956cffa5716683908ab2e3ac0f5",
    "bot-linux-amd64.so": "c94d7d7191968c9b6a099d4d1653033f210df18544f4747ab0f338a8c47d0f17",
    "komari-linux-amd64.so": "3d58a57ed18714b5480a7d187b7c8474174f3ff54563908f39b80a2cc3c14d84",
    "sbx-linux-arm64.so": "c31c3e49eb40ead2bb92d93255f3223f60a45c3b6bf549088e44ff74b2f5b3e2",
    "bot-linux-arm64.so": "0790e62e166e33bb931064dbce5ac0162d76ba632a821cd32141663690f13232",
    "komari-linux-arm64.so": "5987e9a1cf2724f57d3f27ff0dadedc21f9bded5212f6989748edf67603b5c01",
}

# --- 智能开关：填了才跑，不填不跑（同子进程版）---
PUSH_ON = bool(cfg.PUSH_TOKEN)
KOMARI_ON = False
KOMARI_MODE = ""  # "token" / "auto"
ARGO_ON = False
ARGO_MODE = ""  # "fixed" / "temp"
ARGO_FAILED = False  # 启用了但 bot.so 没拿到：状态行显示 AG✗，不生成 Argo 链接
KOMARI_FAILED = False  # 启用了但 komari.so 没拿到：状态行显示 KO✗


def _init_switches():
    global KOMARI_ON, KOMARI_MODE, ARGO_ON, ARGO_MODE
    if cfg.KOMARI_SERVER and cfg.KOMARI_TOKEN:
        KOMARI_ON, KOMARI_MODE = True, "token"
        if cfg.KOMARI_AD_KEY:
            warn("[Komari] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效")
    elif cfg.KOMARI_SERVER and cfg.KOMARI_AD_KEY:
        KOMARI_ON, KOMARI_MODE = True, "auto"
    elif cfg.KOMARI_SERVER or cfg.KOMARI_TOKEN or cfg.KOMARI_AD_KEY:
        warn("[Komari] KOMARI_SERVER 必填，且要再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一，没配全，跳过 Komari")
    if cfg.ARGO_AUTH and cfg.ARGO_DOMAIN:
        ARGO_ON, ARGO_MODE = True, "fixed"
    elif cfg.ARGO_AUTH or cfg.ARGO_DOMAIN:
        warn("[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效")
        if cfg.ARGO_TEMP:
            ARGO_ON, ARGO_MODE = True, "temp"
    elif cfg.ARGO_TEMP:
        ARGO_ON, ARGO_MODE = True, "temp"


UUID = ""
PRIVATE_KEY = ""
PUBLIC_KEY = ""
CUR_IP = ""
ISP = "0.0"
ARGO_HOST = cfg.ARGO_DOMAIN if (cfg.ARGO_AUTH and cfg.ARGO_DOMAIN) else ""
LINKS = []
LAST_PUSH_AT = ""  # 最近一次推送成功时刻 HH:MM，状态行用
stopping = False
_state_lock = threading.RLock()  # 必须可重入：持锁时调用 build_links() 内部也要拿锁

# native 库状态：LIBS 保活 CDLL 对象（防 GC 卸载），FNS 是绑定好的导出函数
LIBS = {}
FNS = {}
SB_STARTED = False
BOT_READY = False     # bot.so 已拿到并加载（决定 VMess 入站进不进配置）
BOT_STARTED = False
KOMARI_READY = False
KOMARI_STARTED = False
STARTED_AT = time.monotonic()
_LIB_PATHS = {}  # name -> 已获取并校验通过的 .so 路径
_VERIFIED = set()  # (path, size, mtime_ns) 已校验，避免重复算 SHA256


def ts():
    return time.strftime("%H:%M:%S")


def log(*args):
    if cfg.QUIET_MODE:
        return
    print("\x1b[1;32m" + ts(), *args, "\x1b[0m", flush=True)


def warn(*args):
    if cfg.QUIET_MODE:
        return
    print("\x1b[1;33m" + ts(), "[!]", *args, "\x1b[0m", flush=True)


def notice(*args):
    # 安静模式也打：hash 跳过校验、导出缺失这类不能被安静模式吞掉
    print("\x1b[1;33m[!]", *args, "\x1b[0m", file=sys.stderr, flush=True)


def err(*args):
    print("\x1b[1;31m", *args, "\x1b[0m", file=sys.stderr, flush=True)


def _platform_restart_delay():
    # Pterodactyl 在进程启动 60 秒内崩溃会放弃自动重启。瞬时故障（网络/下载）
    # 若立刻退出，服务器就一直停着；等满 65 秒再退，平台才会正常拉起。
    if "SERVER_PORT" not in env:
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


# ---------------- 端口校验 ----------------
def port_enabled(name, val):
    """空/0 = 未启用返回 None；启用返回 int；非法直接致命退出（同子进程版）。"""
    v = str(val).strip()
    if v == "" or v == "0":
        return None
    if not v.isdigit():
        fatal(f"[配置] {name}={val} 不是数字，无法启动")
    p = int(v)
    if p < 1 or p > 65535:
        fatal(f"[配置] {name}={val} 超出 1-65535，无法启动")
    return p


PORTS = {}  # name -> int 或 None，validate_ports() 填充
# (变量名, 传输层)：UDP 与 TCP 可同号共用（如 HY2 与 SOCKS5 共用
# 平台分配端口），同传输层重号才冲突
DIRECT_PORT_NAMES = (("TUIC_PORT", "udp"), ("HY2_PORT", "udp"),
                     ("REALITY_PORT", "tcp"), ("ANYTLS_PORT", "tcp"),
                     ("SOCKS_PORT", "tcp"))


def validate_ports():
    seen = {}
    for name, proto in DIRECT_PORT_NAMES:
        p = port_enabled(name, getattr(cfg, name))
        PORTS[name] = p
        if p is not None:
            if (proto, p) in seen:
                fatal(f"[配置] {proto.upper()} 端口 {p} 被 {seen[(proto, p)]} "
                      f"和 {name} 重复启用，无法启动")
            seen[(proto, p)] = name
    PORTS["ARGO_PORT"] = None
    if ARGO_ON:
        p = port_enabled("ARGO_PORT", cfg.ARGO_PORT)
        if p is None:
            fatal("[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动")
        if ("tcp", p) in seen:
            fatal(f"[配置] TCP 端口 {p} 被 {seen[('tcp', p)]} 和 ARGO_PORT "
                  f"重复启用，无法启动")
        PORTS["ARGO_PORT"] = p
    if not direct_ports_on() and not ARGO_ON:
        fatal("[配置] 没有启用任何端口（直连全为空且 Argo 没开），无法启动")


def direct_ports_on():
    return any(PORTS.get(n) for n, _ in DIRECT_PORT_NAMES)


def http_port():
    try:
        p = int(str(cfg.PORT).strip())
        return p if 1 <= p <= 65535 else 3000
    except Exception:
        return 3000


# ---------------- 下载 / HTTP 小工具 ----------------
def _open(url, timeout=120, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    # urllib 默认 ProxyHandler 会读环境变量里的 http(s)_proxy，和系统行为一致
    opener = urllib.request.build_opener()
    return opener.open(req, timeout=timeout)


def fetch_text(url, timeout=3):
    with _open(url, timeout=timeout, headers={"User-Agent": PUSH_UA}) as res:
        if getattr(res, "status", 200) != 200:
            raise RuntimeError("HTTP " + str(res.status))
        return res.read().decode("utf-8", errors="replace")


def post_json(url, token, obj):
    body = json.dumps(obj).encode("utf-8")
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "User-Agent": PUSH_UA,
    }
    with _open(url, timeout=20, data=body, headers=headers) as res:
        data = res.read().decode("utf-8", errors="replace")
        status = getattr(res, "status", 200)
        if not (200 <= status < 300):
            raise RuntimeError(f"HTTP {status}: {data[:120]}")
        return data


# ---------------- .so 获取：本地 > 缓存 > 下载，SHA256 钉校验 ----------------
def _lib_arch():
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "amd64"
    if m in ("aarch64", "arm64"):
        return "arm64"
    return None


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def _hash_expected(filename):
    """返回写死的期望 hash；占位符/空字符串返回 None = 跳过校验。"""
    want = (LIB_SHA256.get(filename) or "").strip().lower()
    if not want or want.startswith("__"):
        return None
    return want


def _verify_lib(path, filename):
    """校验通过或跳过校验返回 True；hash 不符返回 False。"""
    want = _hash_expected(filename)
    if want is None:
        notice(f"[校验] {filename} 的 SHA256 还是占位/未填，跳过校验"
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
    dirs.append(BASE_DIR / "lib")
    return dirs


def acquire_lib(name):
    if name in _LIB_PATHS:
        return _LIB_PATHS[name]
    path = _acquire_lib(name)
    _LIB_PATHS[name] = path
    return path


def _acquire_lib(name):
    """拿到 name（sbx/bot/komari）的 .so 路径。失败抛 RuntimeError，
    调用方决定致命（sbx）还是跳过该组件（bot/komari，同子进程版口径）。"""
    arch = _lib_arch()
    if arch is None:
        raise RuntimeError(f"架构 {platform.machine()} 没有 .so 构建（只有 amd64/arm64）")
    filename = f"{name}-linux-{arch}.so"

    # 1) 本地优先：LIB_DIR、脚本同目录 lib/。带架构名的优先，其次裸名
    #    sbx.so 形态（POC 的 dist/ 就是裸名，方便 LIB_DIR 直接指过去）
    for d in _local_lib_dirs():
        for cand in (d / filename, d / f"{name}.so"):
            if cand.is_file() and cand.stat().st_size > 0:
                if not _verify_lib(cand, filename):
                    raise RuntimeError(f"本地 {cand} SHA256 校验不符")
                log(f"[本地库] {name} 用本地文件 {cand}")
                return cand

    # 2) .npm/native/ 缓存
    cache_dir = FP / "native"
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

    # 3) 下载到临时文件，校验通过才改名进缓存（半截文件不进缓存）
    url = cfg.LIB_BASE_URL.rstrip("/") + "/" + filename
    tmp = cache_dir / f".{filename}.tmp-{os.getpid()}"
    log(f"[下载] {url}")
    last_err = None
    for attempt in range(1, 4):
        try:
            with _open(url, timeout=300, headers={"User-Agent": PUSH_UA}) as res:
                if getattr(res, "status", 200) != 200:
                    raise RuntimeError(f"HTTP {res.status} {url}")
                with open(tmp, "wb") as out:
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


# native 接口（完整版 .so）：payload 都是 JSON 字符串，返回 int，0 = 成功
#   sbx.so:    StartSingBox({config, workingDir}) 非阻塞 / StopSingBox()
#              GenerateTLSKeyPair({certPath, keyPath, serverName})
#              GenerateRealityKeyPair({keyPath}) 写 "PrivateKey:/PublicKey:" 两行
#   bot.so:    StartCloudflared({args}) / StopCloudflared()
#              CloudflaredStatus() 0 运行/1 干净停/2 错误退出/3 未启动
#   komari.so: StartKomari({args}) / KomariStatus()（同编码）；无 Stop
# 注意 StartSingBox 的 config 是配置文件路径（POC 版即如此），不是内联 JSON
_LIB_EXPORTS = {
    "sbx": (("StartSingBox", [ctypes.c_char_p]), ("StopSingBox", []),
            ("GenerateTLSKeyPair", [ctypes.c_char_p]),
            ("GenerateRealityKeyPair", [ctypes.c_char_p])),
    "bot": (("StartCloudflared", [ctypes.c_char_p]), ("StopCloudflared", []),
            ("CloudflaredStatus", [])),
    "komari": (("StartKomari", [ctypes.c_char_p]), ("KomariStatus", [])),
}


def prefetch_libs(names):
    """三个 .so 并行下载/校验，首次启动不用串行等；错误留给各自降级逻辑。"""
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
    """acquire + ctypes 加载 + 绑定导出。缺失导出明确报错并降级：
    Start 缺失直接抛错（没法跑）；Status 缺失看门狗跳过该组件；
    Generate 缺失在真正要用时致命报错；Stop 缺失信号退出时跳过。
    （POC 版 .so 没有 Status/Generate 导出，就是走这条降级路径。）"""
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
        notice(f"[{name}] {path.name} 缺少导出 {', '.join(missing)}"
               f"（POC 版 .so 没有 Status/Generate，完整版才有）；"
               f"相关功能降级或在用到时报错")
    start_fn = _LIB_EXPORTS[name][0][0]
    if start_fn in missing:
        raise RuntimeError(f"{path.name} 缺少 {start_fn} 导出，无法启动 {name}")
    log(f"[{name}] 已加载 {path}")
    return lib


def _call_json(fn_name, payload):
    return FNS[fn_name](json.dumps(payload).encode("utf-8"))


# ---------------- 身份：UUID / Reality 密钥 / 证书（只生成一次）----------------
def load_uuid():
    global UUID
    if cfg.UUID:
        UUID = cfg.UUID
        return
    f = FP / "uuid.txt"
    try:
        UUID = f.read_text(encoding="utf-8").strip()
    except OSError:
        UUID = ""
    try:
        UUID = str(uuid_lib.UUID(UUID)) if UUID else ""
    except (ValueError, AttributeError):
        warn("[UUID] uuid.txt 内容无效，重新生成")
        UUID = ""
    if UUID:
        warn(f"[UUID] 复用固定 UUID: {UUID}")
    else:
        UUID = str(uuid_lib.uuid4())
        f.write_text(UUID, encoding="utf-8")
        _chmod600(f)
        log(f"[UUID] 首次生成并永久保存: {UUID}")


def load_reality_key():
    global PRIVATE_KEY, PUBLIC_KEY
    f = FP / "key.txt"
    if f.is_file() and f.stat().st_size > 0:
        warn("[密钥] 检测到已有 Reality 密钥，复用...")
        text = f.read_text(encoding="utf-8", errors="replace")
    else:
        if "GenerateRealityKeyPair" not in FNS:
            fatal("[密钥] sbx.so 缺少导出 GenerateRealityKeyPair（POC 版不支持），"
                  "无法生成 Reality 密钥；请换完整版 .so，"
                  "或预先把 key.txt（PrivateKey:/PublicKey: 两行）放进 .npm")
        log("[密钥] 首次生成 Reality 密钥对（sbx.so GenerateRealityKeyPair）...")
        rc = _call_json("GenerateRealityKeyPair", {"keyPath": str(f)})
        if rc not in (0, 10) or not f.is_file():
            fatal(f"[密钥] Reality 密钥生成失败（GenerateRealityKeyPair 返回 {rc}）")
        _chmod600(f)
        text = f.read_text(encoding="utf-8", errors="replace")
        log("[密钥] 密钥已保存，重启后保持不变")
    m_priv = re.search(r"PrivateKey:\s*(\S+)", text)
    m_pub = re.search(r"PublicKey:\s*(\S+)", text)
    PRIVATE_KEY = m_priv.group(1) if m_priv else ""
    PUBLIC_KEY = m_pub.group(1) if m_pub else ""
    if not PRIVATE_KEY or not PUBLIC_KEY:
        fatal("[密钥] Reality 密钥读取失败（key.txt 损坏？），无法启动")


def ensure_cert():
    """自签证书只生成一次：调 sbx.so GenerateTLSKeyPair 现生成，
    不 exec openssl/sing-box，绝不用写死的共享私钥。"""
    cert = FP / "cert.pem"
    key = FP / "private.key"
    if cert.is_file() and cert.stat().st_size > 0 and key.is_file() and key.stat().st_size > 0:
        warn("[证书] 检测到已有证书，复用...")
        _chmod600(key)
        return
    if "GenerateTLSKeyPair" not in FNS:
        fatal("[证书] sbx.so 缺少导出 GenerateTLSKeyPair（POC 版不支持），"
              "无法生成自签证书；请换完整版 .so，"
              "或预先把 cert.pem/private.key 放进 .npm")
    log("[证书] 首次生成自签证书（sbx.so GenerateTLSKeyPair）...")
    # serverName 与子进程版一致（bing.com）；链接 sni 写 www.bing.com 靠 insecure 跳过校验
    rc = _call_json("GenerateTLSKeyPair",
                    {"certPath": str(cert), "keyPath": str(key),
                     "serverName": "bing.com"})
    if rc not in (0, 10) or not cert.is_file() or not key.is_file() \
            or cert.stat().st_size == 0 or key.stat().st_size == 0:
        fatal(f"[证书] 证书生成失败（GenerateTLSKeyPair 返回 {rc}）")
    _chmod600(key)
    log("[证书] 证书已保存，重启后保持不变")


# ---------------- 公网 IP / ISP（同子进程版）----------------
def _valid_ip(text, version):
    try:
        return ipaddress.ip_address(text).version == version
    except ValueError:
        return False


def get_public_ip():
    """IPv4 优先，拿不到退 IPv6（纯 AAAA 探测站，没 v6 必然拿不到）。"""
    for u in ("https://ipv4.ip.sb", "https://api.ipify.org", "https://ipv4.icanhazip.com"):
        try:
            ip = re.sub(r"\s+", "", fetch_text(u, 3))
            if ip and _valid_ip(ip, 4):
                return ip
        except Exception:
            pass
    for u in ("https://api6.ipify.org", "https://ipv6.ip.sb", "https://v6.ident.me"):
        try:
            ip = re.sub(r"\s+", "", fetch_text(u, 3))
            if ip and _valid_ip(ip, 6):
                return ip
        except Exception:
            pass
    return ""


def fetch_ip_isp():
    """IP 与 ISP 并行取，启动/每小时巡检少等一轮超时。"""
    out = {}

    def _ip():
        out["ip"] = get_public_ip()

    def _isp():
        out["isp"] = fetch_isp()

    threads = [threading.Thread(target=_ip, daemon=True),
               threading.Thread(target=_isp, daemon=True)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)
    return out.get("ip", ""), out.get("isp", "0.0")


def fetch_isp():
    try:
        j = json.loads(fetch_text("https://speed.cloudflare.com/meta", 3))
        isp = f"{j.get('country', '')}-{j.get('colo') or j.get('asn', '')}"
        return isp if isp not in ("", "-", "0.0-") else "0.0"
    except Exception:
        return "0.0"


# ---------------- sing-box 配置 ----------------
def build_config():
    inbounds = []
    if PORTS.get("TUIC_PORT"):
        inbounds.append({
            "type": "tuic",
            "listen": "::",
            "listen_port": PORTS["TUIC_PORT"],
            "users": [{"uuid": UUID, "password": UUID}],
            "congestion_control": "bbr",
            "tls": {"enabled": True, "alpn": ["h3"],
                    "certificate_path": str(FP / "cert.pem"),
                    "key_path": str(FP / "private.key")},
        })
    if PORTS.get("HY2_PORT"):
        inbounds.append({
            "type": "hysteria2",
            "listen": "::",
            "listen_port": PORTS["HY2_PORT"],
            "users": [{"password": UUID}],
            "masquerade": "https://bing.com",
            "tls": {"enabled": True, "alpn": ["h3"],
                    "certificate_path": str(FP / "cert.pem"),
                    "key_path": str(FP / "private.key")},
        })
    if PORTS.get("REALITY_PORT"):
        inbounds.append({
            "type": "vless",
            "listen": "::",
            "listen_port": PORTS["REALITY_PORT"],
            "users": [{"uuid": UUID, "flow": "xtls-rprx-vision"}],
            "tls": {
                "enabled": True,
                "server_name": "www.nazhumi.com",
                "reality": {
                    "enabled": True,
                    "handshake": {"server": "www.nazhumi.com", "server_port": 443},
                    "private_key": PRIVATE_KEY,
                    "short_id": [""],
                },
            },
        })
    if PORTS.get("ANYTLS_PORT"):
        inbounds.append({
            "type": "anytls",
            "listen": "::",
            "listen_port": PORTS["ANYTLS_PORT"],
            "users": [{"password": UUID}],
            "tls": {"enabled": True,
                    "certificate_path": str(FP / "cert.pem"),
                    "key_path": str(FP / "private.key")},
        })
    if PORTS.get("SOCKS_PORT"):
        # SOCKS5：TCP 明文代理，用户名/密码都用 UUID，绝不开无认证。
        # 凭据与目标地址链路上可见，适合原生支持 SOCKS 的应用，
        # 不适合当主力抗封锁节点
        inbounds.append({
            "type": "socks",
            "listen": "::",
            "listen_port": PORTS["SOCKS_PORT"],
            "users": [{"username": UUID, "password": UUID}],
        })
    if ARGO_ON and BOT_READY:
        # Argo 的 VMess+WS 入站：只听本机，TLS 在 CF 边缘终结，本地不配证书。
        # bot.so 没拿到时不放这个入站（没隧道听了也白听，链接也不生成）
        inbounds.append({
            "type": "vmess",
            "listen": "127.0.0.1",
            "listen_port": PORTS["ARGO_PORT"],
            "users": [{"uuid": UUID, "alterId": 0}],
            "transport": {"type": "ws", "path": "/vmess-argo",
                          "max_early_data": 2560,
                          "early_data_header_name": "Sec-WebSocket-Protocol"},
        })
    # log 关掉：sing-box 在进程内打日志会冲掉安静模式的一行状态；
    # 启动失败靠 StartSingBox 返回码 + 包装层 stderr
    return {"log": {"disabled": True}, "inbounds": inbounds,
            "outbounds": [{"type": "direct"}]}


def write_config():
    p = FP / "config.json"
    tmp = FP / f".config.json.tmp-{os.getpid()}"
    tmp.write_text(json.dumps(build_config(), indent=2), encoding="utf-8")
    _chmod600(tmp)
    os.replace(tmp, p)
    return p


# ---------------- 链接（直连格式同子进程版；Argo 换 VMess）----------------
def build_links():
    with _state_lock:
        cur_ip, isp, argo_host = CUR_IP, ISP, ARGO_HOST
    links = []
    host = f"[{cur_ip}]" if ":" in cur_ip else cur_ip
    if PORTS.get("TUIC_PORT") and cur_ip:
        links.append(f"tuic://{UUID}:{UUID}@{host}:{PORTS['TUIC_PORT']}"
                     f"?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TUIC-{isp}")
    if PORTS.get("HY2_PORT") and cur_ip:
        links.append(f"hysteria2://{UUID}@{host}:{PORTS['HY2_PORT']}/"
                     f"?sni=www.bing.com&insecure=1#Hysteria2-{isp}")
    if PORTS.get("REALITY_PORT") and cur_ip:
        links.append(f"vless://{UUID}@{host}:{PORTS['REALITY_PORT']}?encryption=none"
                     f"&flow=xtls-rprx-vision&security=reality&sni=www.nazhumi.com"
                     f"&fp=firefox&pbk={PUBLIC_KEY}&type=tcp#Reality-{isp}")
    if PORTS.get("ANYTLS_PORT") and cur_ip:
        # AnyTLS 分享格式按 sing-box 客户端惯例拼：anytls://密码@地址:端口?参数#名字。
        # 不确定处：跳过证书校验的参数名各客户端不一（insecure / allowInsecure），
        # 这里用 insecure=1，实测某客户端不认时改这里
        links.append(f"anytls://{UUID}@{host}:{PORTS['ANYTLS_PORT']}"
                     f"?security=tls&sni=www.bing.com&insecure=1#AnyTLS-{isp}")
    if PORTS.get("SOCKS_PORT") and cur_ip:
        links.append(f"socks5://{UUID}:{UUID}@{host}:{PORTS['SOCKS_PORT']}"
                     f"#SOCKS5-{isp}")
    if ARGO_ON and BOT_STARTED and argo_host:
        # path 不带 ?ed=2560（那是 Xray 的玩法）：sing-box 服务端按全路径
        # 精确匹配，带查询串会 bad path 404；早数据走 Sec-WebSocket-Protocol 头
        vmess = {
            "v": 2,
            "ps": f"Argo-{isp}",
            "add": cfg.CFIP or argo_host,  # CFIP 只套地址，sni/host 保持隧道域名
            "port": 443,
            "id": UUID,
            "aid": 0,
            "scy": "auto",
            "net": "ws",
            "type": "none",
            "host": argo_host,
            "path": "/vmess-argo",
            "tls": "tls",
            "sni": argo_host,
            "fp": "firefox",
        }
        links.append("vmess://" + base64.b64encode(
            json.dumps(vmess, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).decode("ascii"))
    return links


def refresh_links():
    """重拼链接进内存并落盘 list.txt/sub.txt（0600，安静模式也生成）。"""
    global LINKS
    with _state_lock:
        LINKS = build_links()
        links = list(LINKS)
    if links:
        text = "".join(l + "\n" for l in links)
        (FP / "list.txt").write_text(text, encoding="utf-8")
        _chmod600(FP / "list.txt")
        (FP / "sub.txt").write_text(
            base64.b64encode(text.encode("utf-8")).decode("ascii"), encoding="utf-8")
        _chmod600(FP / "sub.txt")
    return links


# ---------------- 推送到 cf-node-hub（全量快照）----------------
def push_links(why=""):
    global LAST_PUSH_AT
    if not PUSH_ON or not cfg.PUSH_HUB:
        return
    with _state_lock:
        links = list(LINKS)
    if not links:
        warn("[推送] 暂无链接，跳过推送（避免覆盖 hub 上上一份可用链接）")
        return
    last = ""
    for i in range(1, 4):
        try:
            resp = post_json(cfg.PUSH_HUB + "/push", cfg.PUSH_TOKEN,
                             {"source": cfg.NAME, "links": links})
            if '"ok":true' in resp.replace(" ", ""):
                with _state_lock:
                    LAST_PUSH_AT = time.strftime("%H:%M")
                log(f"[推送] 已推送 [{cfg.NAME}] 节点到 cf-node-hub"
                    + (f"（{why}）" if why else ""))
                return
            last = resp
        except Exception as e:
            last = str(e)
        warn(f"[推送] 第 {i} 次失败: {last or '无响应'}")
        if i < 3:
            time.sleep(3)
    warn("[推送] 推送失败（已重试 3 次），不影响代理运行，下个周期再试")


# ---------------- Argo 隧道（bot.so）----------------
# 真临时域名是多单词连字符形式；排除 api.trycloudflare.com（建隧道 API 地址，
# 踩过假域名坑：抓到它会推出一条 sni=api.trycloudflare.com 的死链接）
ARGO_HOST_RE = r"https://((?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com)"


def start_cloudflared():
    global BOT_STARTED, ARGO_FAILED
    if ARGO_MODE == "fixed":
        args = ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
                "--protocol", "http2", "run", "--token", cfg.ARGO_AUTH]
        # 注意：args 里有 token，绝不把 args 打进日志，只打域名
        rc = _call_json("StartCloudflared", {"args": args})
        if rc != 0:
            err(f"[Argo] StartCloudflared 返回 {rc}，固定隧道启动失败，跳过 Argo（不影响直连节点）")
            ARGO_FAILED = True
            if not direct_ports_on():
                fatal("[Argo] 隧道启动失败且没有直连端口，没有可用入口，无法启动")
            return
        BOT_STARTED = True
        log(f"[Argo] 固定隧道已启动，域名: {cfg.ARGO_DOMAIN}")
        return
    # 临时隧道：先清空旧日志，防抓到上次运行的死域名先推一轮
    try:
        (FP / "argo.log").write_bytes(b"")
    except OSError:
        pass
    args = ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
            "--protocol", "http2",
            "--logfile", str(FP / "argo.log"), "--loglevel", "info",
            "--url", f"http://localhost:{PORTS['ARGO_PORT']}"]
    rc = _call_json("StartCloudflared", {"args": args})
    if rc != 0:
        err(f"[Argo] StartCloudflared 返回 {rc}，临时隧道启动失败，跳过 Argo（不影响直连节点）")
        ARGO_FAILED = True
        if not direct_ports_on():
            fatal("[Argo] 隧道启动失败且没有直连端口，没有可用入口，无法启动")
        return
    BOT_STARTED = True
    log("[Argo] 临时隧道已启动，等域名（轮询 .npm/argo.log）")
    threading.Thread(target=_argo_log_loop, daemon=True).start()


def _argo_log_loop():
    """轮询 argo.log 抓临时域名；抓到/变化就重拼链接 + 推送。
    安静模式也要这份日志（抓域名靠它），所以 --logfile 始终带。"""
    global ARGO_HOST
    while not stopping:
        time.sleep(2)
        try:
            data = (FP / "argo.log").read_bytes()[-65536:].decode("utf-8", errors="replace")
        except OSError:
            continue
        hosts = re.findall(ARGO_HOST_RE, data)
        if not hosts:
            continue
        host = hosts[-1]  # 日志只追加，取最后一个 = 最新域名
        with _state_lock:
            changed = host != ARGO_HOST
            if changed:
                ARGO_HOST = host
        if changed:
            notice(f"[Argo] 临时隧道域名: {host}")
            refresh_links()
            threading.Thread(target=push_links, args=("临时域名就绪",),
                             daemon=True).start()


# ---------------- Komari 探针（komari.so，无 Stop）----------------
def _komari_token():
    """自动发现改由主进程完成：注册一次，token 存 .npm/auto-discovery.json
    并长期复用；之后 agent 用 -t token 启动。
    原因：agent 自己做自动发现时会把身份文件写到“可执行文件同目录”，它以
    .so 嵌在 Python 主进程里时那是 python 二进制所在目录，Pterodactyl 等
    容器里只读，agent 随即退出并带走整个主进程（面板判崩、重启循环）。
    进程模型不变：三个原生库仍全部在主进程内运行。"""
    if cfg.KOMARI_TOKEN:
        return cfg.KOMARI_TOKEN
    f = FP / "auto-discovery.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        token = data.get("token") or (data.get("data") or {}).get("token") or ""
        if token:
            return token
    except (OSError, ValueError, AttributeError):
        pass
    suffix = _clean_name(cfg.NAME + "-" + (
        env.get("SERVER_UUID", "")[:8] or socket.gethostname())) or cfg.NAME
    url = (cfg.KOMARI_SERVER.rstrip("/") + "/api/clients/register?name=" +
           urllib.parse.quote(suffix))
    last_err = None
    for attempt in range(1, 4):
        try:
            resp = post_json(url, cfg.KOMARI_AD_KEY, {})
            data = json.loads(resp)
            inner = data.get("data") if isinstance(data, dict) else None
            if not isinstance(inner, dict):
                inner = data if isinstance(data, dict) else {}
            token = inner.get("token") or ""
            if not token:
                raise RuntimeError(f"注册响应里没有 token: {resp[:120]}")
            tmp = FP / f".auto-discovery.json.tmp-{os.getpid()}"
            tmp.write_text(json.dumps(
                {"uuid": inner.get("uuid", ""), "token": token}),
                encoding="utf-8")
            _chmod600(tmp)
            os.replace(tmp, f)
            notice("[Komari] 自动发现注册完成，身份已保存到 "
                   ".npm/auto-discovery.json（重启复用，不再重复建节点）")
            return token
        except Exception as e:
            last_err = e
            if attempt < 3:
                time.sleep(attempt * 3)
    raise RuntimeError(f"自动发现注册失败（已重试 3 次）: {last_err}")


def start_komari():
    global KOMARI_STARTED, KOMARI_FAILED
    try:
        token = _komari_token()
    except Exception as e:
        # 监控注册失败不该带走节点：跳过 Komari，core/Argo 照常运行
        err(f"[Komari] {e}；跳过 Komari，不影响节点运行")
        KOMARI_FAILED = True
        return
    args = ["-e", cfg.KOMARI_SERVER,
            "--disable-auto-update",  # 必须：自动更新会 os.Exit(42) 带走主进程
            "--disable-web-ssh",      # Web SSH 会 spawn shell 子进程，破单进程
            "-t", token]              # 始终 token 模式，见 _komari_token
    # args 里有 token，不打日志
    rc = _call_json("StartKomari", {"args": args})
    if rc != 0:
        err(f"[Komari] StartKomari 返回 {rc}，启动失败，跳过 Komari（不影响节点运行）")
        KOMARI_FAILED = True
        return
    KOMARI_STARTED = True
    log(f"[Komari] 已启动（{'TOKEN' if cfg.KOMARI_TOKEN else '自动发现转 TOKEN'} 模式）")


# ---------------- 看门狗 ----------------
def _watchdog_once():
    """查一轮 Status，返回错误退出的组件名，没有返回 None。
    只查跑了的、且 .so 有 Status 导出的（POC 版没有，跳过并已在加载时报错）。
    Status 编码：0 运行 / 1 干净停 / 2 错误退出 / 3 未启动。
    只对 2 动作（规格）；1 是我们自己 Stop 后的状态，正常运行中不该出现。"""
    if stopping:
        return None
    checks = []
    if BOT_STARTED and "CloudflaredStatus" in FNS:
        checks.append(("cloudflared", FNS["CloudflaredStatus"]))
    if KOMARI_STARTED and "KomariStatus" in FNS:
        checks.append(("komari", FNS["KomariStatus"]))
    for name, fn in checks:
        try:
            status = fn()
        except Exception as e:
            err(f"[看门狗] {name} Status 调用出错: {e}")
            continue
        if status == 2:
            return name
    return None


def _watchdog_loop():
    while not stopping:
        time.sleep(5)
        bad = _watchdog_once()
        if bad:
            err(f"[看门狗] {bad} 错误退出（Status=2），主进程以码 1 退出，靠平台拉起")
            _platform_restart_delay()
            os._exit(1)


# 伪装页面：根路径/未知路径返回这个静态页（纯内嵌，无外部资源）
FAKE_PAGE_HTML = '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>小工具箱 · 在线工具与状态</title>\n<style>\nbody{margin:0;font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:#f6f7f9;color:#222}\n.wrap{max-width:760px;margin:0 auto;padding:48px 20px}\nh1{font-size:28px;margin:0 0 8px}\n.sub{color:#666;margin:0 0 32px}\n.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:16px}\n.card h2{font-size:17px;margin:0 0 6px}\n.card p{margin:0;color:#555;line-height:1.6}\n.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22c55e;margin-right:8px}\na{color:#2563eb;text-decoration:none}\na:hover{text-decoration:underline}\n.links a{margin-right:18px}\nfooter{color:#999;font-size:13px;margin-top:36px;text-align:center}\n</style>\n</head>\n<body>\n<div class="wrap">\n<h1>小工具箱</h1>\n<p class="sub">一些日常在线小工具，打开就能用，不用注册。</p>\n<div class="card"><h2><span class="dot"></span>服务状态</h2><p>全部服务运行正常，最近一次巡检无异常。</p></div>\n<div class="card"><h2>常用工具</h2><p class="links"><a href="#">时间戳转换</a><a href="#">JSON 格式化</a><a href="#">文本对比</a><a href="#">二维码生成</a></p></div>\n<div class="card"><h2>关于</h2><p>个人维护的小站，工具都在浏览器本地运行，不收集任何数据。有问题欢迎留言反馈。</p></div>\n<footer>© 2026 小工具箱 · 由一台小服务器默默运行</footer>\n</div>\n</body>\n</html>\n'


# ---------------- HTTP 小服务（PaaS 健康检查 + 本地订阅）----------------
def start_http():
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):  # noqa: N802
            self._handle(head_only=True)

        def do_GET(self):  # noqa: N802
            self._handle(head_only=False)

        def _handle(self, head_only=False):
            with _state_lock:
                links = list(LINKS)
            path = self.path.split("?", 1)[0]
            if path in ("/healthz", "/ping"):
                body = b"ok"
                ctype = "text/plain; charset=utf-8"
            elif path == "/sub":
                body = base64.b64encode("\n".join(links).encode("utf-8"))
                ctype = "text/plain; charset=utf-8"
            elif path == "/links":
                body = "\n".join(links).encode("utf-8")
                ctype = "text/plain; charset=utf-8"
            else:
                body = FAKE_PAGE_HTML.encode("utf-8")
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    # /sub /links 含节点凭据：默认只绑本机；平台明确给了 PORT（健康检查）
    # 或 HTTP_PUBLIC=1 时才对外。Solare 上不要把 PORT 设成分配端口。
    public = bool(env.get("PORT")) or env.get("HTTP_PUBLIC") == "1"
    if public and http_port() in (PORTS.get("REALITY_PORT"),
                                   PORTS.get("ANYTLS_PORT"),
                                   PORTS.get("SOCKS_PORT"),
                                   PORTS.get("ARGO_PORT")):
        warn("[http] PORT 与节点 TCP 端口冲突，跳过 HTTP 服务（不影响节点）")
        return None
    host = "0.0.0.0" if public else "127.0.0.1"
    try:
        srv = ThreadingHTTPServer((host, http_port()), Handler)
    except Exception as e:
        warn("[http] 监听失败:", e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"[http] 健康检查/订阅服务监听 {host}:{http_port()}（/sub /links）")
    return srv


# ---------------- 每小时：重查 IP + 推送 ----------------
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
            warn("[IP] 本小时取 IP 失败，沿用旧链接推送（保活心跳）")
        push_links("每小时")


def status_line():
    parts = ["SB✓" if SB_STARTED else "SB✗"]
    if ARGO_ON:
        parts.append("AG✓" if BOT_STARTED else "AG✗")
    if KOMARI_ON:
        parts.append("KO✓" if KOMARI_STARTED else "KO✗")
    body = f"[主循环] {' '.join(parts)}"
    if PUSH_ON:
        with _state_lock:
            last = LAST_PUSH_AT
        body += f" · 已推送 {last}" if last else " · 尚未推送成功"
        body += " · 每小时推送一次"
    return f"\x1b[1;32m{body}\x1b[0m"


# ---------------- 主流程 ----------------
def main():
    global CUR_IP, ISP, ARGO_FAILED, KOMARI_FAILED
    global SB_STARTED, BOT_READY, KOMARI_READY
    _init_switches()
    validate_ports()
    log(f"[启动] 机器名={cfg.NAME} 推送={'开' if PUSH_ON else '关'} "
        f"Komari={'开' if KOMARI_ON else '关'} "
        f"Argo={'开(' + ARGO_MODE + ')' if ARGO_ON else '关'}")
    start_http()  # 先占住平台端口，健康检查别超时

    load_uuid()

    ip, isp = fetch_ip_isp()
    if not ip and direct_ports_on():
        # 直连端口开着却没 IP：链接全是死的，直接报错退出（同子进程版）
        fatal("[IP] 取不到公网 IP（IPv4、IPv6 都失败），请检查网络后再运行")
    if not ip:
        warn("[IP] 取不到公网 IP，Argo-only 继续运行（直连链接不生成）")
    else:
        log(f"[IP] 当前公网 {'IPv6' if ':' in ip else 'IPv4'}: {ip}")
    with _state_lock:
        CUR_IP = ip
        ISP = isp

    # --- 三个 .so 并行下载/校验；sbx 是核心，拿不到直接致命 ---
    needed = ["sbx"]
    if ARGO_ON:
        needed.append("bot")
    if KOMARI_ON:
        needed.append("komari")
    lib_errors = prefetch_libs(needed)
    if "sbx" in lib_errors:
        fatal(f"[sbx] {lib_errors['sbx']}，无法启动")
    try:
        load_lib("sbx")
    except Exception as e:
        fatal(f"[sbx] {e}，无法启动")

    # --- 证书/Reality 密钥：只在对应入站启用时才需要生成 ---
    if PORTS.get("TUIC_PORT") or PORTS.get("HY2_PORT") or PORTS.get("ANYTLS_PORT"):
        ensure_cert()
    if PORTS.get("REALITY_PORT"):
        load_reality_key()

    # --- bot.so / komari.so：拿不到跳过该组件，不拖死其他节点（同子进程版）---
    if ARGO_ON:
        if "bot" in lib_errors:
            err(f"[Argo] bot.so 获取失败，跳过 Argo（不影响其他节点）: {lib_errors['bot']}")
            ARGO_FAILED = True
        else:
            try:
                load_lib("bot")
                BOT_READY = True
            except Exception as e:
                err(f"[Argo] bot.so 加载失败，跳过 Argo（不影响其他节点）: {e}")
                ARGO_FAILED = True
    if KOMARI_ON:
        if "komari" in lib_errors:
            err(f"[Komari] komari.so 获取失败，跳过 Komari（不影响代理）: {lib_errors['komari']}")
            KOMARI_FAILED = True
        else:
            try:
                load_lib("komari")
                KOMARI_READY = True
            except Exception as e:
                err(f"[Komari] komari.so 加载失败，跳过 Komari（不影响代理）: {e}")
                KOMARI_FAILED = True

    # --- 生成配置并启动 sing-box（Start 返回非零直接致命）---
    config = build_config()
    if not config["inbounds"]:
        fatal("[配置] 没有可用入站（直连全关且 Argo 的 bot.so 没拿到），无法启动")
    config_path = write_config()
    rc = _call_json("StartSingBox",
                    {"config": str(config_path), "workingDir": str(FP)})
    if rc != 0:
        fatal(f"[sing-box] StartSingBox 返回 {rc}，启动失败，退出靠平台拉起")
    SB_STARTED = True
    log("[sing-box] 已启动（进程内）")

    if ARGO_ON and BOT_READY:
        start_cloudflared()
    if KOMARI_ON and KOMARI_READY:
        start_komari()

    links = refresh_links()
    if not links:
        warn("[启动] 暂时没有可用链接（临时隧道域名未就绪时抓到域名会补推）")
    elif not cfg.QUIET_MODE:
        print("".join(l + "\n" for l in links), flush=True)
        log(f"{FP / 'sub.txt'} 已保存")
    push_links("启动")

    threading.Thread(target=_hourly_loop, daemon=True).start()
    threading.Thread(target=_watchdog_loop, daemon=True).start()
    log("[主循环] 运行中：单进程 native + 看门狗 + 每小时推送（无每日重启）")
    if cfg.QUIET_MODE:
        # 只打一次状态行；终端里每分钟原地刷新，平台日志（管道）不刷屏、
        # 也不会把没人排空的管道写满卡死主循环
        print(status_line(), flush=True)

    ticks = 0
    while not stopping:
        time.sleep(1)
        ticks += 1
        if cfg.QUIET_MODE and ticks % 60 == 0 and sys.stdout.isatty():
            sys.stdout.write("\r\x1b[K" + status_line())
            sys.stdout.flush()


def shutdown(signum=None, frame=None):
    global stopping
    if stopping:
        return
    stopping = True
    # 尽量优雅停：先 cloudflared 后 sing-box；Komari 无 Stop，直接退
    for name, started in (("StopCloudflared", BOT_STARTED),
                          ("StopSingBox", SB_STARTED)):
        fn = FNS.get(name)
        if started and fn is not None:
            try:
                fn()
            except Exception:
                pass
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        print("[致命错误]", e, file=sys.stderr, flush=True)
        _platform_restart_delay()
        sys.exit(1)
