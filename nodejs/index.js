'use strict';
/*
 * sbx-native-ours（Node 入口）— 单进程 native 版 sing-box 节点脚本
 *
 * 与子进程版 singbox-js 的区别：不再 spawn sing-box / cloudflared / Komari
 * 三个外部二进制，而是把三者编成 .so（sbx.so / bot.so / komari.so）用 koffi
 * 加载进 Node 主进程内运行（Go 侧内部 goroutine），平台上只剩一个进程。
 * 配置口径、链接格式、cf-node-hub 推送、安静模式与 singbox-js 一致；
 * Argo 入站是 VMess+WS（不是 VLESS），另有 AnyTLS 直连可选。
 * 无 sshx、无每日定时重启：看门狗 poll 三组件 Status（core/隧道/
 * Komari 都查），core 停了（Status 1 或 2）或隧道/Komari 错误退出
 * （Status=2）由看门狗 fatal 退出整进程，交给平台拉起，不假活
 * （Komari 本身也没有进程内 Stop，停它等于停整进程）。
 * 启动最早处强制 RLIMIT_CORE=0 禁止 core dump（无开关）：native 崩溃
 * 不留几百 MB 的 core 文件吃磁盘配额。
 *
 * 依赖：唯一 npm 依赖 koffi（其余全 Node 标准库），平台必须能 npm install
 * （koffi 有主流平台预编译包，一般不用编译工具链；装不上就用 Python 版）。
 * .so 首次运行从 LIB_BASE_URL 下载到 .npm/native/ 并按写死的 SHA256 校验，
 * 合计约 82MB，平台磁盘/流量要够；也可把 .so 预置在 LIB_DIR 或 ./lib 里。
 *
 * 配置（环境变量与代码配置段同名同义；布尔开关在代码里是光数字 1/0 独立
 * 一行，环境变量填了 1/0 时听环境变量的，没填才看代码）：
 *   TUIC_PORT      空/0 = 不开 TUIC
 *   HY2_PORT       默认 25618；空/0 = 不开 Hysteria2
 *   REALITY_PORT   空/0 = 不开 VLESS Reality
 *   ANYTLS_PORT    空/0 = 不开 AnyTLS（默认关）
 *   NAIVE          1 = 开 NaiveProxy 直连（H2 TCP + H3 UDP 同端口号，
 *                  真证书），0 = 关（默认关）
 *   NAIVE_PORT     NaiveProxy 端口，空/0 = 不开（与 NAIVE=1 同时满足才跑）
 *   NAIVE_DOMAIN   NaiveProxy 域名（A/AAAA 灰云直连本机，证书签这个域名）
 *   CF_API_TOKEN   Cloudflare API Token（DNS 编辑权限），DNS-01 申请/
 *                  续期 Let's Encrypt 真证书用；只走环境变量/配置行，
 *                  不要把真实值提交进仓库。三件套缺一或证书失败时
 *                  降级跳过 Naive，不拖垮其他节点
 *   PUSH_HUB       默认 https://jd.dsb.loc.cc
 *   PUSH_TOKEN     cf-node-hub 的 token，填了才推送（启动 + 每小时 + 域名变化）
 *   PUSH_SOURCE    本机在面板里的名字，空 = 主机名
 *   KOMARI_SERVER  Komari 面板地址；再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一才跑，
 *                  都填时 TOKEN 优先（自动发现身份文件落在 .npm，别删）
 *   ARGO_TEMP      1 = 临时隧道（随机 *.trycloudflare.com，每次重启变）
 *   ARGO_AUTH + ARGO_DOMAIN  都填 = 固定隧道（优先于临时），
 *                  域名在 CF 后台指到 http://localhost:8001
 *   ARGO_PORT      Argo 本地 VMess+WS 入站端口，默认 8001，只听 127.0.0.1
 *   CFIP           Argo 优选地址：默认 cookiebot.com，只套 Argo 链接的地址处，
 *                  sni/host 保持隧道域名；显式填空 = 不用优选
 *   UUID           不填自动生成存 .npm/uuid.txt
 *   PORT           平台 HTTP 端口，默认 3000：/ 伪装页面（兼健康检查）、/sub、/links
 *   QUIET_MODE     1 = 安静模式（默认）：无例行日志，终端只有一行 [主循环]
 *                  状态；0 = 日志模式（排障用；临时隧道 argo.log 两种模式都写，
 *                  抓域名靠它）
 *   FORCE_DOWNLOAD 1 = 忽略 .npm/native 缓存、强制重新下载 .so（排障用；
 *                  LIB_DIR / ./lib 里预置的本地 .so 仍优先）
 *   LIB_BASE_URL   .so 下载基址（默认 v0.2.0 Release）
 *   LIB_DIR        本地 .so 目录，填了优先用里面的（sbx-linux-<arch>.so
 *                  或 sbx.so 命名都认），其次 ./lib，最后才下载
 *
 * 内存分档：加载 .so 前读 cgroup 配额，≤1GB 时给进程内 Go 运行时设
 * GOMEMLIMIT/GOGC/GOMAXPROCS（环境变量已填不覆盖），大机器不设限。
 *
 * 注意 PaaS 限制：TUIC / HY2 / Naive 是 UDP 入站，多数 Node PaaS 不分配 UDP 端口，
 * 在那种平台上这两条链接连不通，实际只能用 Argo（和分到 TCP 端口时的
 * Reality / AnyTLS）；VPS / 容器上则全协议可用。
 *
 * 数据目录 .npm：uuid / Reality 密钥 / 自签证书 / .so 缓存 / argo.log 都在
 * 里面，平台清文件系统的话每次重启等于换新机器（推送会自动更新面板）。
 */
const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const crypto = require('crypto');
const os = require('os');

// 强制禁止 core dump（无开关）：Node 标准库没有 setrlimit，借已依赖的
// koffi 调 libc setrlimit(RLIMIT_CORE=4, {0,0})，尽量在加载任何 .so
// 之前设好，native 崩溃不写几百 MB 的 core 文件吃磁盘配额。koffi 还没
// 装/加载失败都不拦启动（后面真正加载 .so 时 loadKoffi 会再报错），
// 错误先存着，warn 定义好后按安静/日志模式决定要不要提示一句。
let koffi = null;
let koffiErr = null;
let coreDumpErr = null;
try {
  koffi = require('koffi');
  koffi.struct('rlimit', { rlim_cur: 'uint64', rlim_max: 'uint64' });
  let libc = null;
  for (const name of ['libc.so.6', 'libc.musl-x86_64.so.1', 'libc.musl-aarch64.so.1']) {
    try { libc = koffi.load(name); break; } catch (_) { /* 换下一个候选 */ }
  }
  if (!libc) throw new Error('找不到 libc');
  const setrlimit = libc.func('int setrlimit(int resource, _In_ rlimit *rlim)');
  if (setrlimit(4, { rlim_cur: 0, rlim_max: 0 }) !== 0)
    throw new Error('setrlimit 返回非 0');
} catch (e) {
  if (!koffi) koffiErr = e;
  coreDumpErr = e;
}

// 数据目录放 /tmp，不在项目目录生成任何文件；后缀按脚本目录哈希，
// 同一部署重启后目录不变（/tmp 还在时 uuid/证书/.so 缓存可复用），
// 同机多份部署互不串。/tmp 被平台清空则等于换新机器。
const FP = path.join('/tmp', '.npm-' + require('crypto').createHash('sha256').update(__dirname).digest('hex').slice(0, 8));
fs.mkdirSync(FP, { recursive: true });
// Komari 自动发现的身份文件（auto-discovery.json）落在进程 cwd，chdir 到
// .npm 让它跟 uuid/证书待在一起不丢；本脚本所有路径都是绝对路径，不受影响。
process.chdir(FP);

const env = process.env;
// 端口变量保留原始字符串做校验：undefined 用默认值，空/0 = 关闭
const portVar = (name, dflt) => (env[name] === undefined ? dflt : env[name].trim());
const cfg = {
  TUIC_PORT: portVar('TUIC_PORT', ''),
  HY2_PORT: portVar('HY2_PORT', '25618'),
  REALITY_PORT: portVar('REALITY_PORT', ''),
  ANYTLS_PORT: portVar('ANYTLS_PORT', ''),
  NAIVE: 0,    // 1 = 开 NaiveProxy 直连（真证书），0 = 关
  NAIVE_PORT: portVar('NAIVE_PORT', ''),
  NAIVE_DOMAIN: (env.NAIVE_DOMAIN || '').trim().toLowerCase(),
  CF_API_TOKEN: env.CF_API_TOKEN || '',
  // ACME/CF 接口基址，默认正式环境；环境变量覆盖仅供本地 mock 测试
  ACME_DIRECTORY_URL: env.ACME_DIRECTORY_URL || 'https://acme-v02.api.letsencrypt.org/directory',
  CF_API_BASE: (env.CF_API_BASE || 'https://api.cloudflare.com/client/v4').replace(/\/+$/, ''),
  PUSH_HUB: env.PUSH_HUB || 'https://jd.dsb.loc.cc',
  PUSH_TOKEN: env.PUSH_TOKEN || '',
  PUSH_SOURCE: env.PUSH_SOURCE || '',
  KOMARI_SERVER: env.KOMARI_SERVER || '',
  KOMARI_TOKEN: env.KOMARI_TOKEN || '',
  KOMARI_AD_KEY: env.KOMARI_AD_KEY || '',
  ARGO_TEMP: 0,    // 1 = 开临时隧道，0 = 关
  ARGO_AUTH: env.ARGO_AUTH || '',
  ARGO_DOMAIN: env.ARGO_DOMAIN || '',
  ARGO_PORT: portVar('ARGO_PORT', '8001'),
  CFIP: env.CFIP === undefined ? 'cookiebot.com' : env.CFIP,
  UUID: env.UUID || '',
  PORT: parseInt(env.PORT || '3000', 10) || 3000,
  QUIET_MODE: 1,   // 1 = 安静模式，0 = 日志模式
  FORCE_DOWNLOAD: 0,  // 1 = 强制重新下载 .so（排障用），0 = 用缓存
  // 默认 v0.2.0 Release，环境变量可覆盖
  LIB_BASE_URL: env.LIB_BASE_URL || 'https://github.com/dxxb87/sbx-native-ours/releases/download/v0.2.0',
  LIB_DIR: env.LIB_DIR || '',
};
// 开关优先级：先看环境变量，填了 1/0 就听环境变量的；没填才看上面代码里的数字
for (const k of ['ARGO_TEMP', 'QUIET_MODE', 'FORCE_DOWNLOAD', 'NAIVE'])
  if (env[k]) cfg[k] = env[k] === '1' ? 1 : 0;
const cleanName = (s) => (s || '').replace(/[^\w.-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '').slice(0, 64);
const NAME = cleanName(cfg.PUSH_SOURCE || os.hostname()) || 'unknown';

const ARGO_FIXED = !!(cfg.ARGO_AUTH && cfg.ARGO_DOMAIN);
const ARGO_ON = ARGO_FIXED || cfg.ARGO_TEMP;
const KOMARI_ON = !!(cfg.KOMARI_SERVER && (cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY));
const validDomain = (d) => /^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/.test(d || '');
let NAIVE_ON = false;   // NAIVE=1 且端口/域名/Token 齐全（main 里判定并提示缺项）
let NAIVE_READY = false; // 真证书就绪、入站已进配置

// .so 的 SHA256 写死在这里校验下载产物：待 v0.2.0 Release 发出后回填其
// SHA256SUMS 值（现为 v0.1.0 旧值占位，新产物校验会不符，回填前勿发版部署）。
const LIB_SHA256 = {
  amd64: { sbx: '29bdf6bcf480dacc45378b18749ca5e2bb804956cffa5716683908ab2e3ac0f5', bot: 'c94d7d7191968c9b6a099d4d1653033f210df18544f4747ab0f338a8c47d0f17', komari: '3d58a57ed18714b5480a7d187b7c8474174f3ff54563908f39b80a2cc3c14d84' },
  arm64: { sbx: 'c31c3e49eb40ead2bb92d93255f3223f60a45c3b6bf549088e44ff74b2f5b3e2', bot: '0790e62e166e33bb931064dbce5ac0162d76ba632a821cd32141663690f13232', komari: '5987e9a1cf2724f57d3f27ff0dadedc21f9bded5212f6989748edf67603b5c01' },
};

let UUID = '';
let REALITY = null;         // { privateKey, publicKey }
let CUR_IP = '';
let ISP = '0.0';
let ARGO_HOST = ARGO_FIXED ? cfg.ARGO_DOMAIN : '';
let LINKS = [];
let LAST_PUSH = null;       // Date，最近一次推送成功时刻（状态行显示）
let stopping = false;
// native 句柄与组件状态（Status 编码：0 运行 / 1 干净停 / 2 错误退出 / 3 未启动）
const native = { sbx: null, bot: null, komari: null };
const compStatus = { SB: 3, AG: 3, KO: 3 };
const warnedCleanStop = new Set();

const ts = () => new Date().toISOString().slice(11, 19);
const log = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), ...a); };
const warn = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), '[!]', ...a); };
const fatal = (...a) => { console.error(...a); process.exit(1); };
if (coreDumpErr)
  warn(`[core] 禁止 core dump 失败（${coreDumpErr.message}），崩溃时可能留 core 文件`);

/* ---------------- 端口校验（同 singbox-js） ---------------- */
function portEnabled(name, val) {
  if (val === '' || val === '0') return 0;
  if (!/^\d+$/.test(val)) fatal(`[配置] ${name}=${val} 不是数字，无法启动`);
  const n = parseInt(val, 10);
  if (n < 1 || n > 65535) fatal(`[配置] ${name}=${val} 超出 1-65535，无法启动`);
  return n;
}
const PORTS = {
  tuic: portEnabled('TUIC_PORT', cfg.TUIC_PORT),
  hy2: portEnabled('HY2_PORT', cfg.HY2_PORT),
  reality: portEnabled('REALITY_PORT', cfg.REALITY_PORT),
  anytls: portEnabled('ANYTLS_PORT', cfg.ANYTLS_PORT),
  naive: 0, // NAIVE_ON 判定后在 main 里填（开关没开不占位/不冲突）
  argo: ARGO_ON ? portEnabled('ARGO_PORT', cfg.ARGO_PORT) : 0,
};
(function validatePorts() {
  const seen = new Set();
  for (const [name, p] of Object.entries(PORTS)) {
    if (!p) continue;
    if (seen.has(p)) fatal(`[配置] 端口 ${p} 被重复启用，无法启动`);
    seen.add(p);
  }
  if (ARGO_ON && !PORTS.argo) fatal('[配置] Argo 已启用但 ARGO_PORT 为空/0，无法启动');
  if (!PORTS.tuic && !PORTS.hy2 && !PORTS.reality && !PORTS.anytls && !ARGO_ON && !cfg.NAIVE) {
    fatal('[配置] 没有启用任何端口（直连全为空且 Argo 没开），无法启动');
  }
})();
const DIRECT_ON = () => !!(PORTS.tuic || PORTS.hy2 || PORTS.reality || PORTS.anytls || PORTS.naive);
const CERT_ON = !!(PORTS.tuic || PORTS.hy2 || PORTS.anytls);

/* ---------------- HTTP（只用标准库，浏览器 UA 防 Cloudflare 1010） ---------------- */
const BROWSER_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
function download(url, dest, redirects = 5) {
  return new Promise((resolve, reject) => {
    const lib = url.startsWith('http:') ? http : https;
    const req = lib.get(url, { headers: { 'User-Agent': BROWSER_UA } }, (res) => {
      if ([301, 302, 303, 307, 308].includes(res.statusCode)) {
        res.resume();
        if (redirects <= 0) return reject(new Error('重定向过多'));
        return resolve(download(new URL(res.headers.location, url).href, dest, redirects - 1));
      }
      if (res.statusCode !== 200) { res.resume(); return reject(new Error(`HTTP ${res.statusCode} ${url}`)); }
      const out = fs.createWriteStream(dest);
      res.pipe(out);
      out.on('finish', () => out.close(() => resolve()));
      out.on('error', reject);
    });
    req.setTimeout(300000, () => req.destroy(new Error('下载超时')));
    req.on('error', reject);
  });
}
function fetchText(url, timeoutMs = 5000) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { headers: { 'User-Agent': BROWSER_UA } }, (res) => {
      if (res.statusCode !== 200) { res.resume(); return reject(new Error('HTTP ' + res.statusCode)); }
      let data = '';
      res.on('data', (c) => { data += c; });
      res.on('end', () => resolve(data));
    });
    req.setTimeout(timeoutMs, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
  });
}
function postJson(url, token, obj) {
  return new Promise((resolve, reject) => {
    const body = JSON.stringify(obj);
    const u = new URL(url);
    const lib = u.protocol === 'http:' ? http : https;
    const req = lib.request({
      hostname: u.hostname, port: u.port || (u.protocol === 'http:' ? 80 : 443), path: u.pathname, method: 'POST',
      headers: {
        'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(body), 'User-Agent': BROWSER_UA,
      },
    }, (res) => {
      let data = '';
      res.on('data', (c) => { data += c; });
      res.on('end', () => (res.statusCode >= 200 && res.statusCode < 300) ? resolve(data) : reject(new Error(`HTTP ${res.statusCode}: ${data.slice(0, 120)}`)));
    });
    req.setTimeout(20000, () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(body);
  });
}

/* ---------------- .so 获取（本地优先 -> 缓存 -> 下载 + SHA256） ---------------- */
const ARCH = (() => {
  switch (process.arch) {
    case 'x64': return 'amd64';
    case 'arm64': return 'arm64';
    default: return null;
  }
})();
const sha256File = (p) => crypto.createHash('sha256').update(fs.readFileSync(p)).digest('hex');
// 返回写死的期望值；占位符/空 = 还没填，返回 '' 表示跳过校验
function expectedSha(name) {
  const v = (LIB_SHA256[ARCH] || {})[name] || '';
  return /^[0-9a-f]{64}$/i.test(v) ? v.toLowerCase() : '';
}
async function acquireLib(name) {
  const fileName = `${name}-linux-${ARCH}.so`;
  const want = expectedSha(name);
  if (!want) warn(`[native] ${fileName} 的 SHA256 还没填（占位/空），跳过校验`);
  // 1) 本地预置：LIB_DIR 优先，其次 ./lib；带架构名和不带都认
  const localDirs = [];
  if (cfg.LIB_DIR) localDirs.push(path.resolve(__dirname, cfg.LIB_DIR));
  localDirs.push(path.join(__dirname, 'lib'));
  for (const dir of localDirs) {
    for (const cand of [path.join(dir, fileName), path.join(dir, `${name}.so`)]) {
      if (fs.existsSync(cand) && fs.statSync(cand).size > 0) {
        if (want && sha256File(cand) !== want) {
          warn(`[native] 本地 ${cand} 与写死的 SHA256 不一致，仍按本地预置使用（确认是你要的版本）`);
        }
        log(`[native] ${name} 用本地文件 ${cand}`);
        return cand;
      }
    }
  }
  // 2) 缓存 .npm/native/
  const cacheDir = path.join(FP, 'native');
  fs.mkdirSync(cacheDir, { recursive: true });
  const cached = path.join(cacheDir, fileName);
  if (!cfg.FORCE_DOWNLOAD && fs.existsSync(cached) && fs.statSync(cached).size > 0) {
    if (!want || sha256File(cached) === want) {
      log(`[native] ${name} 用缓存 ${cached}`);
      return cached;
    }
    warn(`[native] 缓存 ${fileName} SHA256 不一致，重新下载`);
  }
  // 3) 下载（先落临时文件，校验通过才改名进缓存，半截文件不进缓存）
  const url = `${cfg.LIB_BASE_URL.replace(/\/+$/, '')}/${fileName}`;
  const tmp = cached + '.tmp-' + crypto.randomBytes(3).toString('hex');
  log(`[下载] ${fileName} <- ${url}`);
  try {
    await download(url, tmp);
    if (!fs.statSync(tmp).size) throw new Error('下载为空');
    if (want && sha256File(tmp) !== want) throw new Error('SHA256 校验失败，拒绝使用');
    fs.chmodSync(tmp, 0o755);
    fs.renameSync(tmp, cached);
  } catch (e) {
    try { fs.unlinkSync(tmp); } catch {}
    throw e;
  }
  log(`[下载] ${fileName} 完成`);
  return cached;
}


/* ---------------- 内存分档：加载 .so 前给 Go 运行时设限 ----------------
 * 三个 .so 各带一个 Go 运行时，共用进程环境变量，必须在 koffi 加载
 * 第一个 .so 前写进 process.env。只在 cgroup 配额 ≤1GB 时设；用户已
 * 填的不覆盖。档位参考 eishare/Node.js，数值按三运行时共用一组值。 */
function applyMemoryTiers() {
  let limitMB = null;
  try {
    const c = typeof process.constrainedMemory === 'function' ? process.constrainedMemory() : 0;
    if (c > 0) limitMB = Math.round(c / 1048576);
  } catch {}
  if (!limitMB) {
    for (const f of ['/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory/memory.limit_in_bytes']) {
      try {
        const raw = fs.readFileSync(f, 'utf8').trim();
        const b = Number(raw);
        if (raw !== 'max' && Number.isFinite(b) && b > 0 && b < 1024 ** 4) {
          limitMB = Math.round(b / 1048576);
          break;
        }
      } catch {}
    }
  }
  if (!limitMB || limitMB > 1024) return;
  let mem, gogc, procs;
  if (limitMB <= 160) { mem = '32MiB'; gogc = '300'; procs = '1'; }
  else if (limitMB < 256) { mem = '64MiB'; gogc = '250'; procs = '1'; }
  else if (limitMB < 352) { mem = '96MiB'; gogc = '220'; procs = '2'; }
  else if (limitMB < 448) { mem = '128MiB'; gogc = '200'; procs = '2'; }
  else if (limitMB < 576) { mem = '160MiB'; gogc = '200'; procs = '2'; }
  else { mem = '256MiB'; gogc = '200'; procs = '2'; }
  for (const [k, v] of [['GOMEMLIMIT', mem], ['GOGC', gogc], ['GOMAXPROCS', procs]]) {
    if (!env[k]) env[k] = v;
  }
  if (!(env.GODEBUG || '').includes('madvdontneed')) {
    env.GODEBUG = ((env.GODEBUG || '') + ',madvdontneed=1').replace(/^,/, '');
  }
  log(`[内存] cgroup 配额 ${limitMB}MB，分档 GOMEMLIMIT=${env.GOMEMLIMIT} GOGC=${env.GOGC} GOMAXPROCS=${env.GOMAXPROCS}`);
}

/* ---------------- koffi 加载与导出绑定 ----------------
 * Start 类函数按接口约定是非阻塞的（Go 侧内部 goroutine 跑主体），同步
 * 调用只阻塞到 Go 侧完成初始化就返回：实测 StartSingBox 首轮约 140ms、
 * 后续约 5ms（同步绑端口），bot/komari 是起 goroutine 后立即返回。
 * 阻塞风险评估：同步调用期间 Node 事件循环停转，HTTP/看门狗/推送都等着，
 * 所以前提是 Go 侧绝不能在 Start 里等网络/等隧道建好才返回（接口已约定
 * 非阻塞）；本脚本不给 Go 注册任何 JS 回调，Go goroutine 在自己的线程上
 * 跑、不需要 Node 事件循环，不存在回调重入死锁。Status 是纯读状态，
 * 5 秒 poll 一次同步调无压力。若将来某个 Start 可能长时间阻塞，应改用
 * koffi 的 func.async（在 libuv 线程池里调）而不是同步调。 */
// koffi 已在脚本开头为禁止 core dump 提前 require（见文件头下方），
// 这里复用同一实例；开头没装上则在这里重试并 fatal。
function loadKoffi() {
  if (koffi) return koffi;
  try {
    koffi = require('koffi');
  } catch (e) {
    fatal(`[native] 加载 koffi 失败（${e.message}）。本版唯一 npm 依赖是 koffi，` +
      '请先在脚本目录执行 npm install；平台装不了 koffi 就改用 Python 版。');
  }
  return koffi;
}
// 绑定一个 .so 的导出；缺导出直接 fatal 并点名（多半是拿了旧版/POC .so）。
// optionalSigs 缺失只警告降级（如旧版 sbx.so 没有 SingBoxStatus，
// 看门狗跳过 core 检查），不拦启动。
function bindLib(libPath, label, sigs, optionalSigs = {}) {
  let lib;
  try {
    lib = loadKoffi().load(libPath);
  } catch (e) {
    fatal(`[native] 加载 ${label}（${libPath}）失败: ${e.message}` +
      '（架构不对或文件损坏？确认 .so 与本机架构一致）');
  }
  const out = {};
  for (const [key, sig] of Object.entries(sigs)) {
    try {
      out[key] = lib.func(sig);
    } catch (e) {
      fatal(`[native] ${label} 缺少导出 ${sig}（${e.message}）。` +
        '这份 .so 不是完整版构建（POC 版就没有 Status/Generate 导出），请换完整版 .so。');
    }
  }
  for (const [key, sig] of Object.entries(optionalSigs)) {
    try {
      out[key] = lib.func(sig);
    } catch (e) {
      console.error(`[!] [native] ${label} 缺少可选导出 ${sig}，相关功能降级` +
        '（旧版 .so？看门狗将跳过该组件检查）');
    }
  }
  return out;
}

/* ---------------- 身份（UUID / Reality 密钥 / 自签证书，只生成一次） ---------------- */
function loadUuid() {
  if (cfg.UUID) { UUID = cfg.UUID; return; }
  const f = path.join(FP, 'uuid.txt');
  try { UUID = fs.readFileSync(f, 'utf8').trim(); } catch {}
  if (!UUID) {
    UUID = crypto.randomUUID();
    fs.writeFileSync(f, UUID, { mode: 0o600 });
    log('[UUID] 首次生成并保存:', UUID);
  }
}
function ensureCert() {
  const cert = path.join(FP, 'cert.pem');
  const key = path.join(FP, 'private.key');
  const ok = (p) => { try { return fs.statSync(p).size > 0; } catch { return false; } };
  if (ok(cert) && ok(key)) { try { fs.chmodSync(key, 0o600); } catch {} return; }
  // 调 sbx.so 生成，不 exec 外部命令、不用写死的共享私钥
  const rc = native.sbx.GenerateTLSKeyPair(JSON.stringify({ certPath: cert, keyPath: key, serverName: 'bing.com' }));
  if ((rc !== 0 && rc !== 10) || !ok(cert) || !ok(key)) fatal(`[证书] GenerateTLSKeyPair 失败（rc=${rc}），无法启动`);
  try { fs.chmodSync(key, 0o600); } catch {}
  log('[证书] 自签证书已生成并保存');
}
function loadRealityKeys() {
  const f = path.join(FP, 'key.txt');
  let text = '';
  try { text = fs.readFileSync(f, 'utf8'); } catch {}
  if (!text) {
    const rc = native.sbx.GenerateRealityKeyPair(JSON.stringify({ keyPath: f }));
    if (rc !== 0 && rc !== 10) fatal(`[密钥] GenerateRealityKeyPair 失败（rc=${rc}），无法启动`);
    try { fs.chmodSync(f, 0o600); } catch {}
    text = fs.readFileSync(f, 'utf8');
    log('[密钥] Reality 密钥对已生成并保存');
  }
  const priv = (text.match(/PrivateKey:\s*(\S+)/) || [])[1];
  const pub = (text.match(/PublicKey:\s*(\S+)/) || [])[1];
  if (!priv || !pub) fatal('[密钥] Reality 密钥读取失败（key.txt 损坏？），无法启动');
  REALITY = { privateKey: priv, publicKey: pub };
}

/* ---------------- 公网 IP / ISP（同 singbox-js） ---------------- */
const validIpv4 = (ip) => {
  const p = ip.split('.');
  return p.length === 4 && p.every((x) => /^\d+$/.test(x) && Number(x) <= 255);
};
const validIpv6 = (ip) => (ip.match(/:/g) || []).length >= 2 && /^[0-9a-fA-F:.]+$/.test(ip);
async function getPublicIp() {
  for (const u of ['https://ipv4.ip.sb', 'https://api.ipify.org', 'https://ipv4.icanhazip.com']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv4(ip)) return ip; } catch {}
  }
  // 纯 AAAA 探测站：没 v6 的机器必然拿不到，不会误报
  for (const u of ['https://api6.ipify.org', 'https://ipv6.ip.sb', 'https://v6.ident.me']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv6(ip)) return ip; } catch {}
  }
  return '';
}
async function fetchIsp() {
  try {
    const j = JSON.parse(await fetchText('https://speed.cloudflare.com/meta'));
    const isp = `${j.country || ''}-${j.colo || j.asn || ''}`;
    ISP = (!isp || isp === '-' || isp === '0.0-') ? '0.0' : isp;
  } catch { ISP = '0.0'; }
  return ISP;
}

/* ---------------- NaiveProxy 真证书：ACME DNS-01（Node 标准库） ----------------
 * crypto 做 EC 密钥/JWS 签名/证书解析，CSR DER 手写编码，全程不 exec
 * openssl、不引新依赖。流程：CF API 写 _acme-challenge TXT -> LE 验证
 * -> finalize 提交 CSR -> fullchain 存 .npm/naive-cert.pem + naive.key。
 * 思路参考 eishare/Node.js 的 DNS-01 实现，代码为本项目自写。 */
const b64url = (buf) => Buffer.from(buf).toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
function httpReq(urlStr, { method = 'GET', headers = {}, body = null, timeout = 30000 } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(urlStr);
    const lib = u.protocol === 'http:' ? http : https;
    const req = lib.request({
      hostname: u.hostname, port: u.port || (u.protocol === 'http:' ? 80 : 443),
      path: u.pathname + u.search, method,
      headers: { 'User-Agent': BROWSER_UA, ...headers,
        ...(body ? { 'Content-Length': Buffer.byteLength(body) } : {}) },
    }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }));
    });
    req.setTimeout(timeout, () => req.destroy(new Error('请求超时: ' + u.hostname)));
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}
async function cfApi(method, apiPath, body) {
  const res = await httpReq(cfg.CF_API_BASE + apiPath, {
    method, timeout: 20000,
    headers: { Authorization: 'Bearer ' + cfg.CF_API_TOKEN, 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : null,
  });
  let j = null;
  try { j = JSON.parse(res.body); } catch {}
  if (!j || j.success !== true) {
    const detail = j && Array.isArray(j.errors) && j.errors.length
      ? j.errors.map((e) => `${e.code || ''} ${e.message || ''}`.trim()).join('; ')
      : `HTTP ${res.status}`;
    throw new Error('Cloudflare API 失败: ' + detail);
  }
  return j.result;
}
const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));
// DER 小工具（CSR 编码用）
const derLen = (n) => {
  if (n < 128) return Buffer.from([n]);
  const b = [];
  while (n) { b.unshift(n & 0xff); n >>= 8; }
  return Buffer.from([0x80 | b.length, ...b]);
};
const tlv = (tag, content) => Buffer.concat([Buffer.from([tag]), derLen(content.length), content]);
const derSeq = (...parts) => tlv(0x30, Buffer.concat(parts));
const derInt0 = () => Buffer.from([0x02, 0x01, 0x00]);
const OID = {
  ecPub: Buffer.from('06072a8648ce3d0201', 'hex'),
  p256: Buffer.from('06082a8648ce3d030107', 'hex'),
  ecdsaSha256: Buffer.from('06082a8648ce3d040302', 'hex'),
  cn: Buffer.from('0603550403', 'hex'),
  extReq: Buffer.from('06092a864886f70d01090e', 'hex'),
  san: Buffer.from('0603551d11', 'hex'),
};
function makeCsrDer(privateKey, domain) {
  const pubJwk = crypto.createPublicKey(privateKey).export({ format: 'jwk' });
  const pub = Buffer.concat([Buffer.from([0x04]),
    Buffer.from(pubJwk.x, 'base64url'), Buffer.from(pubJwk.y, 'base64url')]);
  const name = derSeq(tlv(0x31, derSeq(OID.cn, tlv(0x0c, Buffer.from(domain)))));
  const spki = derSeq(derSeq(OID.ecPub, OID.p256), tlv(0x03, Buffer.concat([Buffer.from([0]), pub])));
  const san = derSeq(OID.san, tlv(0x04, derSeq(tlv(0x82, Buffer.from(domain)))));
  const attrs = tlv(0xa0, derSeq(OID.extReq, tlv(0x31, derSeq(san))));
  const info = derSeq(derInt0(), name, spki, attrs);
  const sig = crypto.sign('sha256', info, { key: privateKey, dsaEncoding: 'der' });
  return derSeq(info, derSeq(OID.ecdsaSha256), tlv(0x03, Buffer.concat([Buffer.from([0]), sig])));
}
function acmeAccountKey() {
  const f = path.join(FP, 'acme-account.key');
  try { return crypto.createPrivateKey(fs.readFileSync(f, 'utf8')); } catch {}
  const { privateKey } = crypto.generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
  fs.writeFileSync(f, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 });
  try { fs.chmodSync(f, 0o600); } catch {}
  return privateKey;
}
async function issueNaiveCert(domain) {
  const labels = domain.split('.');
  let zoneId = null;
  for (let i = 0; i < labels.length - 1 && !zoneId; i++) {
    const zones = await cfApi('GET', `/zones?name=${labels.slice(i).join('.')}&status=active&per_page=1`);
    if (Array.isArray(zones) && zones.length) zoneId = zones[0].id;
  }
  if (!zoneId) throw new Error(`Cloudflare 账号下未找到 ${domain} 所在的 Zone（查域名与 Token 权限）`);
  const acct = acmeAccountKey();
  const jwk = crypto.createPublicKey(acct).export({ format: 'jwk' });
  const thumb = b64url(crypto.createHash('sha256')
    .update(JSON.stringify({ crv: jwk.crv, kty: jwk.kty, x: jwk.x, y: jwk.y })).digest());
  const dirRes = await httpReq(cfg.ACME_DIRECTORY_URL);
  if (dirRes.status !== 200) throw new Error(`获取 ACME 目录失败: HTTP ${dirRes.status}`);
  const directory = JSON.parse(dirRes.body);
  let nonce = null;
  const refreshNonce = async () => {
    const res = await httpReq(directory.newNonce, { method: 'HEAD' });
    nonce = res.headers['replay-nonce'];
    if (!nonce) throw new Error('ACME 未返回 Replay-Nonce');
  };
  await refreshNonce();
  let accountUrl = null;
  const acmePost = async (url, payload, useJwk = false) => {
    for (let attempt = 0; attempt < 3; attempt++) {
      const protectedHeader = { alg: 'ES256', nonce, url };
      if (useJwk) protectedHeader.jwk = jwk; else protectedHeader.kid = accountUrl;
      const p64 = b64url(Buffer.from(JSON.stringify(protectedHeader)));
      const pay64 = payload === '' ? '' : b64url(Buffer.from(JSON.stringify(payload)));
      const sig = crypto.sign('sha256', Buffer.from(`${p64}.${pay64}`, 'ascii'),
        { key: acct, dsaEncoding: 'ieee-p1363' });
      const res = await httpReq(url, {
        method: 'POST', headers: { 'Content-Type': 'application/jose+json' },
        body: JSON.stringify({ protected: p64, payload: pay64, signature: b64url(sig) }),
      });
      if (res.headers['replay-nonce']) nonce = res.headers['replay-nonce'];
      let j = null;
      try { j = JSON.parse(res.body); } catch {}
      if (res.status >= 200 && res.status < 300) return { res, json: j };
      if (j && String(j.type || '').includes('badNonce') && attempt < 2) { await refreshNonce(); continue; }
      throw new Error(`ACME 请求失败 (${res.status}): ${(j && j.detail) || res.body.slice(0, 200)}`);
    }
    throw new Error('ACME 请求失败: nonce 重试用完');
  };
  const account = await acmePost(directory.newAccount,
    { termsOfServiceAgreed: true, contact: [`mailto:admin@${domain}`] }, true);
  accountUrl = account.res.headers.location;
  if (!accountUrl) throw new Error('ACME 未返回账号地址');
  const orderRes = await acmePost(directory.newOrder,
    { identifiers: [{ type: 'dns', value: domain }] });
  const orderUrl = orderRes.res.headers.location;
  let order = orderRes.json;
  if (!orderUrl || !order || !Array.isArray(order.authorizations) || !order.authorizations.length) {
    throw new Error('ACME 订单创建异常');
  }
  const authzUrl = order.authorizations[0];
  let authz = (await acmePost(authzUrl, '')).json;
  const challenge = (authz.challenges || []).find((c) => c.type === 'dns-01');
  if (!challenge) throw new Error('ACME 未提供 dns-01 验证方式');
  const txtValue = b64url(crypto.createHash('sha256')
    .update(`${challenge.token}.${thumb}`, 'ascii').digest());
  const recordName = `_acme-challenge.${domain}`;
  let txtId = null;
  try {
    const created = await cfApi('POST', `/zones/${zoneId}/dns_records`,
      { type: 'TXT', name: recordName, content: txtValue, ttl: 60 });
    txtId = created && created.id;
    log(`[Naive 证书] 已添加 TXT ${recordName}，等传播...`);
    const waitSec = parseInt(env.ACME_TXT_WAIT_SEC || '120', 10) || 0;
    const deadline = Date.now() + waitSec * 1000;
    while (Date.now() < deadline) {
      try {
        const res = await httpReq(
          `https://cloudflare-dns.com/dns-query?name=${recordName}&type=TXT`,
          { headers: { Accept: 'application/dns-json' }, timeout: 10000 });
        const answers = JSON.parse(res.body).Answer || [];
        if (answers.some((a) => String(a.data || '').replace(/"/g, '').trim() === txtValue)) break;
      } catch {}
      await sleepMs(5000);
    }
    await acmePost(challenge.url, {});
    let dl = Date.now() + 180000;
    while (authz.status === 'pending' || authz.status === 'processing') {
      if (Date.now() > dl) throw new Error('域名验证超时');
      await sleepMs(3000);
      authz = (await acmePost(authzUrl, '')).json;
    }
    if (authz.status !== 'valid') throw new Error(`域名验证未通过: ${authz.status}`);
    dl = Date.now() + 120000;
    while (order.status === 'pending' || order.status === 'processing') {
      if (Date.now() > dl) throw new Error('等待订单就绪超时');
      await sleepMs(3000);
      order = (await acmePost(orderUrl, '')).json;
    }
    if (order.status !== 'ready' && order.status !== 'valid') throw new Error(`订单状态异常: ${order.status}`);
    const { privateKey } = crypto.generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
    order = (await acmePost(order.finalize, { csr: b64url(makeCsrDer(privateKey, domain)) })).json;
    dl = Date.now() + 120000;
    while (order.status === 'pending' || order.status === 'processing') {
      if (Date.now() > dl) throw new Error('证书签发超时');
      await sleepMs(3000);
      order = (await acmePost(orderUrl, '')).json;
    }
    if (order.status !== 'valid' || !order.certificate) throw new Error(`证书签发未完成: ${order.status}`);
    const certRes = await acmePost(order.certificate, '');
    if (!certRes.res.body.includes('BEGIN CERTIFICATE')) throw new Error('下载到的证书内容异常');
    const tmpCert = path.join(FP, '.naive-cert.tmp');
    const tmpKey = path.join(FP, '.naive.key.tmp');
    fs.writeFileSync(tmpKey, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 });
    try { fs.chmodSync(tmpKey, 0o600); } catch {}
    fs.writeFileSync(tmpCert, certRes.res.body);
    fs.renameSync(tmpKey, path.join(FP, 'naive.key'));
    fs.renameSync(tmpCert, path.join(FP, 'naive-cert.pem'));
  } finally {
    if (txtId) { try { await cfApi('DELETE', `/zones/${zoneId}/dns_records/${txtId}`); } catch {} }
  }
}
function naiveCertState() {
  try {
    const certPem = fs.readFileSync(path.join(FP, 'naive-cert.pem'), 'utf8');
    const keyPem = fs.readFileSync(path.join(FP, 'naive.key'), 'utf8');
    const cert = new crypto.X509Certificate(certPem);
    const sans = String(cert.subjectAltName || '').split(',')
      .map((s) => s.trim().replace(/^DNS:/i, '').toLowerCase());
    if (!sans.includes(cfg.NAIVE_DOMAIN)) return { ok: false, days: 0 };
    if (!cert.checkPrivateKey(crypto.createPrivateKey(keyPem))) return { ok: false, days: 0 };
    const days = Math.floor((new Date(cert.validTo).getTime() - Date.now()) / 86400000);
    return { ok: days > 0, days: Math.max(days, 0) };
  } catch { return { ok: false, days: 0 }; }
}
async function ensureNaiveCert() {
  let st = naiveCertState();
  if (st.ok) {
    NAIVE_READY = true;
    log(`[Naive 证书] 复用现有证书（${cfg.NAIVE_DOMAIN}，剩余 ${st.days} 天）`);
    return true;
  }
  log(`[Naive 证书] 为 ${cfg.NAIVE_DOMAIN} 申请真证书（DNS-01，首次约 1-2 分钟）...`);
  try {
    await issueNaiveCert(cfg.NAIVE_DOMAIN);
  } catch (e) {
    console.error(`[!] [Naive] 证书申请失败，跳过 Naive（其他节点不受影响）: ${e.message}`);
    return false;
  }
  st = naiveCertState();
  if (!st.ok) {
    console.error('[!] [Naive] 证书已下载但校验不通过，跳过 Naive');
    return false;
  }
  NAIVE_READY = true;
  log(`[Naive 证书] 申请成功（剩余 ${st.days} 天）`);
  return true;
}
function startNaiveRenewTimer() {
  // 每天查一次：剩余 <30 天续期，成功后重启 sing-box 加载新证书
  setInterval(async () => {
    if (stopping || !NAIVE_READY) return;
    let st = naiveCertState();
    if (st.ok && st.days >= 30) return;
    log(`[Naive 证书] 剩余 ${st.days} 天，开始续期...`);
    try {
      await issueNaiveCert(cfg.NAIVE_DOMAIN);
    } catch (e) {
      warn(`[Naive 证书] 续期失败，保留现有证书明天再试: ${e.message}`);
      return;
    }
    st = naiveCertState();
    if (!st.ok) { warn('[Naive 证书] 续期后校验不通过，保留运行中旧证书'); return; }
    log(`[Naive 证书] 续期成功（剩余 ${st.days} 天），重启 sing-box 加载新证书`);
    try {
      native.sbx.StopSingBox();
      const rc = native.sbx.StartSingBox(JSON.stringify(
        { config: path.join(FP, 'config.json'), workingDir: FP }));
      if (rc !== 0) fatal(`[Naive 证书] sing-box 重启失败 rc=${rc}，退出靠平台拉起`);
    } catch (e) {
      fatal(`[Naive 证书] sing-box 重启出错: ${e.message}，退出靠平台拉起`);
    }
  }, 24 * 3600 * 1000);
}

/* ---------------- sing-box 配置（直连同 singbox-js，Argo 改 VMess+WS） ---------------- */
function buildConfig() {
  const inbounds = [];
  const cert = path.join(FP, 'cert.pem');
  const key = path.join(FP, 'private.key');
  if (PORTS.tuic) {
    inbounds.push({
      type: 'tuic', listen: '::', listen_port: PORTS.tuic,
      users: [{ uuid: UUID, password: UUID }],
      congestion_control: 'bbr',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.hy2) {
    inbounds.push({
      type: 'hysteria2', listen: '::', listen_port: PORTS.hy2,
      users: [{ password: UUID }],
      masquerade: 'https://bing.com',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.reality) {
    inbounds.push({
      type: 'vless', listen: '::', listen_port: PORTS.reality,
      users: [{ uuid: UUID, flow: 'xtls-rprx-vision' }],
      tls: {
        enabled: true, server_name: 'www.nazhumi.com',
        reality: {
          enabled: true,
          handshake: { server: 'www.nazhumi.com', server_port: 443 },
          private_key: REALITY.privateKey, short_id: [''],
        },
      },
    });
  }
  if (PORTS.anytls) {
    inbounds.push({
      type: 'anytls', listen: '::', listen_port: PORTS.anytls,
      users: [{ password: UUID }],
      tls: { enabled: true, server_name: 'www.bing.com', certificate_path: cert, key_path: key },
    });
  }
  if (NAIVE_ON && NAIVE_READY) {
    // NaiveProxy H2(TCP)+H3(UDP) 同端口号，真证书；凭据用 UUID 派生
    const naiveUser = UUID.replace(/-/g, '');
    for (const [network, alpn] of [['tcp', ['h2', 'http/1.1']], ['udp', ['h3']]]) {
      const inbound = {
        type: 'naive', network, listen: '::', listen_port: PORTS.naive,
        users: [{ username: naiveUser, password: UUID }],
        tls: {
          enabled: true, alpn,
          certificate_path: path.join(FP, 'naive-cert.pem'),
          key_path: path.join(FP, 'naive.key'),
        },
      };
      if (network === 'udp') inbound.quic_congestion_control = 'bbr';
      inbounds.push(inbound);
    }
  }
  if (ARGO_ON) {
    // Argo 的 VMess+WS 入站：只听本机，TLS 在 CF 边缘终结，本地不配证书。
    // 链接 path 不能带 ?ed=2560：sing-box 按全路径精确匹配会 404，
    // 早数据走 Sec-WebSocket-Protocol 头。
    inbounds.push({
      type: 'vmess', listen: '127.0.0.1', listen_port: PORTS.argo,
      users: [{ uuid: UUID, alterId: 0 }],
      transport: { type: 'ws', path: '/vmess-argo', max_early_data: 2560, early_data_header_name: 'Sec-WebSocket-Protocol' },
    });
  }
  return { log: { disabled: true }, inbounds, outbounds: [{ type: 'direct' }] };
}

/* ---------------- 链接（直连同 singbox-js 格式，Argo 为 VMess） ---------------- */
function buildLinks() {
  const links = [];
  const host = CUR_IP ? (CUR_IP.includes(':') ? `[${CUR_IP}]` : CUR_IP) : '';
  if (host && PORTS.tuic) {
    links.push(`tuic://${UUID}:${UUID}@${host}:${PORTS.tuic}?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TUIC-${ISP}`);
  }
  if (host && PORTS.hy2) {
    links.push(`hysteria2://${UUID}@${host}:${PORTS.hy2}/?sni=www.bing.com&insecure=1#Hysteria2-${ISP}`);
  }
  if (host && PORTS.reality) {
    links.push(`vless://${UUID}@${host}:${PORTS.reality}?encryption=none&flow=xtls-rprx-vision&security=reality&sni=www.nazhumi.com&fp=firefox&pbk=${REALITY.publicKey}&type=tcp#Reality-${ISP}`);
  }
  if (host && PORTS.anytls) {
    links.push(`anytls://${UUID}@${host}:${PORTS.anytls}?security=tls&sni=www.bing.com&insecure=1#AnyTLS-${ISP}`);
  }
  if (NAIVE_ON && NAIVE_READY) {
    const naiveUser = UUID.replace(/-/g, '');
    links.push(`naive+https://${naiveUser}:${UUID}@${cfg.NAIVE_DOMAIN}:${PORTS.naive}?security=tls&sni=${cfg.NAIVE_DOMAIN}#Naive-H2-${ISP}`);
    links.push(`naive+quic://${naiveUser}:${UUID}@${cfg.NAIVE_DOMAIN}:${PORTS.naive}?congestion_control=bbr&security=tls&sni=${cfg.NAIVE_DOMAIN}#Naive-H3-${ISP}`);
  }
  if (ARGO_ON && ARGO_HOST) {
    const vmess = {
      v: '2', ps: `Argo-${ISP}`, add: cfg.CFIP || ARGO_HOST, port: '443', id: UUID,
      aid: '0', scy: 'auto', net: 'ws', type: 'none', host: ARGO_HOST,
      path: '/vmess-argo', tls: 'tls', sni: ARGO_HOST, fp: 'firefox',
    };
    links.push('vmess://' + Buffer.from(JSON.stringify(vmess)).toString('base64'));
  }
  if (!cfg.QUIET_MODE && links.length) {
    fs.writeFileSync(path.join(FP, 'list.txt'), links.join('\n') + '\n', { mode: 0o600 });
    fs.writeFileSync(path.join(FP, 'sub.txt'), Buffer.from(links.join('\n') + '\n').toString('base64'), { mode: 0o600 });
  }
  return links;
}

/* ---------------- 推送到 cf-node-hub（全量快照） ---------------- */
async function pushLinks(why) {
  if (!cfg.PUSH_TOKEN) return;
  if (!LINKS.length) { warn(`[推送] 暂无链接可推（${why}）`); return; }
  for (let i = 1; i <= 3; i++) {
    try {
      const resp = await postJson(cfg.PUSH_HUB + '/push', cfg.PUSH_TOKEN, { source: NAME, links: LINKS });
      if (!resp.includes('"ok":true')) throw new Error(resp.slice(0, 120) || '无响应');
      LAST_PUSH = new Date();
      log(`[推送] 已推送 [${NAME}] ${LINKS.length} 条节点到 cf-node-hub（${why}）`);
      return;
    } catch (e) {
      warn(`[推送] 第 ${i} 次失败: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  warn('[推送] 推送失败（已重试 3 次），不影响代理运行，下个周期再试');
}

/* ---------------- Argo 临时隧道域名抓取（轮询 argo.log） ---------------- */
function pollArgoLog() {
  const logFile = path.join(FP, 'argo.log');
  setInterval(() => {
    if (stopping) return;
    let tail = '';
    try {
      const buf = fs.readFileSync(logFile);
      tail = buf.subarray(Math.max(0, buf.length - 65536)).toString('utf8');
    } catch { return; }
    // 真临时域名是多单词连字符形式；排除 api.trycloudflare.com（建隧道 API 地址）。
    // 取最后一个匹配 = 日志里最新出现的域名。
    const all = [...tail.matchAll(/https:\/\/((?!api\.)[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com)/g)];
    const host = all.length ? all[all.length - 1][1] : '';
    if (host && host !== ARGO_HOST) {
      ARGO_HOST = host;
      log(`[Argo] 临时隧道域名: ${ARGO_HOST}`);
      LINKS = buildLinks();
      pushLinks('临时域名就绪');
    }
  }, 2000);
}

/* -------- 看门狗：三组件都查 Status，异常 -> fatal 整进程 --------
 * core 是核心组件：停了（Status 1 或 2）节点全断，都触发退出；
 * cloudflared/Komari 只对 2 退出，1 只警告（同原规格）。
 * Naive 续期 Stop+Start 是同步连续调用，事件循环期间看门狗跑不了，
 * 不会误报。旧版 sbx.so 无 SingBoxStatus 时降级跳过 core。 */
function startWatchdog() {
  setInterval(() => {
    if (stopping) return;
    const checks = [];
    if (native.sbx && native.sbx.SingBoxStatus)
      checks.push(['SB', 'sing-box', () => native.sbx.SingBoxStatus()]);
    if (native.bot) checks.push(['AG', 'cloudflared', () => native.bot.CloudflaredStatus()]);
    if (native.komari) checks.push(['KO', 'Komari', () => native.komari.KomariStatus()]);
    for (const [short, label, fn] of checks) {
      let st;
      try { st = fn(); } catch (e) { fatal(`[看门狗] ${label} Status 调用出错: ${e.message}`); }
      compStatus[short] = st;
      if (st === 2 || (short === 'SB' && st === 1)) {
        fatal(`[看门狗] ${label} 已停止（Status=${st}），整进程退出等平台拉起` +
          (label === 'cloudflared' && !ARGO_FIXED ? '（临时隧道日志看 .npm/argo.log）' : ''));
      }
      if (st === 1 && !warnedCleanStop.has(short)) {
        warnedCleanStop.add(short);
        warn(`[看门狗] ${label} 已干净停止（Status=1），不再提供服务；需要恢复请重启整进程`);
      }
    }
  }, 5000);
}

// 伪装页面：根路径/未知路径返回这个静态页（纯内嵌，无外部资源）
const FAKE_PAGE_HTML = "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>小工具箱 · 在线工具与状态</title>\n<style>\nbody{margin:0;font-family:-apple-system,\"Segoe UI\",\"PingFang SC\",\"Microsoft YaHei\",sans-serif;background:#f6f7f9;color:#222}\n.wrap{max-width:760px;margin:0 auto;padding:48px 20px}\nh1{font-size:28px;margin:0 0 8px}\n.sub{color:#666;margin:0 0 32px}\n.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:16px}\n.card h2{font-size:17px;margin:0 0 6px}\n.card p{margin:0;color:#555;line-height:1.6}\n.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22c55e;margin-right:8px}\na{color:#2563eb;text-decoration:none}\na:hover{text-decoration:underline}\n.links a{margin-right:18px}\nfooter{color:#999;font-size:13px;margin-top:36px;text-align:center}\n</style>\n</head>\n<body>\n<div class=\"wrap\">\n<h1>小工具箱</h1>\n<p class=\"sub\">一些日常在线小工具，打开就能用，不用注册。</p>\n<div class=\"card\"><h2><span class=\"dot\"></span>服务状态</h2><p>全部服务运行正常，最近一次巡检无异常。</p></div>\n<div class=\"card\"><h2>常用工具</h2><p class=\"links\"><a href=\"#\">时间戳转换</a><a href=\"#\">JSON 格式化</a><a href=\"#\">文本对比</a><a href=\"#\">二维码生成</a></p></div>\n<div class=\"card\"><h2>关于</h2><p>个人维护的小站，工具都在浏览器本地运行，不收集任何数据。有问题欢迎留言反馈。</p></div>\n<footer>© 2026 小工具箱 · 由一台小服务器默默运行</footer>\n</div>\n</body>\n</html>\n";

/* ---------------- HTTP 小服务（健康检查 + 本地订阅） ---------------- */
function startHttp() {
  const srv = http.createServer((req, res) => {
    const urlPath = (req.url || '/').split('?')[0];
    if (urlPath === '/sub') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(Buffer.from(LINKS.join('\n')).toString('base64'));
    } else if (urlPath === '/links') {
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(LINKS.join('\n'));
    } else {
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(FAKE_PAGE_HTML);
    }
  });
  srv.listen(cfg.PORT, () => log(`[http] 健康检查/订阅服务监听 :${cfg.PORT}（/sub /links）`));
  srv.on('error', (e) => warn('[http] 监听失败:', e.message));
}

/* ---------------- 安静模式状态行 ---------------- */
function statusLine() {
  // SB 实时查 SingBoxStatus（旧 .so 无导出时回退看门狗维护的 compStatus）
  if (native.sbx && native.sbx.SingBoxStatus) {
    try { compStatus.SB = native.sbx.SingBoxStatus(); } catch {}
  }
  const parts = [`SB${compStatus.SB === 0 ? '✓' : '✗'}`];
  if (ARGO_ON) parts.push(`AG${compStatus.AG === 0 ? '✓' : '✗'}`);
  if (KOMARI_ON) parts.push(`KO${compStatus.KO === 0 ? '✓' : '✗'}`);
  if (NAIVE_ON) parts.push(`NV${NAIVE_READY ? '✓' : '✗'}`);
  let body = `[主循环] ${parts.join(' ')}`;
  if (cfg.PUSH_TOKEN) {
    const hhmm = LAST_PUSH
      ? `${String(LAST_PUSH.getHours()).padStart(2, '0')}:${String(LAST_PUSH.getMinutes()).padStart(2, '0')}`
      : '--:--';
    body += ` · 已推送 ${hhmm}`;
  }
  body += ' · 每小时推送一次';
  return `\x1b[1;32m${body}\x1b[0m`;
}

/* ---------------- 主流程 ---------------- */
async function main() {
  if ((cfg.ARGO_AUTH && !cfg.ARGO_DOMAIN) || (!cfg.ARGO_AUTH && cfg.ARGO_DOMAIN)) {
    warn('[Argo] ARGO_AUTH 和 ARGO_DOMAIN 要一起填，只填一个，固定隧道不生效' + (cfg.ARGO_TEMP ? '，走临时隧道' : ''));
  }
  if (cfg.KOMARI_SERVER && cfg.KOMARI_TOKEN && cfg.KOMARI_AD_KEY) {
    warn('[Komari] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效');
  } else if (!KOMARI_ON && (cfg.KOMARI_SERVER || cfg.KOMARI_TOKEN || cfg.KOMARI_AD_KEY)) {
    warn('[Komari] KOMARI_SERVER 必填，且要再配 KOMARI_TOKEN 或 KOMARI_AD_KEY 其一，没配全，跳过 Komari');
  }
  if (cfg.NAIVE) {
    const missing = [['NAIVE_PORT', cfg.NAIVE_PORT], ['NAIVE_DOMAIN', cfg.NAIVE_DOMAIN],
      ['CF_API_TOKEN', cfg.CF_API_TOKEN]].filter(([, v]) => !String(v).trim()).map(([n]) => n);
    if (missing.length) {
      console.error(`[!] [Naive] NAIVE=1 但 ${missing.join('/')} 没填，跳过 Naive（其他节点不受影响）`);
    } else if (!validDomain(cfg.NAIVE_DOMAIN)) {
      console.error(`[!] [Naive] NAIVE_DOMAIN=${cfg.NAIVE_DOMAIN} 不是合法域名，跳过 Naive`);
    } else {
      NAIVE_ON = true;
      PORTS.naive = portEnabled('NAIVE_PORT', cfg.NAIVE_PORT);
      for (const [name, p] of Object.entries(PORTS)) {
        if (name !== 'naive' && p && p === PORTS.naive) fatal(`[配置] 端口 ${p} 被重复启用，无法启动`);
      }
    }
  }
  if (!DIRECT_ON() && !ARGO_ON) fatal('[配置] 没有启用任何端口（直连全为空且 Argo 没开），无法启动');
  log(`[启动] 机器名=${NAME} TUIC=${PORTS.tuic || '关'} HY2=${PORTS.hy2 || '关'} Reality=${PORTS.reality || '关'} AnyTLS=${PORTS.anytls || '关'} Naive=${NAIVE_ON ? cfg.NAIVE_DOMAIN + ':' + PORTS.naive : '关'} Argo=${ARGO_ON ? (ARGO_FIXED ? '固定(' + cfg.ARGO_DOMAIN + ')' : '临时') : '关'} Komari=${KOMARI_ON ? '开' : '关'} 推送=${cfg.PUSH_TOKEN ? '开' : '关'}`);
  startHttp(); // 先占住平台端口，健康检查别超时

  if (!ARCH) fatal(`不支持的架构: ${process.arch}（.so 只提供 amd64/arm64）`);
  // 只取用得上的 .so：sbx 必需，bot 只在 Argo 开时，komari 只在 Komari 开时
  const libPaths = {};
  try {
    libPaths.sbx = await acquireLib('sbx');
    if (ARGO_ON) libPaths.bot = await acquireLib('bot');
    if (KOMARI_ON) libPaths.komari = await acquireLib('komari');
  } catch (e) {
    fatal(`[native] .so 获取失败: ${e.message}（检查 LIB_BASE_URL / 网络，或把 .so 预置到 LIB_DIR / ./lib）`);
  }

  // sbx 的 Generate 导出只在真要生成时才绑：证书/密钥已有时旧 .so 也能跑，
  // 缺导出时在生成那一步给清晰报错（见 bindLib）。
  const sbxSigs = { StartSingBox: 'int StartSingBox(str)', StopSingBox: 'int StopSingBox()' };
  const certFile = path.join(FP, 'cert.pem');
  const keyFile = path.join(FP, 'private.key');
  const certReady = [certFile, keyFile].every((p) => { try { return fs.statSync(p).size > 0; } catch { return false; } });
  if (CERT_ON && !certReady) sbxSigs.GenerateTLSKeyPair = 'int GenerateTLSKeyPair(str)';
  if (PORTS.reality && !fs.existsSync(path.join(FP, 'key.txt'))) {
    sbxSigs.GenerateRealityKeyPair = 'int GenerateRealityKeyPair(str)';
  }
  applyMemoryTiers(); // 必须在加载第一个 .so 前设 Go 运行时环境变量
  native.sbx = bindLib(libPaths.sbx, 'sbx.so', sbxSigs,
    { SingBoxStatus: 'int SingBoxStatus()' });

  loadUuid();
  if (CERT_ON) ensureCert();
  if (PORTS.reality) loadRealityKeys();

  CUR_IP = await getPublicIp();
  if (!CUR_IP && DIRECT_ON()) fatal('[IP] 取不到公网 IP（IPv4、IPv6 都失败），直连端口已启用，无法启动');
  if (!CUR_IP) warn('[IP] 取不到公网 IP，Argo-only 继续运行');
  else log(`[IP] 当前公网 ${CUR_IP.includes(':') ? 'IPv6' : 'IPv4'}: ${CUR_IP}`);
  await fetchIsp();

  if (NAIVE_ON) await ensureNaiveCert(); // 失败降级跳过，不拖垮其他节点
  const configPath = path.join(FP, 'config.json');
  const sbConfig = buildConfig();
  if (!sbConfig.inbounds.length) fatal('[配置] 没有可用入站（直连全关、Naive 证书失败且 Argo 没开），无法启动');
  fs.writeFileSync(configPath, JSON.stringify(sbConfig, null, 2), { mode: 0o600 });
  // config 传配置文件路径（同 POC 接口），workingDir 指 .npm
  const rcSb = native.sbx.StartSingBox(JSON.stringify({ config: configPath, workingDir: FP }));
  if (rcSb !== 0) fatal(`[sing-box] StartSingBox 失败（rc=${rcSb}），无法启动（配置在 .npm/config.json）`);
  compStatus.SB = 0;
  log('[sing-box] 已在进程内启动');

  if (ARGO_ON) {
    native.bot = bindLib(libPaths.bot, 'bot.so', {
      StartCloudflared: 'int StartCloudflared(str)',
      StopCloudflared: 'int StopCloudflared()',
      CloudflaredStatus: 'int CloudflaredStatus()',
    });
    let args;
    if (ARGO_FIXED) {
      args = ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', 'run', '--token', cfg.ARGO_AUTH];
      log(`[Argo] 固定隧道启动中，域名: ${cfg.ARGO_DOMAIN}`); // token 不打日志
    } else {
      // 删旧日志再启：免得抓到上次运行的旧域名
      try { fs.unlinkSync(path.join(FP, 'argo.log')); } catch {}
      args = ['tunnel', '--edge-ip-version', 'auto', '--no-autoupdate', '--protocol', 'http2',
        '--logfile', path.join(FP, 'argo.log'), '--url', `http://localhost:${PORTS.argo}`];
      log('[Argo] 临时隧道启动中，域名抓取轮询 .npm/argo.log');
    }
    const rcAg = native.bot.StartCloudflared(JSON.stringify({ args }));
    if (rcAg !== 0) fatal(`[Argo] StartCloudflared 失败（rc=${rcAg}），无法启动`);
    compStatus.AG = 0;
    if (!ARGO_FIXED) pollArgoLog();
  }

  if (KOMARI_ON) {
    native.komari = bindLib(libPaths.komari, 'komari.so', {
      StartKomari: 'int StartKomari(str)',
      KomariStatus: 'int KomariStatus()',
      // 无 Stop：Komari 没有进程内停机 API，停它等于停整进程（信号处理里注明）
    });
    // --disable-auto-update 防它自更新时 os.Exit 带走整进程；
    // --disable-web-ssh 防 Web SSH spawn shell 子进程破单进程纯度。
    // 自动发现身份文件落在 cwd，已 chdir 到 .npm（见文件头处理）。
    const args = ['-e', cfg.KOMARI_SERVER, '--disable-auto-update', '--disable-web-ssh'];
    if (cfg.KOMARI_TOKEN) args.push('-t', cfg.KOMARI_TOKEN);
    else args.push('--auto-discovery', cfg.KOMARI_AD_KEY);
    const rcKo = native.komari.StartKomari(JSON.stringify({ args }));
    if (rcKo !== 0) fatal(`[Komari] StartKomari 失败（rc=${rcKo}），无法启动`);
    compStatus.KO = 0;
    log('[Komari] 已在进程内启动');
  }

  LINKS = buildLinks();
  if (LINKS.length) log('[链接]\n' + LINKS.join('\n'));
  await pushLinks('启动');
  setInterval(() => {
    (async () => {
      const ip = await getPublicIp();
      if (ip && ip !== CUR_IP) { CUR_IP = ip; await fetchIsp(); LINKS = buildLinks(); }
      pushLinks('每小时');
    })();
  }, 3600 * 1000);
  startWatchdog();
  if (NAIVE_ON) startNaiveRenewTimer();
  log('[主循环] 运行中：进程内三组件 + 看门狗 + 每小时推送');
  if (cfg.QUIET_MODE) {
    console.log(statusLine());
    setInterval(() => {
      if (process.stdout.isTTY) process.stdout.write('\r\x1b[K' + statusLine());
    }, 60 * 1000);
  }
}

function shutdown() {
  if (stopping) return;
  stopping = true;
  // 尽量优雅停：cloudflared / sing-box 有 Stop 就调；Komari 无 Stop，
  // 随整进程退出（这正是它的停机语义）。
  try { if (native.bot) native.bot.StopCloudflared(); } catch {}
  try { if (native.sbx) native.sbx.StopSingBox(); } catch {}
  setTimeout(() => process.exit(0), 300);
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

main().catch((e) => { console.error('[致命错误]', e.message); process.exit(1); });
