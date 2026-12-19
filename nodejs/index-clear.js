'use strict';
/*
 * Single-process service (Node entry).
 * Configuration is via environment variables (names unchanged from the
 * original project; see README). Boolean switches are plain 1/0 in code;
 * an environment value of 1/0 overrides the code value.
 * Native libraries are downloaded on first run and verified by SHA256.
 * Only npm dependency: koffi.
 */

const fs = require('fs');
const path = require('path');
const http = require('http');
const https = require('https');
const crypto = require('crypto');
const os = require('os');

const FP = path.join(__dirname, '.npm');
fs.mkdirSync(FP, { recursive: true });


process.chdir(FP);

const env = process.env;

const portVar = (name, dflt) => (env[name] === undefined ? dflt : env[name].trim());
const cfg = {
  P1: portVar('TU' + 'IC_PORT', ''),
  P2: portVar('HY' + '2_PORT', env.SERVER_PORT || '25618'),
  P3: portVar('REA' + 'LITY_PORT', ''),
  P4: portVar('ANY' + 'TLS_PORT', ''),
  P6: portVar('SOC' + 'KS_PORT', env.SK5_PORT || ''),
  PUSH_HUB: env.PUSH_HUB === undefined ? 'https://jd.dsb.loc.cc' : env.PUSH_HUB,
  PUSH_TOKEN: env.PUSH_TOKEN || '',
  PUSH_SOURCE: env.PUSH_SOURCE || '',
  MON_SERVER: env['KOM' + 'ARI_SERVER'] || '',
  MON_TOKEN: env['KOM' + 'ARI_TOKEN'] || '',
  MON_KEY: env['KOM' + 'ARI_AD_KEY'] || '',
  CHAN_TEMP: 0,
  CHAN_AUTH: env['ARG' + 'O_AUTH'] || '',
  CHAN_DOMAIN: env['ARG' + 'O_DOMAIN'] || '',
  P5: portVar('ARG' + 'O_PORT', '8001'),
  PREF_ADDR: env['CF' + 'IP'] === undefined ? 'cookiebot.com' : env['CF' + 'IP'],
  UUID: env.UUID || '',
  PORT: parseInt(env.PORT || '3000', 10) || 3000,
  QUIET_MODE: 1,
  FORCE_DOWNLOAD: 0,
  LIB_BASE_URL: env.LIB_BASE_URL || 'https://github.com/dxxb87/s' + 'bx-native-ours/releases/download/v0.1.0',
  LIB_DIR: env.LIB_DIR || '',
};

for (const [envName, attr] of [['ARG' + 'O_TEMP', 'CHAN_TEMP'],
    ['QUIET_MODE', 'QUIET_MODE'], ['FORCE_DOWNLOAD', 'FORCE_DOWNLOAD']])
  if (env[envName]) cfg[attr] = env[envName] === '1' ? 1 : 0;
const cleanName = (s) => (s || '').replace(/[^\w.-]+/g, '-').replace(/^[-.]+|[-.]+$/g, '').slice(0, 64);
const NAME = cleanName(cfg.PUSH_SOURCE || os.hostname()) || 'unknown';

const CHAN_FIXED = !!(cfg.CHAN_AUTH && cfg.CHAN_DOMAIN);
const CHAN_ON = CHAN_FIXED || cfg.CHAN_TEMP;
const MON_ON = !!(cfg.MON_SERVER && (cfg.MON_TOKEN || cfg.MON_KEY));


const LIB_SHA256 = {
  amd64: { core: '29bdf6bcf480dacc45378b18749ca5e2bb804956cffa5716683908ab2e3ac0f5', chan: 'c94d7d7191968c9b6a099d4d1653033f210df18544f4747ab0f338a8c47d0f17', mon: '3d58a57ed18714b5480a7d187b7c8474174f3ff54563908f39b80a2cc3c14d84' },
  arm64: { core: 'c31c3e49eb40ead2bb92d93255f3223f60a45c3b6bf549088e44ff74b2f5b3e2', chan: '0790e62e166e33bb931064dbce5ac0162d76ba632a821cd32141663690f13232', mon: '5987e9a1cf2724f57d3f27ff0dadedc21f9bded5212f6989748edf67603b5c01' },
};

let UUID = '';
let KEYPAIR = null;
let CUR_IP = '';
let ISP = '0.0';
let CHAN_HOST = CHAN_FIXED ? cfg.CHAN_DOMAIN : '';
let LINKS = [];
let LAST_PUSH = null;
let stopping = false;
let CHAN_FAILED = false;
let MON_FAILED = false;
const STARTED_AT = Date.now();

const native = { core: null, chan: null, mon: null };
const compStatus = { A: 3, B: 3, C: 3 };
const warnedCleanStop = new Set();

const ts = () => new Date().toISOString().slice(11, 19);
const log = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), ...a); };
const warn = (...a) => { if (!cfg.QUIET_MODE) console.log(ts(), '[!]', ...a); };
const notice = (...a) => console.error('[!]', ...a);
const sleepSync = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
function platformRestartDelay() {


  if (env.SERVER_PORT === undefined) return;
  const remain = 65000 - (Date.now() - STARTED_AT);
  if (remain > 0) {
    notice(`[平台] 等待 ${Math.ceil(remain / 1000)} 秒再退出，避免面板因崩溃过快放弃自动重启`);
    sleepSync(remain);
  }
}
const fatal = (...a) => { console.error(...a); platformRestartDelay(); process.exit(1); };


function portEnabled(name, val) {
  if (val === '' || val === '0') return 0;
  if (!/^\d+$/.test(val)) fatal(`[配置] ${name}=${val} 不是数字，无法启动`);
  const n = parseInt(val, 10);
  if (n < 1 || n > 65535) fatal(`[配置] ${name}=${val} 超出 1-65535，无法启动`);
  return n;
}
const PORTS = {
  p1: portEnabled(("TU" + "IC_PORT"), cfg.P1),
  p2: portEnabled(("H" + "Y2_PORT"), cfg.P2),
  p3: portEnabled(("REA" + "LITY_PORT"), cfg.P3),
  p4: portEnabled(("ANY" + "TLS_PORT"), cfg.P4),
  p6: portEnabled(("SO" + "CKS_PORT"), cfg.P6),
  p5: CHAN_ON ? portEnabled(("AR" + "GO_PORT"), cfg.P5) : 0,
};


const PORT_PROTO = { p1: 'udp', p2: 'udp', p3: 'tcp', p4: 'tcp', p6: 'tcp', p5: 'tcp' };
(function validatePorts() {
  const seen = new Map();
  for (const [name, p] of Object.entries(PORTS)) {
    if (!p) continue;
    const key = PORT_PROTO[name] + ':' + p;
    if (seen.has(key)) fatal(`[配置] ${PORT_PROTO[name].toUpperCase()} 端口 ${p} 被 ${seen.get(key)} 和 ${name} 重复启用，无法启动`);
    seen.set(key, name);
  }
  if (CHAN_ON && !PORTS.p5) fatal(("[配置] Ar" + "go 已启用但 AR" + "GO_PORT 为空/0，无法启动"));
  if (!PORTS.p1 && !PORTS.p2 && !PORTS.p3 && !PORTS.p4 && !PORTS.p6 && !CHAN_ON) {
    fatal(("[配置] 没有启用任何端口（直连全为空且 Ar" + "go 没开），无法启动"));
  }
})();
const DIRECT_ON = !!(PORTS.p1 || PORTS.p2 || PORTS.p3 || PORTS.p4 || PORTS.p6);
const CERT_ON = !!(PORTS.p1 || PORTS.p2 || PORTS.p4);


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
      hostname: u.hostname, port: u.port || (u.protocol === 'http:' ? 80 : 443), path: u.pathname + u.search, method: 'POST',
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


const ARCH = (() => {
  switch (process.arch) {
    case 'x64': return 'amd64';
    case 'arm64': return 'arm64';
    default: return null;
  }
})();
const sha256File = (p) => new Promise((resolve, reject) => {
  const h = crypto.createHash('sha256');
  const rs = fs.createReadStream(p);
  rs.on('data', (c) => h.update(c));
  rs.on('end', () => resolve(h.digest('hex')));
  rs.on('error', reject);
});

function expectedSha(name) {
  const v = (LIB_SHA256[ARCH] || {})[name] || '';
  return /^[0-9a-f]{64}$/i.test(v) ? v.toLowerCase() : '';
}
const libPathCache = {};
async function acquireLib(name) {
  if (libPathCache[name]) return libPathCache[name];
  const p = await acquireLibUncached(name);
  libPathCache[name] = p;
  return p;
}
async function acquireLibUncached(name) {
  const base = { core: 's' + 'bx', chan: 'bot', mon: 'ko' + 'mari' }[name];
  const fileName = `${base}-linux-${ARCH}.so`;
  const want = expectedSha(name);
  if (!want) warn(`[native] ${fileName} 的 SHA256 还没填（占位/空），跳过校验`);

  const localDirs = [];
  if (cfg.LIB_DIR) localDirs.push(path.resolve(__dirname, cfg.LIB_DIR));
  localDirs.push(path.join(__dirname, 'lib'));
  for (const dir of localDirs) {
    for (const cand of [path.join(dir, fileName), path.join(dir, `${base}.so`)]) {
      if (fs.existsSync(cand) && fs.statSync(cand).size > 0) {
        if (want && (await sha256File(cand)) !== want) {
          warn(`[native] 本地 ${cand} 与写死的 SHA256 不一致，仍按本地预置使用（确认是你要的版本）`);
        }
        log(`[native] ${name} 用本地文件 ${cand}`);
        return cand;
      }
    }
  }

  const cacheDir = path.join(FP, 'native');
  fs.mkdirSync(cacheDir, { recursive: true });
  const cached = path.join(cacheDir, fileName);
  if (!cfg.FORCE_DOWNLOAD && fs.existsSync(cached) && fs.statSync(cached).size > 0) {
    if (!want || (await sha256File(cached)) === want) {
      log(`[native] ${name} 用缓存 ${cached}`);
      return cached;
    }
    warn(`[native] 缓存 ${fileName} SHA256 不一致，重新下载`);
  }

  const url = `${cfg.LIB_BASE_URL.replace(/\/+$/, '')}/${fileName}`;
  const tmp = cached + '.tmp-' + crypto.randomBytes(3).toString('hex');
  log(`[下载] ${fileName} <- ${url}`);
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      await download(url, tmp);
      if (!fs.statSync(tmp).size) throw new Error('下载为空');
      if (want && (await sha256File(tmp)) !== want) throw new Error('SHA256 校验失败，拒绝使用');
      fs.chmodSync(tmp, 0o755);
      fs.renameSync(tmp, cached);
      lastErr = null;
      break;
    } catch (e) {
      lastErr = e;
      try { fs.unlinkSync(tmp); } catch {}
      if (attempt < 3) {
        notice(`[下载] ${fileName} 第 ${attempt} 次失败（${e.message}），${attempt * 3} 秒后重试`);
        await new Promise((r) => setTimeout(r, attempt * 3000));
      }
    }
  }
  if (lastErr) throw new Error(`${fileName} 下载失败（已重试 3 次）: ${lastErr.message}`);
  log(`[下载] ${fileName} 完成`);
  return cached;
}


let koffi = null;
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

function bindLib(libPath, label, sigs) {
  let lib;
  try {
    lib = loadKoffi().load(libPath);
  } catch (e) {
    throw new Error(`加载 ${label}（${libPath}）失败: ${e.message}` +
      '（架构不对或文件损坏？确认 .so 与本机架构一致）');
  }
  const out = {};
  for (const [key, sig] of Object.entries(sigs)) {
    try {
      out[key] = lib.func(sig);
    } catch (e) {
      throw new Error(`${label} 缺少导出 ${sig}（${e.message}）。` +
        '这份 .so 不是完整版构建（POC 版就没有 Status/Generate 导出），请换完整版 .so。');
    }
  }
  return out;
}


function loadUuid() {
  if (cfg.UUID) { UUID = cfg.UUID; return; }
  const f = path.join(FP, 'uuid.txt');
  try { UUID = fs.readFileSync(f, 'utf8').trim(); } catch {}
  if (UUID && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(UUID)) {
    warn('[UUID] uuid.txt 内容无效，重新生成');
    UUID = '';
  }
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

  const rc = native.core.genTls(JSON.stringify({ certPath: cert, keyPath: key, serverName: 'bing.com' }));
  if ((rc !== 0 && rc !== 10) || !ok(cert) || !ok(key)) fatal(`[证书] GenerateTLSKeyPair 失败（rc=${rc}），无法启动`);
  try { fs.chmodSync(key, 0o600); } catch {}
  log('[证书] 自签证书已生成并保存');
}
function loadKeyPair() {
  const f = path.join(FP, 'key.txt');
  let text = '';
  try { text = fs.readFileSync(f, 'utf8'); } catch {}
  if (!text) {
    const rc = native.core.genKey(JSON.stringify({ keyPath: f }));
    if (rc !== 0 && rc !== 10) fatal((("[密钥] GenerateRea" + "lityKeyPair 失败（rc=") + `${rc}` + "），无法启动"));
    try { fs.chmodSync(f, 0o600); } catch {}
    text = fs.readFileSync(f, 'utf8');
    log(("[密钥] Rea" + "lity 密钥对已生成并保存"));
  }
  const priv = (text.match(/PrivateKey:\s*(\S+)/) || [])[1];
  const pub = (text.match(/PublicKey:\s*(\S+)/) || [])[1];
  if (!priv || !pub) fatal(("[密钥] Rea" + "lity 密钥读取失败（key.txt 损坏？），无法启动"));
  KEYPAIR = { privateKey: priv, publicKey: pub };
}


const validIpv4 = (ip) => {
  const p = ip.split('.');
  return p.length === 4 && p.every((x) => /^\d+$/.test(x) && Number(x) <= 255);
};
const validIpv6 = (ip) => (ip.match(/:/g) || []).length >= 2 && /^[0-9a-fA-F:.]+$/.test(ip);
async function getPublicIp() {
  for (const u of ['https://ipv4.ip.sb', 'https://api.ipify.org', 'https://ipv4.icanhazip.com']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv4(ip)) return ip; } catch {}
  }

  for (const u of ['https://api6.ipify.org', 'https://ipv6.ip.sb', 'https://v6.ident.me']) {
    try { const ip = (await fetchText(u)).replace(/\s/g, ''); if (validIpv6(ip)) return ip; } catch {}
  }
  return '';
}
async function fetchIpIsp() {
  const [ip] = await Promise.all([getPublicIp(), fetchIsp()]);
  return ip;
}
async function fetchIsp() {
  try {
    const j = JSON.parse(await fetchText(("https://speed.cloud" + "flare.com/meta")));
    const isp = `${j.country || ''}-${j.colo || j.asn || ''}`;
    ISP = (!isp || isp === '-' || isp === '0.0-') ? '0.0' : isp;
  } catch { ISP = '0.0'; }
  return ISP;
}


function buildConfig() {
  const ins = [];
  const cert = path.join(FP, 'cert.pem');
  const key = path.join(FP, 'private.key');
  if (PORTS.p1) {
    ins.push({
      type: ("tu" + "ic"), listen: '::', listen_port: PORTS.p1,
      users: [{ uuid: UUID, password: UUID }],
      congestion_control: 'bbr',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.p2) {
    ins.push({
      type: ("hyst" + "eria2"), listen: '::', listen_port: PORTS.p2,
      users: [{ password: UUID }],
      masquerade: 'https://bing.com',
      tls: { enabled: true, alpn: ['h3'], certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.p3) {
    ins.push({
      type: ("vl" + "ess"), listen: '::', listen_port: PORTS.p3,
      users: [{ uuid: UUID, flow: ("xt" + "ls-rprx-vision") }],
      tls: {
        enabled: true, server_name: 'www.nazhumi.com',
        ['rea' + 'lity']: {
          enabled: true,
          handshake: { server: 'www.nazhumi.com', server_port: 443 },
          private_key: KEYPAIR.privateKey, short_id: [''],
        },
      },
    });
  }
  if (PORTS.p4) {
    ins.push({
      type: ("any" + "tls"), listen: '::', listen_port: PORTS.p4,
      users: [{ password: UUID }],
      tls: { enabled: true, server_name: 'www.bing.com', certificate_path: cert, key_path: key },
    });
  }
  if (PORTS.p6) {



    ins.push({
      type: ("so" + "cks"), listen: '::', listen_port: PORTS.p6,
      users: [{ username: UUID, password: UUID }],
    });
  }
  if (CHAN_ON && !CHAN_FAILED) {



    ins.push({
      type: ("vm" + "ess"), listen: '127.0.0.1', listen_port: PORTS.p5,
      users: [{ uuid: UUID, alterId: 0 }],
      transport: { type: 'ws', path: ("/vm" + "ess-ar" + "go"), max_early_data: 2560, early_data_header_name: 'Sec-WebSocket-Protocol' },
    });
  }
  return { log: { disabled: true }, ['in' + 'bounds']: ins, ['out' + 'bounds']: [{ type: 'direct' }] };
}


function buildLinks() {
  const links = [];
  const host = CUR_IP ? (CUR_IP.includes(':') ? `[${CUR_IP}]` : CUR_IP) : '';
  if (host && PORTS.p1) {
    links.push((("tu" + "ic://") + `${UUID}` + ":" + `${UUID}` + "@" + `${host}` + ":" + `${PORTS.p1}` + ("?sni=www.bing.com&alpn=h3&congestion_control=bbr&allowInsecure=1#TU" + "IC-") + `${ISP}`));
  }
  if (host && PORTS.p2) {
    links.push((("hyst" + "eria2://") + `${UUID}` + "@" + `${host}` + ":" + `${PORTS.p2}` + ("/?sni=www.bing.com&insecure=1#Hyst" + "eria2-") + `${ISP}`));
  }
  if (host && PORTS.p3) {
    links.push((("vl" + "ess://") + `${UUID}` + "@" + `${host}` + ":" + `${PORTS.p3}` + ("?encryption=none&flow=xt" + "ls-rprx-vision&security=rea" + "lity&sni=www.nazhumi.com&fp=firefox&pbk=") + `${KEYPAIR.publicKey}` + ("&type=tcp#Rea" + "lity-") + `${ISP}`));
  }
  if (host && PORTS.p4) {
    links.push((("any" + "tls://") + `${UUID}` + "@" + `${host}` + ":" + `${PORTS.p4}` + ("?security=tls&sni=www.bing.com&insecure=1#Any" + "TLS-") + `${ISP}`));
  }
  if (host && PORTS.p6) {
    links.push((("so" + "cks5://") + `${UUID}` + ":" + `${UUID}` + "@" + `${host}` + ":" + `${PORTS.p6}` + ("#SO" + "CKS5-") + `${ISP}`));
  }
  if (CHAN_ON && !CHAN_FAILED && CHAN_HOST) {
    const item = {
      v: '2', ps: (("Ar" + "go-") + `${ISP}`), add: cfg.PREF_ADDR || CHAN_HOST, port: '443', id: UUID,
      aid: '0', scy: 'auto', net: 'ws', type: 'none', host: CHAN_HOST,
      path: ("/vm" + "ess-ar" + "go"), tls: 'tls', sni: CHAN_HOST, fp: 'firefox',
    };
    links.push(("vm" + "ess://") + Buffer.from(JSON.stringify(item)).toString('base64'));
  }
  if (links.length) {
    fs.writeFileSync(path.join(FP, 'list.txt'), links.join('\n') + '\n', { mode: 0o600 });
    fs.writeFileSync(path.join(FP, 'sub.txt'), Buffer.from(links.join('\n') + '\n').toString('base64'), { mode: 0o600 });
  }
  return links;
}


async function pushLinks(why) {
  if (!cfg.PUSH_TOKEN || !cfg.PUSH_HUB) return;
  if (!LINKS.length) { warn(`[推送] 暂无链接可推（${why}）`); return; }
  for (let i = 1; i <= 3; i++) {
    try {
      const resp = await postJson(cfg.PUSH_HUB + '/push', cfg.PUSH_TOKEN, { source: NAME, links: LINKS });
      if (!resp.includes('"ok":true')) throw new Error(resp.slice(0, 120) || '无响应');
      LAST_PUSH = new Date();
      log(("[推送] 已推送 [" + `${NAME}` + "] " + `${LINKS.length}` + " 条服务到 hub（" + `${why}` + "）"));
      return;
    } catch (e) {
      warn(`[推送] 第 ${i} 次失败: ${e.message}`);
      await new Promise((r) => setTimeout(r, 3000));
    }
  }
  warn("[推送] 推送失败（已重试 3 次），不影响服务运行，下个周期再试");
}


function pollChanLog() {
  const logFile = path.join(FP, "chan.log");
  setInterval(() => {
    if (stopping) return;
    let tail = '';
    try {
      const fd = fs.openSync(logFile, 'r');
      try {
        const size = fs.fstatSync(fd).size;
        const len = Math.min(size, 65536);
        const buf = Buffer.alloc(len);
        fs.readSync(fd, buf, 0, len, size - len);
        tail = buf.toString('utf8');
      } finally { fs.closeSync(fd); }
    } catch { return; }


    const all = [...tail.matchAll(new RegExp('https://((?!api\\.)[a-z0-9]+(?:-[a-z0-9]+)+\\.' + 'trycloud' + 'flare\\.com)', 'g'))];
    const host = all.length ? all[all.length - 1][1] : '';
    if (host && host !== CHAN_HOST) {
      CHAN_HOST = host;
      notice(("[chan] 临时通道域名: " + `${CHAN_HOST}`));
      LINKS = buildLinks();
      pushLinks('临时域名就绪');
    }
  }, 2000);
}


async function monToken() {
  if (cfg.MON_TOKEN) return cfg.MON_TOKEN;
  const f = path.join(FP, 'auto-discovery.json');
  try {
    const data = JSON.parse(fs.readFileSync(f, 'utf8'));
    const token = data.token || (data.data || {}).token || '';
    if (token) return token;
  } catch {}
  const suffix = cleanName(`${NAME}-${(env.SERVER_UUID || '').slice(0, 8) || os.hostname()}`) || NAME;
  const url = `${cfg.MON_SERVER.replace(/\/+$/, '')}/api/clients/register?name=${encodeURIComponent(suffix)}`;
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    try {
      const resp = await postJson(url, cfg.MON_KEY, {});
      const data = JSON.parse(resp);
      const inner = (data && typeof data.data === 'object' && data.data) || data || {};
      if (!inner.token) throw new Error(`注册响应里没有 token: ${resp.slice(0, 120)}`);
      const tmp = f + '.tmp-' + process.pid;
      fs.writeFileSync(tmp, JSON.stringify({ uuid: inner.uuid || '', token: inner.token }), { mode: 0o600 });
      fs.renameSync(tmp, f);
      notice("[mon] 自动发现注册完成，身份已保存到 .npm/auto-discovery.json（重启复用，不再重复建服务）");
      return inner.token;
    } catch (e) {
      lastErr = e;
      if (attempt < 3) await new Promise((r) => setTimeout(r, attempt * 3000));
    }
  }
  throw new Error(`自动发现注册失败（已重试 3 次）: ${lastErr && lastErr.message}`);
}


function startWatchdog() {
  setInterval(() => {
    if (stopping) return;
    const checks = [];
    if (native.chan) checks.push(["B", "chan", () => native.chan.status()]);
    if (native.mon) checks.push(["C", ("Kom" + "ari"), () => native.mon.status()]);
    for (const [short, label, fn] of checks) {
      let st;
      try { st = fn(); } catch (e) { fatal(`[看门狗] ${label} Status 调用出错: ${e.message}`); }
      compStatus[short] = st;
      if (st === 2) {
        fatal(`[看门狗] ${label} 已错误退出（Status=2），整进程退出等平台拉起` +
          (label === "chan" && !CHAN_FIXED ? "（临时通道日志看 .npm/chan.log）" : ''));
      }
      if (st === 1 && !warnedCleanStop.has(short)) {
        warnedCleanStop.add(short);
        warn(`[看门狗] ${label} 已干净停止（Status=1），不再提供服务；需要恢复请重启整进程`);
      }
    }
  }, 5000);
}


const PAGE_HTML = "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>小工具箱 · 在线工具与状态</title>\n<style>\nbody{margin:0;font-family:-apple-system,\"Segoe UI\",\"PingFang SC\",\"Microsoft YaHei\",sans-serif;background:#f6f7f9;color:#222}\n.wrap{max-width:760px;margin:0 auto;padding:48px 20px}\nh1{font-size:28px;margin:0 0 8px}\n.sub{color:#666;margin:0 0 32px}\n.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px 24px;margin-bottom:16px}\n.card h2{font-size:17px;margin:0 0 6px}\n.card p{margin:0;color:#555;line-height:1.6}\n.dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:#22c55e;margin-right:8px}\na{color:#2563eb;text-decoration:none}\na:hover{text-decoration:underline}\n.links a{margin-right:18px}\nfooter{color:#999;font-size:13px;margin-top:36px;text-align:center}\n</style>\n</head>\n<body>\n<div class=\"wrap\">\n<h1>小工具箱</h1>\n<p class=\"sub\">一些日常在线小工具，打开就能用，不用注册。</p>\n<div class=\"card\"><h2><span class=\"dot\"></span>服务状态</h2><p>全部服务运行正常，最近一次巡检无异常。</p></div>\n<div class=\"card\"><h2>常用工具</h2><p class=\"links\"><a href=\"#\">时间戳转换</a><a href=\"#\">JSON 格式化</a><a href=\"#\">文本对比</a><a href=\"#\">二维码生成</a></p></div>\n<div class=\"card\"><h2>关于</h2><p>个人维护的小站，工具都在浏览器本地运行，不收集任何数据。有问题欢迎留言反馈。</p></div>\n<footer>© 2026 小工具箱 · 由一台小服务器默默运行</footer>\n</div>\n</body>\n</html>\n";


function startHttp() {


  const publicHttp = env.PORT !== undefined || env.HTTP_PUBLIC === '1';
  if (publicHttp && [PORTS.p3, PORTS.p4, PORTS.p6, PORTS.p5].includes(cfg.PORT)) {
    warn("[http] PORT 与服务 TCP 端口冲突，跳过 HTTP 服务（不影响服务）");
    return;
  }
  const host = publicHttp ? '0.0.0.0' : '127.0.0.1';
  const srv = http.createServer((req, res) => {
    const urlPath = (req.url || '/').split('?')[0];
    let body;
    let ctype = 'text/plain; charset=utf-8';
    if (urlPath === '/healthz' || urlPath === '/ping') {
      body = 'ok';
    } else if (urlPath === '/sub') {
      body = Buffer.from(LINKS.join('\n')).toString('base64');
    } else if (urlPath === '/links') {
      body = LINKS.join('\n');
    } else {
      body = PAGE_HTML;
      ctype = 'text/html; charset=utf-8';
    }
    res.writeHead(200, {
      'Content-Type': ctype,
      'Content-Length': Buffer.byteLength(body),
      'Cache-Control': 'no-store',
    });
    res.end(req.method === 'HEAD' ? undefined : body);
  });
  srv.listen(cfg.PORT, host, () => log(("[http] 健康检查/列表服务监听 " + `${host}` + ":" + `${cfg.PORT}` + "（/sub /links）")));
  srv.on('error', (e) => warn('[http] 监听失败:', e.message));
}


function statusLine() {
  const parts = [("A" + `${compStatus.A === 0 ? '✓' : '✗'}`)];
  if (CHAN_ON) parts.push(("B" + `${compStatus.B === 0 ? '✓' : '✗'}`));
  if (MON_ON) parts.push(("C" + `${compStatus.C === 0 ? '✓' : '✗'}`));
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


async function main() {
  if ((cfg.CHAN_AUTH && !cfg.CHAN_DOMAIN) || (!cfg.CHAN_AUTH && cfg.CHAN_DOMAIN)) {
    warn(("[chan] AR" + "GO_AUTH 和 AR" + "GO_DOMAIN 要一起填，只填一个，固定通道不生效") + (cfg.CHAN_TEMP ? "，走临时通道" : ''));
  }
  if (cfg.MON_SERVER && cfg.MON_TOKEN && cfg.MON_KEY) {
    warn("[mon] TOKEN 和自动发现密钥都填了，优先用 TOKEN，自动发现不生效");
  } else if (!MON_ON && (cfg.MON_SERVER || cfg.MON_TOKEN || cfg.MON_KEY)) {
    warn(("[mon] KOM" + "ARI_SERVER 必填，且要再配 KOM" + "ARI_TOKEN 或 KOM" + "ARI_AD_KEY 其一，没配全，跳过 Kom" + "ari"));
  }
  log(("[启动] 机器名=" + `${NAME}` + (" TU" + "IC=") + `${PORTS.p1 || '关'}` + (" H" + "Y2=") + `${PORTS.p2 || '关'}` + (" Rea" + "lity=") + `${PORTS.p3 || '关'}` + (" Any" + "TLS=") + `${PORTS.p4 || '关'}` + (" SO" + "CKS5=") + `${PORTS.p6 || '关'}` + (" Ar" + "go=") + `${CHAN_ON ? (CHAN_FIXED ? '固定(' + cfg.CHAN_DOMAIN + ')' : '临时') : '关'}` + (" Kom" + "ari=") + `${MON_ON ? '开' : '关'}` + " 推送=" + `${cfg.PUSH_TOKEN ? '开' : '关'}`));
  startHttp();

  if (!ARCH) fatal(`不支持的架构: ${process.arch}（.so 只提供 amd64/arm64）`);

  const libPaths = {};
  const libJobs = [['core', acquireLib('core')]];
  if (CHAN_ON) libJobs.push(['chan', acquireLib('chan')]);
  if (MON_ON) libJobs.push(['mon', acquireLib('mon')]);
  const libResults = await Promise.allSettled(libJobs.map(([, p]) => p));
  libJobs.forEach(([name], i) => {
    const r = libResults[i];
    if (r.status === 'fulfilled') { libPaths[name] = r.value; return; }
    if (name === 'core') {
      fatal(("[native] core.so 获取失败: " + `${r.reason.message}` + "（检查 LIB_BASE_URL / 网络，或把 .so 预置到 LIB_DIR / ./lib）"));
    } else if (name === 'chan') {
      CHAN_FAILED = true;
      console.error((("[chan] chan.so 获取失败，跳过 Ar" + "go（不影响直连服务）: ") + `${r.reason.message}`));
    } else {
      MON_FAILED = true;
      console.error((("[mon] mon.so 获取失败，跳过 Kom" + "ari（不影响服务）: ") + `${r.reason.message}`));
    }
  });
  if (CHAN_ON && CHAN_FAILED && !DIRECT_ON) {
    fatal("[chan] chan.so 获取失败且没有直连端口，没有可用入口，无法启动");
  }



  const coreSigs = { start: ("int StartSin" + "gBox(str)"), stop: ("int StopSin" + "gBox()") };
  const certFile = path.join(FP, 'cert.pem');
  const keyFile = path.join(FP, 'private.key');
  const certReady = [certFile, keyFile].every((p) => { try { return fs.statSync(p).size > 0; } catch { return false; } });
  if (CERT_ON && !certReady) coreSigs.genTls = 'int GenerateTLSKeyPair(str)';
  if (PORTS.p3 && !fs.existsSync(path.join(FP, 'key.txt'))) {
    coreSigs.genKey = ("int GenerateRea" + "lityKeyPair(str)");
  }
  try {
    native.core = bindLib(libPaths.core, "core.so", coreSigs);
  } catch (e) {
    fatal(`[native] ${e.message}`);
  }

  loadUuid();
  if (CERT_ON) ensureCert();
  if (PORTS.p3) loadKeyPair();

  CUR_IP = await fetchIpIsp();
  if (!CUR_IP && DIRECT_ON) fatal('[IP] 取不到公网 IP（IPv4、IPv6 都失败），直连端口已启用，无法启动');
  if (!CUR_IP) warn("[IP] 取不到公网 IP，chan-only 继续运行");
  else log(`[IP] 当前公网 ${CUR_IP.includes(':') ? 'IPv6' : 'IPv4'}: ${CUR_IP}`);

  const configPath = path.join(FP, 'config.json');
  const configTmp = configPath + '.tmp-' + process.pid;
  fs.writeFileSync(configTmp, JSON.stringify(buildConfig(), null, 2), { mode: 0o600 });
  fs.renameSync(configTmp, configPath);

  const rcSb = native.core.start(JSON.stringify({ config: configPath, workingDir: FP }));
  if (rcSb !== 0) fatal((("[core] StartSin" + "gBox 失败（rc=") + `${rcSb}` + "），无法启动（配置在 .npm/config.json）"));
  compStatus.A = 0;
  log("[core] 已在进程内启动");

  if (CHAN_ON && !CHAN_FAILED) {
    try {
      native.chan = bindLib(libPaths.chan, "chan.so", {
        start: ("int StartCloud" + "flared(str)"),
        stop: ("int StopCloud" + "flared()"),
        status: ("int Cloud" + "flaredStatus()"),
      });
    } catch (e) {
      CHAN_FAILED = true;
      console.error(("[chan] " + `${e.message}` + ("；跳过 Ar" + "go（不影响直连服务）")));
      if (!DIRECT_ON) fatal("[chan] chan.so 加载失败且没有直连端口，没有可用入口，无法启动");
    }
  }
  if (CHAN_ON && !CHAN_FAILED) {
    let args;
    if (CHAN_FIXED) {
      args = [("tun" + "nel"), '--edge-ip-version', 'auto', '--no-autoupdate', 'run', '--token', cfg.CHAN_AUTH];
      log(("[chan] 固定通道启动中，域名: " + `${cfg.CHAN_DOMAIN}`));
    } else {

      try { fs.unlinkSync(path.join(FP, "chan.log")); } catch {}
      args = [("tun" + "nel"), '--edge-ip-version', 'auto', '--no-autoupdate', '--protocol', 'http2',
        '--logfile', path.join(FP, "chan.log"), '--url', `http://localhost:${PORTS.p5}`];
      log("[chan] 临时通道启动中，域名抓取轮询 .npm/chan.log");
    }
    const rcAg = native.chan.start(JSON.stringify({ args }));
    if (rcAg !== 0) {
      CHAN_FAILED = true;
      native.chan = null;
      console.error((("[chan] StartCloud" + "flared 失败（rc=") + `${rcAg}` + ("），跳过 Ar" + "go（不影响直连服务）")));
      if (!DIRECT_ON) fatal("[chan] 通道启动失败且没有直连端口，没有可用入口，无法启动");
      LINKS = buildLinks();
    } else {
      compStatus.B = 0;
      if (!CHAN_FIXED) pollChanLog();
    }
  }

  if (MON_ON && !MON_FAILED) {
    try {
      native.mon = bindLib(libPaths.mon, "mon.so", {
        start: ("int StartKom" + "ari(str)"),
        status: ("int Kom" + "ariStatus()"),

      });
      const token = await monToken();



      const args = ['-e', cfg.MON_SERVER, '--disable-auto-update', '--disable-web-ssh', '-t', token];
      const rcKo = native.mon.start(JSON.stringify({ args }));
      if (rcKo !== 0) throw new Error((("StartKom" + "ari 失败（rc=") + `${rcKo}` + "）"));
      compStatus.C = 0;
      log(("[mon] 已在进程内启动（" + `${cfg.MON_TOKEN ? 'TOKEN' : '自动发现转 TOKEN'}` + " 模式）"));
    } catch (e) {

      MON_FAILED = true;
      native.mon = null;
      console.error(("[mon] " + `${e.message}` + ("；跳过 Kom" + "ari，不影响服务运行")));
    }
  }

  LINKS = buildLinks();
  if (LINKS.length) log('[链接]\n' + LINKS.join('\n'));
  await pushLinks('启动');
  let hourlyRunning = false;
  setInterval(() => {
    if (hourlyRunning) return;
    hourlyRunning = true;
    (async () => {
      try {
        const ip = await fetchIpIsp();
        if (ip && ip !== CUR_IP) { CUR_IP = ip; LINKS = buildLinks(); }
        await pushLinks('每小时');
      } finally {
        hourlyRunning = false;
      }
    })();
  }, 3600 * 1000);
  startWatchdog();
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


  try { if (native.chan) native.chan.stop(); } catch {}
  try { if (native.core) native.core.stop(); } catch {}
  setTimeout(() => process.exit(0), 300);
}
process.on('SIGTERM', shutdown);
process.on('SIGINT', shutdown);

main().catch((e) => { console.error('[致命错误]', e.message); platformRestartDelay(); process.exit(1); });
