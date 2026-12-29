# sbx-native-ours — 单进程 native 版节点脚本

参照 eooce/sbx-native 的单进程思路，但动态库全部自己编译：sing-box、cloudflared、Komari agent 三个 Go 程序编成 c-shared 动态库（`.so`），加载进 Python / Node 主进程的线程里运行，`ps` 只看到一个进程，没有常驻子进程。

## 结构

```
native/sbx/      sing-box 包装（StartSingBox/StopSingBox + 证书/Reality 密钥生成导出）
native/bot/      cloudflared 包装（Start/Stop/Status，os.Exit 拦截）
native/komari/   Komari agent 包装（Start/Status，无进程内 Stop）
python/app.py    Python 入口（ctypes，零 pip 依赖）
nodejs/index.js  Node 入口（唯一 npm 依赖 koffi）
.github/workflows/build.yml  amd64/arm64 矩阵构建，tag 触发发 Release
POC-REPORT.md    可行性验证报告
tests/           本地冒烟测试（非交付物）
```

## 用法

Python 版（零依赖）：

```bash
ARGO_TEMP=1 PUSH_TOKEN=xxx PUSH_SOURCE=my-machine python3 app.py
```

Node 版（先装 koffi）：

```bash
cd nodejs && npm install
ARGO_TEMP=1 PUSH_TOKEN=xxx PUSH_SOURCE=my-machine node index.js
```

也可以把配置直接写进脚本配置段：开关是光数字 `1`/`0`（1=开、0=关），环境变量填了 1/0 时听环境变量的，没填才看代码里的数字。

## 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `ARGO_TEMP` | `0` | 1=临时隧道（随机 trycloudflare 域名）；固定隧道填下面两个 |
| `ARGO_AUTH` + `ARGO_DOMAIN` | 空 | 都填=固定隧道，优先于临时 |
| `ARGO_PORT` | `8001` | Argo 本地 VMess+WS 入站端口，只听 127.0.0.1 |
| `CFIP` | `cookiebot.com` | Argo 链接优选地址，只套地址、sni/host 保持隧道域名；显式填空禁用 |
| `HY2_PORT` | `25618` | Hysteria2 直连端口，空/0 关 |
| `TUIC_PORT` | 空 | TUIC 直连端口，空/0 关 |
| `REALITY_PORT` | 空 | VLESS Reality 直连端口，空/0 关 |
| `ANYTLS_PORT` | 空 | AnyTLS 直连端口，空/0 关（默认关） |
| `NAIVE` | `0` | 1=开 NaiveProxy 直连（H2 TCP + H3 UDP 同端口号，真证书） |
| `NAIVE_PORT` | 空 | NaiveProxy 端口，空/0 关（与 `NAIVE=1` 同时满足才跑） |
| `NAIVE_DOMAIN` | 空 | NaiveProxy 域名，A/AAAA 灰云直连本机，证书签这个域名 |
| `CF_API_TOKEN` | 空 | Cloudflare API Token（DNS 编辑权限），DNS-01 申请/续期真证书；缺一或证书失败降级跳过 Naive |
| `PUSH_TOKEN` | 空 | cf-node-hub 推送 token，填了才推（启动+每小时+域名变化） |
| `PUSH_SOURCE` | 空 | 面板里的机器名，空=主机名 |
| `PUSH_HUB` | `https://jd.dsb.loc.cc` | cf-node-hub 地址 |
| `KOMARI_SERVER` | 空 | Komari 面板地址；再配 token 或自动发现密钥其一才跑 |
| `KOMARI_TOKEN` / `KOMARI_AD_KEY` | 空 | 二选一，都填 TOKEN 优先 |
| `UUID` | 空 | 空=自动生成存 `.npm/uuid.txt` 持久化 |
| `PORT` | `3000` | 本地订阅 HTTP 端口：`/` 伪装页面（兼健康检查）、`/sub`、`/links` |
| `QUIET_MODE` | `1` | 1=安静模式一行状态，0=完整日志 |
| `FORCE_DOWNLOAD` | `0` | 1=忽略 .so 缓存强制重下 |
| `LIB_BASE_URL` | 本仓库 Release | .so 下载基址，可换自托管 |
| `LIB_DIR` | 空 | 本地 .so 目录，填了优先用本地不下载 |

## .so 来源与校验

三个 `.so` 由本仓库 `native/` 下的 Go 包装代码经 GitHub Actions 矩阵构建（amd64 + arm64），Release 托管并附 `SHA256SUMS.txt`。脚本下载后按脚本内写死的 SHA256 校验，不一致拒绝使用。

版本 pin：sing-box v1.14.8（tags `with_quic,with_utls`）、cloudflared 2026.12.2、komari-agent ea0c3a2。

脚本默认从 v0.2.0 Release 下载；脚本内 hash 待 v0.2.0 Release 发出后回填其 `SHA256SUMS.txt` 值（现为 v0.1.0 旧值占位）。以后发新版 Release 时，须同步把脚本内 hash 与 `LIB_BASE_URL` 更新为新版的值。离线/自托管可把 `.so` 放 `LIB_DIR` 或脚本同目录 `lib/`。

三库合计约 81MB（sbx 42MB + bot 30MB + komari 10MB），只下载用得上的：不开 Argo 不下 bot，不开 Komari 不下 komari。

## 与子进程版的差异

- **单进程**：服务跑在主进程线程里，平台按进程数限制/查杀时更隐蔽；代价是 native 库崩溃会带走整个主进程，没有子进程隔离。
- **Argo 只走 VMess+WS** 一个协议（自带加密，过 CF 不露明文）；子进程 xray 版是三协议。
- **无 sshx**（Rust 程序包不进 Go 库）。
- **无每日重启**：看门狗每 5 秒查三组件（sing-box core / cloudflared / Komari）Status，core 停了（干净停或错误退出）或隧道/Komari 错误退出则主进程以非零码退出，靠平台整体拉起，不假活；每小时推送照旧。
- **禁止 core dump**：双入口启动最早处强制 `RLIMIT_CORE=0`（无开关），native 崩溃不留几百 MB 的 core 文件吃磁盘配额。
- **Komari 无进程内停止**：停它等于停主进程，与看门狗模型自洽；已默认 `--disable-auto-update --disable-web-ssh` 防它自作主张退出或 spawn shell。
- AnyTLS 直连可选（默认关），子进程版没有。
- NaiveProxy 直连可选（默认关）：Cloudflare DNS-01 + Let's Encrypt 真证书（纯标准库 ACME，不 exec openssl），H2/H3 同端口，剩余 <30 天自动续期并重启 sing-box 加载；思路吸收自 eishare/Node.js。XHTTP 直连 sing-box 无此 transport，留待二期加 Xray 库。
- 内存分档：cgroup 配额 ≤1GB 时加载 .so 前给进程内 Go 运行时设 GOMEMLIMIT/GOGC/GOMAXPROCS。
- Node 版需要 `npm install` 装 koffi（预编译包）；Python 版零依赖。

## 验证边界

本地已验：三库编译、Python/Node 双入口全协议入站启动、VMess+WS 101 与协议链路（POC）、mock cf-node-hub 推送、看门狗真实触发退出、koffi 加载。Naive：现有 .so（with_quic,with_utls）直接带 naive 入站无需重编，mock ACME+CF 全流程申请/链接/推送双入口通过，入站 TLS ALPN h2 探活通过。

待真机验证：临时隧道真实建隧道+抓域名+数据面（沙箱出口被 CF 拒）、固定隧道、Komari 真面板上报、arm64 产物与 koffi arm64 包、Naive 真域名 DNS-01 申请与客户端（v2rayN 等）真连接、证书续期重启。CI 首次构建与 v0.1.0 Release 已完成（amd64/arm64 双架构一次通过），干净目录只放 app.py 实测：三库从 Release 自动下载、SHA256 校验全过、进程内加载启动、看门狗在隧道失败时整进程退出码 1。
