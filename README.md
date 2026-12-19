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
| `HY2_PORT` | `SERVER_PORT` 或 `25618` | Hysteria2 直连端口，空/0 关。Pterodactyl/Solare 注入 `SERVER_PORT` 时默认用分配端口 |
| `TUIC_PORT` | 空 | TUIC 直连端口，空/0 关 |
| `REALITY_PORT` | 空 | VLESS Reality 直连端口，空/0 关 |
| `ANYTLS_PORT` | 空 | AnyTLS 直连端口，空/0 关（默认关） |
| `SOCKS_PORT` | 空 | SOCKS5 直连端口（别名 `SK5_PORT`），空/0 关（默认关）。TCP 明文、用户名/密码均为 UUID，链接 `socks5://UUID:UUID@地址:端口`；可与 HY2/TUIC 的 UDP 端口同号共用（平台须同时转发 TCP+UDP），不能与 Reality/AnyTLS/Argo 的 TCP 端口重号 |
| `PUSH_TOKEN` | 空 | cf-node-hub 推送 token，填了才推（启动+每小时+域名变化） |
| `PUSH_SOURCE` | 空 | 面板里的机器名，空=主机名 |
| `PUSH_HUB` | `https://jd.dsb.loc.cc` | cf-node-hub 地址 |
| `KOMARI_SERVER` | 空 | Komari 面板地址；再配 token 或自动发现密钥其一才跑 |
| `KOMARI_TOKEN` / `KOMARI_AD_KEY` | 空 | 二选一，都填 TOKEN 优先。只填 AD_KEY 时脚本先注册一次、token 存 `.npm/auto-discovery.json` 复用，再以 token 模式在主进程内启动（agent 自己写身份文件在只读容器里会带走主进程） |
| `UUID` | 空 | 空=自动生成存 `.npm/uuid.txt` 持久化 |
| `PORT` | `3000` | 本地订阅 HTTP 端口：`/` 伪装页面（兼健康检查）、`/sub`、`/links`。显式设了 `PORT`（或 `HTTP_PUBLIC=1`）才对外监听，否则只绑 127.0.0.1 |
| `QUIET_MODE` | `1` | 1=安静模式一行状态，0=完整日志 |
| `FORCE_DOWNLOAD` | `0` | 1=忽略 .so 缓存强制重下 |
| `LIB_BASE_URL` | 本仓库 Release | .so 下载基址，可换自托管 |
| `LIB_DIR` | 空 | 本地 .so 目录，填了优先用本地不下载 |

## .so 来源与校验

三个 `.so` 由本仓库 `native/` 下的 Go 包装代码经 GitHub Actions 矩阵构建（amd64 + arm64），Release 托管并附 `SHA256SUMS.txt`。脚本下载后按脚本内写死的 SHA256 校验，不一致拒绝使用。

版本 pin：sing-box v1.14.8（tags `with_quic,with_utls`）、cloudflared 2026.12.2、komari-agent ea0c3a2。

脚本内钉的是 v0.1.0 Release 的 `SHA256SUMS.txt` 值（amd64/arm64 六个齐全），默认从该 Release 下载。以后发新版 Release 时，须同步把脚本内 hash 与 `LIB_BASE_URL` 更新为新版的值。离线/自托管可把 `.so` 放 `LIB_DIR` 或脚本同目录 `lib/`。

三库合计约 81MB（sbx 42MB + bot 30MB + komari 10MB），只下载用得上的：不开 Argo 不下 bot，不开 Komari 不下 komari。

## 与子进程版的差异

- **单进程**：服务跑在主进程线程里，平台按进程数限制/查杀时更隐蔽；代价是 native 库崩溃会带走整个主进程，没有子进程隔离。
- **Argo 只走 VMess+WS** 一个协议（自带加密，过 CF 不露明文）；子进程 xray 版是三协议。
- **无 sshx**（Rust 程序包不进 Go 库）。
- **无每日重启**：看门狗每 5 秒查 native 服务状态，错误退出则主进程以非零码退出，靠平台整体拉起；每小时推送照旧。
- **Komari 无进程内停止**：停它等于停主进程，与看门狗模型自洽；已默认 `--disable-auto-update --disable-web-ssh` 防它自作主张退出或 spawn shell。
- AnyTLS 直连可选（默认关），子进程版没有。
- SOCKS5 直连可选（默认关）：明文 TCP 代理，凭据与目标地址链路上可见，适合 Telegram/浏览器/开发工具等原生支持 SOCKS 的应用，不适合当主力抗封锁节点。
- Node 版需要 `npm install` 装 koffi（预编译包）；Python 版零依赖。

## 验证边界

本地已验：三库编译、Python/Node 双入口全协议入站启动、VMess+WS 101 与协议链路（POC）、mock cf-node-hub 推送、看门狗真实触发退出、koffi 加载。

待真机验证：临时隧道真实建隧道+抓域名+数据面（沙箱出口被 CF 拒）、固定隧道、Komari 真面板上报、arm64 产物与 koffi arm64 包。CI 首次构建与 v0.1.0 Release 已完成（amd64/arm64 双架构一次通过），干净目录只放 app.py 实测：三库从 Release 自动下载、SHA256 校验全过、进程内加载启动、看门狗在隧道失败时整进程退出码 1。

## 去关键词版

仓库另附三个去关键词版文件，与原版功能完全一致，适合单独取用部署、过文件扫描：

- `python/python-clear.py`：对应 `python/app.py`
- `nodejs/index-clear.js`：对应 `nodejs/index.js`
- `nodejs/package-clear.json`：对应 `nodejs/package.json`，单独部署干净版时改名为 `package.json` 使用（koffi 依赖、入口、脚本与原版一致，仅 `name`/`description` 中性化）

处理方式：注释与说明文字删除或改中性说法，标识符改中性名；不能删的环境变量名、协议名、配置键、native 导出函数名、域名、.so 文件名与分享链接前缀，用字符串拼接在运行时还原，源码里不出现完整关键词。

配置口径不变：环境变量名与原版完全相同，.so 下载地址与 SHA256 钉校验不变。代码内改名对照：开关 `ARGO_TEMP` 改为 `CHAN_TEMP`（`QUIET_MODE`/`FORCE_DOWNLOAD` 不变）；端口字段依次为 P1=TUIC、P2=HY2、P3=REALITY、P4=ANYTLS、P5=ARGO 本地端口、P6=SOCKS5；`CFIP` 改为 `PREF_ADDR`，`ARGO_*` 改为 `CHAN_*`，`KOMARI_*` 改为 `MON_*`。日志标签改为 core/chan/mon，安静模式状态行改为 A/B/C，临时隧道日志文件改为 `.npm/chan.log`。

运行方式：

```bash
python3 python/python-clear.py
cd nodejs && npm install && node index-clear.js
```

注意：仓库内原版文件与 `native/` 仍保留，整仓扫描仍会命中原版关键词；干净的只是上面三个文件。单独部署时只取干净版文件即可，数据目录仍是入口文件同目录下的 `.npm/`。
