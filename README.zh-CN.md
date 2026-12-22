<div align="center">
  <h1>Agent Media Pipeline</h1>
  <p><strong>让 AI Agent 搜索授权媒体，再由确定性流水线完成下载到媒体库的全过程。</strong></p>

  [English](README.md) · 简体中文

  [![状态：Beta](https://img.shields.io/badge/status-beta-2563eb.svg)](#项目状态)
  [![CI](https://github.com/roanpy/agent-media-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/roanpy/agent-media-pipeline/actions/workflows/ci.yml)
  [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg?logo=python&logoColor=white)](#运行要求)
  [![Agent Skill](https://img.shields.io/badge/Agent%20Skill-compatible-111827.svg)](SKILL.md)
  [![MIT License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
</div>

## 它解决什么问题

常见媒体自动化通常分成两类：简单的下载命令包装，或者需要长期运行的完整媒体服务器栈。Agent Media Pipeline 位于两者之间：AI Agent 负责搜索、核实候选和询问决策；本地 CLI 负责下载、转码或免转码整理、Plex 元数据生成、校验和可选归档。

不需要 NAS、媒体服务器、Docker 或 `*Arr` 服务也能使用。归档目标可以是本地目录、外置磁盘或网络存储，并且完全可选。

## 核心能力

| 能力 | 主要用途 |
| --- | --- |
| Agent 辅助发现 | Jackett、通用 Torznab/Prowlarr、可复用网页搜索模板，以及浏览器辅助的公开来源发现 |
| 多种获取方式 | 本地文件、magnet、torrent 文件、HTTP(S) 链接，以及 YouTube/Bilibili 等 yt-dlp 支持的网站 |
| 明确的处理选择 | TV/电影默认模式，以及逐任务转码、免转码、播放列表、来源质量、登录会话和归档开关 |
| Plex 友好输出 | 电影/剧集命名（可带可靠单集标题）、剧集级/单集级 NFO、字幕、单集剧照、海报、背景图、横幅和透明 Logo |
| 存量库安全修复 | 对单部剧目录先预览、再按可靠分集标题修复文件名和单集 NFO；不覆盖冲突文件 |
| 本地交付或归档 | 成品可交付到 `downloadDir`，也可预检后增量合并/原子归档到已有媒体库目标 |
| 安全与恢复 | 私有配置、来源脱敏、任务锁、失败工作区恢复、防覆盖、SHA-256、停止和挂载检查 |

项目只处理用户有权访问和下载的来源，不绕过 DRM、付费墙、认证控制、验证码或站点限制。

## 特别之处

- 它是带确定性执行后端的 Agent Skill，不只是提示词，也不只是下载器包装。
- Agent 判断与文件系统变更分离：先审查候选，实际操作走严格校验。
- 从来源发现一直覆盖到 Plex 目录，不要求部署长期运行的媒体自动化栈。
- 本地使用是一等路径，NAS 和外置媒体库都不是必需项。
- Python 只使用标准库，外部工具作为明确的运行时调用。

## 快速开始

```bash
git clone https://github.com/roanpy/agent-media-pipeline.git
cd agent-media-pipeline
cp config.example.json config.json
chmod 600 config.json
./run.sh --version
./run.sh doctor
```

示例配置把本地成品交付到 `$HOME/MediaDownloader/Incoming`，不包含任何归档目标。只在本地处理电影；完成后的 Plex 文件夹会落到该目录，并清理任务缓存：

```bash
./run.sh adopt "示例电影" "/path/to/movie.mkv" \
  --type movie --no-archive
```

下载用户有权使用的 YouTube/Bilibili 播放列表，按电视剧整理，不转码也不归档：

```bash
./run.sh probe "PLAYLIST_URL" --playlist
./run.sh ingest "课程名称" "PLAYLIST_URL" \
  --type tv --downloader yt-dlp --playlist \
  --season 1 --episode 1 --no-transcode --no-archive
```

`probe URL` 会列出单个视频的可用格式；`probe URL --playlist` 返回脱敏后的播放列表数量和顺序。仅当用户自己的 YouTube/Bilibili 会话确实需要登录时，才在探测和下载中同时加入 `--cookies chrome`，或传入当前用户拥有且权限为 `0600` 的 Netscape cookies.txt。

网页媒体应只发一条 `ingest`：脚本会连续完成下载、转码或整理、NFO/图片、交付或归档及缓存清理，不需要下载后再补发 `adopt`。若明确不转移，使用 `--no-deliver`，成品和该任务工作区会保留。

运行 `./run.sh --help`、`./run.sh ingest --help`，或直接调用 [`agent-media-pipeline` Skill](SKILL.md) 用自然语言描述任务。

## 运行要求

- macOS 或 Linux
- Python 3.9+
- FFmpeg 和 FFprobe
- 可选：aria2，用于种子和直链
- 可选：yt-dlp，用于网页视频和播放列表
- 可选：Jackett、Prowlarr 或其他 Torznab 服务
- 可选：TMDB API key，用于更完整的电影/剧集资料

macOS 示例：

```bash
brew install ffmpeg aria2 yt-dlp
```

密钥仅放在 `TMDB_API_KEY`、`JACKETT_API_KEY`、`PROWLARR_API_KEY` 等环境变量中，不要写进 URL 或提交文件。

## 常用流程

```bash
# 查看工具、目标、profile 和私有搜索源
./run.sh doctor
./run.sh profiles
./run.sh sources

# 查看单视频可用质量，或核实播放列表数量与顺序
./run.sh probe "VIDEO_URL"
./run.sh probe "PLAYLIST_URL" --playlist --cookies chrome

# 搜索结构化来源；真实下载 URL 不对外显示
./run.sh search "剧名 S01" --source jackett --type tv --timeout 90

# 用户审查确认后添加公开网页搜索模板
./run.sh add-source public-site \
  'https://example.test/search?q={query}' --type web

# 添加私有 Torznab 端点，只保存环境变量名
./run.sh add-source prowlarr \
  'http://127.0.0.1:9696/1/api' --type torznab \
  --api-key-env PROWLARR_API_KEY

# 使用默认 MP4 profile 转码并归档
./run.sh adopt "剧名" "/path/to/Show.S01E01.mkv" \
  --type tv --transcode --target tv-library --merge

# 网页来源提供字幕时，随播放列表一起下载外挂字幕
./run.sh ingest "课程名称" "PLAYLIST_URL" --type tv --downloader yt-dlp \
  --playlist --write-subs --sub-langs "zh-CN,en"

# 保留原容器，只整理和归档
./run.sh organize "电影名" "/path/to/Movie.mkv" \
  --type movie --target movie-library

# 先预览一部存量剧，再应用已确认的改名和单集 NFO 更新
./run.sh repair "剧名" "/path/to/剧名 (2026)" --year 2026 --season 1 \
  --metadata "/path/to/metadata.json"
./run.sh repair "剧名" "/path/to/剧名 (2026)" --year 2026 --season 1 \
  --metadata "/path/to/metadata.json" --update-nfo --apply
```

转码默认清理继承的全局和章节元数据，但保留实际映射的视频、音频和字幕轨道的语言/名称标签，再由规范文件名、NFO 和本地图片提供 Plex 资料。免转码整理保持媒体字节不变，因此不会修改内嵌元数据。

默认转换容器由 `defaultProfiles.tv|movie` 指向的 profile 决定（示例为 MP4），只支持 `mp4` 和 `mkv`。转码默认将所有软字幕提取为成品旁的外挂字幕，并保留全部音轨。MKV 同时保留内封字幕和附件；MP4 使用外挂字幕，不再直接丢弃字幕。已有同名外挂字幕继续跟随。ASS 保留样式；图片字幕或不适合直接外挂的编码以仅含字幕的 Matroska 文件保留，但 Plex 不一定能直接识别这类外挂文件。音轨按 profile 的编码/码率转换并保留语言、名称和默认等标志，“全部音轨”不代表音频逐字节不变。示例有 `movie1080-mkv`、`tv1080-mkv`，私有配置可能没有这些名称，使用前运行 `profiles`。

轨道检查报告内封轨道数量、语言、名称、编码、默认/强制标志、从 0 开始的编号，以及同名外挂字幕。电影和电视剧的已有外挂字幕都跟随成品视频的新文件名，保留语言、forced 等后缀，并复制到最终交付或归档目录，不是只留在缓存中。语言未知标为 `und`；外挂文件名中的语言标签只是提示，不等于识别了实际语言。明确选择烧录某条内封或外挂文字字幕才会生成**硬字幕**（一直显示、不能关闭），必须重新编码视频，且仍保留外挂字幕副本；MP4 和 MKV 都适用。FFprobe 不能可靠识别或提取原本已压进画面的硬字幕。免转码整理保留原文件字节和内封轨道，不支持烧录或筛选音轨；字幕保留失败会停止交付和缓存清理，保留任务来源。

```bash
./run.sh tracks "/path/to/Movie.mkv"
./run.sh ingest "电影名" "VIDEO_URL" --type movie --no-archive --track-review-seconds 60
# check 显示 track-review 时，根据明确选择提交：
./run.sh choose-tracks TASK_ID --burn-subtitle 0 --audio-tracks 0,1
# 也可启动前明确选择第 0 条字幕烧录：
./run.sh adopt "电影名" "/path/to/Movie.mkv" --type movie --transcode --no-archive --burn-subtitle 0
# 或按语言选择；每集独立解析编号，歧义时会拒绝：
./run.sh adopt "电影名" "/path/to/Movie.mkv" --type movie --transcode --no-archive \
  --burn-subtitle-lang zh-CN --sub-size 24 --sub-margin-v 24
# 也可烧录 Movie.zh.srt，使用 tracks 列出的同名后缀：
./run.sh adopt "电影名" "/path/to/Movie.mkv" --type movie --transcode --no-archive --burn-sidecar zh.srt
```

烧录后仍保留外挂副本。播放硬字幕成品时，请关闭播放器的可选字幕，避免再次叠加。

询问窗口可选且有时限，普通 CLI 不等待。Agent 可在下载完成后询问，未回复则按原 profile 继续转换并保留全部轨道。`--burn-subtitle N`、`--burn-subtitle-lang zh-CN` 和 `--burn-sidecar zh.srt` 三者互斥，也都可用于 `choose-tracks`。按语言时逐文件匹配一条内封文字字幕，因此每集的序号可以不同；找不到、匹配多条、只有位图字幕或批次间语言/简繁/forced 不一致，都会在转码前失败。支持 `zh`、`zh-CN`、`chi`、`zh-Hans`，以及标题里的 Simplified/简体/简中、Traditional/繁體/繁中等标记；若 `zh` 同时匹配简体和繁体则会提示歧义。可选 `--sub-font`、`--sub-size`（1-200）和 `--sub-margin-v`（0-1000）调整硬字幕样式，不假定某种操作系统字体。`--burn-sidecar` 只接收 `tracks` 列出的安全同名字幕后缀，不接受任意路径，批次每集都必须有该安全且未改变的字幕。过期选择会拒绝，不会假装已经生效。只有明确传入 `--audio-tracks` 才筛选音轨，外挂字幕副本始终保留。常见图片字幕（`.sup`、`.idx`/`.sub`）复制保留，不烧录、不做 OCR。文字烧录要求 FFmpeg 带 `subtitles`/libass 滤镜并有合适字体，`doctor` 单独报告此能力；`MEDIA_DOWNLOADER_FFMPEG=/绝对路径/ffmpeg` 是权威显式选择，不会被绕过。普通转码继续使用配置/PATH 的 FFmpeg；只有明确要求硬烧且未显式配置时，才会尝试有限的已知候选路径，不扫描任意应用目录。失败会列出探测路径。不会保证中文字体覆盖；不支持的图片字幕烧录会明确失败。

yt-dlp 来源不写 `--format` 时选择最佳可用流；需要限制质量时可使用 `--format "bv*[height<=720]+ba/b[height<=720]"`。它只控制下载源，不决定流水线是否转码：默认转码 profile 决定最终 MP4，`--no-transcode` 则保留 yt-dlp 下载后的编码和容器。播放列表及 Bilibili 分 P/合集必须使用 `--type tv --playlist`，并在核实顺序后从 `--season`/`--episode` 开始映射。

`--write-subs` 只对 yt-dlp 来源生效：下载手动/自动外挂字幕、转换为 `srt` 并随媒体一起整理，源没有字幕时跳过；`--sub-langs` 必须与它一起使用，用逗号分隔语言代码（如 `zh-CN,en`），默认取 `metadata.subtitleLanguages`、元数据语言或 `zh-CN`。`--write-subs` 本身不访问第三方字幕库；第三方字幕补全由独立的可选 `subs` 子系统负责。

### 字幕补全子系统（`subs`）

`subs` 默认关闭（私有 `config.json` 中 `subs.enabled: false`），只使用 JSON 配置，核心代码不写死任何站点域名、账号或密钥。

```bash
# 只生成计划（不写任何状态文件、不写任何字幕文件）
./run.sh subs "剧名" "/path/to/Show.S01E01.mkv" --type tv --dry-run

# 处理整个文件夹或指定已入库剧集目录（建议先看 dry-run 结果）
./run.sh subs "剧名" "/path/to/剧名 (2026)" --type tv --season 1 --allow-mt

# 指定或排除字幕源
./run.sh subs "片名" "/path/to/movie.mkv" --type movie --providers local_cache,opensubtitles --exclude subhd --dry-run

# 在下载/整理主流程完成后顺手补字幕（沿用默认转码/归档/downloadDir 交付与缓存清理规则）
./run.sh adopt "剧名" "/path/to/episodes" --type tv --sub-auto --no-transcode
```

核心规则与安全边界：

- **命名与语言标记**：字幕紧贴最终视频命名为 `<视频文件名>.<标准语言码>.<格式>`（例如 `Show.zh.ass`，开启 `zh_srt` 时附带 `zh-Hans.srt`）。机翻字幕绝不使用 `.zh-MT.ass` 这类非标准标记，机翻信息记录在 `manifest.json` 和 ASS 标题中。`und` 和粤语 `zh-HK` 不会被误认成简中。
- **已有字幕判定与质量闸门**：内嵌/外挂的 `forced` 轨、纯片名/歌曲提示轨、PGS/DVD/VobSub 图片轨均不算完整中文字幕。候选字幕需通过中文文本层 CJK 占比、按时间区间并集计算的对白覆盖率、末条与片长容差三项闸门。自动识别 UTF-8/UTF-16/GB18030/Big5 并转 UTF-8，过滤推广广告行；`zh-TW` 仅在 `opencc tw2sp` 可用时转简（缺工具时宁可跳过也不冒充简中）。
- **时间轴三段检测**：有完整英文参考轨时，采用顺序跟踪区分固定偏移（自动平移）、FPS 线性漂移（拒绝直接平移，标记 `linear_drift`）和剪辑错版（拒绝并换下一个候选，标记 `version_mismatch`）。无英文参考轨时回退片长与末条容差校验，并在 manifest 标明依据。
- **字幕源与验证码熔断**：在私有 `config.json` 的 `subs.providers` 中配置 `local_cache`、`api`、`web_cookie`、`web_mt`。密钥只从环境变量读取，Cookie 文件必须通过私有权限检查。遇到 HTTP `401/402/403/429/503`、预期数据却返回 HTML、或 Turnstile/hCaptcha/reCAPTCHA 特征时立即熔断该源并写入 `stateDir/subs/` 冷却状态，并发任务自动跳过；**绝不自动过验证码**。全部源失败时写入 `manual_required` 清单；用户手动下载放进 `dropInDir` 后下次运行自动匹配、校验并落盘。
- **API Key 与 OpenSubtitles 登录**：API Key 优先从 `auth.apiKeyEnv` 指定的环境变量读取；若环境变量不存在（例如后台 agent 不加载 `~/.zshenv`），自动回退读取 `auth.apiKeyFile`（或 `auth.filePath`）指向的 `0600` 私密 Key 文件——读取前会严格检查文件属主、非符号链接、单硬链接和无组/其他权限，且绝不明文写进 `config.json`。OpenSubtitles 源（`apiFlavor: "opensubtitles"`）只用 API Key 即可搜索；若同时配置了账号密码环境变量 `OPENSUBTITLES_USERNAME`/`OPENSUBTITLES_PASSWORD`（或 `auth.usernameFile`/`passwordFile` 私密文件），会自动调用 `{baseUrl}/login` 换取 JWT 并缓存在 `stateDir/subs/auth-tokens.json`（`0600`，20 小时有效），下载时自动附带 `Authorization: Bearer` 头；遇到人机校验同样直接熔断，不绕过。
- **与整理/归档流程配合**：在 `ingest`/`adopt`/`organize` 加 `--sub-auto` 时，字幕写入工作区 `outputRoot` 的 `Season XX/` 下，随 `archive()` 一起交付到 NAS 目标或 `downloadDir` 并清理缓存。字幕没找到默认不拖垮已经转好的视频（`subs.strict: true` 可改为强制）。默认 `noClobber` 不覆盖不同字幕；只有满足 `allowUpgradeFromMt` 且 manifest 记录 `machineTranslated: true`、磁盘 SHA-256 未变化时才替换旧机翻字幕，并先把备份保存到媒体库之外。
- **OpenCC 探测、缓存与巡检并发**：默认 `languageTagStyle: "zh"`，落盘统一为 `<视频名>.zh.ass`（同时开 `zh_srt` 时附带 `zh-Hans.srt`），机翻只在 manifest 和 ASS 头部标记。繁转简按顺序尝试：当前 Python 的 `opencc` 包、`opencc` CLI、`subs.openccPath`（可填 opencc 二进制路径，也可填装了 `opencc` 包的虚拟环境 Python 路径），以及常见工作区 `.venv/bin/python`（例如 OpenClaw 工作区里已装 Python 包 `opencc` 的 venv），无需强制装系统包。内嵌轨清单和提取出的字幕内容按 `(路径, 大小, mtime)` 缓存到 `stateDir/subs/` 下，避免在 NAS 上反复 `ffprobe`/`ffmpeg` 读取（`--dry-run` 只读缓存、绝不写缓存）。输出语义明确：`skipped_existing` 只给 `skipReason`（不会带误导性的 `manualRequiredReason`），`manual_required` 才带 `manualRequiredReason` 和 `manualRequired` 明细。文件夹/`--sweep` 支持 `--concurrency N`（`1`–`4`，默认 `1`），并发时依然遵守各源的限速与持久化熔断。

配额与大文件性能保护规则：

- **电影默认自动补、电视剧按需补（两者都先查已有字幕）**：开启 `subs.enabled: true` 与 `subs.autoAfterProcess: true` 后，`ingest`/`adopt`/`organize` **先把视频转码/整理、写好 NFO 海报并归档/交付完成，最后才检查并补字幕**，字幕直接写到最终交付视频旁边（记录真实交付路径，不受工作区清理影响）。字幕源故障不会耽误视频交付。**无论电影还是电视剧，都优先检查内嵌轨和旁边已有的外挂字幕**：只要已有完整、非 forced 的中文字幕轨就直接保留（`skipped_existing`），绝不联网搜索、不重复下载也不覆盖（`noClobber`）。确认缺中文字幕时，电影默认自动去联网字幕源搜索（`autoMovieOnline: true`）；电视剧默认只查本地缓存和 `dropInDir`（`autoTvOnline: false`），不消耗联网字幕源的下载配额。想给某部电视剧临时开启联网搜索时，在该次命令加 `--sub-auto` 即可。

- **免费搜索与下载配额分开**：`dailyBudget` 只限制真实的字幕下载调用（`dailyDownloadCount` 单独计数），免费搜索不占用下载配额。对有 `dailyBudget` 的源（例如免费 OpenSubtitles 每天 5 次），单轮**默认最多只下载 `maxDownloadsPerRun` 个候选（默认 1）**，一个合格即停止，剩余额度留给后续或人工选择。`--dry-run` **绝不调用下载接口**，只发免费搜索请求并返回 `search_hit_dry_run` 候选清单。OpenSubtitles 的 `userAgent` 默认使用 `AgentMediaPipeline v0.5.2` 规范格式。
- **大文件快路径**：先读取并校验几 KB 的外挂字幕，一条合格即直接判定完成，不再扫描 GB 级内嵌字幕。英文参考轨最多只抽一条最佳普通英文轨（跳过 SDH/forced），受 `subs.probeTimeoutSeconds`（默认 `45` 秒）超时保护；超时或抽取失败会写入 24 小时负缓存并降级为片长/自身跨度校验（`referenceBasis: "duration_only"`），绝不让整轮卡死。


默认 Plex 电视剧模板在取得可靠单集标题时命名为 `剧名 - S01E03 - 单集标题.ext`；没有标题则保持 `剧名 - S01E03.ext`。同一个标题和该集自己的来源 ID 写入单集 NFO；`tvshow.nfo` 只保存整部剧资料，不重复塞入全季集数清单。元数据查询默认按需启用：`metadata.provider: "none"` 会禁用所有 provider 请求，省略 `metadata` 配置也不会隐式访问 TVMaze。若 `metadata.requireArtwork` 开启但找不到海报，可用 `--allow-missing-artwork` 对单次任务放行；它不会修改私有配置。`provider: "tmdb"` 仍默认保留 TVMaze fallback；省略 provider 时需显式设置 `tvFallback: "tvmaze"` 才启用。TMDB、TVMaze fallback、Jackett 和 Prowlarr 都是可选项，缺少凭据不会阻塞直链、本地文件或网页媒体主流程。

`repair` 只接受单部剧目录，默认仅输出 JSON 预览；显式 `--apply` 才执行。它支持 Season 0，将同名字幕、单集图片和 NFO 随媒体一起处理；没有可靠集标题就保留原路径，`tvshow.nfo` 不修改。新路径全部复制并逐字节校验后才移除旧路径，中断最多留下副本。多集单文件（如 `S01E01-E02`）仍要求先拆分。

`--metadata` 必须指向已存在的普通 JSON 文件；路径缺失或不是普通文件会立即报错。

## 安全与隐私

- 搜索结果仅公开审查字段和候选 ID，不公开缓存的下载 URL。
- `--version`、doctor、dry-run 和任务状态都会提供程序版本及配置 schema，供 Agent 执行前识别旧副本。
- 带签名或 token 的 URL 通过当前用户拥有的 `0600` 文件配合 `--source-file` 传入。
- `config.json`、默认工作区/缓存、运行状态、日志、`.env*` 和常见命名的 cookies 文件都被 Git 忽略；私有 JSON 文件按 `0600` 写入，且私有配置不得是符号链接。自定义凭据文件名仍需在提交前检查。
- `check` 仅在记录的父任务和所属下载器均已退出时报告 `stale: true`；`orphaned: true` 表示父任务已退出但下载器仍运行，应先 `stop` 再重试。这些诊断标记不会修改保存的状态。
- 元数据和远程图片只允许 DNS 解析到公网的 HTTP(S) 目标，并拒绝跨主机或 HTTPS 降级重定向；明确配置的本地索引器仍受支持。
- 已存在且内容不同的目标文件永不覆盖。
- 存量库修复拒绝媒体库/分类根目录、重复 SxxEyy 和已存在目标；默认预览，不清理遗留空目录。
- 归档会先完成冲突预检，避免最后因图片冲突而留下“部分成功”；只有边车文件而没有视频时会直接拒绝。电视剧分集增量归档可用 `--merge` 保留已有图片（节目级 poster/fanart/banner/clearlogo、单集剧照、季海报）和 `tvshow.nfo`，不同视频、字幕和单集 NFO 仍拒绝写入。
- aria2 连续零流量达到 `btStopTimeoutSeconds`（默认 600 秒）后停止；是否换源仍由 Agent 与用户明确决定。
- `downloadRetries` 控制有限原生网络重试（`0-10`，默认 `3`；`0` 禁用），按 aria2 请求或 yt-dlp HTTP/分片/提取器请求计算，而非整条播放列表；不可用分片会中止下载。现有任务超时仍生效，流水线不会自动换源。
- `doctor` 离线报告工具版本及 yt-dlp 识别到的 Deno/EJS。`doctor --online` 才探测 TMDB `/configuration` 与启用的 Torznab `t=caps`（每项 10 秒，离线模式下跳过）；caps 可读不代表资源可下载。`doctor --cookies SPEC` 检查私有文件权限或接受浏览器名称，均不证明登录有效。YouTube 环境说明参考上游 [EJS 指南](https://github.com/yt-dlp/yt-dlp/wiki/EJS)。
- 只有大小、SHA-256、媒体有效性和目标身份校验全部通过后才清理工作区；调试时可用 `--keep-work` 保留任务缓存。
- 本地失败任务的重试指纹包含同名字幕及约定名称图片；这些边车文件发生增删改后，确认来源再使用 `--reset-work`。
- `--reset-work` 只删除验证过所有权的任务工作区，必须明确使用。
- Agent 发现的新网站只有在用户确认后才会保存，并且只写入私有 `config.json`。

## Plex 兼容性

默认命名 preset 遵循 Plex 推荐的电影目录和电视剧季/集结构。本地资源包括 `poster`、`fanart`、`banner` 和 `clearlogo`；同时生成电影、剧集和单集 NFO，供 Plex NFO Agent 使用。官方 NFO Agent 要求 Plex Media Server 1.43.1 或更高版本。使用本地图片时需在 Plex 媒体库设置中启用本地资源。

每集剧照按 Plex 官方规则与视频完全同名，只把扩展名改为 `.jpg`：优先使用 Agent 提供的 `thumbPath`/`thumbUrl`，其次用 TMDB 分集 `still_path`。季海报写入对应季目录，S02 为 `Season02.jpg`，Season 0 为 `season-specials-poster.jpg`。

新增 S02 时，`--merge` 保留已有的 `tvshow.nfo`、`poster` 和 `fanart`；已存在且内容不同的单集剧照、季海报同样保留旧文件而不是让任务失败，只补新集媒体、单集 NFO/图片/字幕，季海报槽位为空时才写入。Plex 不要求为此重写根级资料，`season.nfo` 也不是必需项；历史 `thumb.png` 不作为 Plex 标准资源维护。

普通频道视频、短片或无法匹配影视数据库的网络内容，通常更适合独立的 Plex “Other Videos” 库。本项目不会自动把任意网页视频伪装成正式电影或电视剧。

## 项目状态

当前源码处于 **Beta**。本地文件、HTTP、yt-dlp、转码、免转码整理、元数据、增量归档、恢复、子进程停止和主要安全路径已由无第三方 Python 依赖的集成测试覆盖。真实索引器、公开网站、下载器版本和网络挂载仍取决于运行环境。

暂未内置 qBittorrent 和 Transmission 下载客户端。当前 aria2 覆盖种子/直链下载，通用 Torznab 已覆盖 Prowlarr 类型的来源发现。未来只有在具备隔离下载目录、认证处理、完成轮询和明确清理语义时才应加入常驻下载器适配器。

## 开发与验证

```bash
./scripts/smoke-test.sh
python3 -m py_compile media-downloader.py tests/test_pipeline.py
ruff check media-downloader.py tests/test_pipeline.py
python3 /path/to/skill-creator/scripts/quick_validate.py .
```

## AI 开发协助说明

项目由所有者主导，并使用 AI 协助设计、实现、测试、审查和文档维护。项目所有者负责复核改动，并承担维护、安全和许可证决策责任。

## 许可证

项目源码使用 [MIT License](LICENSE)。FFmpeg、aria2、yt-dlp、Plex、TMDB、Jackett、Prowlarr 及各支持网站是独立项目或服务，适用各自许可证和条款。


**多字幕源可插拔与身份安全（v0.5.5）**：

- **OpenSubtitles 只是可选源之一**：未配置 `OPENSUBTITLES_API_KEY`、禁用 `opensubtitles` 或它处于冷却期时，`local_cache`、`dropInDir` 以及任何已启用 `api`（自定义接口）、ASSRT 等源会按 `priority` 正常参与搜索与下载，完全不绑死某一家。
- **用英文原名与 ID 检索**：优先取 `metadata.originalTitle` 和 `ids.tmdb`/`ids.imdb`（或同目录 `.nfo` 里的 `originaltitle`/`uniqueid`）去搜索，避免拿中文片名去英文源搜不到。
- **下载前三重身份门**：下载接口调用前先核对 `feature_details` 里的 TMDB/IMDb ID 和年份，不一致或命中 `Asylum` 山寨关键词直接跳过（0 配额消耗）；OpenSubtitles 自带的 `machine_translated`/`ai_translated` 标记也会被识别，需 `--allow-mt` 才允许使用。
- **503 与验证码区分**：HTTP 503 视为服务端临时过载，做短退避重试，失败也只冷却 `transientCooldownSeconds`（默认 10 分钟），不会像人机验证那样直接熔断 1 小时。


### 外部 Agent 上网搜字幕兜底与导入（v0.5.6）

当联网字幕源故障（如 OpenSubtitles 返回 HTTP 503 配额/会员限制）或没有匹配结果时：

1. **备用源自动继续**：同一次命令会继续尝试其他已启用源（本地缓存、`dropInDir`、自定义 API、ASSRT 等），完全不依赖 OpenSubtitles。
2. **AI 自行上网搜索并导入（0 API 配额）**：`manual_required` 结果里会返回 `agentFallback`（含英文原名 `queryTitle`、年份、`releaseTag`、推荐搜索词和避坑词），外部 AI 可以用自己的网页搜索/浏览器去字幕网站找匹配该 Release 的中文字幕（不绕验证码），下载到临时目录后交给技能质检落盘：
   - `./run.sh subs "<标题>" "<视频路径>" --type movie --import-file /tmp/subtitle.zip`（支持 `.srt`/`.ass`/`.ssa`/`.vtt`/`.zip`/`.rar`/`.7z` 或文件夹）
   - `./run.sh subs "<标题>" "<视频路径>" --type movie --import-url "https://.../sub.srt"`
   - 导入走完整的解包防穿越、Big5/GB18030 转 UTF-8、`opencc` 简繁转换、CJK 占比、覆盖率与时间轴校验、`noClobber` 保护和标准 `.zh.ass` 命名，**完全不消耗 OpenSubtitles 下载配额**。
- **503 真实原因透传**：解析 OpenSubtitles 返回体中的 `message`/`errors`，如果是 VIP 会员专享限制会直接报错原因并避免无意义立即重试。


### 声明式源、SubDL、安全导入与巡检报告（v0.6.0）

- **声明式 API 源（只改配置不改代码）**：任何 `type: "api"` 的字幕源都可以在私有 `config.json` 里写 `search` 与 `download` 块，支持 `{title}`、`{year}`、`{season}`、`{episode}`、`{sxxexx}`、`{imdbId}`、`{tmdbId}`、`{moviehash}` 占位符和 `$.subtitles[*]` 路径映射。`config.example.json` 已附默认关闭的 **SubDL** 模板（用环境变量 `SUBDL_API_KEY` 或 `auth.apiKeyFile` 提供 key）。
- **下载额度精确记账**：`dailyDownloadCount` 只在服务端真正签发下载链接时 +1；503 等失败单独计入 `attemptFailures`。OpenSubtitles 返回的 `remaining` 或响应头余量会写入 `lastServerRemaining` 并据此校准额度。
- **导入功能增强**：`--import-file` 配合 `--also-file <英文.srt>` 可生成“中上英下”的双语 ASS（按时间重叠合并）；自动把 `<i>`/`<b>` 转为 `{\i1}`/`{\b1}`，清除 `{\an8}`/`{\fs80}` 等干扰标签并防止 `\N` 注入新开事件；`--source-kind official|human|mt` 明确指定来源类型（用户主动导入的字幕不受自动联网 MT 开关拦截）；`--import-url` 支持 `--allow-domain` 域名白名单。
- **可选外部对齐**：开启 `subs.allowExternalAligner: true`（默认 false）后，若字幕时间轴不匹配且本机装有 `ffsubsync` 或 `alass`，可尝试外部对齐并复检质量。
- **库级巡检报告**：执行 `./run.sh subs sweep --root "/path/to/library" --type movie --dry-run --report`（或 `--sweep <dir> --report`），输出 `report` 字段，包含 `missingCount`（缺字幕数）、`missingList`（缺字幕清单）、各源 `sourceHitRate`（命中率）与 `mtShareOfInstalled`（机翻占比）。报告仅输出到本地终端/JSON，不自动向 Telegram 推送，也不自动创建定时任务。
