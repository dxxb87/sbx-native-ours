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
  整个主进程，信号退出时直接退。启动最早处强制 RLIMIT_CORE=0 禁止
  core dump（无开关）：native 崩溃不留几百 MB 的 core 文件吃磁盘配额。

与子进程版（singbox-py/app.py）的差异：
  - Argo 入站是 VMess+WS（path /vmess-argo），不是 VLESS+WS；
    VMess 链接 path 不带 ?ed=2560（sing-box 服务端按全路径精确匹配，
    带查询串会 404，早数据走 Sec-WebSocket-Protocol 头）。
  - 新增 AnyTLS 直连入站（ANYTLS_PORT，默认关）。
  - 没有 sshx、没有每日 05:00 全量重启；子进程保活拉起改为看门狗
    poll 三组件 Status（core/隧道/Komari 都查）：core 停了（Status
    1 或 2）或隧道/Komari 错误退出（Status=2），主进程 os._exit(1)
    靠平台拉起，不假活。
  - 下载对象从 sing-box/cloudflared/komari 二进制变成三个 .so，
    按架构拼文件名、缓存到数据目录 native/、SHA256 钉校验（见下）。
  - 配置口径、cf-node-hub 推送、直连链接格式、安静模式与子进程版一致。

.so 来源与校验：
  文件名 sbx-linux-<arch>.so / bot-linux-<arch>.so /
  komari-linux-<arch>.so（x86_64→amd64，aarch64→arm64，其余架构
  没有构建，直接报错）。获取顺序：LIB_DIR 里有就用本地的，其次脚本
  同目录 lib/，再其次数据目录 native/ 缓存，都没有才从 LIB_BASE_URL 下载。
  LIB_BASE_URL 默认指向本仓库 v0.2.0 Release，可用环境变量覆盖。
  SHA256 写死在下面 LIB_SHA256 里（待 v0.2.0 Release 发出后回填
  其 SHA256SUMS 值，现为 v0.1.0 旧值占位）；本地文件、缓存、
  新下载都校验，不符的下载直接丢弃、缓存不符自动重下。
  FORCE_DOWNLOAD=1 只忽略数据目录 native/ 缓存强制重下，不影响 LIB_DIR /
  lib/ 的本地文件（本地优先是排障/离线部署的口子）。

配置（环境变量同名同义；布尔开关在配置段直接改光数字 1/0，
环境变量填了 1/0 时听环境变量的，没填才看代码，同子进程版）：
  TUIC_PORT      TUIC 端口，空/0 = 不开
  HY2_PORT       Hysteria2 端口，默认 25618，空/0 = 不开
  REALITY_PORT   VLESS Reality 端口，空/0 = 不开
  ANYTLS_PORT    AnyTLS 端口，空/0 = 不开（默认关）
  NAIVE          1 = 开 NaiveProxy 直连（H2 TCP + H3 UDP 同端口号，
                 真证书），0 = 关（默认关）
  NAIVE_PORT     NaiveProxy 端口，空/0 = 不开（与 NAIVE=1 同时满足才跑）
  NAIVE_DOMAIN   NaiveProxy 域名（A/AAAA 灰云直连本机，证书就签这个域名）
  CF_API_TOKEN   Cloudflare API Token（DNS 编辑权限），DNS-01 申请/
                 续期 Let's Encrypt 真证书用；只走环境变量/配置行，
                 不要把真实值提交进仓库。NAIVE 三件套（端口/域名/
                 Token）缺一或证书申请失败时降级跳过 Naive，不拖垮
                 其他节点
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
  UUID           不填自动生成并存数据目录 uuid.txt（/tmp 清空会变）
  PORT           平台 HTTP 端口，默认 3000：/ 伪装页面（兼健康检查）、
                 /sub base64 订阅、/links 明文链接
  QUIET_MODE     1 = 安静模式（默认）：一行 [主循环] 状态（TTY 每分钟
                 原地刷新，非 TTY 只打一次，防管道写满卡死），致命错误
                 和校验警告始终打印；0 = 完整日志 + list.txt/sub.txt 落盘
  FORCE_DOWNLOAD 1 = 忽略数据目录 native/ 缓存、强制重新下载 .so（排障用）
  LIB_BASE_URL   .so 下载基址（默认 v0.2.0 Release）
  LIB_DIR        本地 .so 目录，填了优先用本地、不下载
                 （相对路径按脚本所在目录解析）

数据目录在 /tmp/.npm-<脚本目录哈希>（项目目录不生成文件）：uuid /
Reality 密钥 / 证书 / config.json / argo.log / native/ 三个 .so 缓存 /
Komari 自动发现身份都在里面。/tmp 被平台清空等于换新机器（uuid/证书
重新生成、.so 重新下载、Komari 会重复注册）；想固定身份就把 UUID
填进环境变量、Komari 改 TOKEN 模式。

内存分档：启动加载 .so 前读 cgroup 内存上限（面板配额），≤1GB 时按
档位给进程内 Go 运行时设 GOMEMLIMIT/GOGC/GOMAXPROCS（环境变量已填的
不覆盖）；无配额的大机器不设限。三个 .so 共用同一组值。

注意 PaaS 限制：TUIC / HY2 / AnyTLS / Naive 是 UDP/TCP 直连入站，多数
Node/Python PaaS 不给入站端口，在那种平台上实际只能用 Argo；
VPS / 容器上则全协议可用。三个 .so 合计约 82MB，磁盘/流量要考虑。
"""
import base64
import ctypes
import datetime
import hmac
import hashlib
import ipaddress
import json
import os
import platform
import re
import resource
import shutil
import signal
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid as uuid_lib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 强制禁止 core dump（无开关）：必须在加载任何 .so 之前设好，native 崩溃
# （SIGILL/SIGSEGV）时不写几百 MB 的 core 文件吃磁盘配额。失败不拦启动，
# 错误先存着，main 里按安静/日志模式决定要不要 warn 一句。
_CORE_DUMP_ERR = None
try:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
except Exception as _e:  # 平台不允许/无 resource 模块等，降级跳过
    _CORE_DUMP_ERR = _e

BASE_DIR = Path(__file__).resolve().parent
# 数据目录放 /tmp，不在项目目录生成任何文件；后缀按脚本目录哈希，
# 同一部署重启后目录不变（/tmp 还在时 uuid/证书/.so 缓存可复用），
# 同机多份部署互不串。/tmp 被平台清空则等于换新机器：uuid/证书
# 重新生成、.so 重新下载、Komari 自动发现会重复注册。
FP = Path("/tmp") / (".npm-" + hashlib.sha256(str(BASE_DIR).encode()).hexdigest()[:8])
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


def _valid_domain(d):
    return bool(re.fullmatch(
        r"(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}", d or ""))


class Cfg:
    TUIC_PORT = _env_or("TUIC_PORT", "")
    HY2_PORT = _env_or("HY2_PORT", "25618")
    REALITY_PORT = _env_or("REALITY_PORT", "")
    ANYTLS_PORT = _env_or("ANYTLS_PORT", "")
    NAIVE = 0    # 1 = 开 NaiveProxy 直连（真证书），0 = 关
    NAIVE_PORT = _env_or("NAIVE_PORT", "")
    NAIVE_DOMAIN = (env.get("NAIVE_DOMAIN") or "").strip().lower()
    CF_API_TOKEN = env.get("CF_API_TOKEN") or ""
    # ACME/CF 接口基址，默认正式环境；环境变量覆盖仅供本地 mock 测试
    ACME_DIRECTORY_URL = env.get("ACME_DIRECTORY_URL") or "https://acme-v02.api.letsencrypt.org/directory"
    CF_API_BASE = (env.get("CF_API_BASE") or "https://api.cloudflare.com/client/v4").rstrip("/")
    PUSH_HUB = env.get("PUSH_HUB") or "https://jd.dsb.loc.cc"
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
    # 默认 v0.2.0 Release，环境变量可覆盖
    LIB_BASE_URL = env.get("LIB_BASE_URL") or "https://github.com/dxxb87/sbx-native-ours/releases/download/v0.2.0"
    LIB_DIR = env.get("LIB_DIR") or ""  # 本地 .so 目录，填了优先用本地不下载
    NAME = _clean_name(PUSH_SOURCE or socket.gethostname()) or "unknown"


cfg = Cfg

# 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for _k in ("ARGO_TEMP", "QUIET_MODE", "FORCE_DOWNLOAD", "NAIVE"):
    if env.get(_k):
        setattr(Cfg, _k, 1 if env[_k] == "1" else 0)

# .so 的 SHA256 钉校验：待 v0.2.0 Release 发出后回填其 SHA256SUMS 值
# （现为 v0.1.0 旧值占位，新 Release 产物校验会不符，回填前勿发版部署）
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
NAIVE_ON = False      # NAIVE=1 且端口/域名/Token 齐全（_init_switches 判定）
NAIVE_READY = False   # 真证书就绪、入站已进配置（证书失败降级时 False）


def _init_switches():
    global KOMARI_ON, KOMARI_MODE, ARGO_ON, ARGO_MODE, NAIVE_ON
    if cfg.NAIVE:
        missing = [n for n, v in (("NAIVE_PORT", cfg.NAIVE_PORT),
                                  ("NAIVE_DOMAIN", cfg.NAIVE_DOMAIN),
                                  ("CF_API_TOKEN", cfg.CF_API_TOKEN)) if not str(v).strip()]
        if missing:
            notice(f"[Naive] NAIVE=1 但 {'/'.join(missing)} 没填，跳过 Naive（其他节点不受影响）")
        elif not _valid_domain(cfg.NAIVE_DOMAIN):
            notice(f"[Naive] NAIVE_DOMAIN={cfg.NAIVE_DOMAIN} 不是合法域名，跳过 Naive")
        else:
            NAIVE_ON = True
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
SB_RESTARTING = False  # Naive 续期 Stop+Start 窗口内看门狗跳过 core 检查
BOT_READY = False     # bot.so 已拿到并加载（决定 VMess 入站进不进配置）
BOT_STARTED = False
KOMARI_READY = False
KOMARI_STARTED = False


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


def fatal(*args):
    err(*args)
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
DIRECT_PORT_NAMES = ("TUIC_PORT", "HY2_PORT", "REALITY_PORT", "ANYTLS_PORT", "NAIVE_PORT")


def validate_ports():
    seen = {}
    for name in DIRECT_PORT_NAMES:
        if name == "NAIVE_PORT" and not NAIVE_ON:
            PORTS[name] = None  # 开关没开，端口填了也不占位/不冲突
            continue
        p = port_enabled(name, getattr(cfg, name))
        PORTS[name] = p
        if p is not None:
            if p in seen:
                fatal(f"[配置] 端口 {p} 被重复启用，无法启动")
            seen[p] = name
    PORTS["ARGO_PORT"] = None
    if ARGO_ON:
        p = port_enabled("ARGO_PORT", cfg.ARGO_PORT)
        if p is None:
            fatal("[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动")
        if p in seen:
            fatal(f"[配置] 端口 {p} 被重复启用，无法启动")
        PORTS["ARGO_PORT"] = p
    if not direct_ports_on() and not ARGO_ON:
        fatal("[配置] 没有启用任何端口（直连全为空且 Argo 没开），无法启动")


def direct_ports_on():
    return any(PORTS.get(n) for n in DIRECT_PORT_NAMES
               if n != "NAIVE_PORT" or NAIVE_ON)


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
    got = _sha256_file(path)
    if got != want:
        err(f"[校验] {filename} SHA256 不符：期望 {want}，实际 {got}，拒绝使用")
        return False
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
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    log(f"[下载] {filename} 完成（{cache.stat().st_size // 1024 // 1024} MB）")
    return cache



# ---------------- 内存分档：加载 .so 前给 Go 运行时设限 ----------------
# 三个 .so 各带一个 Go 运行时，共用进程环境变量：GOMEMLIMIT/GOGC/
# GOMAXPROCS 必须在第一次 CDLL 前写进 os.environ，运行时初始化时读。
# 只在检测到 cgroup 配额且 ≤1GB 时设（大机器不设限）；用户已在环境
# 变量里填了的不覆盖。档位参考 eishare/Node.js 的分档思路，数值按
# 单进程三运行时共用一组值取 sing-box 档。
def apply_memory_tiers():
    limit_mb = None
    for f in ("/sys/fs/cgroup/memory.max",
              "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            raw = Path(f).read_text().strip()
            b = int(raw)
            if 0 < b < 1024 ** 4:
                limit_mb = b // 1024 // 1024
                break
        except Exception:
            pass
    if not limit_mb or limit_mb > 1024:
        return
    if limit_mb <= 160:
        mem, gogc, procs = "32MiB", "300", "1"
    elif limit_mb < 256:
        mem, gogc, procs = "64MiB", "250", "1"
    elif limit_mb < 352:
        mem, gogc, procs = "96MiB", "220", "2"
    elif limit_mb < 448:
        mem, gogc, procs = "128MiB", "200", "2"
    elif limit_mb < 576:
        mem, gogc, procs = "160MiB", "200", "2"
    else:
        mem, gogc, procs = "256MiB", "200", "2"
    for k, v in (("GOMEMLIMIT", mem), ("GOGC", gogc), ("GOMAXPROCS", procs)):
        env.setdefault(k, v)
    if "madvdontneed" not in env.get("GODEBUG", ""):
        env["GODEBUG"] = (env.get("GODEBUG", "") + ",madvdontneed=1").strip(",")
    log(f"[内存] cgroup 配额 {limit_mb}MB，分档 GOMEMLIMIT={env['GOMEMLIMIT']} "
        f"GOGC={env['GOGC']} GOMAXPROCS={env['GOMAXPROCS']}")

# native 接口（完整版 .so）：payload 都是 JSON 字符串，返回 int，0 = 成功
#   sbx.so:    StartSingBox({config, workingDir}) 非阻塞 / StopSingBox()
#              SingBoxStatus() 0 运行/1 干净停/2 错误退出/3 未启动
#              GenerateTLSKeyPair({certPath, keyPath, serverName})
#              GenerateRealityKeyPair({keyPath}) 写 "PrivateKey:/PublicKey:" 两行
#   bot.so:    StartCloudflared({args}) / StopCloudflared()
#              CloudflaredStatus() 0 运行/1 干净停/2 错误退出/3 未启动
#   komari.so: StartKomari({args}) / KomariStatus()（同编码）；无 Stop
# 注意 StartSingBox 的 config 是配置文件路径（POC 版即如此），不是内联 JSON
_LIB_EXPORTS = {
    "sbx": (("StartSingBox", [ctypes.c_char_p]), ("StopSingBox", []),
            ("SingBoxStatus", []),
            ("GenerateTLSKeyPair", [ctypes.c_char_p]),
            ("GenerateRealityKeyPair", [ctypes.c_char_p])),
    "bot": (("StartCloudflared", [ctypes.c_char_p]), ("StopCloudflared", []),
            ("CloudflaredStatus", [])),
    "komari": (("StartKomari", [ctypes.c_char_p]), ("KomariStatus", [])),
}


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


# ---------------- NaiveProxy 真证书：ACME DNS-01（纯标准库）----------------
# Python 标准库没有 EC 运算，P-256 点乘/ECDSA(RFC6979)/CSR DER 编码
# 在下面手写（约 150 行），全程不 exec openssl、不引第三方包，保持
# 单进程零依赖。流程：CF API 写 _acme-challenge TXT -> LE 验证 ->
# finalize 提交 CSR -> 下载 fullchain 存 FP/naive-cert.pem + naive.key。
# 思路参考 eishare/Node.js 的 DNS-01 实现，代码为本项目自写。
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
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def _ecdsa_sign(priv, digest):
    """RFC6979 确定性 k，返回 (r, s)；digest 为 SHA256 摘要字节。"""
    z = int.from_bytes(digest, "big")
    bx = priv.to_bytes(32, "big") + (z % _P256_N).to_bytes(32, "big")
    v, k = b"\x01" * 32, b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + bx, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + bx, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        cand = int.from_bytes(v, "big")
        if 1 <= cand < _P256_N:
            r = _ec_mul(cand)[0] % _P256_N
            if r:
                s = pow(cand, -1, _P256_N) * (z + r * priv) % _P256_N
                if s:
                    return r, s
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def _der_len(n):
    if n < 128:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag, content):
    return bytes([tag]) + _der_len(len(content)) + content


def _der_seq(*parts):
    return _tlv(0x30, b"".join(parts))


def _der_int(n):
    b = n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return _tlv(0x02, b)


_OID_EC_PUBKEY = bytes.fromhex("06072a8648ce3d0201")    # 1.2.840.10045.2.1
_OID_P256 = bytes.fromhex("06082a8648ce3d030107")       # 1.2.840.10045.3.1.7
_OID_ECDSA_SHA256 = bytes.fromhex("06082a8648ce3d040302")
_OID_CN = bytes.fromhex("0603550403")
_OID_EXT_REQ = bytes.fromhex("06092a864886f70d01090e")  # 1.2.840.113549.1.9.14
_OID_SAN = bytes.fromhex("0603551d11")                  # 2.5.29.17


def _ec_key_pem(priv):
    """PKCS#8 PEM（sing-box/Go 可直接读）。"""
    ec_priv = _der_seq(_der_int(1), _tlv(0x04, priv.to_bytes(32, "big")),
                       _tlv(0xA1, _tlv(0x03, b"\x00" + _ec_pub_bytes(priv))))
    pkcs8 = _der_seq(_der_int(0), _der_seq(_OID_EC_PUBKEY, _OID_P256),
                     _tlv(0x04, ec_priv))
    b64 = base64.encodebytes(pkcs8).decode()
    return "-----BEGIN PRIVATE KEY-----\n" + b64 + "-----END PRIVATE KEY-----\n"


def _make_csr_der(priv, domain):
    name = _der_seq(_tlv(0x31, _der_seq(_OID_CN, _tlv(0x0C, domain.encode()))))
    spki = _der_seq(_der_seq(_OID_EC_PUBKEY, _OID_P256),
                    _tlv(0x03, b"\x00" + _ec_pub_bytes(priv)))
    san = _der_seq(_OID_SAN, _tlv(0x04, _der_seq(_tlv(0x82, domain.encode()))))
    attrs = _tlv(0xA0, _der_seq(_OID_EXT_REQ, _tlv(0x31, _der_seq(san))))
    info = _der_seq(_der_int(0), name, spki, attrs)
    r, s = _ecdsa_sign(priv, hashlib.sha256(info).digest())
    sig = _tlv(0x03, b"\x00" + _der_seq(_der_int(r), _der_int(s)))
    return _der_seq(info, _der_seq(_OID_ECDSA_SHA256), sig)


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _http_req(url, method="GET", headers=None, body=None, timeout=30):
    req = urllib.request.Request(url, data=body, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.build_opener().open(req, timeout=timeout) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _cf_api(method, path, body=None):
    status, _, data = _http_req(
        cfg.CF_API_BASE + path, method,
        {"Authorization": "Bearer " + cfg.CF_API_TOKEN,
         "Content-Type": "application/json", "User-Agent": PUSH_UA},
        json.dumps(body).encode() if body is not None else None, timeout=20)
    try:
        j = json.loads(data)
    except Exception:
        j = {}
    if not j.get("success"):
        detail = "; ".join(f"{e.get('code', '')} {e.get('message', '')}".strip()
                           for e in j.get("errors", [])) or f"HTTP {status}"
        raise RuntimeError(f"Cloudflare API 失败: {detail}")
    return j.get("result")


def _acme_account_priv():
    """ACME 账号私钥：存 FP/acme-account.key（十六进制标量，0600）。"""
    f = FP / "acme-account.key"
    try:
        priv = int(f.read_text().strip(), 16)
        if 1 <= priv < _P256_N:
            return priv
    except Exception:
        pass
    priv = int.from_bytes(os.urandom(32), "big") % (_P256_N - 1) + 1
    f.write_text(format(priv, "064x"), encoding="utf-8")
    _chmod600(f)
    return priv


def _issue_naive_cert(domain):
    """DNS-01 申请证书，成功写 FP/naive-cert.pem + naive.key；失败抛错。"""
    labels = domain.split(".")
    zone_id = None
    for i in range(len(labels) - 1):
        zones = _cf_api("GET", f"/zones?name={'.'.join(labels[i:])}&status=active&per_page=1")
        if zones:
            zone_id = zones[0]["id"]
            break
    if not zone_id:
        raise RuntimeError(f"Cloudflare 账号下未找到 {domain} 所在的 Zone（查域名与 Token 权限）")

    acct = _acme_account_priv()
    pub = _ec_pub_bytes(acct)
    jwk = {"crv": "P-256", "kty": "EC",
           "x": _b64url(pub[1:33]), "y": _b64url(pub[33:65])}
    thumb = _b64url(hashlib.sha256(json.dumps(
        jwk, sort_keys=True, separators=(",", ":")).encode()).digest())

    status, _, data = _http_req(cfg.ACME_DIRECTORY_URL, headers={"User-Agent": PUSH_UA})
    if status != 200:
        raise RuntimeError(f"获取 ACME 目录失败: HTTP {status}")
    directory = json.loads(data)
    nonce = [None]

    def refresh_nonce():
        _, headers, _ = _http_req(directory["newNonce"], "HEAD",
                                  {"User-Agent": PUSH_UA})
        nonce[0] = headers.get("Replay-Nonce")
        if not nonce[0]:
            raise RuntimeError("ACME 未返回 Replay-Nonce")

    refresh_nonce()
    account_url = [None]

    def acme_post(url, payload, use_jwk=False):
        for attempt in range(3):
            protected = {"alg": "ES256", "nonce": nonce[0], "url": url}
            protected["jwk" if use_jwk else "kid"] = jwk if use_jwk else account_url[0]
            p64 = _b64url(json.dumps(protected, separators=(",", ":")).encode())
            pay64 = "" if payload == "" else _b64url(
                json.dumps(payload, separators=(",", ":")).encode())
            r, s = _ecdsa_sign(acct, hashlib.sha256(
                f"{p64}.{pay64}".encode("ascii")).digest())
            body = json.dumps({"protected": p64, "payload": pay64,
                               "signature": _b64url(r.to_bytes(32, "big")
                                                    + s.to_bytes(32, "big"))}).encode()
            status, headers, data = _http_req(
                url, "POST", {"Content-Type": "application/jose+json",
                              "User-Agent": PUSH_UA}, body)
            if headers.get("Replay-Nonce"):
                nonce[0] = headers["Replay-Nonce"]
            try:
                j = json.loads(data)
            except Exception:
                j = None
            if 200 <= status < 300:
                return headers, j, data
            if j and "badNonce" in str(j.get("type", "")) and attempt < 2:
                refresh_nonce()
                continue
            detail = (j or {}).get("detail") or data[:200].decode(errors="replace")
            raise RuntimeError(f"ACME 请求失败 ({status}): {detail}")
        raise RuntimeError("ACME 请求失败: nonce 重试用完")

    headers, _, _ = acme_post(directory["newAccount"],
                              {"termsOfServiceAgreed": True,
                               "contact": [f"mailto:admin@{domain}"]}, use_jwk=True)
    account_url[0] = headers.get("Location")
    if not account_url[0]:
        raise RuntimeError("ACME 未返回账号地址")
    headers, order, _ = acme_post(directory["newOrder"],
                                  {"identifiers": [{"type": "dns", "value": domain}]})
    order_url = headers.get("Location")
    if not order_url or not order.get("authorizations"):
        raise RuntimeError("ACME 订单创建异常")
    authz_url = order["authorizations"][0]
    _, authz, _ = acme_post(authz_url, "")
    challenge = next((c for c in authz.get("challenges", [])
                      if c.get("type") == "dns-01"), None)
    if not challenge:
        raise RuntimeError("ACME 未提供 dns-01 验证方式")
    txt_value = _b64url(hashlib.sha256(
        f"{challenge['token']}.{thumb}".encode("ascii")).digest())
    record_name = f"_acme-challenge.{domain}"

    txt_id = None
    try:
        created = _cf_api("POST", f"/zones/{zone_id}/dns_records",
                          {"type": "TXT", "name": record_name,
                           "content": txt_value, "ttl": 60})
        txt_id = (created or {}).get("id")
        log(f"[Naive 证书] 已添加 TXT {record_name}，等传播...")
        wait_sec = int(env.get("ACME_TXT_WAIT_SEC") or 120)
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            try:
                _, _, data = _http_req(
                    "https://cloudflare-dns.com/dns-query"
                    f"?name={record_name}&type=TXT",
                    headers={"Accept": "application/dns-json",
                             "User-Agent": PUSH_UA}, timeout=10)
                answers = json.loads(data).get("Answer") or []
                if any(str(a.get("data", "")).replace('"', "").strip() == txt_value
                       for a in answers):
                    break
            except Exception:
                pass
            time.sleep(5)
        acme_post(challenge["url"], {})
        deadline = time.time() + 180
        while authz.get("status") in ("pending", "processing"):
            if time.time() > deadline:
                raise RuntimeError("域名验证超时")
            time.sleep(3)
            _, authz, _ = acme_post(authz_url, "")
        if authz.get("status") != "valid":
            raise RuntimeError(f"域名验证未通过: {authz.get('status')}")
        deadline = time.time() + 120
        while order.get("status") in ("pending", "processing"):
            if time.time() > deadline:
                raise RuntimeError("等待订单就绪超时")
            time.sleep(3)
            _, order, _ = acme_post(order_url, "")
        if order.get("status") not in ("ready", "valid"):
            raise RuntimeError(f"订单状态异常: {order.get('status')}")

        cert_priv = int.from_bytes(os.urandom(32), "big") % (_P256_N - 1) + 1
        csr = _make_csr_der(cert_priv, domain)
        _, order, _ = acme_post(order["finalize"], {"csr": _b64url(csr)})
        deadline = time.time() + 120
        while order.get("status") in ("pending", "processing"):
            if time.time() > deadline:
                raise RuntimeError("证书签发超时")
            time.sleep(3)
            _, order, _ = acme_post(order_url, "")
        if order.get("status") != "valid" or not order.get("certificate"):
            raise RuntimeError(f"证书签发未完成: {order.get('status')}")
        _, _, data = acme_post(order["certificate"], "")
        fullchain = data.decode()
        if "BEGIN CERTIFICATE" not in fullchain:
            raise RuntimeError("下载到的证书内容异常")
        # 先写临时再改名：半截证书不覆盖现有可用证书
        tmp_cert, tmp_key = FP / ".naive-cert.tmp", FP / ".naive.key.tmp"
        tmp_key.write_text(_ec_key_pem(cert_priv), encoding="utf-8")
        _chmod600(tmp_key)
        tmp_cert.write_text(fullchain, encoding="utf-8")
        os.replace(tmp_key, FP / "naive.key")
        os.replace(tmp_cert, FP / "naive-cert.pem")
    finally:
        if txt_id:
            try:
                _cf_api("DELETE", f"/zones/{zone_id}/dns_records/{txt_id}")
            except Exception:
                pass


def _cert_not_after(pem_text):
    """从 PEM 首张证书 DER 里读 notAfter（手写 DER 游走，不引依赖）。"""
    try:
        b64 = "".join(l.strip() for l in pem_text.splitlines()
                      if l and "CERTIFICATE" not in l)
        der = base64.b64decode(b64)

        def read_tlv(buf, off):
            tag = buf[off]
            off += 1
            ln = buf[off]
            off += 1
            if ln & 0x80:
                n = ln & 0x7F
                ln = int.from_bytes(buf[off:off + n], "big")
                off += n
            return tag, off, ln  # 内容起点 off，长度 ln

        _, off, _ = read_tlv(der, 0)          # Certificate SEQ
        _, off, tbs_len = read_tlv(der, off)  # TBSCertificate SEQ
        end = off + tbs_len
        # TBS 子项：[0]版本(可选) 序列号 签名算法 颁发者 有效期...
        fields = []
        while off < end:
            tag, coff, ln = read_tlv(der, off)
            fields.append((tag, coff, ln))
            off = coff + ln
        idx = 1 if fields and fields[0][0] == 0xA0 else 0
        _, voff, _ = fields[idx + 3]          # validity SEQ
        _, noff, nlen = read_tlv(der, voff)   # notBefore
        tag, coff, ln = read_tlv(der, noff + nlen)  # notAfter
        text = der[coff:coff + ln].decode()
        if tag == 0x17:  # UTCTime YYMMDDHHMMSSZ
            year = int(text[:2])
            year += 2000 if year < 50 else 1900
            dt = datetime.datetime(year, int(text[2:4]), int(text[4:6]),
                                   int(text[6:8]), int(text[8:10]),
                                   int(text[10:12]),
                                   tzinfo=datetime.timezone.utc)
        else:            # GeneralizedTime YYYYMMDDHHMMSSZ
            dt = datetime.datetime(int(text[:4]), int(text[4:6]),
                                   int(text[6:8]), int(text[8:10]),
                                   int(text[10:12]), int(text[12:14]),
                                   tzinfo=datetime.timezone.utc)
        return dt
    except Exception:
        return None


def _naive_cert_state():
    """返回 (可用, 剩余天数)；证书缺失/域名不符/已过期返回 (False, 0)。"""
    cert, key = FP / "naive-cert.pem", FP / "naive.key"
    try:
        pem = cert.read_text(encoding="utf-8")
        if not key.is_file() or key.stat().st_size == 0:
            return False, 0
        der = base64.b64decode("".join(
            l.strip() for l in pem.splitlines()
            if l and "CERTIFICATE" not in l))
        # SAN dNSName 编码 [2] IA5String：域名必须出现在证书里
        dom = cfg.NAIVE_DOMAIN.encode()
        if b"\x82" + _der_len(len(dom)) + dom not in der:
            return False, 0
        not_after = _cert_not_after(pem)
        if not_after is None:
            return False, 0
        days = (not_after - datetime.datetime.now(datetime.timezone.utc)).days
        return days > 0, max(days, 0)
    except Exception:
        return False, 0


def ensure_naive_cert():
    """启动时确保真证书可用。已有有效证书直接用（剩余<30 天后台续）；
    没有/过期则同步申请；失败返回 False 降级跳过 Naive。"""
    global NAIVE_READY
    ok, days = _naive_cert_state()
    if ok:
        NAIVE_READY = True
        log(f"[Naive 证书] 复用现有证书（{cfg.NAIVE_DOMAIN}，剩余 {days} 天）")
        return True
    log(f"[Naive 证书] 为 {cfg.NAIVE_DOMAIN} 申请真证书（DNS-01，首次约 1-2 分钟）...")
    try:
        _issue_naive_cert(cfg.NAIVE_DOMAIN)
    except Exception as e:
        notice(f"[Naive] 证书申请失败，跳过 Naive（其他节点不受影响）: {e}")
        return False
    ok, days = _naive_cert_state()
    if not ok:
        notice("[Naive] 证书已下载但校验不通过，跳过 Naive")
        return False
    NAIVE_READY = True
    log(f"[Naive 证书] 申请成功（剩余 {days} 天）")
    return True


def _naive_renew_loop():
    """每天查一次：剩余 <30 天就续期，成功后重启 sing-box 加载新证书
    （Stop+Start 同配置，短暂中断全部入站；续期失败保留旧证书下次再试）。"""
    while not stopping:
        for _ in range(24 * 3600):
            if stopping:
                return
            time.sleep(1)
        if not NAIVE_READY:
            continue
        ok, days = _naive_cert_state()
        if ok and days >= 30:
            continue
        log(f"[Naive 证书] 剩余 {days} 天，开始续期...")
        try:
            _issue_naive_cert(cfg.NAIVE_DOMAIN)
        except Exception as e:
            warn(f"[Naive 证书] 续期失败，保留现有证书明天再试: {e}")
            continue
        ok, days = _naive_cert_state()
        if not ok:
            warn("[Naive 证书] 续期后校验不通过，保留运行中旧证书")
            continue
        log(f"[Naive 证书] 续期成功（剩余 {days} 天），重启 sing-box 加载新证书")
        global SB_RESTARTING
        SB_RESTARTING = True  # Stop+Start 窗口内看门狗别把 core 干净停当死亡
        try:
            FNS["StopSingBox"]()
            rc = _call_json("StartSingBox",
                            {"config": str(FP / "config.json"),
                             "workingDir": str(FP)})
            if rc != 0:
                err(f"[Naive 证书] sing-box 重启失败 rc={rc}，退出靠平台拉起")
                os._exit(1)
        except Exception as e:
            err(f"[Naive 证书] sing-box 重启出错: {e}，退出靠平台拉起")
            os._exit(1)
        finally:
            SB_RESTARTING = False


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
    if NAIVE_ON and NAIVE_READY:
        # NaiveProxy H2(TCP)+H3(UDP) 同端口号，真证书；凭据与现有协议
        # 一致用 UUID 派生（用户名=UUID 去横线，密码=UUID 本身）
        naive_user = UUID.replace("-", "")
        for network, alpn in (("tcp", ["h2", "http/1.1"]), ("udp", ["h3"])):
            inbound = {
                "type": "naive",
                "network": network,
                "listen": "::",
                "listen_port": PORTS["NAIVE_PORT"],
                "users": [{"username": naive_user, "password": UUID}],
                "tls": {"enabled": True, "alpn": alpn,
                        "certificate_path": str(FP / "naive-cert.pem"),
                        "key_path": str(FP / "naive.key")},
            }
            if network == "udp":
                inbound["quic_congestion_control"] = "bbr"
            inbounds.append(inbound)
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
    p.write_text(json.dumps(build_config(), indent=2), encoding="utf-8")
    _chmod600(p)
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
    if NAIVE_ON and NAIVE_READY:
        naive_user = UUID.replace("-", "")
        links.append(f"naive+https://{naive_user}:{UUID}@{cfg.NAIVE_DOMAIN}"
                     f":{PORTS['NAIVE_PORT']}?security=tls&sni={cfg.NAIVE_DOMAIN}"
                     f"#Naive-H2-{isp}")
        links.append(f"naive+quic://{naive_user}:{UUID}@{cfg.NAIVE_DOMAIN}"
                     f":{PORTS['NAIVE_PORT']}?congestion_control=bbr&security=tls"
                     f"&sni={cfg.NAIVE_DOMAIN}#Naive-H3-{isp}")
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
    """重拼链接进内存；日志模式同时落盘 list.txt/sub.txt（安静模式不生成）。"""
    global LINKS
    with _state_lock:
        LINKS = build_links()
        links = list(LINKS)
    if not cfg.QUIET_MODE and links:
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
    if not PUSH_ON:
        return
    with _state_lock:
        links = list(LINKS)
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
    global BOT_STARTED
    if ARGO_MODE == "fixed":
        args = ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
                "--protocol", "http2", "run", "--token", cfg.ARGO_AUTH]
        # 注意：args 里有 token，绝不把 args 打进日志，只打域名
        rc = _call_json("StartCloudflared", {"args": args})
        if rc != 0:
            fatal(f"[Argo] StartCloudflared 返回 {rc}，固定隧道启动失败，退出靠平台拉起")
        BOT_STARTED = True
        log(f"[Argo] 固定隧道已启动，域名: {cfg.ARGO_DOMAIN}")
        return
    # 临时隧道：先清空旧日志，防抓到上次运行的死域名先推一轮
    try:
        (FP / "argo.log").write_bytes(b"")
    except OSError:
        pass
    # 安静模式降 loglevel 到 warn：INF 不再刷控制台（bot.so 会同步打出来）。
    # 代价是 argo.log 里也没有域名行，所以域名改从 cloudflared 本地
    # metrics 接口 /quicktunnel 轮询抓（见 _argo_host_loop），日志抓取
    # 只作兜底。日志模式保持 info，方便排障。
    args = ["tunnel", "--edge-ip-version", "auto", "--no-autoupdate",
            "--protocol", "http2",
            "--metrics", "127.0.0.1:20241",
            "--logfile", str(FP / "argo.log"),
            "--loglevel", "warn" if cfg.QUIET_MODE else "info",
            "--url", f"http://localhost:{PORTS['ARGO_PORT']}"]
    rc = _call_json("StartCloudflared", {"args": args})
    if rc != 0:
        fatal(f"[Argo] StartCloudflared 返回 {rc}，临时隧道启动失败，退出靠平台拉起")
    BOT_STARTED = True
    log("[Argo] 临时隧道已启动，等域名（轮询 metrics /quicktunnel + argo.log）")
    threading.Thread(target=_argo_host_loop, daemon=True).start()


def _argo_host_loop():
    """抓临时域名：先问 cloudflared 本地 metrics 接口 /quicktunnel
    （安静模式 loglevel=warn，日志里没有域名行），问不到再扫 argo.log
    兜底（日志模式 info 时有）。抓到/变化就重拼链接 + 推送。"""
    global ARGO_HOST
    while not stopping:
        time.sleep(2)
        host = ""
        try:
            j = json.loads(fetch_text("http://127.0.0.1:20241/quicktunnel", 2))
            h = (j.get("hostname") or "").strip().lower()
            if re.fullmatch(r"(?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com", h):
                host = h
        except Exception:
            pass
        if not host:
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
            log(f"[Argo] 临时隧道域名: {host}")
            refresh_links()
            threading.Thread(target=push_links, args=("临时域名就绪",),
                             daemon=True).start()


# ---------------- Komari 探针（komari.so，无 Stop）----------------
def start_komari():
    global KOMARI_STARTED
    args = ["-e", cfg.KOMARI_SERVER,
            "--disable-auto-update",  # 必须：自动更新会 os.Exit(42) 带走主进程
            "--disable-web-ssh"]      # Web SSH 会 spawn shell 子进程，破单进程
    if KOMARI_MODE == "auto":
        # 自动发现身份文件 auto-discovery.json 按 cwd 落盘。主进程 chdir 到
        # .npm 保身份：本脚本所有路径（config/证书/日志/.so 缓存）都是绝对
        # 路径，chdir 不影响其他组件；且只 chdir 一次、不切回，之后 Go 库
        # 的相对路径写入也都落 .npm。token 模式没有身份文件，不 chdir。
        try:
            os.chdir(FP)
        except OSError as e:
            warn(f"[Komari] chdir 到 .npm 失败（{e}），自动发现身份文件可能不持久")
        args += ["--auto-discovery", cfg.KOMARI_AD_KEY]
    else:
        args += ["-t", cfg.KOMARI_TOKEN]
    # args 里有 token/密钥，不打日志
    rc = _call_json("StartKomari", {"args": args})
    if rc != 0:
        fatal(f"[Komari] StartKomari 返回 {rc}，启动失败，退出靠平台拉起")
    KOMARI_STARTED = True
    log(f"[Komari] 已启动（{'自动发现' if KOMARI_MODE == 'auto' else 'TOKEN'} 模式）")


# ---------------- 看门狗 ----------------
def _watchdog_once():
    """查一轮 Status，返回 (组件名, Status)，没有异常返回 None。
    只查跑了的、且 .so 有 Status 导出的（旧版 sbx.so 没有 SingBoxStatus
    时降级跳过 core，加载时已提示）。
    Status 编码：0 运行 / 1 干净停 / 2 错误退出 / 3 未启动。
    core 是核心组件：停了（1 或 2）节点全断，都触发整进程退出；
    cloudflared/Komari 只对 2 动作，1 只警告（同原规格）。
    Naive 续期重启 core 的窗口（SB_RESTARTING）内跳过 core 检查。"""
    if stopping:
        return None
    checks = []
    if SB_STARTED and not SB_RESTARTING and "SingBoxStatus" in FNS:
        checks.append(("sing-box", FNS["SingBoxStatus"], (1, 2)))
    if BOT_STARTED and "CloudflaredStatus" in FNS:
        checks.append(("cloudflared", FNS["CloudflaredStatus"], (2,)))
    if KOMARI_STARTED and "KomariStatus" in FNS:
        checks.append(("komari", FNS["KomariStatus"], (2,)))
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
            os._exit(1)


# 伪装页面：根路径/未知路径返回这个静态页（纯内嵌，无外部资源）
FAKE_PAGE_HTML = '<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>小工具箱 · 在线工具与状态</title>\n<style>\nbody{margin:0;font-family:-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:#f6f7f9;color:#222}\n.wrap{max-width:760px;margin:0 auto;padding:48px 20px}\nh1{font-size:28px;margin:0 0 8px}\n.sub{color:#666;margin:0 0 32px}\n.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:16px}\n.card h2{font-size:17px;margin:0 0 6px}\n.card p{margin:0;color:#555;line-height:1.6}\n.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22c55e;margin-right:8px}\na{color:#2563eb;text-decoration:none}\na:hover{text-decoration:underline}\n.links a{margin-right:18px}\nfooter{color:#999;font-size:13px;margin-top:36px;text-align:center}\n</style>\n</head>\n<body>\n<div class="wrap">\n<h1>小工具箱</h1>\n<p class="sub">一些日常在线小工具，打开就能用，不用注册。</p>\n<div class="card"><h2><span class="dot"></span>服务状态</h2><p>全部服务运行正常，最近一次巡检无异常。</p></div>\n<div class="card"><h2>常用工具</h2><p class="links"><a href="#">时间戳转换</a><a href="#">JSON 格式化</a><a href="#">文本对比</a><a href="#">二维码生成</a></p></div>\n<div class="card"><h2>关于</h2><p>个人维护的小站，工具都在浏览器本地运行，不收集任何数据。有问题欢迎留言反馈。</p></div>\n<footer>© 2026 小工具箱 · 由一台小服务器默默运行</footer>\n</div>\n</body>\n</html>\n'


# ---------------- HTTP 小服务（PaaS 健康检查 + 本地订阅）----------------
def start_http():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            with _state_lock:
                links = list(LINKS)
            path = self.path.split("?", 1)[0]
            if path == "/sub":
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
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", http_port()), Handler)
    except Exception as e:
        warn("[http] 监听失败:", e)
        return None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"[http] 健康检查/订阅服务监听 :{http_port()}（/sub /links）")
    return srv


# ---------------- 每小时：重查 IP + 推送 ----------------
def _hourly_loop():
    global CUR_IP, ISP
    while not stopping:
        time.sleep(3600)
        if stopping:
            return
        ip = get_public_ip()
        if ip:
            with _state_lock:
                changed = ip != CUR_IP
            if changed:
                log(f"[IP] 公网 IP 已变化 -> {ip}，重新生成链接")
                new_isp = fetch_isp()
                with _state_lock:
                    CUR_IP = ip
                    ISP = new_isp
                refresh_links()
        else:
            warn("[IP] 本小时取 IP 失败，沿用旧链接推送（保活心跳）")
        push_links("每小时")


def _sb_alive():
    """状态行 SB 实时判断：有 SingBoxStatus 导出就查它（0=运行），
    旧 .so 无导出或调用出错时回退静态标志 SB_STARTED。"""
    fn = FNS.get("SingBoxStatus")
    if fn is None or SB_RESTARTING:
        return SB_STARTED
    try:
        return fn() == 0
    except Exception:
        return SB_STARTED


def status_line():
    parts = ["SB✓" if _sb_alive() else "SB✗"]
    if ARGO_ON:
        parts.append("AG✓" if BOT_STARTED else "AG✗")
    if KOMARI_ON:
        parts.append("KO✓" if KOMARI_STARTED else "KO✗")
    if NAIVE_ON:
        parts.append("NV✓" if NAIVE_READY else "NV✗")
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
    if _CORE_DUMP_ERR is not None:
        warn(f"[core] 禁止 core dump 失败（{_CORE_DUMP_ERR}），崩溃时可能留 core 文件")
    validate_ports()
    log(f"[启动] 机器名={cfg.NAME} 推送={'开' if PUSH_ON else '关'} "
        f"Komari={'开' if KOMARI_ON else '关'} "
        f"Argo={'开(' + ARGO_MODE + ')' if ARGO_ON else '关'} "
        f"Naive={'开(' + cfg.NAIVE_DOMAIN + ')' if NAIVE_ON else '关'}")
    start_http()  # 先占住平台端口，健康检查别超时

    load_uuid()

    ip = get_public_ip()
    if not ip and direct_ports_on():
        # 直连端口开着却没 IP：链接全是死的，直接报错退出（同子进程版）
        fatal("[IP] 取不到公网 IP（IPv4、IPv6 都失败），请检查网络后再运行")
    if not ip:
        warn("[IP] 取不到公网 IP，Argo-only 继续运行（直连链接不生成）")
    else:
        log(f"[IP] 当前公网 {'IPv6' if ':' in ip else 'IPv4'}: {ip}")
    isp = fetch_isp()
    with _state_lock:
        CUR_IP = ip
        ISP = isp

    apply_memory_tiers()  # 必须在第一次加载 .so 前设 Go 运行时环境变量
    # --- sbx.so 是核心：拿不到/加载不了直接致命 ---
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
        try:
            load_lib("bot")
            BOT_READY = True
        except Exception as e:
            err(f"[Argo] bot.so 获取/加载失败，跳过 Argo（不影响其他节点）: {e}")
            ARGO_FAILED = True
    if KOMARI_ON:
        try:
            load_lib("komari")
            KOMARI_READY = True
        except Exception as e:
            err(f"[Komari] komari.so 获取/加载失败，跳过 Komari（不影响代理）: {e}")
            KOMARI_FAILED = True

    # --- Naive 真证书：申请失败降级跳过，不拖垮其他节点 ---
    if NAIVE_ON:
        ensure_naive_cert()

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
    if NAIVE_ON:
        threading.Thread(target=_naive_renew_loop, daemon=True).start()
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
        sys.exit(1)
