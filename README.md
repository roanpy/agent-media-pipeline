<div align="center">
  <h1>Agent Media Pipeline</h1>
  <p><strong>Let an AI agent find authorized media, then run a deterministic download-to-library pipeline.</strong></p>

  English · [简体中文](README.zh-CN.md)

  [![Status: Beta](https://img.shields.io/badge/status-beta-2563eb.svg)](#project-status)
  [![CI](https://github.com/roanpy/agent-media-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/roanpy/agent-media-pipeline/actions/workflows/ci.yml)
  [![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg?logo=python&logoColor=white)](#requirements)
  [![Agent Skill](https://img.shields.io/badge/Agent%20Skill-compatible-111827.svg)](SKILL.md)
  [![MIT License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
</div>

## The problem it solves

Media automation is usually split between simple download wrappers and large always-on server stacks. Agent Media Pipeline fills the middle ground: an AI agent searches, reviews, and asks for decisions; a local CLI performs downloading, transcoding or lossless organization, Plex-compatible metadata generation, validation, and optional archival.

It works without a NAS, a media server, Docker, or an `*Arr` stack. Archive targets can be local folders, external drives, or network storage, and are entirely optional.

## Key capabilities

| Capability | What it provides |
| --- | --- |
| Agent-guided discovery | Jackett, generic Torznab/Prowlarr, reusable web search templates, and browser-assisted public-source discovery |
| Multiple acquisition paths | Local files, magnet links, torrent files, HTTP(S) links, and yt-dlp-supported pages including YouTube and Bilibili |
| Explicit processing choices | TV/movie defaults with per-task transcode, organize, playlist, source-quality, authenticated-session, and archive overrides |
| Plex-ready output | Movie and TV naming (including optional episode titles), per-show/per-episode NFO, subtitles, episode thumbnails, poster, fanart, banner, and clear logo assets |
| Safe existing-library repair | Preview one show's folder, then repair episode names and per-episode NFO from reliable metadata without clobbering conflicts |
| Subtitle acquisition (`subs`) | Optional, off-by-default subsystem for local caches/drop-ins, configurable API/Cookie/MT subtitle providers, persistent challenge circuit-breaking, quality gates, and MT upgrades with backup |
| Local delivery or archival | Deliver finished Plex folders to `downloadDir`, or preflight and atomically merge/archive them into an existing library target |
| Safety and recovery | Private configuration, redacted sources, task locks, resumable workspaces, no-clobber archival, SHA-256 checks, safe stop, and mounted-volume checks |

This project only handles sources the user is authorized to access and download. It does not bypass DRM, paywalls, authentication controls, CAPTCHAs, or site restrictions.

## Why it is different

- It is an Agent Skill with an executable, deterministic backend—not only a prompt and not only a download wrapper.
- Agent judgment stays outside the destructive path: candidates are reviewed before acquisition, while filesystem changes follow strict validation rules.
- It covers the complete handoff from source discovery to a Plex-ready folder without requiring a permanent media automation stack.
- Local-only use is first-class. NAS and external-library targets are optional.
- The Python implementation uses only the standard library; external tools are invoked as explicit runtimes.

## Quick start

```bash
git clone https://github.com/roanpy/agent-media-pipeline.git
cd agent-media-pipeline
cp config.example.json config.json
chmod 600 config.json
./run.sh --version
./run.sh doctor
```

The example configuration delivers local output to `$HOME/MediaDownloader/Incoming` and defines no archive targets. Process a local movie without archiving; the finished Plex folder is delivered there and the task cache is removed:

```bash
./run.sh adopt "Example Movie" "/path/to/movie.mkv" \
  --type movie --no-archive
```

Download an authorized YouTube or Bilibili playlist, organize it as a TV season, keep the original containers, and leave the result locally:

```bash
./run.sh probe "PLAYLIST_URL" --playlist
./run.sh ingest "Course Name" "PLAYLIST_URL" \
  --type tv --downloader yt-dlp --playlist \
  --season 1 --episode 1 --no-transcode --no-archive
```

`probe URL` lists a single video's available formats. `probe URL --playlist` returns a redacted JSON summary of playlist count and order. Add `--cookies chrome` (or a private `0600` Netscape cookies.txt path) to both probe and ingest only when the user's authorized YouTube/Bilibili session is required.

Use one `ingest` command for the whole web pipeline. It downloads, transcodes or organizes, writes NFO/artwork, delivers or archives, and cleans its cache without a second `adopt` command. Add `--no-deliver` when the finished folder must stay in the owned workspace with no transfer or cleanup.

Run `./run.sh --help`, `./run.sh ingest --help`, or invoke the [`agent-media-pipeline` Skill](SKILL.md) and ask the agent in natural language.

## Requirements

- macOS or Linux
- Python 3.9+
- FFmpeg and FFprobe
- Optional: aria2 for torrents/direct links
- Optional: yt-dlp for supported web video sites and playlists
- Optional: Jackett, Prowlarr, or another Torznab endpoint for structured search
- Optional: TMDB API key for richer movie/TV metadata

Examples on macOS:

```bash
brew install ffmpeg aria2 yt-dlp
```

Secrets stay in environment variables such as `TMDB_API_KEY`, `JACKETT_API_KEY`, or `PROWLARR_API_KEY`. Do not put credentials in URLs or committed files.

## Common workflows

```bash
# Inspect tools, targets, profiles, and private search sources
./run.sh doctor
./run.sh profiles
./run.sh sources

# Inspect one video's source formats, or a playlist's count and order
./run.sh probe "VIDEO_URL"
./run.sh probe "PLAYLIST_URL" --playlist --cookies chrome

# Search configured structured sources; download URLs remain private
./run.sh search "Show Name S01" --source jackett --type tv --timeout 90

# Add a reusable public search template after reviewing it
./run.sh add-source public-site \
  'https://example.test/search?q={query}' --type web

# Add a private Torznab endpoint; only the environment-variable name is saved
./run.sh add-source prowlarr \
  'http://127.0.0.1:9696/1/api' --type torznab \
  --api-key-env PROWLARR_API_KEY

# Transcode to the default MP4 profile and archive to a configured target
./run.sh adopt "Show Name" "/path/to/Show.S01E01.mkv" \
  --type tv --transcode --target tv-library --merge

# Download provider subtitles with a web playlist when the source offers them
./run.sh ingest "Course Name" "PLAYLIST_URL" --type tv --downloader yt-dlp \
  --playlist --write-subs --sub-langs "zh-CN,en"

# Preserve the original container and organize only
./run.sh organize "Movie Name" "/path/to/Movie.mkv" \
  --type movie --target movie-library

# Preview one existing show, then apply the reviewed episode-name/NFO repair
./run.sh repair "Show Name" "/path/to/Show Name (2026)" --year 2026 --season 1 \
  --metadata "/path/to/metadata.json"
./run.sh repair "Show Name" "/path/to/Show Name (2026)" --year 2026 --season 1 \
  --metadata "/path/to/metadata.json" --update-nfo --apply
```

Transcoding removes inherited global and chapter metadata by default, while preserving language/title labels on mapped audio, video, and subtitle tracks. It then relies on normalized filenames, NFO, and local artwork. Organize/no-transcode mode preserves the media bytes and therefore does not alter embedded metadata.

The default transcode container comes from the profile that `defaultProfiles.tv|movie` selects (MP4 in the example). Profiles support only `mp4` and `mkv`. Transcoding preserves all soft-subtitle tracks as external sidecars and keeps all audio tracks by default. MKV additionally retains embedded subtitles and attachments; MP4 uses the sidecars rather than discarding subtitles. Existing same-stem external subtitles survive both modes. ASS styling is retained; bitmap/unsupported subtitle codecs are preserved in subtitle-only Matroska files, which are not universally recognized as external subtitles by Plex. Audio is encoded according to the profile, with language/title/disposition labels preserved; “all tracks” does not mean byte-identical audio. The example includes `movie1080-mkv` and `tv1080-mkv`; run `profiles` before selecting a name that may not exist in private configuration.

Track inspection reports embedded track counts, language, title, codec, default/forced flags, and zero-based ordinals, plus same-stem external subtitles. For both movies and TV episodes, existing external subtitles follow the final renamed video stem and retain their language/forced suffixes; they are copied into the final delivery/archive directory, not merely left in the cache. Unknown language is reported as `und`; external filename labels are hints, not verified language detection. Burning an explicitly selected embedded or external text subtitle creates **hard subtitles** (always visible, not switchable) and requires video re-encoding; it is never the default and does not remove the external subtitle copies. This applies to MP4 and MKV. Already-hardcoded text cannot reliably be detected or extracted by FFprobe. Organize/no-transcode preserves the original bytes and embedded tracks; it cannot burn subtitles or select a subset of audio tracks. A preservation failure stops delivery/cleanup and retains the source workspace.

```bash
./run.sh tracks "/path/to/Movie.mkv"
./run.sh ingest "Movie Name" "VIDEO_URL" --type movie --no-archive --track-review-seconds 60
# While check reports track-review, submit a reviewed choice:
./run.sh choose-tracks TASK_ID --burn-subtitle 0 --audio-tracks 0,1
# Or choose a hard subtitle before launching:
./run.sh adopt "Movie Name" "/path/to/Movie.mkv" --type movie --transcode --no-archive --burn-subtitle 0
# Or select by language; each episode resolves its own ordinal and rejects ambiguity:
./run.sh adopt "Movie Name" "/path/to/Movie.mkv" --type movie --transcode --no-archive \
  --burn-subtitle-lang zh-CN --sub-size 24 --sub-margin-v 24
# Or burn Movie.zh.srt, using the same-stem suffix shown by tracks:
./run.sh adopt "Movie Name" "/path/to/Movie.mkv" --type movie --transcode --no-archive --burn-sidecar zh.srt
```

External copies remain even for burned output. Disable selectable subtitles in the player when watching hard subtitles to avoid a second overlay.

The review window is optional and bounded; ordinary CLI runs do not wait. An agent uses it to ask after acquisition, then the pipeline continues with all tracks if there is no reply. `--burn-subtitle N`, `--burn-subtitle-lang zh-CN`, and `--burn-sidecar zh.srt` are mutually exclusive, and each is supported by `choose-tracks`. Language selection resolves one matching text subtitle per file, so ordinals may differ across episodes; zero/multiple matches, bitmap-only matches, or known language/script/forced mismatches fail before conversion. `zh`, `zh-CN`, `chi`, `zh-Hans`, and title labels such as Simplified/简体/简中 or Traditional/繁體/繁中 are supported; generic `zh` correctly errors when multiple Chinese tracks match. Optional `--sub-font`, `--sub-size` (1-200), and `--sub-margin-v` (0-1000) style hard subtitles without imposing a platform-specific font default. `--burn-sidecar` accepts a same-stem suffix shown by `tracks`, not an arbitrary path; every batch file must have that safe, unchanged subtitle. Late choices are rejected. `--audio-tracks` narrows audio only when explicitly supplied, and subtitle copies are always preserved. Common bitmap sidecars (`.sup`, `.idx`/`.sub`) are copied but not burned or OCR'd. Text burning requires an FFmpeg build with the `subtitles`/libass filter and suitable fonts; `doctor` reports filter capability separately. `MEDIA_DOWNLOADER_FFMPEG=/absolute/path/to/ffmpeg` is authoritative and never bypassed. Ordinary transcodes keep the configured/PATH binary; only a hard-burn request may fall back to a known executable candidate when no explicit binary is set, without scanning arbitrary applications. If unavailable, the error lists candidates. The pipeline does not guarantee CJK glyph coverage; unsupported bitmap burning fails clearly.

For yt-dlp sources, omit `--format` for the best available streams or set a ceiling such as `--format "bv*[height<=720]+ba/b[height<=720]"`. This controls source selection only. The default transcode profile determines the final MP4 output; `--no-transcode` preserves yt-dlp's downloaded codecs and container. Playlists and Bilibili multi-part collections require `--type tv --playlist` and are mapped in confirmed playlist order from `--season`/`--episode`.

`--write-subs` is valid only for yt-dlp sources. It downloads manual/auto external subtitle tracks, converts them to `srt`, and carries them through organize/transcode as same-stem sidecars; sources without subtitles are skipped. `--sub-langs` requires `--write-subs`, takes comma-separated codes (e.g. `zh-CN,en`), and defaults to `metadata.subtitleLanguages`, metadata language, then `zh-CN`. `--write-subs` itself never contacts third-party subtitle libraries; optional external subtitle acquisition is handled separately by the `subs` subsystem.

### Subtitle subsystem (`subs`)

The `subs` subsystem is disabled by default (`subs.enabled: false` in `config.json`) and uses JSON configuration only, with no hardcoded credentials or mandatory subtitle provider.

```bash
# Dry-run plan (no state files written, no subtitle files written)
./run.sh subs "Show Name" "/path/to/Show.S01E01.mkv" --type tv --dry-run

# Process a folder or sweep an existing show directory (never apply blindly without reviewing dry-run)
./run.sh subs "Show Name" "/path/to/Show Name (2026)" --type tv --season 1 --allow-mt

# Sweep with explicit provider selection / exclusions
./run.sh subs "Show Name" "/path/to/media" --type movie --providers local_cache,opensubtitles --exclude subhd --dry-run

# Allow automatic subtitle search during a normal pipeline run (default mode/profile settings still apply)
./run.sh adopt "Show Name" "/path/to/episodes" --type tv --sub-auto --no-transcode
```

Key behaviors and safety boundaries:

- **Language & naming**: files are written next to the final video as `<VideoStem>.<langTag>.<ext>` (for example `Show.zh.ass` plus optional `zh_srt` on `zh-Hans`). Machine-translated subtitles never use nonstandard tags such as `.zh-MT.ass`; MT provenance lives in the manifest and ASS header. Cantonese `zh-HK` and untagged `und` tracks are never silently treated as Simplified Chinese.
- **Completeness & quality gates**: embedded and external forced tracks, signs-only tracks, and bitmap subtitles (PGS/DVD/VobSub `.sup`/`.sub`) do not count as complete Chinese subtitles. Candidates must pass a Chinese-layer CJK ratio check, union-based dialogue time coverage, and end-time tolerance. Big5/GB18030/UTF-8/UTF-16 encodings are normalized to UTF-8 after filtering obvious ad cues, and `zh-TW` to Simplified conversion uses `opencc tw2sp` when available (otherwise skipped with a recorded reason, never mislabeled).
- **Timeline checks**: with a complete English reference track, segmented cue-offset tracking distinguishes constant offsets (shifted safely), linear FPS drift (rejected for constant shifting; optional external aligners are not invoked unless explicitly enabled), and cut/version mismatch (rejected and next candidate tried). Sources without an English reference fall back to duration/end-delta checks and record `referenceBasis`.
- **Providers & circuit breaking**: configure providers under `subs.providers` in private `config.json` (`local_cache`, `api`, `web_cookie`, `web_mt`). Secrets come only from environment variables (`apiKeyEnv`) or private `0600` cookie files (`cookieFile` validated via `require_private_input`). HTTP 401/402/403/429/503, HTML instead of expected subtitle/API content, or Turnstile/hCaptcha/reCAPTCHA markers trip a persistent cooldown breaker stored under `stateDir/subs/` so concurrent jobs skip the source. CAPTCHAs are never solved automatically. When nothing qualifies, items are listed in `manual_required` with search hints; user-downloaded files placed in `dropInDir` are automatically matched and validated on the next run.
- **API keys & OpenSubtitles login**: for API providers, `auth.apiKeyEnv` (environment variable, checked first) can be paired with `auth.apiKeyFile` (or `auth.filePath`) pointing to a private `0600` file containing just the key — `open_private_input()` verifies ownership, regular-file status, single hard link, and zero group/other permissions before reading, and never relies on shell startup files like `~/.zshenv`. Never store the key inline in `config.json` or inside the skill directory. For OpenSubtitles (`apiFlavor: "opensubtitles"`), an API key alone (`Api-Key` header) works for searches; if you also set `auth.usernameEnv`/`auth.passwordEnv` (default env names `OPENSUBTITLES_USERNAME` / `OPENSUBTITLES_PASSWORD`, or `usernameFile`/`passwordFile` as `0600` files), `subs` logs in at `{baseUrl}/login`, caches the JWT Bearer token for 20 hours in `stateDir/subs/auth-tokens.json` (`0600`, locked), and attaches `Authorization: Bearer <token>` on download requests. Login endpoints are never probed when credentials are absent, and challenge pages trigger the same circuit breaker without bypassing.
- **Archival, no-clobber & MT upgrades**: inside `ingest`/`adopt`/`organize` with `--sub-auto`, subtitles are placed in the pipeline's `outputRoot` (`Season XX/`) *before* `archive()`, so normal target archiving, `--no-archive` delivery to `downloadDir`, and cache cleanup apply together. A missing subtitle does not fail an already finished video unless `subs.strict: true`. Existing different subtitles are never overwritten (`noClobber`). Replacing a previous MT subtitle requires `allowUpgradeFromMt: true` (or `--allow-upgrade-from-mt`), a matching manifest `machineTranslated: true` record and SHA-256 match on disk, and saves a backup outside the media library first. `subs.strict`, `ocrMode: "auto"` (optional local `tesseract` check when soft subs are absent before MT), and offline `doctor` checks (`subs`, `subs:tool:*`) are included.
- **OpenCC discovery, caching & sweep speed**: by default `languageTagStyle` is `zh`, so installed Simplified/bilingual files use `<VideoStem>.zh.ass` (and `zh-Hans.srt` when `zh_srt` is also enabled); MT status is only recorded in the manifest and ASS header. For `zh-TW` to Simplified conversion, `subs` tries in-process `opencc`, an `opencc` CLI, `subs.openccPath` (either an `opencc` binary or a virtualenv `python` executable), and common workspace `.venv` Python interpreters (for example an OpenClaw workspace `.venv/bin/python` where the `opencc` Python package is installed) — no system package install is required. Track inventories and extracted subtitle cues are cached by `(path, size, mtime_ns)` under `stateDir/subs/` to avoid repeated `ffprobe`/`ffmpeg` reads on NAS/network storage (`--dry-run` never writes these caches). `subs` output is explicit: `skipped_existing` entries report `skipReason` and never carry a misleading `manualRequiredReason`, while `manual_required` entries carry both `manualRequiredReason` and `manualRequired` details. Folder/sweep runs accept `--concurrency N` (`1`–`4`, default `1`); provider rate limits and persistent circuit breakers still apply across workers.

Additional quota and large-file protections in `subs`:

- **Movie-first automatic subtitles, on-demand TV (always check existing subtitles first)**: with `subs.enabled: true` and `subs.autoAfterProcess: true`, `ingest`/`adopt`/`organize` delivers and archives the video FIRST (after organize/transcode, NFO and artwork), and checks subtitles LAST — writing subtitle sidecars directly beside the final delivered video. Video delivery never waits on subtitle lookups, and a missing subtitle never blocks a finished video. **Both movies and TV always check embedded and neighboring external subtitles first**: if a complete non-forced Chinese text subtitle already exists, it is used as-is (`skipped_existing`) — nothing is searched online and nothing is downloaded. Only when Chinese subtitles are missing do movies search online providers (`autoMovieOnline: true`, default), whereas TV episodes only check local cache/`dropInDir` automatically (`autoTvOnline: false`) to avoid spending daily quotas. Passing `--sub-auto` on a specific command explicitly enables online search for TV episodes on demand. Existing subtitles are never overwritten (`noClobber`).

- **Free search vs quota-counted downloads**: `dailyBudget` limits only actual subtitle download calls (`is_download=True`), tracked separately as `dailyDownloadCount` from free search requests. For providers with a `dailyBudget` (for example OpenSubtitles `dailyBudget: 5`), each run downloads **at most `maxDownloadsPerRun` candidates (default 1)** and stops as soon as one passes quality gates — saving the remaining daily quota instead of auto-trying dozens of downloads. `--dry-run` **never calls download endpoints**: it performs only free search requests and lists `search_hit_dry_run` candidates. Set `userAgent` on OpenSubtitles to a standard client name such as `AgentMediaPipeline v0.5.2`.
- **Large-file fast path**: external subtitle sidecars are read and validated **before** embedded tracks, and the first complete Chinese sidecar short-circuits without extracting multi-GB embedded streams. Only ONE best embedded English reference track (non-SDH/non-forced) is extracted per file, bounded by `subs.probeTimeoutSeconds` (default `45` seconds). If extraction times out or has no embedded track, `subs` marks a 24-hour negative cache (preventing repeated scans on NAS) and falls back to duration/coverage checks (`coverageBasis: "self_duration"`, `referenceBasis: "duration_only"`) instead of hanging.


The default Plex TV template appends a verified per-episode title when available: `Show - S01E03 - Episode title.ext`. With no reliable title it keeps `Show - S01E03.ext`. The same title and episode-specific provider ID are written to the sibling episode NFO; `tvshow.nfo` remains show-level and does not embed the episode catalogue. Metadata lookups are opt-in: `metadata.provider: "none"` disables all provider requests, and omitting the metadata block does not trigger an implicit TVMaze request. If `metadata.requireArtwork` is enabled but no poster is found, use `--allow-missing-artwork` for a one-task exception; it does not modify the private config. `provider: "tmdb"` retains the TVMaze fallback by default; an omitted provider needs an explicit `tvFallback: "tvmaze"` to enable it. TMDB, TVMaze fallback, Jackett, and Prowlarr are optional; missing credentials do not block direct/local/web ingest.

`repair` accepts exactly one existing show folder and emits a JSON preview by default; only explicit `--apply` changes files. It supports Season 0 and carries same-stem subtitles, episode images, and NFO with the media. Missing reliable titles preserve original paths, and `tvshow.nfo` is never changed. Every new path is copied and byte-verified before the old path is removed, so interruption can leave duplicates but not lose media. Multi-episode files such as `S01E01-E02` must still be split first. `--metadata` requires an existing regular JSON file; missing paths fail immediately.

## Safety and privacy

- Search results expose review fields and candidate IDs, not stored download URLs.
- `--version`, doctor, dry-run, and task status expose the pipeline version/config schema for stale-install detection.
- Signed or tokenized URLs can be supplied through a user-owned `0600` file with `--source-file`.
- `config.json`, default work/cache folders, runtime state, logs, `.env*`, and commonly named cookies files are Git-ignored; private JSON files are written as `0600`, and the private config must not be a symlink. Custom credential filenames still require review before committing.
- `check` reports `stale: true` only when neither recorded owned process is running. `orphaned: true` means a downloader is still running without its pipeline parent; stop it before retrying. These diagnostic flags do not modify stored state.
- Metadata and remote artwork accept only DNS-resolved public HTTP(S) destinations and reject cross-host or HTTPS-downgrade redirects; explicitly configured local indexers remain supported.
- Existing different files are never overwritten. Matching files are verified before being accepted.
- Existing-library repair rejects library/category roots, duplicate SxxEyy media, and existing destinations; it previews by default and leaves legacy empty directories alone.
- Archive conflict preflight prevents a late artwork conflict from leaving a task partially delivered; an output containing only NFO/artwork/subtitles is rejected. For incremental TV episodes, `--merge` keeps existing different artwork (show-level poster/fanart/banner/clearlogo, episode thumbnails, season posters) and `tvshow.nfo` while media, subtitle, and episode-NFO conflicts still fail.
- aria2 stops after the configured sustained-zero-traffic interval (`btStopTimeoutSeconds`, default 600 seconds); source fallback remains an explicit agent/user decision.
- `downloadRetries` controls finite native network retries (`0-10`, default `3`; `0` disables them). Counts are per aria2 request or yt-dlp HTTP/fragment/extractor request, not a whole playlist; unavailable yt-dlp fragments abort the download. Existing task timeouts still apply, and the pipeline does not switch sources automatically.
- `doctor` reports tool versions and yt-dlp's Deno/EJS inventory without contacting sites. `doctor --online` explicitly probes configured TMDB `/configuration` and enabled Torznab `t=caps` endpoints (10s each), unless offline mode is set; readable caps do not prove download availability. `doctor --cookies SPEC` checks a private file's permissions or accepts a browser specification; neither proves a working login. YouTube setup follows the upstream [EJS guide](https://github.com/yt-dlp/yt-dlp/wiki/EJS).
- Delivery/archive cleanup runs only after size, SHA-256, media, and target-identity checks succeed. Use `--keep-work` to retain the task cache for debugging.
- Failed local retries fingerprint same-stem subtitle and conventional artwork siblings; after changing one, use `--reset-work` only after confirming the new source.
- `--reset-work` removes only a verified task-owned workspace and must be used deliberately.
- Newly discovered reusable websites are saved only after user confirmation and only to private `config.json`.

## Plex compatibility

The default naming preset follows Plex's recommended movie and season/episode layout. Local assets include `poster`, `fanart`, `banner`, and `clearlogo`; movie, show, and episode NFO files are generated for the Plex NFO Agent. The official NFO Agent requires Plex Media Server 1.43.1 or newer. Enable local assets in the Plex library settings when using local artwork.

Plex episode artwork uses the exact video basename with a `.jpg` extension: an agent-supplied `thumbPath`/`thumbUrl` takes precedence, then TMDB's episode `still_path`. Season artwork goes inside its season folder as `Season02.jpg`, or `season-specials-poster.jpg` for Season 0.

When adding S02 with `--merge`, existing `tvshow.nfo`, poster, and fanart remain unchanged, and an existing different episode thumbnail or season poster is kept instead of failing the task; the pipeline adds new episode NFO/artwork/subtitles and the season poster when that slot is free. Plex does not require rewriting show-level metadata for a new season, and `season.nfo` is optional. Legacy root `thumb.png` is not maintained as a Plex-standard asset.

Ordinary channel uploads, clips, and unmatched web videos may fit a separate Plex “Other Videos” library better than a movie or TV library. This project does not automatically disguise arbitrary web content as catalogued film or television.

## Project status

The source is **beta**. The core local-file, HTTP, yt-dlp, transcode, organize, metadata, incremental archive, resume, owned-child stop, and safety paths are covered by a dependency-free integration test. Real indexers, public websites, downloader versions, and network mounts remain environment-dependent.

qBittorrent and Transmission are not built-in download clients. aria2 handles the current torrent/direct-link path; generic Torznab already supports Prowlarr-compatible discovery. A future client adapter should only be added with isolated download directories, authenticated API handling, completion polling, and explicit cleanup semantics.

## Development and validation

```bash
./scripts/smoke-test.sh
python3 -m py_compile media-downloader.py tests/test_pipeline.py
ruff check media-downloader.py tests/test_pipeline.py
python3 /path/to/skill-creator/scripts/quick_validate.py .
```

## AI-assisted development disclosure

This project is owner-led and developed with AI assistance for design, implementation, testing, review, and documentation. The project owner reviews the resulting changes and remains responsible for maintenance, security, and licensing decisions.

## License

The project source is released under the [MIT License](LICENSE). FFmpeg, aria2, yt-dlp, Plex, TMDB, Jackett, Prowlarr, and supported websites are separate projects or services governed by their own licenses and terms.


### Subtitle provider pluggability & identity safety (v0.5.5)

- **OpenSubtitles is optional, never required**: `subs` iterates every enabled provider in `subs.providers` sorted by `priority` (local cache, `dropInDir`, custom HTTP APIs, OpenSubtitles, ASSRT, etc.). When `OPENSUBTITLES_API_KEY` is absent or `opensubtitles.enabled` is `false` (or its circuit breaker is cooling), remaining configured providers run normally. Tests verify installation through a non-OpenSubtitles custom API provider alone.
- **Query by original title and IDs**: `subs` reads `metadata.originalTitle`, `ids.tmdb`/`ids.imdb` or adjacent `movie.nfo`/episode `.nfo` (`<originaltitle>`, `<uniqueid>`) to build search queries and pass `imdb_id`/`tmdb_id` filters to providers, instead of sending only a localized Chinese title.
- **Triple identity gate before spending quota**: OpenSubtitles `feature_details` (`tmdb_id`, `imdb_id`, `year`, `title`) is checked before any download call: contradicting TMDB/IMDb IDs, conflicting years, or known spoof keywords (`Asylum`) are rejected at zero download cost. Machine-translated flags returned by the provider (`machine_translated`/`ai_translated`) are respected and require `--allow-mt`. CLI `--prefer-release` and `--reject-release` let callers narrow to specific release groups/formats.
- **503 vs human challenges**: HTTP 503 (server overload/maintenance) is retried with short backoff and falls back to a short cooldown (`transientCooldownSeconds`, default `600`s) instead of a 1-hour human-challenge circuit break. True CAPTCHA/Turnstile/401/403/429 responses still trip the strict circuit breaker and are never bypassed.


### Agent web-search fallback and subtitle import (v0.5.6)

When online subtitle providers fail (e.g. OpenSubtitles returns HTTP 503 with quota/VIP limits) or return no match:

1. **Other configured providers still run** in the same command (local cache, `dropInDir`, custom `api`, ASSRT, etc.), regardless of whether OpenSubtitles is configured or enabled.
2. **`agentFallback` guidance**: `manual_required` results now include `agentFallback` with `queryTitle` (original English title), `year`, `releaseTag`, `keywords`, and `avoidKeywords`. An external AI agent can use its own web search / browser to find the matching subtitle on public subtitle sites (without bypassing CAPTCHAs or paywalls), download it to a temp file/archive, and pass it back to the pipeline:
   - `./run.sh subs "<Title>" "<VideoPath>" --type movie --import-file /tmp/subtitle.zip` (supports `.srt`, `.ass`, `.ssa`, `.vtt`, `.zip`, `.rar`, `.7z`, or a folder)
   - `./run.sh subs "<Title>" "<VideoPath>" --type movie --import-url "https://.../sub.srt"`
   - Imports run the full safety and quality gates (safe unpacking, Big5/GB18030 → UTF-8, opencc conversion, CJK ratio, coverage, timeline checks, `noClobber`, standard `.zh.ass` naming) and consume **zero OpenSubtitles API quota**.
- **Better error detail**: HTTP 503 responses from OpenSubtitles parse the server's `message`/`errors` body (surfacing VIP/subscription restrictions explicitly and avoiding pointless immediate retries when the message says VIP/premium is required).


### Declarative providers, SubDL, safe import & sweep reports (v0.6.0)

- **Declarative JSON API providers (no code changes needed)**: any provider with `type: "api"` can declare `search` and `download` blocks in private `config.json`. Supported placeholder tokens include `{title}`, `{year}`, `{season}`, `{episode}`, `{sxxexx}`, `{imdbId}`, `{tmdbId}`, `{moviehash}`. Example (SubDL is included as an optional disabled template in `config.example.json`, using `SUBDL_API_KEY` env or `auth.apiKeyFile`):
  ```json
  {
    "name": "subdl", "enabled": true, "type": "api", "priority": 4,
    "auth": {"type": "token_param", "apiKeyEnv": "SUBDL_API_KEY", "tokenParam": "api_key"},
    "search": {
      "url": "https://api.subdl.com/api/v1/subtitles",
      "params": {"imdb_id": "{imdbId}", "languages": "ZH", "subs_per_page": "20"},
      "map": {"items": "$.subtitles[*]", "id": "$.id", "title": "$.release_name", "url": "$.url", "lang": "$.language"}
    }
  }
  ```
- **Honest download quota accounting**: `dailyDownloadCount` only increments when a download link is actually issued by the provider; failed downloads (including HTTP 503) increment `attemptFailures` separately. When OpenSubtitles returns `remaining` (or `X-RateLimit-Remaining`), it is stored as `lastServerRemaining` and reconciled with the local budget.
- **Safer imports**: `--import-file` accepts `--also-file <english.srt>` to merge Simplified Chinese on top and English below in the bilingual ASS (with time-overlap merging); `<i>`/`<b>` tags normalize to `{\i1}`/`{\b1}`, layout overrides like `{\an8}`/`{\fs80}` and `\N` newline injection are sanitized. `--source-kind official|human|mt` sets manifest `sourceKind` and `machineTranslated` explicitly (user imports are honored even when automatic web MT search is off). `--import-url` supports `--allow-domain a.com,b.com` host allowlists plus archive size/extraction guards.
- **Optional external aligners**: set `subs.allowExternalAligner: true` (default `false`) to let `subs` try local `ffsubsync` (`alignMediaPath`) or `alass` (`alignReferenceSrt`) when constant-offset timeline checks fail, re-running quality checks on the result.
- **Library sweep reports**: `./run.sh subs sweep --root "/path/to/library" --type movie --dry-run --report` (or `--sweep <dir> --report`) adds `report` to the JSON output with `missingCount`, `missingList`, `byAction`, `byProvider`, per-source `sourceHitRate`, and `mtShareOfInstalled`. Reports are local CLI/JSON output only; sending summaries to Telegram or scheduling cron is left to your own automation.


### Optional aligners and hard-subtitle OCR (v0.6.3)

- All subtitle outputs run a final tag-sanitation pass at render/write time (`<i>`/`<b>` → `{\i1}`/`{\b1}`, removing `\an8`/`\fs` layout tags, preventing `\N` cue injection).
- `subs.allowExternalAligner` (default `false`) enables optional local alignment tools when constant-offset checks fail. Install them only if you want audio/subtitle-rate alignment: `brew install alass` (or download releases) and `pip install ffsubsync` (in a venv or Homebrew). When enabled, `subs` tries `alass` (with `alignReferenceSrt`) or `ffsubsync` (with `alignMediaPath`) and re-validates quality afterwards.
- Hard-subtitle OCR uses local `tesseract` in a single batched pass (bottom 20% tiled sheet, 1 OCR process). `ocrMode: "auto"` controls MT-gate OCR; `ocrOnMissingSoftSubs` (default `false` to keep pipeline fast) additionally checks for burned-in subtitles *before* spending online download quota. Set `ocrOnMissingSoftSubs: true` on hosts where avoiding duplicate soft subtitles matters more than ~3s OCR per movie.
- `subs sweep --root <dir> --report` returns `report.summaryText` (a one-line Chinese summary) suitable for a cron script to forward to Telegram via your existing bot without the skill owning external push credentials.
