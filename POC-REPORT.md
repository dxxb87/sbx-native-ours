# sbx-native-ours POC 报告（2026-12-18）

验证「自己编译 Go 包装库」路线。环境：沙箱 x86_64、gcc 13.3、Python 3.12、自下载 Go 1.27.5。

## 1. sing-box 库 sbx.so — 通

- 包装代码自写（poc-sbx/main.go，约 90 行）：导出 `StartSingBox(payload JSON)` / `StopSingBox()`，
  内部用官方 module `github.com/sagernet/sing-box v1.14.8`（与现用版本一致）的 `box.New + Start/Close`，
  `include.Context` 注册协议，配置 JSON 解析同官方 cmd。
- build tags：`with_quic,with_utls`（HY2/TUIC 靠 with_quic）。官方默认 tags 还含
  gvisor/wireguard/tailscale/clash_api/cloudflared 等十余个，不带可大幅减小体积；
  注意 sing-box 1.14 起自带 `with_cloudflared` 入站（token 固定隧道、流量直接进路由），
  不支持 quick tunnel，不能替代 bot.so，但固定隧道场景可省一个库。
- 产物：sbx.so 42MB（-s -w 后；官方全 tags 二进制 79MB）。
- 构建耗时：首次 go mod tidy 8 分钟（依赖下载约 2.7GB），首次编译约 3 分钟（中途因 /tmp 512MB
  tmpfs 写满失败，GOTMPDIR 指到工作目录后 23 秒完成，缓存已热）。

## 2. Python ctypes 加载 + 10 次 Stop/Start — 通

- VMess+WS 入站 127.0.0.1:18001 + direct 出站，ctypes.CDLL 进程内启动。
- 10/10 循环干净：每轮 start_rc=0、WS 升级探针返回 `HTTP/1.1 101 Switching Protocols`、
  stop_rc=0、停后端口确认关闭。首轮启动 201ms，后续 3-11ms；stop 0-1ms。
- 内存：基线 RSS 21.0MB → 运行中 47.3MB → 第 10 轮 48.8MB，10 轮只涨约 1.5MB，无明显泄漏。
- 协议层全链路：官方 sing-box 1.14.8 客户端 socks → VMess+WS → 本地 HTTP，
  返回预期标记，CHAIN OK。验证到真实 VMess 通道，不只是端口在听。

## 3. cloudflared 库 bot.so — 编译通，quick tunnel 沙箱内 403（环境问题）

- 官方仓库 tunnel 逻辑在可 import 的 `cmd/cloudflared/tunnel` 包（非 internal、非 main），
  包装层构造 cli.App（tunnel.Flags/Commands/TunnelCommand）+ graceShutdown 通道停机，
  payload 传 args 数组。无需改源码 vendoring。
- 踩坑：cloudflared go.mod 里有 replace（urfave/cli 换 ipostelnik fork、quic-go 换
  cloudflare fork 等），依赖的 replace 对消费者不生效，必须抄进自己的 go.mod；
  不抄 cli 的 replace 直接编译失败（altsrc.ApplyInputSource undefined）。
  quic-go 的 replace 本次没抄也编过了，但为与官方行为一致正式版应抄全。
- 产物：bot.so 30MB。版本 pin 用 pseudo-version（其 release 号 2026.12.2 非 semver，
  go mod 解析为 commit pseudo-version，正式版要 pin commit）。
- 实测：同进程 sbx.so+bot.so 启动 quick tunnel，日志到
  `Requesting new quick Tunnel on trycloudflare.com...` 后
  `quick tunnel provisioning failed with status 403`——沙箱共享出口 IP 被 CF 拒，
  是已知环境问题，不是代码问题；域名没抓到，隧道数据面未验证。
- 重要发现：错误路径默认会 os.Exit(1) 带走 Python 主进程（urfave/cli 的
  HandleExitCoder→OsExiter）。包装层设 `cli.OsExiter` 拦截后进程存活、
  错误回到 goroutine，看门狗能接管。正式版必须带这个拦截。
- StopCloudflared（关 graceShutdown 通道）因隧道没建起来未实测。

## 4. Komari agent 库 komari.so — 编译+加载通，停机是短板

- 官方仓库 main.go 只是调 `cmd.Execute()`（cobra），cmd 包可 import；
  包装层设 os.Args 后 goroutine 跑 Execute。产物 komari.so 9.6MB（本地 replace HEAD ea0c3a2；
  仓库无 release tag，正式版 pin commit pseudo-version）。
- 实测：ctypes 加载、假 endpoint 启动，正常采集挂载点/网卡、尝试连接，
  6 秒后主进程存活（10 线程）。未连真实面板验证上报。
- 短板：没有进程内 Stop API。它的停机路径是信号→shutdown coordinator→os.Exit，
  自动更新触发也是 os.Exit(42)。在单进程里这意味着：停 Komari = 停整个主进程
  （与看门狗/平台拉起模型倒是自洽），且必须传 --disable-auto-update 防它自作主张退出。
  Web SSH 终端功能被使用时会 spawn shell 子进程，单进程纯度在那一刻破功（可 --disable-web-ssh）。

## 5. 产物与交叉编译

| 库 | 大小 | 说明 |
|---|---|---|
| sbx.so | 42MB | sing-box v1.14.8，tags with_quic,with_utls |
| bot.so | 30MB | cloudflared 2026.12.2（commit 73fc76d） |
| komari.so | 9.6MB | komari-agent HEAD ea0c3a2 |
| 合计 | 约 82MB | 运行时下载量，平台磁盘/流量要考虑 |

- Go 版本：工具链 1.27.5；sing-box v1.14.8 的 go.mod 要求 go 1.26.0。
- arm64 交叉编译：c-shared 必须有目标架构 C 工具链。沙箱只有 clang 无 arm64 sysroot，
  实测失败（bits/libc-header-start.h not found）。GitHub Actions 方案：
  用 ubuntu-24.04-arm 原生 runner，或 amd64 runner 上 apt 装 gcc-aarch64-linux-gnu
  并设 CC=aarch64-linux-gnu-gcc，矩阵构建 amd64/arm64 两套 .so 发 Release，
  脚本按架构下载 + SHA256 钉校验。

## 结论

路线成立，值得继续。三个库都能自己编、进程内加载，sing-box 的 Stop/Start
循环和 VMess 通道都实测干净。

完整版还要解决：
1. bot.so 在真实网络验证 quick tunnel 建隧道+抓域名+数据面（沙箱 403 验不了），
   以及 StopCloudflared 优雅停机实测。
2. 三个库合并成一个 .so 还是三个分开：合并可共享 Go runtime 减小总大小，
   但 sing-box/cloudflared 依赖版本冲突风险（quic-go fork 等）要实测。
3. Node 版 koffi 加载同三个 .so 的验证（本次只验了 Python ctypes）。
4. GitHub Actions 矩阵构建 + Release 托管 + 脚本钉 SHA256。
5. Komari 停机语义定版（接受停=整进程退出）、--disable-auto-update/--disable-web-ssh 默认值。
6. 82MB 下载体积对小磁盘 PaaS 的影响，及缓存策略。
