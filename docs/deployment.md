# 部署指南

本文覆盖 Video Translator 的三种使用方式：**桌面发布版**（Windows/macOS/Linux，内置后端与 ffmpeg，见 [桌面版指南](desktop.md)）、**源码原生运行**（开发 / 有 GPU 的桌面）与 **Docker Compose**（NAS / 服务器）。架构、接口与安全设计的完整说明见 [设计方案](design.md)，日常使用见 [用户指南](user-guide.md)。

> **Windows 普通用户**：优先下载 GitHub Release 的 `VideoTranslator-0.2.0-win-x64.exe` 或 `VideoTranslator-0.2.0-win-x64.zip`；无需安装 Python/Node/ffmpeg，详见 [桌面版指南 §2](desktop.md#2-windows-使用)。发布产物需由标签触发 release 工作流或本地构建（见 [发布流程](release-process.md)）；以下 2–5 节是源码与服务器部署细节。

- 单用户、单任务串行；同一时间只运行一个 worker（`vidtrans serve` 内嵌线程，或独立 `vidtrans worker`，二选一）。
- 默认只监听 `127.0.0.1`；对局域网或公网开放前必须启用认证（或可信反向代理认证）。
- 云优先：没有 GPU 也能完整使用云 ASR + LLM 翻译 + CPU 编码。

## 1. 环境要求

| 组件 | 要求 | 说明 |
| --- | --- | --- |
| Python | 3.12 或 3.13 | `pyproject.toml` 限制 `>=3.12,<3.14` |
| uv | 0.13.7（镜像与 CI 固定）或更新稳定版 | 依赖安装与运行；`uv sync` 依据 `uv.lock` |
| Node.js | 22.12+ | 仅构建前端时需要（Vite 8 / Vitest 5 要求；镜像与 CI 使用 Node 22） |
| pnpm | 12.18.0 | 仅构建前端时需要；镜像与 CI 固定 12.18.0，`web/pnpm-lock.yaml` 由 pnpm 12 生成并以 `--frozen-lockfile` 安装 |
| ffmpeg / ffprobe | 含 `libass`、`libx264` | 硬字幕依赖 `ass` 滤镜；CPU 回退依赖 `libx264` |
| CJK 字体 | Noto Sans CJK SC / Microsoft YaHei / PingFang SC | Linux 安装 `fonts-noto-cjk` 或文泉驿；`vidtrans check` 会按平台探测字体目录 |
| 可选 GPU | NVIDIA CUDA（faster-whisper）、NVENC、VideoToolbox | 没有 GPU 时云 ASR + CPU 编码可用 |

`vidtrans check` 会检查环境并输出 JSON；**仅当所有必需项通过时退出码为 0**：

- 必需：ffmpeg、ffprobe、libass（`ass` 滤镜）、libx264、yt-dlp、数据目录可写、可用磁盘 ≥ 2 GiB、可用内存 ≥ 1 GiB、CJK 字体。
- 可选（不影响退出码）：CUDA、NVENC、VideoToolbox。

```bash
# 原生
uv run vidtrans check
# 或本地 / CI 包装脚本（优先 uv，缺失 uv 时回退到 python -m vidtrans.cli）
python3 scripts/check_env.py   # Windows: python scripts/check_env.py

# Docker（镜像构建后）
docker compose exec worker vidtrans check
```

字体缺失但找到平台兜底 CJK 字体时，`vidtrans check` 会通过并在 `warnings` 中提示回退字体；完全没有可用 CJK 字体时才会失败。

## 2. 原生部署

### 2.1 安装与启动

```bash
# 1. 安装 Python 依赖（含开发依赖）
uv sync

# 2. 构建前端（生成 web/dist，FastAPI 同源托管）
pnpm --dir web install
pnpm --dir web build

# 3. 检查环境
uv run vidtrans check

# 4. 启动 API + 内嵌 worker（默认 http://127.0.0.1:8080）
uv run vidtrans serve
```

浏览器打开 `http://127.0.0.1:8080`。`web/dist` 未构建时，API 仍可启动，但首页/SPA 不可用（`/api/v1/*` 正常）。

Windows PowerShell 使用相同命令；`make`（Windows 需 GNU make）提供 `make sync / test / lint / check / serve / worker / web-build` 等快捷目标。

### 2.2 进程模式

| 命令 | 行为 |
| --- | --- |
| `vidtrans serve` | 启动 FastAPI 与内嵌 worker 线程（桌面一键启动） |
| `vidtrans serve --no-worker` | 只启动 API，不消费队列（供 Compose 的 `api` 使用） |
| `vidtrans worker` | 独立 worker 进程，只消费 SQLite 队列 |
| `vidtrans check` | 环境自检，输出 JSON |
| `vidtrans hash-password` | 交互式生成 Argon2id 密码哈希 |

不要让内嵌 worker 与独立 worker 同时消费同一数据目录：默认 `serve` 已含 worker，只有使用 `--no-worker` 时才额外启动 `vidtrans worker`。

### 2.3 配置方式

进程级配置来自环境变量（前缀 `VIDTRANS_`）或项目根目录的 `.env`（参见 `.env.example`）；模型、API Key、Cookie、上传目标等用户配置保存在数据库的设置表中，通过网页「设置」页维护。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `VIDTRANS_DATA_DIR` | `./data` | 数据根目录：`vidtrans.db`、`secret.key`、`work/`、`output/`、`models/`、`cache/`、`logs/` |
| `VIDTRANS_HOST` | `127.0.0.1` | 监听地址；非回环地址必须有认证或显式放行 |
| `VIDTRANS_PORT` | `8080` | 监听端口 |
| `VIDTRANS_WEB_DIST_DIR` | 仓库 `web/dist` | 构建后的 SPA 目录；Docker 镜像为 `/app/web/dist` |
| `VIDTRANS_SECRET_KEY` | 空 | Fernet 密钥；为空时首次启动生成 `data/secret.key`（0600） |
| `VIDTRANS_REQUIRE_SECRET_KEY` | `false` | 为 `true` 时拒绝自动生成 `secret.key`，必须显式提供 |
| `VIDTRANS_AUTH_PASSWORD_HASH` | 空 | 内置单用户登录的 Argon2id 哈希；设置后启用登录 |
| `VIDTRANS_TRUST_PROXY_AUTH` | `false` | 信任来自本机回环反向代理的 `X-Forwarded-User` |
| `VIDTRANS_ALLOW_INSECURE_BIND` | `false` | 显式允许无认证的非回环监听（不推荐） |
| `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE` | 空（用 `PATH`） | 指定 ffmpeg / ffprobe 路径；旧别名 `_BIN` 仍兼容 |
| `VIDTRANS_ASS_FONT` | 平台默认 | Linux `Noto Sans CJK SC`、Windows `Microsoft YaHei`、macOS `PingFang SC` |
| `VIDTRANS_DATABASE_URL` | 空（SQLite） | 默认 `sqlite:///<data>/vidtrans.db`；自定义时 API 与 worker 必须一致 |
| `VIDTRANS_MAX_DURATION_S` | `14400` | 单视频时长上限（4 小时） |
| `VIDTRANS_MAX_TTS_DURATION_S` | `7200` | 开启配音时的时长上限（2 小时） |
| `VIDTRANS_MAX_UPLOAD_BYTES` | `21474836480` | 上传/文件大小上限（20 GiB） |
| `VIDTRANS_LOG_LEVEL` | `INFO` | 日志级别 |
| `VIDTRANS_WORKER_POLL_INTERVAL_S` | `1.0` | worker 轮询间隔 |
| `VIDTRANS_HEARTBEAT_INTERVAL_S` | `5.0` | 任务心跳间隔 |
| `VIDTRANS_STALE_AFTER_S` | `180.0` | 心跳超时后任务重新入队 |

非回环监听校验：当 `VIDTRANS_HOST` 不是 `127.0.0.1` / `localhost` / `::1` 时，必须至少满足一项，否则进程拒绝启动：设置 `VIDTRANS_AUTH_PASSWORD_HASH`、设置 `VIDTRANS_TRUST_PROXY_AUTH=true`（由可信反向代理认证）、或显式设置 `VIDTRANS_ALLOW_INSECURE_BIND=true`（明确接受风险）。

### 2.4 启用登录

```bash
uv run vidtrans hash-password   # 连续输入两次密码，输出 Argon2id 哈希
```

把哈希写入 `.env`：

```dotenv
VIDTRANS_AUTH_PASSWORD_HASH='$argon2id$v=19$m=65536,t=3,p=4$...'
```

哈希包含 `$`：在 `.env` / Compose 变量替换中必须用**单引号**包裹（或用 `$$` 转义），否则会被当作变量展开。会话 Cookie 名为 `vidtrans_session`，HttpOnly、SameSite=Lax，HTTPS 下自动带 Secure，有效期 7 天；修改 `secret.key` / `VIDTRANS_SECRET_KEY` 会使已有会话失效。

## 3. Docker Compose 部署

镜像为多阶段构建：

1. `node:22-bookworm-slim` + pnpm 12.18.0：`pnpm install --frozen-lockfile` 后构建 `web/`，产物 `web/dist`；
2. `python:3.12-slim-bookworm` + uv 0.13.7，按 `uv.lock` 安装运行时依赖（`uv sync --frozen --no-dev --no-editable`）；
3. 精简运行时：ffmpeg（libass + libx264）、fontconfig、`fonts-noto-cjk`、非 root 用户 `app`（UID/GID 10001）、`/data` 数据卷、健康检查 `/api/v1/health`、默认命令 `vidtrans serve`。

### 3.1 启动

```bash
# 可选：准备 .env（设置登录哈希、端口等；不设置也能以默认值启动）
cp .env.example .env

docker compose up -d --build
docker compose ps
docker compose logs -f api worker
```

- 打开 `http://127.0.0.1:8080`；健康检查：`curl http://127.0.0.1:8080/api/v1/health`。
- `api` 服务运行 `vidtrans serve --no-worker`，只提供 API + SPA；`worker` 服务运行 `vidtrans worker`，是唯一消费队列的进程。
- 两个服务共享命名卷 `video-translator_vidtrans-data`（容器内 `/data`）；重启策略 `unless-stopped`；`worker` 等待 `api` 健康后启动。`worker` 不提供 HTTP，因此 Compose 关闭了它的健康检查（否则会继承镜像中探测 API 端口的 `HEALTHCHECK` 而一直显示 unhealthy），并把它的 `VIDTRANS_HOST` 固定为 `127.0.0.1`。
- 端口默认仅发布到宿主 `127.0.0.1`：`127.0.0.1:${VIDTRANS_PORT:-8080}:8080`。容器内固定监听 `8080`，`VIDTRANS_PORT` 只改变宿主端口。
- `api` 在容器内必须监听 `0.0.0.0` 才能被端口映射访问，因此 `api` 服务默认显式设置 `VIDTRANS_ALLOW_INSECURE_BIND=true`；安全性由「宿主只发布到回环地址」保证。`worker` 不监听端口，Compose 将其 `VIDTRANS_HOST` 设为 `127.0.0.1`，不受该启动校验影响。要扩大监听范围（见 4.1 节），先设置登录哈希并把 `VIDTRANS_ALLOW_INSECURE_BIND` 改为 `false`。

`.env` 中与原生不同的点：

- `VIDTRANS_DATA_DIR`、`VIDTRANS_HOST`、`VIDTRANS_WEB_DIST_DIR` 由 Compose 固定为容器路径/地址（`api` 的 host 为 `0.0.0.0`，`worker` 为 `127.0.0.1`，`VIDTRANS_WEB_DIST_DIR` 仅 `api` 需要），`.env` 中的同名值不会传入容器。
- `.env.example` 里的 `VIDTRANS_AUTH_PASSWORD_HASH` 记得用单引号包裹哈希。
- Compose 显式转发 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE`（默认为空，使用镜像内 `/usr/bin/ffmpeg`）、`VIDTRANS_ASS_FONT`、认证/密钥/限制/日志等变量；其他进程级变量需要自行加到 `docker-compose.yml` 的 `environment`。

不经过 Compose 直接运行镜像时，容器同样需要显式允许非回环绑定（Compose 已代为设置；端口仍建议只映射到宿主回环）：

```bash
docker build -t vidtrans:local .
docker run --rm -p 127.0.0.1:8080:8080 -v vidtrans-data:/data \
  -e VIDTRANS_ALLOW_INSECURE_BIND=true vidtrans:local
```

镜像默认 `VIDTRANS_HOST=0.0.0.0`，因此任何加载 Settings 的命令（`serve`、`worker`、`check`）直接运行时都需要显式允许非回环绑定，或把 host 设为 `127.0.0.1`。容器内自检示例：

```bash
docker run --rm -e VIDTRANS_ALLOW_INSECURE_BIND=true vidtrans:local vidtrans check
```

直接用 `docker run` 运行 `vidtrans worker` 时请加 `--no-healthcheck`：镜像级 `HEALTHCHECK` 探测的是 API 端口，worker 不提供 HTTP，否则容器会一直显示 unhealthy（Compose 已为 `worker` 关闭健康检查）。

在容器内生成密码哈希：

```bash
docker compose run --rm api vidtrans hash-password
```

### 3.2 常用操作

```bash
docker compose stop                      # 停止（保留容器与数据卷）
docker compose down                      # 删除容器与网络，保留数据卷
docker compose down -v                   # 危险：同时删除数据卷（数据库、密钥、产物）
docker compose exec api vidtrans check   # 在 API 容器内自检
docker compose exec worker vidtrans check
docker compose run --rm --entrypoint vidtrans api --version
```

绑定宿主机目录代替命名卷时（`./data:/data`），目录必须对 UID/GID 10001 可写：

```bash
mkdir -p data && sudo chown -R 10001:10001 data
```

### 3.3 Docker 与 GPU

默认镜像不含 CUDA / cuDNN 运行时库，**默认按 CPU 路径部署**：云 ASR、CPU 编码。Compose 中已为 `api` / `worker` 留出 NVIDIA 设备预约注释块（`deploy.resources.reservations.devices`）。

- **Linux + NVIDIA**：安装 NVIDIA 驱动与 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)，执行 `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`，验证 `docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi`。然后在 `docker-compose.yml` 中取消 `worker`（以及需要让 `/api/v1/options` 报告 CUDA 时的 `api`）的设备预约注释，`docker compose up -d`。
  - ffmpeg 的 NVENC：Debian 的 ffmpeg 提供 `h264_nvenc`，在设备可见且驱动正常时可用；`vidtrans check` 的 `nvenc` 仅表示 ffmpeg 编译了该编码器，最终能否硬件编码还取决于驱动与 GPU。
  - faster-whisper 的 CUDA：需要 CUDA/cuDNN 运行时库，默认 slim 镜像未包含。若要在 Docker 内使用本地 GPU ASR，请基于 NVIDIA CUDA 运行时镜像扩展本 Dockerfile（安装对应 cuDNN/cuBLAS 并确认 `ctranslate2` 可见 GPU），或改为原生运行（GPU 桌面推荐原生）。
- **Windows + WSL2**：安装 NVIDIA Windows 驱动与 Docker Desktop（WSL2 后端），在 WSL2 发行版内安装 NVIDIA Container Toolkit；上述设备预约与镜像限制同样适用。GPU 桌面优先原生 Windows。
- **macOS**：Docker 中无 CUDA，也无法使用 VideoToolbox；需要 VideoToolbox 时请原生运行（`uv run vidtrans serve`）。Docker 在 macOS 上仅走 CPU。
- **无 GPU**：云 ASR + CPU 编码完整可用；`cuda` / `nvenc` / `videotoolbox` 为可选项，失败不会让 `vidtrans check` 返回非零。

## 4. 反向代理、HTTPS 与 Cookie

默认部署只监听回环地址，适合本机使用。需要域名访问时，推荐「宿主 `127.0.0.1:8080` + 反向代理终止 TLS」。示例（nginx）：

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name video.example.com;

    ssl_certificate     /etc/letsencrypt/live/video.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/video.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host              $host;  # 必须保留，CSRF 校验会比较 Origin 与 Host
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_buffering off;                        # SSE 进度流需要
        proxy_read_timeout 3600s;                   # SSE 长连接
    }
}
```

Caddy 示例：

```caddyfile
video.example.com {
    reverse_proxy 127.0.0.1:8080
}
```

要点：

- **保留 Host、传递 `X-Forwarded-Proto`**：应用的状态变更请求会校验 `Origin` / `Referer` 与 `Host` 同源（CSRF 防护）；不一致返回 403 `csrf_rejected`。登录 Cookie 的 `Secure` 标志取决于应用看到的请求协议。
- **Uvicorn 代理信任**：uvicorn 默认只信任来自 `127.0.0.1` 的 `X-Forwarded-*`。通过 Docker 端口映射进入容器的请求源地址是 Docker 桥接网关而非 `127.0.0.1`，因此容器部署在 TLS 反向代理后面时，设置 `FORWARDED_ALLOW_IPS=*`（Compose 已转发该变量；端口仅回环，可信）或宿主机 Docker 桥接地址，`X-Forwarded-Proto: https` 才会被采纳，会话 Cookie 才会带 `Secure`。原生部署且代理在同机时默认值即可。
- **SSE 与产物下载**：任务进度使用 Server-Sent Events，代理需关闭响应缓冲并放宽读超时；产物下载支持 Range，nginx 默认透传。
- **内置登录**：设置 `VIDTRANS_AUTH_PASSWORD_HASH` 后，登录页输入密码；`/api/v1/health`、登录状态与登录接口公开，其余业务接口、SSE、产物下载均要求会话 Cookie（代理认证模式下也可用 `X-Forwarded-User`）。
- **代理认证模式**：设置 `VIDTRANS_TRUST_PROXY_AUTH=true` 后（可不设置 `VIDTRANS_AUTH_PASSWORD_HASH`；两者都设置时任一方式通过即可），应用接受来自 `127.0.0.1` / `::1` 且带 `X-Forwarded-User` 的请求作为已认证；非回环来源即使带该请求头也不会被当作代理认证（没有有效会话 Cookie 时返回 401）。仅代理认证模式下密码登录接口返回 `proxy_auth_required`，客户端必须经反向代理携带 `X-Forwarded-User` 访问，否则页面/接口会收到 401。反向代理必须完成登录、**剥离客户端传入的 `X-Forwarded-User`**，并只在回环地址转发到应用。注意 Docker 默认桥接网络下应用看到的来源是 Docker 网关而非 `127.0.0.1`，因此该模式在容器里不可用（除非改用 host 网络并自行做好防火墙）；容器部署请优先使用内置登录。
- 反向代理不要暴露额外的管理端口；只代理 HTTP，不要直接暴露 worker 或 Docker API。

### 4.1 对局域网开放

两种做法：

1. **推荐**：反向代理 + HTTPS（保持端口 `127.0.0.1` 发布，由代理对外），并按本节设置登录/代理认证。
2. 直接发布端口：把 `docker-compose.yml` 的 `ports` 改为 `"8080:8080"`，在 `.env` 设置 `VIDTRANS_AUTH_PASSWORD_HASH`，并把 `VIDTRANS_ALLOW_INSECURE_BIND` 设为 `false`（有认证即可通过启动校验）。没有 HTTPS 时 Cookie 不带 Secure；请自行评估局域网风险。绝不建议在无认证的情况下把端口暴露到公网。

## 5. 数据、备份与升级

### 5.1 数据卷内容

`VIDTRANS_DATA_DIR`（Docker 为 `/data`，命名卷 `video-translator_vidtrans-data`）包含：

| 路径 | 内容 |
| --- | --- |
| `vidtrans.db` | SQLite（WAL）任务、阶段、设置、缓存元数据 |
| `secret.key` | 自动生成的 Fernet 密钥（未设置 `VIDTRANS_SECRET_KEY` 时） |
| `output/` | 本地上传后端的默认根目录 |
| `work/<task_id>/` | 任务工作目录：下载源、字幕、配音、成片与 `artifacts.json` |
| `models/` | faster-whisper 等本地模型缓存 |
| `cache/` | 翻译 / TTS 缓存 |
| `logs/` | 日志 |
| `.env`（项目根，不在卷内） | 进程级配置与登录哈希（Compose 读取） |
| 桌面版数据目录 | Electron userData 下的 `data/`（Windows `%APPDATA%\Video Translator\data`、macOS `~/Library/Application Support/Video Translator/data`、Linux `~/.config/Video Translator/data`）；日志在 `<userData>/logs/` |

### 5.2 备份

`secret.key` 必须与数据库一起备份：API Key、Cookie、上传凭据用该密钥加密；丢失后已存凭据无法解密（只能重新填写），登录会话也会失效。备份时保持两者一致：

```bash
# Docker：停止写入后备份卷内容（推荐停机保证 SQLite 一致）
docker compose stop api worker
docker run --rm -v video-translator_vidtrans-data:/data -v "$PWD":/backup \
  alpine tar czf /backup/vidtrans-data-$(date +%F).tar.gz -C /data .
docker compose start api worker

# 原生
uv run vidtrans serve  # 或先停止服务
tar czf vidtrans-data-$(date +%F).tar.gz -C data .
```

也可在服务运行时用 SQLite 在线备份数据库，但 `secret.key`、产物和模型仍应一并复制；需要完整一致时就停服务。

### 5.3 恢复

```bash
docker compose down
docker run --rm -v video-translator_vidtrans-data:/data -v "$PWD":/backup \
  alpine sh -c 'rm -rf /data/* && tar xzf /backup/vidtrans-data-YYYY-MM-DD.tar.gz -C /data && chown -R 10001:10001 /data'
docker compose up -d
```

恢复后确认 `data_dir_writable` 通过、`vidtrans check` 无必需项失败。若更换了 `secret.key` 或 `VIDTRANS_SECRET_KEY`，需重新填写 API Key / Cookie / 上传凭据。

### 5.4 升级

- **原生**：先备份；`git pull`；`uv sync`；`pnpm --dir web install && pnpm --dir web build`；重启 `vidtrans serve` / `vidtrans worker`。Alembic 迁移在 API 与 worker 启动时自动执行（`run_migrations`），无需手工迁移。
- **Docker**：先备份；`git pull`（或更新发布镜像）；`docker compose build --pull && docker compose up -d`。数据卷保留，容器启动时自动迁移。
- **桌面版**：安装新版本即可，系统用户数据目录中的 `data/` 保留；备份 / 迁移见 [桌面版指南](desktop.md) §5。
- **yt-dlp 更新**：yt-dlp 随 Python 依赖安装；原生可 `uv lock --upgrade-package yt-dlp && uv sync` 后重启；Docker 重新构建镜像。
- **回退**：旧镜像/旧代码 + 备份数据。迁移通常向前兼容，但仍建议升级前备份 `vidtrans.db` 与 `secret.key`。

## 6. 安全清单

- [ ] 默认只监听 / 发布 `127.0.0.1`；需要外部访问时使用 HTTPS 反向代理并启用认证。
- [ ] 设置 `VIDTRANS_AUTH_PASSWORD_HASH`（哈希放 `.env`，用单引号；`.env` 已在 `.gitignore`，不要提交）。
- [ ] 妥善保管 `secret.key` / `VIDTRANS_SECRET_KEY`，权限最小化；备份时加密存放。
- [ ] 不要把 `VIDTRANS_ALLOW_INSECURE_BIND=true` 与 `0.0.0.0` 端口发布组合使用。
- [ ] 反向代理保留 `Host`、设置 `X-Forwarded-Proto`，并剥离外部传入的 `X-Forwarded-User`；只代理应用 HTTP 端口。
- [ ] 单用户应用没有多租户隔离：不要把同一实例共享给互不信任的用户。
- [ ] 仅下载/处理有权使用的内容，不绕过 DRM；平台风控与 Cookie 合规由使用者负责。
- [ ] 定期清理 `work/`、`output/` 与大文件；按 5.2 备份数据库与密钥。

关于 SSRF：应用只接受 YouTube / 哔哩哔哩白名单链接，拒绝内网地址、`file:`、含凭据 URL，并对短链逐跳与 DNS 解析结果做校验；预检 DNS 与 yt-dlp 再次解析之间存在 DNS rebinding / TOCTOU 窗口，本机单用户场景接受该残余风险（详见设计方案第 10 节）。不要把该服务暴露为公网开放代理。

## 7. 故障排查

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| `vidtrans check` 退出码 1 | 查看 JSON 的 `required_failures` | 缺 ffmpeg/ffprobe、libass、libx264、yt-dlp、数据目录权限、磁盘/内存不足或 CJK 字体 |
| `ffmpeg` / `ffprobe` 失败 | 未安装或不在 `PATH` | 安装含 libass/libx264 的 ffmpeg，或设置 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE` |
| `libass` 失败 | ffmpeg 未编译 `ass` 滤镜 | 换用完整构建的 ffmpeg（Docker 镜像自带） |
| `font` 失败或出现回退 warning | 缺少 CJK 字体 | Linux 安装 `fonts-noto-cjk` 或 `fonts-wqy-zenhei`；也可设置 `VIDTRANS_ASS_FONT` 为已安装字体名 |
| 启动报错 `Binding a non-loopback address requires ...` | 非回环监听但无认证/放行 | 设置 `VIDTRANS_AUTH_PASSWORD_HASH`、`VIDTRANS_TRUST_PROXY_AUTH=true` 或显式 `VIDTRANS_ALLOW_INSECURE_BIND=true` |
| 登录后仍 401 / 登录循环 | 代理未传 `Host` / `X-Forwarded-Proto`，或 `FORWARDED_ALLOW_IPS` 未包含代理 | 按第 4 节配置；确认 Cookie 未禁用；`Origin` 与 `Host` 同源 |
| 403 `csrf_rejected` | 反向代理改写了 `Host` | `proxy_set_header Host $host`，保持外部域名一致 |
| `data_dir_writable` 失败 | 数据目录/卷权限不足 | Docker 确保 UID 10001 可写；原生检查目录权限与磁盘挂载 |
| 任务一直排队 | 未启动 worker、worker 启动失败、误开多个 worker | 确认 `api` 为 `serve --no-worker` 且仅一个 `worker`；查看 `docker compose logs worker` |
| 任务卡住后自动重新入队 | 心跳超时（`VIDTRANS_STALE_AFTER_S`） | 检查 worker 日志与系统负载；确认只有一个 worker |
| 下载失败 / `bot_check` | 平台风控、Cookie 过期或缺失 | 在设置页更新对应站点 Cookie；升级 yt-dlp；稍后重试 |
| CUDA / NVENC 不可用 | 无 GPU、驱动或容器未挂载设备、镜像无 CUDA 库 | 属可选项；按第 3.3 节配置 GPU；或使用云 ASR + CPU 编码 |
| VideoToolbox 不可用 | 非 macOS 或 ffmpeg 未包含该编码器 | macOS 原生运行并检查 `vidtrans check`；Linux 容器不支持 |
| Docker 构建失败在前端阶段 | `web/` 依赖未安装或构建报错 | 本地先跑 `pnpm --dir web install && pnpm --dir web build` 定位 |
| 构建很慢 / 磁盘占用大 | 依赖与字体体积 | 依赖层已缓存；清理无用镜像与 `work/`、`output/` 大文件 |
| 代理下 SSE 不更新或断开 | 代理缓冲/超时 | `proxy_buffering off`、放宽 `proxy_read_timeout` |
| 端口被占用 | 宿主 8080 已使用 | 在 `.env` 设置 `VIDTRANS_PORT`（仅改变宿主端口）或修改 `ports` |
| 上传失败 | 本地上传根目录权限、S3/WebDAV 凭据或网络 | 设置页「测试连接」；修正后重试任务（保留已完成阶段） |

## 8. CI 与本地验证

`.github/workflows/ci.yml` 包含：

- 后端单元测试矩阵（Ubuntu / Windows / macOS，uv 0.13.7，Python 3.12；Ubuntu 额外运行 `ruff check` 与 `mypy src`）；
- 三平台 fake-provider 冒烟（真实 HTTP + worker，创建 / 取消 / 完成 / 产物下载，不依赖 ffmpeg 或网络）；
- Linux ffmpeg 集成测试（安装 ffmpeg、`fonts-noto-cjk` 后跑全量 pytest）；
- 环境自检包装脚本 `scripts/check_env.py`；
- 前端 lint / test / build（pnpm 12.18.0 + Node 22）；
- 桌面壳 lint / test / build（pnpm 12.18.0 + Node 22；CI 设置 `ELECTRON_SKIP_BINARY_DOWNLOAD=1`，不运行图形窗口）；
- Compose 校验（`docker compose config` + 断言恰好一个 worker、API 为 `serve --no-worker`、端口只发布到 `127.0.0.1`、worker 主机回环且健康检查关闭）与 Docker 镜像构建；
- 镜像构建后在容器内运行 `vidtrans check`，验证 ffmpeg / libass / 字体 / yt-dlp 可用。

本地无 Docker 守护进程时，至少用 YAML 解析验证 Compose 结构，并记录镜像未实际构建运行；完整校验以 CI 的 Docker 任务为准。

桌面版三平台发布构建、版本/测试门禁、产物校验、校验和与 GitHub Release 由 `.github/workflows/release.yml` 负责，操作手册见 [发布流程](release-process.md) 与 [桌面版指南](desktop.md) §4.4。本地环境只验证了 Linux 产物与 Xvfb 冒烟；Windows / macOS 云端构建需由 GitHub 运行器验证。
