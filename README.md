# FnSVN

为飞牛 fnOS 打造的原生 Subversion 管理应用。FnSVN 以 FPK 应用包安装，自带 Python 与 Subversion 运行库，在应用中心完成启动、停止和运行状态检查，并通过中文 Web 控制台管理仓库、SVN 账户与访问权限。

当前版本：**0.7.9** · 平台：**x86-64 fnOS**（ARM64 为实验性支持，尚需实机验证） · 许可协议：**MIT**

![FnSVN 管理界面](docs/images/UI1.png)

[安装](#安装) · [快速开始](#快速开始) · [功能使用](#功能使用) · [备份与恢复](#数据与运维) · [常见问题](#常见问题) · [开发与测试](#本地开发与测试)

## 功能

- **仓库管理**：创建仓库（可选自动初始化 `trunk / branches / tags` 标准目录）、随时启用/停用仓库、查看仓库磁盘占用与一键 `svnadmin verify` 完整性体检、浏览文件和分页查询提交历史；支持按作者和日期筛选、查看变更文件、文本版本比较及提交活动热力图。
- **文件锁管理**：查看仓库中当前被锁定的文件（路径、锁定人、锁定时间与备注），支持单个或全部强制解锁（`svnadmin lslocks` / `rmlocks`）。
- **账户与授权**：管理 SVN 账户和用户组，为仓库及子目录设置权限，并预览已保存配置的生效权限。
- **提交规则与通知**：配置提交说明最少字符数、提交说明正则表达式、单文件大小上限（MB）、禁止提交的文件后缀或目录名（如 `.tmp`、`node_modules`）以及 HTTP 通知，同时保留已有仓库 hooks。
- **备份**：为单个仓库生成完整 SVN dump，在线查看备份列表（含创建时间与大小）、下载、在线恢复为新仓库或删除旧备份。
- **接管已有仓库**：扫描飞牛上的绝对目录，识别标准服务端仓库，通过 `svnadmin hotcopy` 复制接管；源仓库保持不变。
- **存储迁移**：在系统设置中切换仓库目录时暂停 SVN，复制并核对 UUID 与最新版本后切换；失败时恢复原配置和原服务。
- **Web 管理安全**：首次使用创建管理员，密码使用 scrypt 散列保存；支持登录会话、登录限速、CSRF 请求标记和可选的 Web 登录验证开关。
- **原生集成**：提供飞牛应用中心入口、iframe 管理页、安装/升级/配置向导，以及独立的服务日志和持久化数据目录。

## 环境要求

- x86-64 或 ARM64（aarch64）架构的飞牛 fnOS 设备，国内版最低版本 `1.1.3100`（按官方统一网关 Native 案例声明）。ARM64 构建为实验性支持，尚需真实设备验证，不支持 32 位 ARM。
- 配置的 SVN 端口保持空闲，端口范围为 `1024–65535`；Web 管理界面通过飞牛统一网关访问，不占用独立 TCP 端口。
- 自定义仓库目录需要事先授予 `fnsvn` 应用用户读写权限。

安装包包含对应架构的 Debian 12 Python 3.11、Subversion 及私有动态库，无需在 NAS 上额外安装运行环境，也不会修改系统级软件包。

## 安装

从 [Releases](https://github.com/Rogue324/fnsvn/releases) 查看是否有适合设备架构的已发布 FPK；如果没有，可通过 [GitHub Actions](#github-actions-构建) 获取构建产物，或使用源码自行构建。Actions 产物不等同于经过实机验证的正式发布包。

本地构建示例：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-fpk.ps1
```

默认产物为 `dist/fnsvn-amd64.fpk`；ARM64 构建使用 `-Architecture arm64`，产物为 `dist/fnsvn-arm64.fpk`。两者只能用于对应架构，ARM64 尚需实机验证。在飞牛应用中心选择手动安装并上传对应文件，然后按向导完成配置：

1. 设置 SVN 端口，默认 `3690`。
2. 选择是否启用 Web 登录验证，默认启用。
3. 启动 FnSVN，从应用卡片或桌面入口打开管理页。Web 地址为飞牛当前访问地址下的 `/app/fnsvn`，局域网与公网远程入口均复用飞牛的域名、协议和会话校验。

首次安装默认使用应用私有的 `data/repos` 作为仓库目录；如需自定义，可在安装后的网页「系统设置」中修改。

飞牛统一网关先校验 NAS 登录会话，FnSVN 再按应用设置校验 Web 管理权限。启用 Web 登录验证时，首次打开管理页需要创建 Web 管理员；该账户与 NAS 账户、SVN 客户端账户相互独立。网关确认 NAS 用户已登录，不会自动授予 FnSVN 管理权限。

## 快速开始

1. 在「仓库管理」中新建仓库。
2. 在「SVN 账户」中创建客户端账户。
3. 打开仓库的「访问权限」，为用户授予只读或读写权限。新仓库默认拒绝所有客户端访问，包括匿名访问。
4. 复制管理页显示的应用连接地址，在 TortoiseSVN 或命令行中检出：

```bash
svn checkout svn://NAS地址:3690/仓库名
```

默认端口 `3690` 在生成的地址中可以省略；使用其他端口时会保留端口，例如 `svn://NAS地址:13690/仓库名`。

如需使用 **HTTP 协议**（Apache `mod_dav_svn`），可在安装/配置向导或网页「系统设置」中开启「启用 HTTP 协议访问（http://）」并设置 HTTP 端口（默认 `3691`，不能与 `svn://` 端口相同）。启用后可通过以下地址检出和提交，与 `svn://` 共享同一套 SVN 账户、用户组及目录权限：

```bash
svn checkout http://NAS地址:3691/svn/仓库名
```

飞牛统一网关承载 Web 管理界面的 HTTP 请求，不转发 `svn://` TCP 连接，也不代理 HTTP SVN 端口。远程检出和提交仍需确保 SVN 客户端可通过 VPN、反向代理或其他受控网络连接到配置的 SVN / HTTP 端口；仅能远程打开飞牛桌面不代表 SVN 端口可达。

## 功能使用

### 查看提交和热力图

打开「仓库管理」，进入目标仓库：

- 「文件浏览」用于查看仓库目录；文件下载、修改和提交请使用 SVN 客户端。
- 「提交日志」支持按作者名称和日期筛选，点击版本号查看变更文件；选择文件后可填写两个版本号，查看文本差异。
- 「提交热力图」显示最近 365 天每天的提交次数，可按提交人筛选。日期按 **UTC** 统计，北京时间凌晨的提交可能落在前一天。统计入口位于单个仓库，当前 SVN 账户列表不提供跨仓库的历史总数。

### 设置用户组与目录权限

1. 在「SVN 账户」中创建账户与用户组（勾选成员并保存）。用户组在所有仓库共享。
2. 进入目标仓库的「访问权限」，在「仓库根目录权限」中为账户或用户组设置权限并保存。
3. 如需按目录细分授权，在「子目录授权」中添加以 `/` 开头的子目录（例如 `/trunk/project`），为账户或用户组设置权限并保存；未单独设置的目录会继承上级权限。
4. 在「实际生效权限预览」选择账户、输入路径并查询。预览读取**已保存**的配置，修改后请先保存，再用 SVN 客户端验证实际读写权限。

### 提交规则与 HTTP 通知

在仓库详情中打开「提交规则与通知」。提交说明最少字符数设为 `0` 时不限制长度；不满足设置的提交会被拒绝。填写通知地址后，提交完成时向该地址发送 `application/json` POST，例如：

```json
{"repository":"project","revision":12,"author":"alice","message":"修复登录问题"}
```

通知失败不会撤销已完成的提交，当前没有通知重试或投递状态界面。FnSVN 会保留已有的 `pre-commit` 和 `post-commit` hooks，并先执行原 hook；原 hook 失败时 FnSVN 对应规则不会继续执行。已有 hook 及其依赖应在迁移和升级后检查。

## 已有仓库迁移

在「仓库管理」中选择「扫描已有仓库」，填写飞牛上的绝对路径。FnSVN 会识别含有 `format`、`db`、`conf` 的服务端仓库，并显示 UUID 与版本号。

接管过程会复制仓库到 FnSVN 的仓库目录，保留版本历史和 UUID，源仓库不会被移动或改写。复制完成后：

- 客户端认证切换为 FnSVN 账户体系，需要重新授权。
- 原认证配置保留为 `conf/svnserve.conf.before-fnsvn`。
- 原仓库后续的新提交不会自动同步，切换前应停止向旧仓库写入。
- 已有 hooks 会随仓库复制，并将在 FnSVN 应用用户身份下执行，需要自行检查其依赖。

## 数据与运维

在常规 fnOS 安装中：

| 内容 | 路径 |
| --- | --- |
| 应用代码与运行库 | `$TRIM_APPDEST` |
| 应用数据 | `$TRIM_PKGVAR/data` |
| 服务设置 | `$TRIM_PKGVAR/service-settings.json` |
| 服务日志 | `$TRIM_PKGVAR/logs/fnsvn.log` |
| 默认仓库目录 | `$TRIM_PKGVAR/data/repos` |
| dump 备份 | `$TRIM_PKGVAR/data/backups` |
| 删除仓库回收区 | `$TRIM_PKGVAR/data/deleted` |

应用数据目录中的 `config/` 保存管理员密码散列、SVN 账户和授权配置。svnserve 的内置认证需要可恢复的客户端密码，因此 SVN 密码以私有文件权限保存；请限制该目录的访问。

升级前应停止应用，并备份整个数据目录、`service-settings.json` 和自定义仓库目录。单个仓库的 dump 不包含账户、授权配置和其他仓库，不能替代整应用备份。

删除仓库时，FnSVN 会直接永久删除该仓库目录及其版本历史；dump 备份不会随删除操作移除。

### 恢复 dump

请在独立目录中验证恢复，不要直接覆盖正在服务的仓库：

```bash
svnadmin create /path/to/restored-repo
svnadmin load /path/to/restored-repo < project.svndump
svnadmin verify /path/to/restored-repo
```

## 安全说明

- Web 管理使用飞牛统一网关 `/app/fnsvn`，跟随飞牛访问地址使用 HTTP 或 HTTPS；应用服务只监听 `${TRIM_APPDEST}/app.sock`，不对外开放 Web TCP 端口。远程访问应使用飞牛提供的 HTTPS 入口。SVN 使用独立的原生 `svn://` TCP 协议，本身不加密，远程检出和提交请通过 VPN 或其他受控安全网络。
- 关闭「Web 登录验证」后，任何通过飞牛会话校验且能访问 FnSVN 入口的人都可以管理仓库、账户和设置。此开关只关闭应用自身的管理员登录，不会关闭网关的 NAS 会话校验，也不会影响 SVN 客户端认证。
- 用户组与子目录授权通过权限页面配置；预览基于已保存的配置。
- 暂不支持在线 dump 恢复、定时备份和普通 SVN 用户的 Web 登录。
- Socket 文件允许系统网关连接；本机进程也可能连接该 Socket，因此 Web 管理员登录默认启用，应用不把客户端传入的用户 Header 当作业务授权。

关于 SVN 客户端重复提示登录，请参阅 [认证排查说明](docs/authentication.md)。

## 常见问题

**能打开飞牛桌面，但 SVN 客户端连接不上？** 统一网关只承载 Web 管理，`svn://` 使用独立 TCP 端口。检查应用是否运行、客户端使用的主机和端口是否正确，以及 VPN、防火墙和网络连通性。公网访问建议使用 VPN；`svn://` 本身不加密。

**客户端反复要求输入用户名和密码？** 请使用「SVN 账户」而非飞牛账户或 Web 管理员账户，并确认已为该账户授予仓库权限。清理客户端保存的旧认证记录后重试，详见 [认证排查说明](docs/authentication.md)。

**能检出但不能提交？** 检查账户在目标路径的生效权限是否为读写，确认提交说明符合仓库规则，并检查是否有原有 hook 拒绝提交。

**更换仓库保存目录需要注意什么？** 迁移会暂时停止 SVN 服务，复制仓库并核对 UUID 与最新版本。操作前先备份，确认目标目录可读写、空间充足且没有同名仓库；迁移过程中不要关闭应用。原目录会保留。

**单个仓库的 dump 能恢复整个 FnSVN 吗？** 不能。dump 用于恢复单个仓库历史，不含 SVN 账户、权限和应用设置。完整备份应包含应用数据目录、服务设置及任何自定义仓库目录，恢复前先在独立环境验证。

## 构建

构建机需要 Python 3.12 与 PowerShell。首次构建会从 Debian 官方 HTTPS 软件源下载目标架构的运行库依赖，按下载的索引校验 SHA256，并检查 ELF 架构与动态库依赖闭包；当前不验证索引签名。整个过程不会在构建机或 NAS 上执行 deb 安装脚本。

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build-fpk.ps1
```

常用参数：

```powershell
# 构建 ARM64（实验性，发布前需实机验证）
powershell -ExecutionPolicy Bypass -File scripts/build-fpk.ps1 -Architecture arm64

# 对应架构运行库已就绪时跳过下载（仍会检查架构和依赖）
powershell -ExecutionPolicy Bypass -File scripts/build-fpk.ps1 -Architecture arm64 -SkipRuntimeBuild

# 指定 Python、fnpack 或输出目录
powershell -ExecutionPolicy Bypass -File scripts/build-fpk.ps1 `
  -PythonPath C:\Python312\python.exe `
  -FnpackPath C:\tools\fnpack.exe `
  -OutputDirectory .\dist
```

刷新 Debian 运行库依赖：

```powershell
py -3.12 scripts/build-runtime.py --arch arm64 --refresh
py -3.12 scripts/check-runtime.py --arch arm64
```

`scripts/build-fpk.ps1` 使用官方 fnpack 1.2.3；本机未安装时会下载到用户工具缓存。构建后在 `fnos/app/runtime/packages.json` 生成原生运行库的软件包清单，各组件的许可证保留在运行库的 `/usr/share/doc` 中。

### GitHub Actions 构建

在 GitHub 的 Actions 页面选择 `Build FnSVN FPK` 并手动运行，可分别构建 amd64 和 ARM64 包，并在运行记录的 Artifacts 中下载 FPK 和对应的 SHA256 文件（保留 30 天）。默认不会发布 Release。工作流需要先提交到仓库默认分支，才能在 Actions 页面手动运行。

推送以 `v` 开头的版本标签后，工作流自动构建并创建 Release 草稿。标签必须与 `fnos/manifest` 版本一致（例如 `0.7.5` 对应 `v0.7.5`）：

```bash
git tag v0.7.5
git push origin v0.7.5
```

也可手动运行工作流，选择已有版本标签并勾选 `create_draft_release`。两种架构都构建和校验通过后才会创建草稿；如果该标签已有 Release，创建会失败，不会覆盖现有附件。检查和实机验证后由维护者手动发布，草稿不会自动公开。该流程不会自动更新 FnDepot 应用源。ARM64 构建和应用尚未在 ARM fnOS 实机验证，不能以 Actions 成功替代实测。

## 本地开发与测试

本地需要将 `svn`、`svnadmin`、`svnlook` 和 `svnserve` 放入 `PATH`：

```powershell
py -3.12 server.py --host 127.0.0.1 --data data
py -3.12 -m unittest discover -s tests -v
node --check static/app.js
```

`--web-only` 只启动管理界面而不启动 SVN，适合前端调试。浏览器流程测试位于 `tests/browser.cjs`，需要先启动一个使用全新数据目录的本地服务，并安装 Playwright：

```powershell
node tests/browser.cjs
```

可用环境变量：

| 变量 | 作用 |
| --- | --- |
| `FNSVN_TEST_URL` | 覆盖浏览器测试地址 |
| `PLAYWRIGHT_MODULE` | 指定 Playwright 模块路径 |
| `FNSVN_TEST_IFRAME=1` | 测试跨端口 iframe 嵌入流程 |
| `FNSVN_TEST_DESKTOP_URL` | 测试带 `#fnos-app` iframe 的桌面模拟页面 |

`tests/test_gateway.py` 验证网关前缀、登录会话与备份下载；支持 Unix Socket 的 Python 还会验证真实 Socket 权限、陈旧 Socket 恢复及退出清理。Windows Python 缺少 `AF_UNIX` 时，HTTP 测试通过本机 TCP 运行，Unix 专用测试跳过。

`tests/gateway-browser.cjs` 自动启动临时 SVN/Web 后端和 HTTPS 网关模拟器，验证同域 HTTPS iframe 下的创建仓库、账户、权限、备份下载和退出登录。需 Playwright、SVN 和测试证书：

```powershell
$env:FNSVN_TEST_CERT = 'C:\path\to\test.crt'
$env:FNSVN_TEST_KEY = 'C:\path\to\test.key'
node tests/gateway-browser.cjs
```

此模拟测试不替代 fnOS 实机的网关注册和 NAS 会话校验验证。

后端也支持通过 `--data`、`--port`、`--svn-port`、`--repos` 和 `--settings-file` 指定运行参数。Linux 上可使用 `--unix-socket /path/to/app.sock --base-path /app/fnsvn` 测试网关后端；FPK 固定使用该 Unix Socket 模式，不启用 Web TCP 监听。

## 项目结构

```text
.
├── server.py              # 无第三方依赖的 Web 管理服务与 svnserve 生命周期管理
├── history.py             # 提交历史、变更文件与版本比较
├── commit_rules.py        # 提交规则与通知 hooks
├── static/                # Web 管理界面
├── fnos/                  # FPK 清单、向导、生命周期脚本与界面资源
├── scripts/               # 原生运行库准备、依赖审计与 FPK 构建
├── tests/                 # 设置、认证缓存、HTTP/SVN 集成与浏览器测试
└── docs/                  # 认证排查文档
```

FPK 封装细节、生命周期和数据目录说明见 [fnos/README.md](fnos/README.md)。

## 验证边界

本项目已完成 Windows 本地 SVN 检出、提交、只读拒写、账户认证、dump 备份与恢复、Web 认证和设置保存/迁移约束测试，并对 Linux 运行库的 ELF 架构和动态依赖闭包、FPK 包结构进行了检查。统一网关的本地验证不能替代 NAS 实测。发布前仍应在真实 x86-64 fnOS 设备上验证安装权限、应用启停、局域网及公网远程桌面入口、登录和备份下载、实际提交、重启持久化以及升级后的数据保留。

## 许可证

本项目基于 [MIT License](LICENSE) 发布。
