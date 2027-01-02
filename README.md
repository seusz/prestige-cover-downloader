# Cover Downloader（Prestige + DMM 大厂）

Prestige / 蚊香社与 DMM 各大厂封面图批量下载器。内置全站已嗅探好的封面地址库与 DMM 番号映射，按厂牌与画幅筛选，高清优先、自动降级，支持自定义代理、失效重嗅探，已下载的不会重复下载。同时提供 **Docker** 与 **飞牛 fnOS 应用包（.fpk）** 两种部署方式。

[![Release](https://img.shields.io/github/v/release/seusz/prestige-cover-downloader)](https://github.com/seusz/prestige-cover-downloader/releases)
![Python](https://img.shields.io/badge/python-3.8%2B-blue)
![Deps](https://img.shields.io/badge/dependencies-standard%20library%20only-brightgreen)

## 特性

- **内置地址库**：蚊香社 10,544 个番号（17 目录、约 20,000 条已验证地址，`catalog.json.gz`）＋ **DMM 大厂 40,783 个番号**（`dmm_map.json.gz`），合计 51,327 个番号，无需自己先嗅探
- **DMM 大厂数据源**：移植自 DmmCoverWinUI v2.1 核心，覆盖 MOODYZ / S1 / Idea Pocket / Madonna / OPPAI / Attackers / E-BODY 等 1,635 个番号系列；2K 横版优先，官方竖版与 tenhow 高清镜像兜底，按番号动态生成 DMM cid 候选并按站点自动切换 Referer
- **按厂牌筛选**：prestige（蚊香社本体）及 mbm / magic / onemore / kanbi / gets / luxutv / kurofune / saikyouzokusei / ara / shiroutotv / documentv / jackson / nanpatv / sukesuke / doc 共 17 个目录，另含哈希路径媒体与 `dmm` 大厂数据源（可在界面一键开关）
- **两种画幅**：整幅（full）与竖幅（vertical），可分别勾选
- **高清优先、自动降级**：
  - 整幅 `pb`（2535×3762）→ 高清缺失时降级 `pb_e`（539×800）
  - 竖幅 `pf`（2535×1783）→ 高清缺失时降级 `pf_p`（备用小图）
  - DMM 整幅 `pl`（2184×1468 2K）→ 降级 800×536 标清；竖幅 `ps`（1032×1468）→ 降级 tenhow 镜像（约 1056×1500）
  - 勾选「严格仅高清」可关闭降级
- **自定义代理**：`http://` / `https://` / `socks5://`，留空则直连；显式禁用系统注册表代理
- **不重复下载**：SQLite 记录已下载条目，启动时扫描磁盘校准，已存在的图片直接跳过
- **失效重嗅探**：失败条目按番号展开候选（新旧根 × pb/pf/pb_e/pf_p 等前缀）HEAD 验证，成功后更新地址库覆盖层并清除失败标记
- **限速与并发**：可调并发数、请求速率、超时、重试，避免触发 CloudFront 节点限流
- **纯标准库**：Python 3.8+，无第三方依赖；自带 Web 界面
- **自定义下载目录**：界面内输入绝对路径或用目录选择器逐级浏览，切换后自动重扫去重

## 快速开始

### Docker（推荐）

```bash
git clone https://github.com/seusz/prestige-cover-downloader.git
cd prestige-cover-downloader
docker compose up -d --build
```

打开 `http://<NAS_IP>:7788`。也可在 Web 界面里随时修改代理、目录、并发等参数（网页配置优先于环境变量）。

> 容器内 `127.0.0.1` 不是宿主机。代理请填宿主机局域网地址（如 `http://192.168.1.10:7890`）或留空后在网页里填。

### 飞牛 fnOS

1. 从 [Releases](https://github.com/seusz/prestige-cover-downloader/releases) 下载 `prestigecoverdl-1.0.2.fpk`
2. 飞牛 **应用中心 → 设置 → 手动安装应用**，选择该 `.fpk`
3. 桌面打开「封面专用下载器」，或访问 `http://<NAS_IP>:7788`

首次安装会弹「未经验证应用安全提示」——本地调试包未签名属正常，点继续即可。默认下载目录取授权共享目录，可在界面里改填任意绝对路径（如 `/vol1/1000/Photos/Covers`）；代理填 NAS 上实际可达的地址（如 `http://192.168.x.x:7890`）。

### 直接运行

```bash
cd app && python webui.py        # Web 界面，默认 http://127.0.0.1:7788
```

环境变量：`PORT`、`BIND_HOST`、`DATA_DIR`、`DOWNLOAD_DIR`、`PROXY`。

命令行批处理：

```bash
python app/downloader.py --data-dir data --download-dir covers \
  --proxy http://127.0.0.1:7890 --makers prestige --modes full,vertical
```

## Web 界面

- **筛选**：厂牌多选（17 个蚊香社目录 + `dmm` 大厂，可开关数据源）、画幅（整幅/竖幅/两者）、严格仅高清开关；默认只选蚊香社，点「仅 DMM 大厂」即可切换
- **预览**：实时显示当前筛选下的待下载数量
- **运行参数**：代理、并发、速率、超时、重试、下载目录（支持目录浏览选择）
- **下载控制**：开始 / 停止 / 限量 / 指定番号；日志实时滚动
- **失败列表**：单条或全部触发重新嗅探，成功后更新地址库

## 图片规格

| 前缀 | 槽位 | 规格 | 说明 |
|---|---|---|---|
| `pb` | full_hd | 2535×3762 | 整幅高清（蚊香社） |
| `pb_e` | full_std | 539×800 | 整幅标准 |
| `pf` | vertical_hd | 2535×1783 | 竖幅高清 |
| `pf_p` | vertical_std | 258×182 | 竖幅备用小图 |
| `single` | single | 哈希路径媒体 | 多 SKU 共享同一张图，去重后约 3,453 条 |
| `pl` | full_hd / full_std | 2184×1468 / 800×536 | DMM 官方 2K 横版及标清（awsimgsrc CDN） |
| `ps` / tenhow | vertical_hd / vertical_std | 1032×1468 / 约 1056×1500 | DMM 官方竖版，缺失时 tenhow 镜像兜底 |

文件按厂牌与番号命名：`<下载目录>/<厂牌>/<番号>_full.jpg`、`<番号>_vertical.jpg`；DMM 条目统一保存在 `<下载目录>/dmm/` 下。DMM 2K 图床存在地域限制，需配置日本出口代理。

## 开发工具

| 脚本 | 用途 |
|---|---|
| `build_catalog.py` | 从地址清单重建 `catalog.json.gz` |
| `app/dmm_source.py` | DMM 大厂封面核心：候选生成、尺寸校验、tenhow 兜底与重嗅探 |
| `build_fpk.py` | 生成飞牛 `.fpk` 应用包（优先调用官方 fnpack，无则纯标准库打包） |
| `test_downloader.py` | 本地端到端自测（高清优先、去重、降级、重嗅探等 7 项） |

## 许可与说明

应用以纯标准库实现，方便在飞牛 / Docker / 任意 Python 环境部署。内置地址库由公开封面地址清单整理而成；仅供个人收藏用途，请自行遵守目标站与所在网络的规定。

---

**Release 资源**：最新 `.fpk` 包见 [Releases](https://github.com/seusz/prestige-cover-downloader/releases/latest)（当前 v1.0.2）。

## 更新记录

- **v1.0.2** — 合并 DMM 大厂封面数据源：内置 40,783 条番号映射（合计 51,327 个番号），支持 2K 横版、官方竖版与 tenhow 高清镜像兜底，按站点动态 Referer，失效重嗅探与停止机制同步适配；Web 界面新增「仅 DMM 大厂」快捷筛选与数据源开关
- **v1.0.1** — 修复停止按钮：停止即时生效、被停止的条不再记为失败（记为「未下载」）；下载改滑动窗口派发，大批量任务停止不再排队；重嗅探过程中也可停止
- **v1.0.0** — 首次发布：内置地址库、厂牌/画幅筛选、高清优先降级、代理、去重、失效重嗅探、自定义目录、Docker 与飞牛部署
