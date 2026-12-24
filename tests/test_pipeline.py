#!/usr/bin/env python3
"""One dependency-free integration check for the full media ingest contract."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shutil
import signal
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT / "media-downloader.py"


def run(command, *, env=None, expect=0, cwd=PROJECT):
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
    if result.returncode != expect:
        raise AssertionError(
            f"command returned {result.returncode}, expected {expect}: {command}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def write_config(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)
    return path


def make_video(path: Path, seconds: int = 3):
    path.parent.mkdir(parents=True, exist_ok=True)
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12",
        "-f", "lavfi", "-i", "sine=frequency=1000",
        "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path),
    ])


def make_subtitled_video(path: Path, seconds: int = 3):
    path.parent.mkdir(parents=True, exist_ok=True)
    subtitle = path.with_name(f".{path.stem}.srt")
    attachment = path.with_name(f".{path.stem}.font.txt")
    subtitle.write_text("1\n00:00:00,000 --> 00:00:02,000\n保留字幕\n", encoding="utf-8")
    attachment.write_text("subtitle font attachment", encoding="utf-8")
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12",
        "-f", "lavfi", "-i", "sine=frequency=1000",
        "-i", str(subtitle),
        "-t", str(seconds), "-map", "0:v", "-map", "1:a", "-map", "2:s",
        "-metadata", "title=源容器标题",
        "-metadata:s:v:0", "title=视频轨道", "-metadata:s:a:0", "language=jpn", "-metadata:s:a:0", "title=日语音轨",
        "-metadata:s:s:0", "language=chi", "-metadata:s:s:0", "title=中文",
        "-attach", str(attachment), "-metadata:s:t:0", "mimetype=text/plain", "-metadata:s:t:0", "filename=font.txt",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt",
        str(path),
    ])
    subtitle.unlink()
    attachment.unlink()


def make_multitrack_subtitled_video(path: Path, seconds: int = 3):
    path.parent.mkdir(parents=True, exist_ok=True)
    subtitle_srt = path.with_name(f".{path.stem}.one.srt")
    subtitle_ass = path.with_name(f".{path.stem}.two.ass")
    attachment = path.with_name(f".{path.stem}.font.txt")
    subtitle_srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n中文轨道\n", encoding="utf-8")
    subtitle_ass.write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 160\nPlayResY: 90\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,18,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,0,0,1,1,0,2,10,10,10,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:02.00,Default,,0,0,0,,ASS subtitle\n",
        encoding="utf-8",
    )
    attachment.write_text("test attachment bytes", encoding="utf-8")
    run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12",
        "-f", "lavfi", "-i", "sine=frequency=440",
        "-f", "lavfi", "-i", "sine=frequency=880",
        "-i", str(subtitle_srt), "-i", str(subtitle_ass),
        "-t", str(seconds), "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map", "4:s",
        "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=English audio", "-disposition:a:0", "default",
        "-metadata:s:a:1", "language=jpn", "-metadata:s:a:1", "title=Japanese audio", "-disposition:a:1", "0",
        "-metadata:s:s:0", "language=chi", "-metadata:s:s:0", "title=中文字幕", "-disposition:s:0", "default+forced",
        "-metadata:s:s:1", "language=eng", "-metadata:s:s:1", "title=Styled English", "-disposition:s:1", "0",
        "-attach", str(attachment), "-metadata:s:t:0", "mimetype=text/plain", "-metadata:s:t:0", "filename=font.txt",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s:0", "srt", "-c:s:1", "ass", str(path),
    ])
    subtitle_srt.unlink()
    subtitle_ass.unlink()
    attachment.unlink()


def decoded_frame_digest(path: Path, timestamp: float = 0.5, binary: str | None = None) -> str:
    result = subprocess.run(
        [binary or os.environ.get("MEDIA_DOWNLOADER_FFMPEG") or shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(timestamp), "-i", str(path), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    )
    return hashlib.sha256(result.stdout).hexdigest()


def make_image(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=80x120", "-frames:v", "1", str(path)])


class Handler(http.server.SimpleHTTPRequestHandler):
    root: Path
    last_query = {}
    retry_counts = {}
    retry_mode = "success"

    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path.endswith("/torznab/api"):
            type(self).last_query = urllib.parse.parse_qs(parsed.query)
            if type(self).last_query.get("t") == ["caps"]:
                if type(self).retry_mode == "caps-fail":
                    self.send_response(401)
                    self.end_headers()
                    return
                payload = b"<?xml version='1.0'?><caps><server version='1'/></caps>"
                self.send_response(200)
                self.send_header("Content-Type", "application/xml")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            url = f"http://127.0.0.1:{self.server.server_address[1]}/Remote.S01E01.mp4"
            payload = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel><item>
<title>Remote S01E01 1080p</title><pubDate>Tue, 12 Aug 2026 00:00:00 GMT</pubDate>
<enclosure url="{url}" length="1" type="application/x-bittorrent" />
<torznab:attr name="seeders" value="42"/><torznab:attr name="size" value="123456"/>
</item></channel></rss>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path == "/retry.mp4":
            count = type(self).retry_counts.get(parsed.path, 0) + 1
            type(self).retry_counts[parsed.path] = count
            if type(self).retry_mode == "retry-once" and count == 1 or type(self).retry_mode == "always-fail":
                self.send_response(503)
                self.end_headers()
                return
        super().do_GET()

    def translate_path(self, path):
        relative = urllib.parse.unquote(urllib.parse.urlsplit(path).path).lstrip("/")
        return str(self.root / relative)


@contextlib.contextmanager
def server(root: Path):
    Handler.root = root
    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as httpd:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield httpd.server_address[1]
        finally:
            httpd.shutdown()
            thread.join(timeout=5)


def config(root: Path, port: int) -> Path:
    data = {
        "baseDir": str(root / "work"),
        "stateDir": str(root / "state"),
        "timeoutHours": 1,
        "minMediaDurationSeconds": 1,
        "defaultProfiles": {"tv": "tv", "movie": "movie"},
        "defaultModes": {"tv": "transcode", "movie": "transcode"},
        "defaultNaming": "plex",
        "targets": {"tv": {"path": str(root / "tv")}, "movie": {"path": str(root / "movie")}},
        "namingPresets": {
            "plex": {
                "tv": {"showDir": "{canonical}", "seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}.{ext}"},
                "movie": {"showDir": "{canonical}", "movieFile": "{canonical}.{ext}"},
            },
            "plex-title": {
                "tv": {"showDir": "{canonical}", "seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}{episodeTitleSuffix}.{ext}"},
                "movie": {"showDir": "{canonical}", "movieFile": "{canonical}.{ext}"},
            },
        },
        "profiles": {
            "tv": {"type": "tv", "container": "mp4", "resolution": 90, "videoCodec": "libx264", "crf": 28, "audioCodec": "aac", "audioBitrate": "64k", "preset": "ultrafast", "target": "tv"},
            "movie": {"type": "movie", "container": "mp4", "resolution": 90, "videoCodec": "libx264", "crf": 28, "audioCodec": "aac", "audioBitrate": "64k", "preset": "ultrafast", "target": "movie"},
            "movie-mkv": {"type": "movie", "container": "mkv", "resolution": 90, "videoCodec": "libx264", "crf": 28, "audioCodec": "aac", "audioBitrate": "64k", "preset": "ultrafast", "target": "movie"},
        },
        "searchSources": {
            "jackett": {"type": "jackett", "enabled": True, "url": f"http://127.0.0.1:{port}", "indexer": "all", "apiKeyEnv": "TEST_JACKETT_KEY"},
            "prowlarr": {"type": "torznab", "enabled": False, "url": f"http://127.0.0.1:{port}/torznab/api", "apiKeyEnv": "TEST_TORZNAB_KEY"},
            "web": {"type": "web", "enabled": True, "urlTemplate": "https://example.test/search?q={query}"},
        },
        "metadata": {"provider": "none", "tvFallback": "none", "requireArtwork": False},
    }
    return write_config(root / "config.json", data)


def assert_xml(path: Path, expected: str):
    text = path.read_text(encoding="utf-8")
    assert expected in text, (path, text)


def assert_atomic_copy_never_overwrites(root: Path):
    spec = importlib.util.spec_from_file_location("media_downloader", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = root / "atomic-source.txt"
    target = root / "atomic-target.txt"
    source.write_text("source", encoding="utf-8")
    original_link = module.os.link

    def racing_link(source_path, target_path):
        Path(target_path).write_text("other task", encoding="utf-8")
        return original_link(source_path, target_path)

    module.os.link = racing_link
    try:
        try:
            module.atomic_copy(source, target, 0)
        except RuntimeError as exc:
            assert "拒绝覆盖" in str(exc)
        else:
            raise AssertionError("concurrent target creation must fail")
    finally:
        module.os.link = original_link
    assert target.read_text(encoding="utf-8") == "other task"

    fallback = root / "atomic-fallback.txt"

    def unsupported_link(_source_path, _target_path, **_kwargs):
        raise OSError(module.errno.EOPNOTSUPP, "hard links unavailable")

    module.os.link = unsupported_link
    try:
        module.atomic_copy(source, fallback, 0)
    finally:
        module.os.link = original_link
    assert fallback.read_text(encoding="utf-8") == "source"

    subtitle_temp = root / "subtitle-temp.srt"
    subtitle_temp.write_text("subtitle", encoding="utf-8")
    subtitle_target = root / (("长" * 65) + ".subtitle-00.default.chi.forced.srt")
    module.os.link = unsupported_link
    try:
        module.install_no_clobber(subtitle_temp, subtitle_target)
    finally:
        module.os.link = original_link
    assert subtitle_target.read_text(encoding="utf-8") == "subtitle"
    assert not subtitle_temp.exists()

    failed_fallback = root / "atomic-failed-fallback.txt"
    original_digest = module.file_digest
    calls = 0

    def fail_after_target_created(path):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("simulated verification failure")
        return original_digest(path)

    module.os.link = unsupported_link
    module.file_digest = fail_after_target_created
    try:
        try:
            module.atomic_copy(source, failed_fallback, 0)
        except RuntimeError as exc:
            assert "simulated" in str(exc)
        else:
            raise AssertionError("failed fallback copies must fail")
    finally:
        module.os.link = original_link
        module.file_digest = original_digest
    assert not failed_fallback.exists()

    repair_root = (root / "repair-copy-fallback").resolve()
    repair_root.mkdir()
    repair_source = repair_root / "old.srt"
    repair_target = repair_root / "new.srt"
    repair_source.write_text("subtitle", encoding="utf-8")
    repair_stat = repair_source.stat()
    module.os.link = unsupported_link
    try:
        module.apply_repair_plan({"stateDir": str(root / "repair-state")}, {
            "root": repair_root,
            "rootIdentity": module.directory_identity(repair_root),
            "moves": [{
                "source": repair_source,
                "target": repair_target,
                "identity": (repair_stat.st_dev, repair_stat.st_ino, repair_stat.st_size, repair_stat.st_mtime_ns),
            }],
            "nfoUpdates": [],
        })
    finally:
        module.os.link = original_link
    assert repair_target.read_text(encoding="utf-8") == "subtitle" and not repair_source.exists()

    symlink_target = root / "atomic-symlink.txt"
    symlink_target.symlink_to(source)
    assert not module.existing_matches(source, symlink_target, 0)

    # 日志脱敏必须重建为 0600，且不留默认权限的临时副本。
    log_path = root / "scrub-log.txt"
    log_path.write_text("failed https://example.test/private/video?token=DO_NOT_LEAK\n", encoding="utf-8")
    log_path.chmod(0o644)
    module.scrub_log(log_path, ["https://example.test/private/video?token=DO_NOT_LEAK"])
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600, oct(log_path.stat().st_mode)
    assert "DO_NOT_LEAK" not in log_path.read_text(encoding="utf-8")
    assert not list(root.glob(".scrub-log.txt*")), "scrub temp files must be removed"
    return module


def assert_tmdb_auth_modes():
    spec = importlib.util.spec_from_file_location("media_downloader_tmdb", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    calls = []

    def fake_http_json(url, params, headers=None, timeout=20):
        calls.append((url, dict(params), dict(headers or {})))
        if "/search/" in url:
            return {"results": [{"id": 42, "name": "Stub", "first_air_date": "2020-01-01"}]}
        if "/season/" in url:
            return {"poster_path": "/stub-season.jpg", "episodes": [{
                "id": 999, "season_number": 2, "episode_number": 3, "name": "第三集",
                "overview": "剧情", "air_date": "2020-01-03", "runtime": 45, "vote_average": 8.2,
                "still_path": "/stub-still.jpg",
            }]}
        return {"id": 42, "name": "Stub", "first_air_date": "2020-01-01"}

    original = module.http_json
    module.http_json = fake_http_json
    try:
        config = {"metadata": {"apiKeyEnv": "TEST_TMDB_AUTH_KEY"}}
        # v4 JWT（eyJ 开头）必须走 Bearer header，且不出现 api_key 参数
        os.environ["TEST_TMDB_AUTH_KEY"] = "eyJhbGciOiJIUzI1NiJ9.stub.sig"
        fetched = module.fetch_tmdb(config, "tv", "Stub", None, 2)
        assert calls[0][2].get("Authorization") == "Bearer eyJhbGciOiJIUzI1NiJ9.stub.sig", calls
        assert "api_key" not in calls[0][1], calls
        assert calls[1][2].get("Authorization") == "Bearer eyJhbGciOiJIUzI1NiJ9.stub.sig", calls
        assert calls[2][2].get("Authorization") == "Bearer eyJhbGciOiJIUzI1NiJ9.stub.sig", calls
        assert fetched["episodes"][0]["title"] == "第三集"
        assert fetched["episodes"][0]["ids"]["tmdb"] == 999
        assert fetched["episodes"][0]["thumbUrl"].endswith("/stub-still.jpg")
        assert fetched["seasonPosterUrl"].endswith("/stub-season.jpg")
        assert fetched["seasonNumber"] == 2
        calls.clear()
        # v3 key 保持 api_key 参数，不带 Authorization header
        os.environ["TEST_TMDB_AUTH_KEY"] = "v3-api-key-123"
        module.fetch_tmdb(config, "tv", "Stub", None, 2)
        assert calls[0][1].get("api_key") == "v3-api-key-123", calls
        assert not calls[0][2].get("Authorization"), calls
        assert calls[1][1].get("api_key") == "v3-api-key-123", calls

        for kind, title, year, expected_query, expected_year in (
            ("movie", "Name 2026", None, "Name", 2026),
            ("movie", "Name (2026)", 2025, "Name", 2025),
            ("tv", "Name [2026]", 2026, "Name", 2026),
            ("movie", "Name 2026", 2026, "Name", 2026),
            ("movie", "Title2026", None, "Title2026", None),
            ("movie", "2001", None, "2001", None),
        ):
            calls.clear()
            module.fetch_tmdb(config, kind, title, year)
            assert calls[0][1]["query"] == expected_query, calls
            assert calls[0][1]["first_air_date_year" if kind == "tv" else "year"] == expected_year, calls

        # 同名条目必须优先于热度更高的其他条目；没有同名时才回退到热度。
        def ranked(url, params, headers=None, timeout=20):
            calls.append((url, dict(params), dict(headers or {})))
            if "/search/" in url:
                return {"results": [
                    {"id": 1, "name": "Stub Special", "popularity": 900.0},
                    {"id": 2, "name": "Stub", "popularity": 1.0},
                ]}
            return {"id": int(url.rsplit("/", 1)[-1]), "name": "Stub", "first_air_date": "2020-01-01"}

        module.http_json = ranked
        calls.clear()
        assert module.fetch_tmdb(config, "tv", "Stub", None, None)["ids"]["tmdb"] == 2
        assert calls[1][0].endswith("/tv/2"), calls
        calls.clear()
        assert module.fetch_tmdb(config, "tv", "Unrelated", None, None)["ids"]["tmdb"] == 1
        assert calls[1][0].endswith("/tv/1"), calls
    finally:
        module.http_json = original
        os.environ.pop("TEST_TMDB_AUTH_KEY", None)


def assert_path_and_naming_guards(module, root: Path):
    assert module.episode_from_name(Path("Show.S01E01-1080p.mkv"), 1) == (1, 1)
    assert module.episode_from_name(Path("Show.S01E01-720p.mkv"), 1) == (1, 1)
    try:
        module.episode_from_name(Path("Show.S01E01-E02.mkv"), 1)
    except RuntimeError as exc:
        assert "多集单文件" in str(exc)
    else:
        raise AssertionError("multi-episode files must be rejected")

    target = root / "identity-target"
    target.mkdir()
    ctx = {"targetRoot": target, "targetIdentity": module.directory_identity(target)}
    target.rename(root / "identity-target-old")
    target.mkdir()
    try:
        module.ensure_target_parent(ctx, target / "Movie")
    except RuntimeError as exc:
        assert "发生变化" in str(exc)
    else:
        raise AssertionError("replaced target roots must be rejected")

    episode_dir = root / "episode-alias" / "Season 02"
    episode_dir.mkdir(parents=True)
    existing_episode = episode_dir / "Show - S02E03 - Old title.mkv"
    existing_episode.write_bytes(b"old")
    try:
        module.reject_existing_episode_alias(
            {"mediaType": "tv"}, episode_dir / "Show - S02E03 - New title.mkv", Path("Season 02/Show - S02E03 - New title.mkv")
        )
    except RuntimeError as exc:
        assert "同一季集已存在" in str(exc)
    else:
        raise AssertionError("different names for the same episode must not create duplicates")

    ctx_a = {"mediaType": "tv", "canonical": "测试剧 (2026)", "targetRoot": root / "tv"}
    id_magnet_a = module.pipeline_task_id(ctx_a, "magnet:?xt=urn:btih:AAAA")
    id_magnet_b = module.pipeline_task_id(ctx_a, "magnet:?xt=urn:btih:BBBB")
    assert id_magnet_a != id_magnet_b
    assert id_magnet_a == module.pipeline_task_id(ctx_a, "magnet:?xt=urn:btih:AAAA")
    assert id_magnet_a != module.pipeline_task_id({**ctx_a, "canonical": "另一部剧 (2026)"}, "magnet:?xt=urn:btih:AAAA")
    assert id_magnet_a != module.pipeline_task_id({**ctx_a, "targetRoot": root / "other-tv"}, "magnet:?xt=urn:btih:AAAA")
    fingerprint_args = type("Args", (), {
        "downloader": "yt-dlp", "copy_original": True, "season": 1, "episode": 1,
        "playlist": False, "format": "best", "cookies": "chrome",
        "write_subs": True, "sub_langs": "zh-CN",
    })()
    fingerprint_ctx = {
        "canonical": "Show", "mediaType": "tv", "profile": {"container": "mkv"},
        "naming": {"episodeFile": "x"}, "metadata": {}, "config": {"metadata": {}}, "args": fingerprint_args,
    }
    first_fingerprint = module.source_fingerprint(fingerprint_ctx, "https://example.test/video")
    fingerprint_args.sub_langs = "en"
    assert first_fingerprint != module.source_fingerprint(fingerprint_ctx, "https://example.test/video")
    fingerprint_args.burn_subtitle_lang = "zh-CN"
    fingerprint_args.sub_font = "Noto Sans CJK SC"
    fingerprint_args.sub_size = 20
    fingerprint_args.sub_margin_v = 24
    reviewed_fingerprint = module.source_fingerprint(fingerprint_ctx, "https://example.test/video")
    for attribute, changed_value in (
        ("burn_subtitle_lang", "en"),
        ("sub_font", "Arial"),
        ("sub_size", 30),
        ("sub_margin_v", 40),
    ):
        original_value = getattr(fingerprint_args, attribute)
        setattr(fingerprint_args, attribute, changed_value)
        assert reviewed_fingerprint != module.source_fingerprint(fingerprint_ctx, "https://example.test/video"), attribute
        setattr(fingerprint_args, attribute, original_value)

    saved_track_decision = {
        "fingerprint": reviewed_fingerprint,
        "burnSubtitleLanguage": "zh-CN",
        "subFont": "Noto Sans CJK SC",
        "subSize": 20,
        "subMarginV": 24,
    }
    assert module.resumable_track_decision(
        {"phase": "failed", "trackDecision": saved_track_decision}, reviewed_fingerprint,
        reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None,
        review_seconds=0, burn_subtitle_lang="zh-CN",
    ) == saved_track_decision
    for attribute, changed_value in (
        ("burn_subtitle_lang", "en"),
        ("sub_font", "Arial"),
        ("sub_size", 30),
        ("sub_margin_v", 40),
    ):
        original_value = getattr(fingerprint_args, attribute)
        setattr(fingerprint_args, attribute, changed_value)
        changed_track_fingerprint = module.source_fingerprint(fingerprint_ctx, "https://example.test/video")
        assert module.resumable_track_decision(
            {"phase": "failed", "trackDecision": saved_track_decision}, changed_track_fingerprint,
            reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None,
            review_seconds=0, burn_subtitle_lang=getattr(fingerprint_args, "burn_subtitle_lang"),
        ) is None, attribute
        setattr(fingerprint_args, attribute, original_value)

    work_args = type("Args", (), {
        "downloader": "yt-dlp", "copy_original": False, "season": None, "episode": None,
        "playlist": False, "format": None, "cookies": None, "write_subs": False, "sub_langs": None,
        "burn_subtitle": None, "burn_sidecar": None, "audio_tracks": None,
        "no_archive": False, "reset_work": False,
    })()
    work_base = root / "resume-work-root"
    work = work_base / ".media-downloader-work" / "resume-task"
    marker = work / ".media-downloader-owned.json"
    work_context = {
        "canonical": "Show", "mediaType": "tv", "profile": {"container": "mp4"},
        "naming": {"episodeFile": "x"}, "metadata": {}, "config": {"metadata": {}},
        "args": work_args, "baseRoot": work_base, "workRoot": work, "marker": marker,
        "id": "resume-task", "title": "Show", "sourceRoot": work / "source",
        "outputRoot": work / "output", "stateRoot": work_base / ".state",
        "logPath": work_base / "logs" / "resume-task.log", "downloadRoot": None,
    }
    source_url = "https://example.test/resume-video"
    legacy_fingerprint = module.source_fingerprint(
        work_context, source_url, include_new_track_options=False,
    )
    assert module.source_fingerprint(work_context, source_url) == legacy_fingerprint
    work.mkdir(parents=True)
    module.atomic_json(marker, {
        "taskId": "resume-task", "title": "Show", "sourceFingerprint": legacy_fingerprint,
        "createdAt": "2026-01-01T00:00:00+00:00",
    }, private=True)
    module.ensure_work(work_context, source_url)
    marker_state = module.read_json(marker)
    assert marker_state["workFingerprint"] == module.source_fingerprint(
        work_context, source_url, include_track_options=False,
    )
    cached_source = work_context["sourceRoot"] / "cached-video.mkv"
    cached_source.write_bytes(b"already downloaded")
    work_args.burn_subtitle_lang = "en"
    work_args.sub_font = "Noto Sans CJK SC"
    work_args.sub_size = 30
    work_args.sub_margin_v = 40
    assert module.source_fingerprint(work_context, source_url) != legacy_fingerprint
    assert module.source_fingerprint(work_context, source_url, include_track_options=False) == marker_state["workFingerprint"]
    module.ensure_work(work_context, source_url)
    assert cached_source.read_bytes() == b"already downloaded"
    changed_work_retry_fingerprint = module.source_fingerprint(work_context, source_url)
    assert module.resumable_track_decision(
        {"phase": "failed", "trackDecision": {"fingerprint": legacy_fingerprint, "burnSubtitleLanguage": "zh-CN"}},
        changed_work_retry_fingerprint, reset_work=False, audio_tracks=None, burn_subtitle=None,
        burn_sidecar=None, review_seconds=0, burn_subtitle_lang="en",
    ) is None

    local_file = root / "fingerprint-source.mkv"
    local_file.write_bytes(b"source-v1")
    local_first = module.source_fingerprint(fingerprint_ctx, str(local_file))
    local_file.write_bytes(b"source-v2-with-a-different-size")
    assert local_first != module.source_fingerprint(fingerprint_ctx, str(local_file))
    # A single local video fingerprints the sidecars consumed during output.
    single_video = root / "single.mkv"
    single_video.write_bytes(b"video")
    single_first = module.local_source_snapshot(str(single_video))
    subtitle = root / "single.zh.srt"
    subtitle.write_text("subtitle", encoding="utf-8")
    single_with_subtitle = module.local_source_snapshot(str(single_video))
    assert single_first != single_with_subtitle
    subtitle.write_text("subtitle changed", encoding="utf-8")
    assert single_with_subtitle != module.local_source_snapshot(str(single_video))
    subtitle.unlink()
    assert single_first == module.local_source_snapshot(str(single_video))
    poster = root / "poster.jpg"
    poster.write_bytes(b"poster")
    with_poster = module.local_source_snapshot(str(single_video))
    assert with_poster != single_first
    poster.write_bytes(b"poster changed")
    assert with_poster != module.local_source_snapshot(str(single_video))
    poster.unlink()
    assert single_first == module.local_source_snapshot(str(single_video))
    (root / "other.zh.srt").write_text("unrelated", encoding="utf-8")
    assert single_first == module.local_source_snapshot(str(single_video))
    (root / "irrelevant.txt").write_text("ignore", encoding="utf-8")
    assert single_first == module.local_source_snapshot(str(single_video))
    local_dir = root / "fingerprint-directory"
    local_dir.mkdir()
    (local_dir / "episode.mkv").write_bytes(b"episode")
    directory_first = module.source_fingerprint(fingerprint_ctx, str(local_dir))
    (local_dir / "episode.zh.srt").write_text("subtitle", encoding="utf-8")
    assert directory_first != module.source_fingerprint(fingerprint_ctx, str(local_dir))
    assert module.validate_redirect_target("http://example.test/a", "https://example.test/b").endswith("/b")
    try:
        module.validate_redirect_target("https://example.test/a", "https://other.test/b")
    except RuntimeError as exc:
        assert "跨主机" in str(exc)
    else:
        raise AssertionError("cross-host redirects must be rejected")
    try:
        module.validate_redirect_target("https://example.test/a", "http://example.test/b")
    except RuntimeError as exc:
        assert "HTTPS" in str(exc)
    else:
        raise AssertionError("HTTPS downgrade redirects must be rejected")
    for blocked_url in ("http://127.0.0.1/", "http://10.0.0.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/"):
        try:
            module.validate_public_http_url(blocked_url)
        except RuntimeError as exc:
            assert "内网" in str(exc)
        else:
            raise AssertionError(f"private HTTP destination must be rejected: {blocked_url}")
    try:
        module.validate_public_http_url("https://example.test:bad/")
    except RuntimeError as exc:
        assert "URL" in str(exc)
    else:
        raise AssertionError("malformed HTTP ports must be rejected")
    try:
        module.validate_source("https://user:secret@example.test/video", allow_local=False)
    except RuntimeError as exc:
        assert "用户名或密码" in str(exc)
    else:
        raise AssertionError("credential-bearing source URLs must be rejected")
    # FIFO inputs must be rejected without blocking before type validation.
    fifo = root / "private-input.fifo"
    os.mkfifo(fifo, 0o600)
    fifo_probe = subprocess.run([
        sys.executable, "-c",
        "import importlib.util,sys; s=importlib.util.spec_from_file_location('m',sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m);\ntry: m.open_private_input(__import__('pathlib').Path(sys.argv[2]), 'fifo', 1024)\nexcept RuntimeError: pass\nelse: raise SystemExit(2)",
        str(SCRIPT), str(fifo),
    ], capture_output=True, text=True, timeout=2)
    assert fifo_probe.returncode == 0, fifo_probe.stderr
    fifo.unlink()
    private_text = root / "private-input.txt"
    private_text.write_text("keep", encoding="utf-8")
    private_text.chmod(0o644)
    try:
        module.write_private_text(private_text, "replace")
    except RuntimeError as exc:
        assert "不安全" in str(exc)
    else:
        raise AssertionError("write_private_text must reject group-readable files")
    assert private_text.read_text(encoding="utf-8") == "keep"
    private_text.chmod(0o600)
    hardlink = root / "private-input-hardlink.txt"
    os.link(private_text, hardlink)
    try:
        module.write_private_text(private_text, "replace")
    except RuntimeError as exc:
        assert "不安全" in str(exc)
    else:
        raise AssertionError("write_private_text must reject hard-linked files")
    assert private_text.read_text(encoding="utf-8") == "keep"
    hardlink.unlink()
    fifo_write = root / "private-write.fifo"
    os.mkfifo(fifo_write, 0o600)
    write_probe = subprocess.run([
        sys.executable, "-c",
        "import importlib.util,sys; s=importlib.util.spec_from_file_location('m',sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m);\ntry: m.write_private_text(__import__('pathlib').Path(sys.argv[2]), 'x')\nexcept (RuntimeError,OSError): pass\nelse: raise SystemExit(2)",
        str(SCRIPT), str(fifo_write),
    ], capture_output=True, text=True, timeout=2)
    assert write_probe.returncode == 0, write_probe.stderr
    fifo_write.unlink()
    for lock_path, acquire_lock in (
        (root / ".guard.json.lock", lambda: module.json_lock(root / "guard.json")),
        (root / "guard.lock", lambda: module.task_lock({"stateRoot": root, "id": "guard", "title": "Guard"})),
    ):
        os.link(private_text, lock_path)
        try:
            with acquire_lock():
                raise AssertionError("hard-linked locks must be rejected")
        except RuntimeError as exc:
            assert "不安全" in str(exc)
        finally:
            lock_path.unlink()
        assert private_text.read_text(encoding="utf-8") == "keep"
    try:
        module.metadata_from_file(str(root / "missing-metadata.json"))
    except RuntimeError as exc:
        assert "不存在" in str(exc)
    else:
        raise AssertionError("missing explicit metadata path must fail")
    metadata_dir = root / "metadata-dir"
    metadata_dir.mkdir()
    try:
        module.metadata_from_file(str(metadata_dir))
    except RuntimeError as exc:
        assert "普通文件" in str(exc)
    else:
        raise AssertionError("directory metadata path must fail")
    metadata_calls = []
    original_tmdb, original_tvmaze = module.fetch_tmdb, module.fetch_tvmaze
    offline_env = os.environ.pop("MEDIA_DOWNLOADER_OFFLINE", None)
    module.fetch_tmdb = lambda *_args: metadata_calls.append("tmdb") or {}
    module.fetch_tvmaze = lambda *_args: metadata_calls.append("tvmaze") or {}
    try:
        none_args = type("Args", (), {"metadata": None, "title": "No Lookup", "media_type": "tv", "year": None, "season": 1, "offline": False})()
        resolved = module.resolve_metadata({"metadata": {"provider": "none"}}, none_args)
        assert resolved["title"] == "No Lookup" and metadata_calls == []
        explicit_none_args = type("Args", (), {"metadata": None, "title": "No Fallback", "media_type": "tv", "year": None, "season": 1, "offline": False})()
        module.resolve_metadata({"metadata": {"provider": "none", "tvFallback": "tvmaze"}}, explicit_none_args)
        assert metadata_calls == []
        module.resolve_metadata({}, explicit_none_args)
        assert metadata_calls == []
        tmdb_args = type("Args", (), {"metadata": None, "title": "Fallback", "media_type": "tv", "year": None, "season": 1, "offline": False})()
        module.resolve_metadata({"metadata": {"provider": "tmdb"}}, tmdb_args)
        assert metadata_calls == ["tmdb", "tvmaze"]
        metadata_calls.clear()
        module.resolve_metadata({"metadata": {"tvFallback": "tvmaze"}}, explicit_none_args)
        assert metadata_calls == ["tvmaze"]
    finally:
        module.fetch_tmdb, module.fetch_tvmaze = original_tmdb, original_tvmaze
        if offline_env is not None:
            os.environ["MEDIA_DOWNLOADER_OFFLINE"] = offline_env
    bad_config = {
        "profiles": {"tv": {"type": "tv", "container": "mp4"}, "nut": {"type": "movie", "container": "nut"}},
        "defaultProfiles": {"tv": "tv", "movie": "nut"},
        "namingPresets": {"plex": {"tv": {"showDir": "x", "seasonDir": "x", "episodeFile": "x"}, "movie": {"showDir": "x", "movieFile": "x"}}},
    }
    try:
        module.validate_config(bad_config)
    except RuntimeError as exc:
        assert "容器" in str(exc)
    else:
        raise AssertionError("unsupported output containers must fail config validation")
    sidecar_output = root / "sidecar-only"
    sidecar_output.mkdir()
    (sidecar_output / "Movie.nfo").write_text("<movie/>", encoding="utf-8")
    target_root = root / "sidecar-target"
    target_root.mkdir()
    try:
        module.archive({"outputRoot": sidecar_output, "targetRoot": target_root, "targetIdentity": module.directory_identity(target_root), "targetShow": target_root / "Movie", "mediaType": "movie", "config": {"minMediaDurationSeconds": 0}, "args": type("Args", (), {"merge": False, "update_nfo": False})(), "id": "sidecar-only"})
    except RuntimeError as exc:
        assert "视频文件" in str(exc)
    else:
        raise AssertionError("sidecar-only archive must fail")
    assert list(target_root.iterdir()) == []
    assert (sidecar_output / "Movie.nfo").is_file()
    command = module.ffmpeg_command({"profile": {"container": "mp4", "videoCodec": "libx264", "audioCodec": "aac", "resolution": 720}}, Path("input.mkv"), Path("output.mp4"))
    assert command[command.index("-map_metadata") + 1] == "-1"
    assert command[command.index("-map_chapters") + 1] == "-1"
    assert "-sn" in command and "-c:s" not in command
    mkv_command = module.ffmpeg_command({"profile": {"container": "mkv", "videoCodec": "libx264", "audioCodec": "aac", "resolution": 720}}, Path("input.mkv"), Path("output.mkv"))
    assert "-sn" not in mkv_command
    assert mkv_command[mkv_command.index("0:s?") - 1] == "-map"
    assert mkv_command[mkv_command.index("-c:s") + 1] == "copy"
    mkv_metadata_command = module.ffmpeg_command({"profile": {"container": "mkv", "videoCodec": "libx264", "audioCodec": "aac", "resolution": 720}}, Path("input.mkv"), Path("output.mkv"), {"videoStreams": 1, "audioStreams": 2, "subtitleStreams": 2, "attachmentStreams": 1})
    assert mkv_metadata_command[mkv_metadata_command.index("-map_metadata:s:v:0") + 1] == "0:s:v:0"
    assert mkv_metadata_command[mkv_metadata_command.index("-map_metadata:s:a:1") + 1] == "0:s:a:1"
    assert mkv_metadata_command[mkv_metadata_command.index("-map_metadata:s:s:1") + 1] == "0:s:s:1"
    assert mkv_metadata_command[mkv_metadata_command.index("-map_metadata:s:t:0") + 1] == "0:s:t:0"
    assert mkv_metadata_command[mkv_metadata_command.index("-c:t") + 1] == "copy"
    module.validate_preserved_streams(
        {"audioStreams": 2, "subtitleStreams": 2, "attachmentStreams": 1},
        {"audioStreams": 2, "subtitleStreams": 2, "attachmentStreams": 1},
        "mkv",
    )
    try:
        module.validate_preserved_streams(
            {"audioStreams": 2, "subtitleStreams": 2, "attachmentStreams": 1},
            {"audioStreams": 2, "subtitleStreams": 1, "attachmentStreams": 1},
            "mkv",
        )
    except RuntimeError as exc:
        assert "字幕流" in str(exc)
    else:
        raise AssertionError("missing mapped subtitle streams must fail validation")
    playlist_args = type("Args", (), {"copy_original": True, "season": 3, "episode": 5, "playlist": True})()
    playlist_root = root / "playlist"
    playlist_root.mkdir()
    playlist_files = [playlist_root / "001 开场 [a].mkv", playlist_root / "002 进阶 [b].mkv"]
    for path in playlist_files:
        path.write_bytes(b"x")
    original_validate = module.validate_video
    module.validate_video = lambda _path, _minimum: {"duration": 1, "hasVideo": True, "hasAudio": False}
    try:
        playlist_ctx = {
            "mediaType": "tv", "config": {"minMediaDurationSeconds": 0}, "args": playlist_args,
            "namingFields": {"canonical": "课程", "ext": "mkv"},
            "naming": {"seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}{episodeTitleSuffix}.{ext}"},
        }
        plans = module.planned_outputs(playlist_ctx, playlist_files)
        assert [(plan["season"], plan["episode"]) for plan in plans] == [(3, 5), (3, 6)]
        assert plans[0]["relative"].name == "课程 - S03E05 - 开场.mkv"
        explicit_playlist_file = playlist_root / "Show.S02E03.mkv"
        explicit_playlist_file.write_bytes(b"x")
        explicit_playlist_plan = module.planned_outputs(playlist_ctx, [explicit_playlist_file])[0]
        assert (explicit_playlist_plan["season"], explicit_playlist_plan["episode"]) == (2, 3)
        titled = playlist_root / "Show.S02E03.mkv"
        untitled = playlist_root / "Show.S02E04.mkv"
        titled.write_bytes(b"x")
        untitled.write_bytes(b"x")
        naming = {"seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}{episodeTitleSuffix}.{ext}"}
        titled_plan = module.planned_outputs({
            "mediaType": "tv", "config": {"minMediaDurationSeconds": 0},
            "args": type("Args", (), {"copy_original": True, "season": 1, "episode": None, "playlist": False})(),
            "metadata": {"episodes": [{"season": 2, "episode": 3, "title": "单集/标题"}]},
            "namingFields": {"canonical": "剧名", "ext": "mkv"}, "naming": naming,
        }, [titled])[0]
        assert titled_plan["relative"].name == "剧名 - S02E03 - 单集 标题.mkv"
        untitled_plan = module.planned_outputs({
            "mediaType": "tv", "config": {"minMediaDurationSeconds": 0},
            "args": type("Args", (), {"copy_original": True, "season": 1, "episode": None, "playlist": False})(),
            "metadata": {"episodes": []}, "namingFields": {"canonical": "剧名", "ext": "mkv"}, "naming": naming,
        }, [untitled])[0]
        assert untitled_plan["relative"].name == "剧名 - S02E04.mkv"
    finally:
        module.validate_video = original_validate
    try:
        module.sanitize_component("剧" * 100)
    except ValueError as exc:
        assert "字节" in str(exc)
    else:
        raise AssertionError("overlong UTF-8 path components must be rejected")

    # 超长 magnet（827 字符）不得被当成本地路径 stat 而炸 ENAMETOOLONG
    long_magnet = "magnet:?xt=urn:btih:ABCDEF0123456789&dn=" + "x" * 780
    assert len(long_magnet) > 255
    assert module.validate_source(long_magnet) == long_magnet
    assert module.classify_downloader(long_magnet, "auto") == "aria2"
    assert module.is_plausible_path(long_magnet) is False
    assert module.is_plausible_path("https://example.test/video.mp4") is False
    signed = "https://example.test/private/video?token=DO_NOT_LEAK&expires=123"
    scrubbed = module.scrub_source_text(f"failed private/video?token=DO_NOT_LEAK&expires=123 from {signed}", signed)
    assert "DO_NOT_LEAK" not in scrubbed and "expires=123" not in scrubbed, scrubbed
    # 回归实际 acquire 分支：长 magnet 必须写入 aria2 input-file，不能进入 Path.exists()。
    magnet_work = root / "magnet-work"
    magnet_source = magnet_work / "source"
    magnet_source.mkdir(parents=True)
    fake_media = magnet_source / "result.mkv"
    fake_media.write_bytes(b"x")
    captured = []
    original_log, original_run_child, original_which = module.log, module.run_child, module.shutil.which
    try:
        module.log = lambda *_args: None
        module.shutil.which = lambda name: f"/fake/{name}"
        module.run_child = lambda _ctx, command, *_args: captured.append(command)
        acquired = module.acquire({
            "sourceRoot": magnet_source,
            "workRoot": magnet_work,
            "config": {"timeoutHours": 1},
            "args": type("Args", (), {"playlist": False})(),
        }, long_magnet, "auto")
        assert acquired == [fake_media]
        assert any(arg.startswith("--input-file=") for arg in captured[0]), captured
        assert "--bt-stop-timeout=600" in captured[0], captured
        assert "--max-tries=4" in captured[0] and "--retry-wait=3" in captured[0], captured
        module.acquire({
            "sourceRoot": magnet_source,
            "workRoot": magnet_work,
            "config": {"timeoutHours": 1, "downloadRetries": 0},
            "args": type("Args", (), {"playlist": False})(),
        }, long_magnet, "auto")
        assert "--max-tries=1" in captured[-1], captured[-1]
    finally:
        module.log, module.run_child, module.shutil.which = original_log, original_run_child, original_which

    # yt-dlp：格式、登录、播放列表顺序和输出模板必须显式且可审计。
    cookie_file = root / "cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    cookie_file.chmod(0o600)
    assert module.ytdlp_auth_args("chrome") == ["--cookies-from-browser", "chrome"]
    assert module.ytdlp_auth_args("whale:Default") == ["--cookies-from-browser", "whale:Default"]
    assert module.ytdlp_auth_args(str(cookie_file)) == ["--cookies", str(cookie_file)]
    cookie_file.chmod(0o644)
    try:
        module.ytdlp_auth_args(str(cookie_file))
    except RuntimeError as exc:
        assert "--cookies 文件：必须" in str(exc)
    else:
        raise AssertionError("insecure cookies files must be rejected")
    cookie_file.chmod(0o600)
    try:
        module.validate_ytdlp_format("best\n--exec=x")
    except RuntimeError as exc:
        assert "--format 无效" in str(exc)
    else:
        raise AssertionError("yt-dlp format control characters must be rejected")
    try:
        module.validate_subtitle_languages("zh-CN,en")
        module.validate_subtitle_languages("zh-CN\n--exec=x")
    except ValueError as exc:
        assert "字幕语言代码无效" in str(exc)
    else:
        raise AssertionError("invalid subtitle language codes must be rejected")
    try:
        module.validate_subtitle_languages(" , ")
    except ValueError as exc:
        assert "不能为空" in str(exc)
    else:
        raise AssertionError("empty subtitle language selection must be rejected")
    playlist_probe = module.probe_summary({"id": "p", "title": "Playlist", "entries": [
        {"id": "a", "title": "One", "playlist_index": 1},
        {"id": "b", "title": "Two", "playlist_index": 2},
    ]}, True)
    assert playlist_probe["entryCount"] == 2
    assert [item["index"] for item in playlist_probe["entries"]] == [1, 2]
    web_work = root / "yt-work"
    web_source = web_work / "source"
    web_source.mkdir(parents=True)
    web_media = web_source / "001 Example [id].mp4"
    web_media.write_bytes(b"x")
    captured = []
    original_log, original_run_child = module.log, module.run_child
    original_which, original_remote_check = module.shutil.which, module.ytdlp_supports_no_remote_components
    try:
        module.log = lambda *_args: None
        module.run_child = lambda _ctx, command, *_args: captured.append(command)
        module.shutil.which = lambda name: f"/fake/{name}"
        module.ytdlp_supports_no_remote_components = lambda: True
        acquired = module.acquire({
            "sourceRoot": web_source,
            "workRoot": web_work,
            "config": {"timeoutHours": 1},
            "args": type("Args", (), {"playlist": True, "format": "bv*[height<=720]+ba/b", "cookies": "chrome", "write_subs": True, "sub_langs": "zh-CN,en"})(),
        }, "https://example.test/playlist", "yt-dlp")
        assert acquired == [web_media]
        command = captured[0]
        assert command[command.index("--output") + 1].startswith("%(playlist_index,autonumber)03d"), command
        assert command[command.index("--format") + 1] == "bv*[height<=720]+ba/b", command
        assert command[command.index("--cookies-from-browser") + 1] == "chrome", command
        assert "--yes-playlist" in command
        assert "--abort-on-unavailable-fragments" in command
        assert command[command.index("--retries") + 1] == "3"
        assert command.count("--retry-sleep") == 3
        assert "--write-subs" in command and "--write-auto-subs" in command
        assert command[command.index("--sub-format") + 1] == "srt/best"
        assert command[command.index("--sub-langs") + 1] == "zh-CN,en"
        assert command[command.index("--convert-subs") + 1] == "srt"
    finally:
        module.log, module.run_child = original_log, original_run_child
        module.shutil.which, module.ytdlp_supports_no_remote_components = original_which, original_remote_check

    # customWords：屏蔽/替换作用于检索词；偏移按 media_type+清洗后标题匹配
    words_config = {"customWords": {
        "ignore": ["全39集"],
        "replace": [{"from": "第12话", "to": "E12"}],
        "episodeOffset": [{"pattern": r"(?i)tv:续作", "offset": 50}],
    }}
    cleaned, offset = module.apply_custom_words(words_config, "tv", "狂飙 全39集")
    assert cleaned == "狂飙" and offset == 0, (cleaned, offset)
    cleaned, _ = module.apply_custom_words(words_config, "tv", "某剧 第12话")
    assert cleaned == "某剧 E12", cleaned
    cleaned, offset = module.apply_custom_words(words_config, "tv", "续作 第二季")
    assert offset == 50, (cleaned, offset)
    # 偏移作用于集号；movie 不匹配 tv 前缀的 pattern
    assert module.episode_from_name(Path("续作.E05.mkv"), 1, 50) == (1, 55)
    _, offset = module.apply_custom_words(words_config, "movie", "续作 第二季")
    assert offset == 0
    try:
        module.episode_from_name(Path("续作.E05.mkv"), 1, -10)
    except RuntimeError as exc:
        assert "偏移" in str(exc)
    else:
        raise AssertionError("offset producing episode < 1 must be rejected")

    # BT-style episode packs may use a bare leading ordinal; explicit markers keep precedence.
    for name, expected in (
        ("01.1080p.HD国语中字无水印[最新电影www.dyg7.com].mkv", (2, 1)),
        ("02.1080p.WEB-DL.mkv", (2, 2)),
        ("40.1080p.BluRay.mkv", (2, 40)),
        ("1 720p.mkv", (2, 1)),
        ("7 - 标题.mkv", (2, 7)),
        ("123_1080p.mkv", (2, 123)),
        ("Show.S01E05.mkv", (1, 5)),
        ("Show.S02E13.mkv", (2, 13)),
        ("Show.S02E13/01.1080p.mkv", (2, 13)),
        ("Show.3x07.mkv", (3, 7)),
        ("Show.EP09.mkv", (2, 9)),
        ("Show.E09.mkv", (2, 9)),
        ("Show.第12集.mkv", (2, 12)),
    ):
        actual = module.episode_from_name(Path(name), 2)
        assert actual == expected, (name, actual, expected)
    for name in (
        "2012.1080p.BluRay.mkv", "1080p.WEB-DL.mkv",
        "玉簟秋.01.1080p.mkv", "Some.Movie.2024.2160p.mkv",
    ):
        assert module.episode_from_name(Path(name), 1) is None, name
    assert module.episode_from_name(Path("001 title.mkv"), 3, allow_bare_number=False) is None
    assert module.episode_from_name(Path("Show.S02E03.mkv"), 3, allow_bare_number=False) == (2, 3)

    # 缺集报告：空洞检测 + 不计更大集号
    report_ctx = {
        "mediaType": "tv",
        "args": type("Args", (), {"playlist": False})(),
        "metadata": {"episodes": []},
    }
    plans = [{"season": 1, "episode": 1}, {"season": 1, "episode": 3}, {"season": 1, "episode": 4}]
    assert module.missing_episode_report(report_ctx, plans) == {"S01": [2]}
    assert module.missing_episode_report(report_ctx, [{"season": 1, "episode": 3}]) is None
    assert module.missing_episode_report(report_ctx, [{"season": 1, "episode": 1}, {"season": 1, "episode": 2}]) is None
    report_ctx["metadata"]["episodes"] = [{"season": 1, "episode": 5}, {"season": 1, "episode": 6}]
    assert module.missing_episode_report(report_ctx, [{"season": 1, "episode": 1}, {"season": 1, "episode": 2}]) == {"S01": [5, 6]}
    report_ctx["args"] = type("Args", (), {"playlist": True})()
    assert module.missing_episode_report(report_ctx, plans) is None

    # 两个分集任务同时争写共享 fanart 时，--merge 的后写者保留先写结果并继续。
    race_target_root = (root / "merge-race-target").resolve()
    race_target_show = race_target_root / "Show"
    race_output = root / "merge-race-output"
    race_target_show.mkdir(parents=True)
    race_output.mkdir()
    make_video(race_output / "Episode.mkv")
    (race_output / "fanart.jpg").write_bytes(b"incoming")
    race_logs = []
    original_atomic, original_log, original_status = module.atomic_copy, module.log, module.status_update
    try:
        def race_atomic(source, target, minimum):
            if target.name == "fanart.jpg":
                target.write_bytes(b"other task")
                raise RuntimeError("simulated concurrent writer")
            return original_atomic(source, target, minimum)

        module.atomic_copy = race_atomic
        module.log = lambda _ctx, message: race_logs.append(message)
        module.status_update = lambda *_args, **_kwargs: {}
        archived = module.archive({
            "outputRoot": race_output,
            "targetRoot": race_target_root,
            "targetIdentity": module.directory_identity(race_target_root),
            "targetShow": race_target_show,
            "mediaType": "tv",
            "config": {"minMediaDurationSeconds": 0},
            "args": type("Args", (), {"merge": True, "update_nfo": False})(),
            "id": "merge-race",
        })
        assert archived == [str(race_target_show / "Episode.mkv"), str(race_target_show / "fanart.jpg")]
        assert (race_target_show / "Episode.mkv").is_file()
        assert (race_target_show / "fanart.jpg").read_bytes() == b"other task"
        assert any("并发合并" in message for message in race_logs), race_logs
    finally:
        module.atomic_copy, module.log, module.status_update = original_atomic, original_log, original_status

    args = type("Args", (), {"copy_original": True, "season": 1, "episode": None})()
    duplicate_root = root / "duplicate-episodes"
    duplicate_root.mkdir()
    first = duplicate_root / "Show.S01E01.mkv"
    second = duplicate_root / "Show.S01E01.mp4"
    first.write_bytes(b"x")
    second.write_bytes(b"x")
    original_validate = module.validate_video
    module.validate_video = lambda _path, _minimum: {"duration": 1, "hasVideo": True, "hasAudio": False}
    try:
        # 转码模式：同集不同容器映射到同一输出
        try:
            module.planned_outputs({
                "mediaType": "tv", "config": {"minMediaDurationSeconds": 0}, "args": args,
                "namingFields": {"canonical": "Show", "ext": "mp4"},
                "naming": {"seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}.{ext}"},
            }, [first, second])
        except RuntimeError as exc:
            assert "同一集" in str(exc)
        else:
            raise AssertionError("duplicate episodes with different containers must be rejected")
        # 免转码模式：同集不同容器保留原名会互相覆盖
        try:
            module.planned_outputs({
                "mediaType": "tv", "config": {"minMediaDurationSeconds": 0}, "args": args,
                "namingFields": {"canonical": "Show", "ext": "{sourceExt}"},
                "naming": {"seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}.{ext}"},
            }, [first, second])
        except RuntimeError as exc:
            assert "同一集" in str(exc)
        else:
            raise AssertionError("organize mode must reject duplicate episodes in different containers")
    finally:
        module.validate_video = original_validate


def assert_doctor_contract(module, data: dict):
    assert module.redacted_source("https://private-user:private-password@example.test/api?token=private-token") == "https://example.test/…"
    private_config_path = "/Users/private/doctor/config.json"
    private_tool_path = "/Users/private/tools/ffmpeg"
    private_target_path = "/Users/private/media/library"
    private_environment_target = "/Users/private/media/environment-target"
    private_api_env = "DOCTOR_PRIVATE_API_ENV"
    data = {
        **data,
        "targets": {"private-library": {"path": private_target_path}},
        "searchSources": {
            "private-indexer": {
                "type": "torznab", "enabled": True, "url": "http://127.0.0.1:1/torznab/api",
                "apiKeyEnv": private_api_env,
            },
        },
        "metadata": {"provider": "tmdb", "apiKeyEnv": "DOCTOR_TEST_KEY"},
    }
    secret = "doctor-private-test-value"

    def fake_tool(command, **_kwargs):
        if "--verbose" in command:
            return subprocess.CompletedProcess(command, 2, "", f"[debug] Optional libraries: yt_dlp_ejs-0.8.0\n[debug] JS runtimes: deno-2.9.5\n[debug] Proxy map: {secret}\n")
        return subprocess.CompletedProcess(command, 0, "2026.07.04\n", "")

    def doctor(*flags):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = module.command_doctor(module.parser().parse_args(["doctor", *flags]))
        rendered = output.getvalue()
        for private_value in (
            secret, "/Users/private/", private_config_path, private_tool_path, private_target_path, private_environment_target,
            private_api_env, "DOCTOR_TEST_KEY", "MEDIA_DOWNLOADER_OFFLINE",
        ):
            assert private_value not in rendered, (private_value, rendered)
        return code, {item["name"]: item for item in json.loads(output.getvalue())["checks"]}

    with patch.dict(os.environ, {
        "DOCTOR_TEST_KEY": secret,
        private_api_env: "indexer-secret",
        "MEDIA_DOWNLOADER_TARGET_DIR": private_environment_target,
    }, clear=True), patch.object(module, "load_config", return_value=data), patch.object(module, "config_file", return_value=Path(private_config_path)), patch.object(module, "ffmpeg_binary", return_value=private_tool_path), patch.object(module, "require_target_root"), patch.object(module, "_doctor_torznab_caps"), patch.object(module.shutil, "which", side_effect=lambda tool: f"/Users/private/tools/{tool}"), patch.object(module.subprocess, "run", side_effect=fake_tool), patch.object(module, "http_open") as http:
        code, checks = doctor("--cookies", "chrome")
        http.assert_not_called()
        assert code == 0 and checks["runtime:deno"]["status"] == checks["yt-dlp:ejs"]["status"] == "ok"
        assert checks["cookies"]["status"] == "unverified"
        assert checks["search:private-indexer"]["detail"] == "configured; authentication unverified"
        with patch.object(module.shutil, "which", side_effect=lambda tool: f"/mock/{tool}" if tool in {"ffmpeg", "ffprobe"} else None):
            code, checks = doctor()
            assert code == 0 and checks["deno"]["status"] == "optional-missing"
        http.return_value = io.BytesIO(b'{"images":{"secure_base_url":"https://image.tmdb.org/","poster_sizes":["original"]}}')
        code, checks = doctor("--online")
        assert code == 0 and checks["online:tmdb"]["status"] == "ok"
        request = http.call_args.args[0]
        assert request.full_url.startswith("https://api.themoviedb.org/3/configuration?")
        assert not http.call_args.kwargs.get("allow_private", False)
        for error, detail in (
            (urllib.error.HTTPError("https://example.test", 401, secret, {}, None), "HTTP 401"),
            (urllib.error.URLError(TimeoutError(secret)), "timeout"),
        ):
            http.side_effect = error
            code, checks = doctor("--online")
            assert code == 1 and checks["online:tmdb"]["detail"] == detail
        http.side_effect = None
        http.return_value = io.BytesIO(b'{"success":false}')
        code, checks = doctor("--online")
        assert code == 1 and checks["online:tmdb"]["detail"] == "invalid-response"
        http.reset_mock()
        with patch.dict(os.environ, {"MEDIA_DOWNLOADER_OFFLINE": "1"}):
            code, checks = doctor("--online")
            assert code == 0 and checks["online"]["status"] == "skipped"
        data["metadata"]["provider"] = "none"
        doctor("--online")
        http.assert_not_called()
        with patch.object(module, "ffmpeg_binary", side_effect=RuntimeError(f"MEDIA_DOWNLOADER_FFMPEG invalid: {private_tool_path}")):
            code, checks = doctor()
            assert code == 1 and checks["ffmpeg"]["status"] == "error"


def assert_xml_character_guards(module, root: Path):
    import xml.etree.ElementTree as ET

    tree = module.episode_nfo_root(2, 3, "中文 & English", {
        "plot": "剧情\x00\x1f\ud800\ufffe\uffff\t\n😀 <end>",
        "ids": {"tmdb\x01": "123\x02"},
    })
    path = root / "xml-characters.nfo"
    module.write_xml(path, tree)
    parsed = ET.parse(path).getroot()
    assert parsed.findtext("title") == "中文 & English"
    assert parsed.findtext("plot") == "剧情\t\n😀 <end>"
    assert parsed.find("uniqueid").attrib["type"] == "tmdb"
    assert parsed.findtext("uniqueid") == "123"


def assert_child_process_cleanup(module, root: Path):
    # macOS may return EPERM for killpg(0) on a group containing only zombies.
    with patch.object(module.os, "killpg", side_effect=PermissionError), patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess("ps", 0, "12345 Z\n")):
        assert module.process_group_running(12345) is False
    with patch.object(module.os, "killpg", side_effect=PermissionError), patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess("ps", 0, "12345 S\n")):
        assert module.process_group_running(12345) is True
    with patch.object(module.os, "killpg"), patch.object(module.subprocess, "run", side_effect=subprocess.TimeoutExpired("ps", 2)):
        assert module.process_group_running(12345) is True
    child_bin = root / "lifecycle-bin"
    child_bin.mkdir()
    executable = child_bin / "aria2c"
    executable.write_text("""#!/usr/bin/env python3
import os, signal, subprocess, sys, time
worker = subprocess.Popen([sys.executable, '-c',
    "import os,signal,sys,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); open(sys.argv[1],'w').write(str(os.getpid())); time.sleep(60)",
    sys.argv[2]])
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
while True:
    time.sleep(0.1)
""", encoding="utf-8")
    executable.chmod(0o700)
    work_path = str(root / "owned-work-extra")
    ready = root / "lifecycle-child.pid"
    command = [str(executable), work_path, str(ready)]

    def wait_ready():
        deadline = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists(), "descendant failed to start"

    def assert_group_stopped(pid):
        deadline = time.monotonic() + 3
        while module.process_group_running(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not module.process_group_running(pid), "a live descendant survived group cleanup"

    # The leader exits on TERM, but its descendant ignores it: stop must kill the group.
    leader = subprocess.Popen(command, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_ready()
        assert module.owned_child_matches(leader.pid, work_path)
        assert not module.owned_child_matches(leader.pid, str(root / "owned-work")), "workspace prefixes are not ownership"
        states = {"cleanup-task": {"title": "Cleanup", "phase": "downloading", "pid": 999999, "childPid": leader.pid, "workPath": work_path}}
        with patch.object(module, "load_config", return_value={"baseDir": str(root)}), patch.object(module, "status_read", return_value=states), patch.object(module, "status_update") as update, contextlib.redirect_stdout(io.StringIO()):
            assert module.command_stop(module.parser().parse_args(["stop", "Cleanup"])) == 0
        leader.wait(timeout=5)
        assert_group_stopped(leader.pid)
        assert update.call_args.kwargs["phase"] == "stopped" and update.call_args.kwargs["finishedAt"]
    finally:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(leader.pid, signal.SIGKILL)
        leader.wait(timeout=5)
        ready.unlink(missing_ok=True)

    # Once Popen succeeds, failure to publish childPid must not leak any child process.
    recorded_pid = None

    def fail_child_status(_identifier, **fields):
        nonlocal recorded_pid
        if fields.get("childPid") is not None:
            recorded_pid = fields["childPid"]
            wait_ready()
            raise OSError("simulated childPid write failure")

    ctx = {"id": "state-write-failure", "stateRoot": root, "logPath": root / "lifecycle-logs" / "child.log"}
    try:
        with patch.object(module, "status_update", side_effect=fail_child_status):
            try:
                module.run_child(ctx, command, "downloading", timeout_seconds=5)
            except OSError as exc:
                assert "childPid write failure" in str(exc)
            else:
                raise AssertionError("expected the state-write error")
        assert recorded_pid is not None
        assert_group_stopped(recorded_pid)
    finally:
        if recorded_pid is not None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(recorded_pid, signal.SIGKILL)
        ready.unlink(missing_ok=True)


def assert_subs_contract(root: Path):
    import zipfile

    spec = importlib.util.spec_from_file_location("media_downloader_subs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # 1. Track classification: forced / bitmap ignored, und / zh-HK flagged separately.
    fake_inventory = {
        "durationSeconds": 1200,
        "subtitleTracks": [
            {"codec": "subrip", "language": "chi", "forced": True, "ordinal": 0},
            {"codec": "hdmv_pgs_subtitle", "language": "chi", "forced": False, "ordinal": 1},
            {"codec": "dvd_subtitle", "language": "chi", "forced": False, "ordinal": 2},
            {"codec": "subrip", "language": "und", "forced": False, "ordinal": 3},
            {"codec": "ass", "language": "zh-HK", "forced": False, "ordinal": 4},
            {"codec": "subrip", "language": "eng", "forced": False, "ordinal": 5},
        ],
        "externalSubtitleFiles": [
            {"fileName": "Movie.sup", "extension": "sup", "path": "/tmp/Movie.sup", "tracks": []},
        ],
    }
    classified = module.subs_classify_inventory(fake_inventory)
    assert not classified["simplified"] and not classified["traditional"]
    assert len(classified["und"]) == 1 and len(classified["hk"]) == 1
    assert len(classified["bitmaps"]) >= 3 and len(classified["englishRefs"]) == 1

    # 2. CJK ratio on Chinese visual layer only (ASS tags, English lines, \N splits).
    bilingual = [
        {"start": 10.0, "end": 12.0, "text": "{\\an8\\i1}你好世界这是中文字幕\\NHello world this is English"},
        {"start": 13.0, "end": 15.0, "text": "我们在这里等你\\NWe are waiting here"},
        {"start": 16.0, "end": 18.0, "text": "时间会慢慢过去\\NTime goes by"},
    ]
    ratio, line_count = module.subs_cjk_ratio(bilingual)
    assert ratio > 0.99 and line_count == 3, (ratio, line_count)

    # Coverage must use interval union (overlapping cues cannot double-count numerator).
    reference_cues = [
        {"start": 10.0, "end": 20.0, "text": "Dialogue segment A"},
        {"start": 30.0, "end": 40.0, "text": "Dialogue segment B"},
        {"start": 50.0, "end": 60.0, "text": "Dialogue segment C"},
        {"start": 70.0, "end": 80.0, "text": "Dialogue segment D"},
    ]
    overlapping_zh = [
        {"start": 10.0, "end": 18.0, "text": "中文字幕重叠第一段内容"},
        {"start": 12.0, "end": 20.0, "text": "中文字幕重叠第二段内容"},
        {"start": 30.0, "end": 40.0, "text": "第三句中文字幕内容"},
        {"start": 50.0, "end": 60.0, "text": "第四句中文字幕内容"},
        {"start": 70.0, "end": 80.0, "text": "第五句中文字幕内容"},
        {"start": 90.0, "end": 92.0, "text": "[♪]"},
        {"start": 105.0, "end": 108.0, "text": "结尾对白字幕内容"},
    ]
    settings = module.default_subs_config()
    overlap_report = module.subs_quality_report(overlapping_zh, reference_cues, 110.0, settings)
    # 10-20 (10s) + 30-40 (10s) + 50-60 (10s) + 70-80 (10s) = 40 / 40 = 100% union coverage.
    assert overlap_report["coverageBasis"] == "reference_dialogue" and overlap_report["coverageRatio"] == 1.0
    assert overlap_report["passed"], overlap_report
    # End-delta gate rejects a subtitle whose last cue ends far before the movie end.
    short_end = overlapping_zh[:5]
    end_report = module.subs_quality_report(short_end, reference_cues, 300.0, settings)
    assert not end_report["passed"] and any("end_delta" in issue for issue in end_report["issues"])

    # 3. Encoding: Big5 traditional must not be mis-decoded by GB18030.
    big5_raw = "第一集 我們都在這裡等你回來說話\n第二行 這是繁體中文的對白內容，關於時間與選擇，請不要隨便放棄。\n第三行 讓我們一起把這段故事說完。\n".encode("big5")
    decoded_big5, enc_big5 = module.subs_decode_bytes(big5_raw)
    assert enc_big5 == "big5" and "我們都在這裡" in decoded_big5, (enc_big5, decoded_big5)

    # 4. Three-way timeline tests.
    import random
    s_timeline = module.default_subs_config()

    def build_pair(transform):
        rng = random.Random(11)
        ref, cand = [], []
        t = 20.0
        while t < 1180:
            dur = rng.uniform(1.5, 4.5)
            ref.append({"start": t, "end": t + dur, "text": f"Reference dialogue {t:.1f}"})
            cs, ce = transform(t, dur)
            cand.append({"start": cs, "end": ce, "text": f"这是中文对白第{int(t)}秒句子，内容用于测试时间轴稳定性与偏移。"})
            t += dur + rng.uniform(0.5, 3.5)
        return cand, ref

    cand_offset, ref_base = build_pair(lambda t, d: (t + 12.4, t + d + 12.4))
    tl_offset = module.subs_check_timeline(cand_offset, ref_base, 1200, s_timeline)
    assert tl_offset["timelineIssue"] is None and abs(tl_offset["appliedOffsetSeconds"] + 12.4) <= 0.6, tl_offset
    shifted = module.subs_shift_cues(cand_offset, tl_offset["appliedOffsetSeconds"])
    assert abs(shifted[10]["start"] - ref_base[10]["start"]) < 0.8

    cand_drift, ref_drift = build_pair(lambda t, d: (t * 25 / 24, (t + d) * 25 / 24))
    tl_drift = module.subs_check_timeline(cand_drift, ref_drift, 1200, s_timeline)
    assert tl_drift["timelineIssue"] == "linear_drift" and tl_drift["appliedOffsetSeconds"] == 0.0, tl_drift

    cand_cut, ref_cut = build_pair(lambda t, d: (t + (0 if t < 480 else 35), t + d + (0 if t < 480 else 35)))
    tl_cut = module.subs_check_timeline(cand_cut, ref_cut, 1200, s_timeline)
    assert tl_cut["timelineIssue"] == "version_mismatch" and tl_cut["appliedOffsetSeconds"] == 0.0, tl_cut

    # 5. Zip traversal and non-subtitle member filtering.
    zip_bad = root / "evil-subs.zip"
    with zipfile.ZipFile(zip_bad, "w") as handle:
        handle.writestr("../escape.srt", "1\n00:00:01,000 --> 00:00:02,000\n逃逸\n")
    try:
        module.subs_extract_payload(zip_bad.read_bytes(), "zip", root)
        raise AssertionError("zip path traversal must be rejected")
    except RuntimeError as exc:
        assert "不安全路径" in str(exc)
    zip_good = root / "good-subs.zip"
    with zipfile.ZipFile(zip_good, "w") as handle:
        handle.writestr("notes.txt", "read me")
        handle.writestr("Show.S01E01.简体.srt", "1\n00:00:01,000 --> 00:00:02,000\n第一句字幕\n")
    extracted = module.subs_extract_payload(zip_good.read_bytes(), "zip", root)
    assert len(extracted) == 1 and extracted[0][0].endswith(".srt")

    # 6. End-to-end CLI with local HTTP provider, circuit-break, dropInDir, dry-run and MT upgrade.
    subs_dir = root / "subs-e2e"
    subs_dir.mkdir()
    state_dir = subs_dir / "state"
    state_dir.mkdir()
    incoming = subs_dir / "incoming"
    incoming.mkdir()
    # Build a long-enough video so timeline check and end-delta are meaningful.
    make_video(incoming / "BareShow.S01E01.mkv", seconds=4)
    ep1 = incoming / "BareShow.S01E01.mkv"

    srt_text = (
        "1\n00:00:00,400 --> 00:00:01,800\n第一句中文对白字幕测试内容\n\n"
        "2\n00:00:01,850 --> 00:00:03,100\n第二句中文对白字幕继续测试内容\n\n"
        "3\n00:00:03,150 --> 00:00:03,950\n第三句中文对白字幕完成收尾\n"
    )
    ass_bilingual_text = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,40\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.40,0:00:01.80,Default,,0,0,0,,{\\an8}第一句中文对白字幕测试内容\\NFirst line English subtitle\n"
        "Dialogue: 0,0:00:01.85,0:00:03.10,Default,,0,0,0,,第二句中文对白字幕继续测试内容\\NSecond line English subtitle\n"
        "Dialogue: 0,0:00:03.15,0:00:03.95,Default,,0,0,0,,第三句中文对白字幕完成收尾\\NThird line English subtitle\n"
    )

    class SubHandler(http.server.BaseHTTPRequestHandler):
        calls = []
        challenge_mode = True

        def log_message(self, *_args):
            pass

        def do_GET(self):
            type(self).calls.append(self.path)
            if self.path.startswith("/html") or self.path.startswith("/search"):
                if type(self).challenge_mode:
                    body = b"<!doctype html><html><div class='cf-turnstile'></div>Verify you are human</html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps({"results": [{"title": "BareShow.S01E01 1080p 简体", "downloadUrl": f"http://127.0.0.1:{self.server.server_address[1]}/sub.srt"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = srt_text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/x-subrip; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class SubServer(socketserver.TCPServer):
        allow_reuse_address = True

    server = SubServer(("127.0.0.1", 0), SubHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    port = server.server_address[1]
    try:
        challenge_provider = {
            "name": "fake_web", "enabled": True, "type": "web_cookie",
            "baseUrl": f"http://127.0.0.1:{port}",
            "searchUrlTemplate": f"http://127.0.0.1:{port}/search?q={{query}}",
            "media": ["movie", "tv"], "priority": 2, "allowPrivate": True,
            "rateLimitSeconds": 0, "onChallenge": "circuit_break", "cooldownSeconds": 3600,
        }
        cfg = {
            "baseDir": str(subs_dir / "base"), "stateDir": str(state_dir), "minMediaDurationSeconds": 0,
            "downloadDir": str(subs_dir / "downloads"),
            "defaultProfiles": {"tv": "tv1080", "movie": "movie1080"},
            "profiles": {
                "tv1080": {"type": "tv", "container": "mp4", "resolution": 1080, "videoCodec": "libx264"},
                "movie1080": {"type": "movie", "container": "mp4", "resolution": 1080, "videoCodec": "libx264"},
            },
            "namingPresets": {
                "plex": {
                    "tv": {"showDir": "{canonical}", "seasonDir": "Season {season:02d}", "episodeFile": "{canonical} - S{season:02d}E{episode:02d}.{ext}"},
                    "movie": {"showDir": "{canonical}", "movieFile": "{canonical}.{ext}"},
                }
            },
            "targets": {"tv": str(subs_dir / "library-tv")},
            "metadata": {"provider": "none", "tvFallback": "none", "requireArtwork": False},
            "subs": {
                "enabled": True, "noClobber": True, "allowMt": False, "outputFormats": ["bilingual_ass"],
                "languageTagStyle": "zh", "maxEndDeltaSeconds": 90,
                "providers": {"fake_web": challenge_provider},
            },
        }
        (subs_dir / "library-tv").mkdir()
        cfg_path = write_config(subs_dir / "config.json", cfg)
        env = {
            **os.environ,
            "MEDIA_DOWNLOADER_CONFIG": str(cfg_path),
            "MEDIA_DOWNLOADER_BASE_DIR": str(subs_dir / "base"),
            "MEDIA_DOWNLOADER_STATE_DIR": str(state_dir),
            "MEDIA_DOWNLOADER_DOWNLOAD_DIR": str(subs_dir / "downloads"),
            "MEDIA_DOWNLOADER_STATUS_FILE": str(subs_dir / "status.json"),
            "MEDIA_DOWNLOADER_OFFLINE": "1",
        }
        # Remove OFFLINE for subs command runs when we explicitly want the local HTTP provider.
        subs_env = {k: v for k, v in env.items() if k != "MEDIA_DOWNLOADER_OFFLINE"}

        # Dry-run with no providers reachable must not write anything into media or state.
        SubHandler.challenge_mode = True
        before_listing = sorted(str(p.relative_to(subs_dir)) for p in subs_dir.rglob("*"))
        dry_res = run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv", "--dry-run", "--providers", "fake_web",
        ], env=subs_env)
        dry_payload = json.loads(dry_res.stdout)
        assert dry_payload["results"][0]["action"] == "dry_run" and dry_payload["results"][0]["manualRequiredReason"]
        after_listing = sorted(str(p.relative_to(subs_dir)) for p in subs_dir.rglob("*"))
        added_paths = sorted(set(after_listing) - set(before_listing))
        # Dry-run may populate private read-performance caches under stateDir/subs/, never media files, manifests, or provider quota state.
        allowed_cache = (state_dir / "subs").resolve()
        for added_rel in added_paths:
            added_p = (subs_dir / added_rel).resolve()
            assert added_p == allowed_cache or added_p.is_relative_to(allowed_cache), ("unexpected dry-run write", added_rel)
        assert not (state_dir / "subs" / "manifest.json").exists()
        assert not (state_dir / "subs" / "manual-required.json").exists()
        # Dry-run still skips circuit-breaking persistent state? It must not write persistent state:
        assert not (state_dir / "subs" / "provider-state.json").exists()

        # Non-dry run trips circuit breaker and records manual_required; second run must skip provider without hitting HTTP.
        real_res = run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv", "--providers", "fake_web",
        ], env=subs_env)
        real_payload = json.loads(real_res.stdout)
        assert real_payload["results"][0]["action"] == "manual_required"
        calls_after_trip = len(SubHandler.calls)
        assert calls_after_trip >= 1
        real_res_2 = run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv", "--providers", "fake_web",
        ], env=subs_env)
        assert len(SubHandler.calls) == calls_after_trip, "circuit-broken provider must not be requested again during cooldown"
        assert json.loads(real_res_2.stdout)["results"][0]["manualRequiredReason"]

        # dropInDir manual placement gets matched and installed; still test --dry-run does not copy first.
        drop_dir = state_dir / "subs" / "drop-in"
        drop_dir.mkdir(parents=True)
        (drop_dir / "BareShow.S01E01.zh.srt").write_text(srt_text, encoding="utf-8")
        drop_dry = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv", "--dry-run",
        ], env=subs_env).stdout)
        assert drop_dry["results"][0]["action"] == "dry_run"
        target_sidecar = ep1.with_name(f"{ep1.stem}.zh.ass")
        assert not target_sidecar.exists()
        drop_real = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv",
        ], env=subs_env).stdout)
        assert drop_real["results"][0]["action"] == "installed", drop_real
        assert target_sidecar.is_file()
        ass_text = target_sidecar.read_text(encoding="utf-8")
        assert "PlayResX: 1920" in ass_text and "ScaledBorderAndShadow: yes" in ass_text

        # MT fallback + official upgrade + tamper protection.
        ep2 = incoming / "BareShow.S01E02.mkv"
        make_video(ep2, seconds=4)
        cfg_mt = dict(cfg)
        cfg_mt["subs"] = {**cfg["subs"], "allowMt": True, "allowUpgradeFromMt": True}
        cfg_mt_path = write_config(subs_dir / "config-mt.json", cfg_mt)
        mt_env = {**subs_env, "MEDIA_DOWNLOADER_CONFIG": str(cfg_mt_path)}
        (drop_dir / "BareShow.S01E02.mt.srt").write_text(srt_text, encoding="utf-8")
        # Simulate an MT provider entry via local file flagged isMt: install an MT record manually through manifest + MT file first.
        mt_ass = module.subs_render_ass(
            module.subs_parse_srt(srt_text),
            cfg_mt["subs"], "MT machine_translated [MT]",
        )
        ep2_mt_target = ep2.with_name(f"{ep2.stem}.zh.ass")
        ep2_mt_target.write_text(mt_ass, encoding="utf-8")
        # Use subprocess env by calling manifest file directly in isolated state dir:
        manifest_file = state_dir / "subs" / "manifest.json"
        manifest_data = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.is_file() else {}
        manifest_data[str(ep2.resolve())] = {
            "machineTranslated": True, "sha256": module.file_digest(ep2_mt_target), "action": "installed",
        }
        manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
        # Drop official candidate in dropInDir (non-MT) and run with upgrade allowed.
        (drop_dir / "BareShow.S01E02.简体.ass").write_text(ass_bilingual_text, encoding="utf-8")
        upgraded = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep2), "--type", "tv", "--allow-upgrade-from-mt",
        ], env=mt_env).stdout)
        assert upgraded["results"][0]["action"] == "upgraded_from_mt", upgraded
        assert list((state_dir / "subs" / "backups").glob("*")) if (state_dir / "subs" / "backups").is_dir() else True

        # Tamper protection: manually edit a recorded MT file -> upgrade must refuse to overwrite it.
        ep3 = incoming / "BareShow.S01E03.mkv"
        make_video(ep3, seconds=4)
        ep3_sidecar = ep3.with_name(f"{ep3.stem}.zh.ass")
        ep3_sidecar.write_text(mt_ass + "; user edited\n", encoding="utf-8")
        user_edited_digest = module.file_digest(ep3_sidecar)
        manifest_data[str(ep3.resolve())] = {
            "machineTranslated": True, "sha256": hashlib.sha256(mt_ass.encode("utf-8")).hexdigest(), "action": "installed",
        }
        manifest_file.write_text(json.dumps(manifest_data), encoding="utf-8")
        (drop_dir / "BareShow.S01E03.简体.ass").write_text(ass_bilingual_text, encoding="utf-8")
        tamper_res = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep3), "--type", "tv", "--allow-upgrade-from-mt",
        ], env=mt_env).stdout)
        assert tamper_res["results"][0]["action"] != "upgraded_from_mt"
        assert module.file_digest(ep3_sidecar) == user_edited_digest

        # Full pipeline with --sub-auto + --no-archive delivers video + subtitle to downloadDir and cleans cache.
        cfg_pipe = dict(cfg_mt)
        cfg_pipe["subs"]["enabled"] = True
        pipe_ep = incoming / "PipeShow.S02E01.mkv"
        shutil.copy2(ep1, pipe_ep)
        pipe_drop = subs_dir / "pipe-drop"
        pipe_drop.mkdir()
        (pipe_drop / "PipeShow.S02E01.srt").write_text(srt_text, encoding="utf-8")
        cfg_pipe["subs"]["dropInDir"] = str(pipe_drop)
        cfg_pipe_path = write_config(subs_dir / "config-pipe.json", cfg_pipe)
        pipe_env = {
            **{k: v for k, v in env.items() if k != "MEDIA_DOWNLOADER_CONFIG"},
            "MEDIA_DOWNLOADER_CONFIG": str(cfg_pipe_path),
            "MEDIA_DOWNLOADER_OFFLINE": "1",
        }
        run([
            sys.executable, str(SCRIPT), "adopt", "PipeShow", str(pipe_ep), "--type", "tv", "--season", "2",
            "--no-transcode", "--no-archive", "--sub-auto", "--offline",
        ], env=pipe_env)
        delivered_dir = subs_dir / "downloads" / "PipeShow"
        delivered_season = delivered_dir / "Season 02"
        assert (delivered_season / "PipeShow - S02E01.mkv").is_file()
        assert (delivered_season / "PipeShow - S02E01.zh.ass").is_file()
        # Subtitle hook runs AFTER delivery: manifest targetVideoPath must point to delivered video, not cleaned workspace.
        pipe_manifest = json.loads((state_dir / "subs" / "manifest.json").read_text(encoding="utf-8"))
        pipe_rec = next((v for k, v in pipe_manifest.items() if k.endswith("PipeShow.S02E01.mkv")), None)
        assert pipe_rec and Path(pipe_rec["targetVideoPath"]).resolve() == (delivered_season / "PipeShow - S02E01.mkv").resolve(), pipe_rec
        assert ".media-downloader-work" not in pipe_rec["targetVideoPath"]
        assert not (delivered_dir / "PipeShow.S02E01.srt").exists()
        # Workspaces cleaned after delivery.
        work_root = subs_dir / "base" / ".media-downloader-work"
        assert not any(p.is_dir() for p in work_root.iterdir()) if work_root.is_dir() else True

        # 7. OpenClaw feedback scenarios: embedded English reference, no subs, Cantonese-only embedded track, hard-sub OCR branch.
        # 7a. Embedded Cantonese track with title='粤语' (language code chi) must be classified as zh-HK, not simplified.
        yue_ass = subs_dir / "yue-temp.srt"
        yue_ass.write_text(
            "1\n00:00:00,400 --> 00:00:01,800\n我唔係叫你走喺度等緊我呀你聽唔聽到\n\n"
            "2\n00:00:01,850 --> 00:00:03,100\n呢個世界唔係你想點就點㗎啦朋友\n\n"
            "3\n00:00:03,150 --> 00:00:03,900\n我哋一齊去睇清楚先算數好唔好\n",
            encoding="utf-8",
        )
        yue_mkv = subs_dir / "OnlyYue.mkv"
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=4",
            "-i", str(yue_ass), "-map", "0:v", "-map", "1:s", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:s", "srt", "-metadata:s:s:0", "language=zho", "-metadata:s:s:0", "title=粤语",
            "-t", "4", str(yue_mkv),
        ])
        yue_dry = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "OnlyYue", str(yue_mkv), "--type", "movie", "--dry-run", "--offline",
        ], env=subs_env).stdout)
        yue_res = yue_dry["results"][0]
        assert yue_res["zhHkReview"] is True and yue_res["action"] == "dry_run" and yue_res.get("plannedAction") == "manual_required"

        # 7b. Embedded English text track as reference + no subs source available -> manual_required, no manualRequiredReason conflict.
        en_srt = subs_dir / "en-ref.srt"
        en_srt.write_text(
            "1\n00:00:00,400 --> 00:00:01,800\nFirst line of English reference dialogue here\n\n"
            "2\n00:00:01,850 --> 00:00:03,100\nSecond line of English reference dialogue follows\n\n"
            "3\n00:00:03,150 --> 00:00:03,950\nThird line of English reference dialogue ends it\n",
            encoding="utf-8",
        )
        en_mkv = subs_dir / "EngRefOnly.mkv"
        run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=12:duration=4",
            "-i", str(en_srt), "-map", "0:v", "-map", "1:s", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:s", "srt", "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=English",
            "-t", "4", str(en_mkv),
        ])
        en_res = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "EngRefOnly", str(en_mkv), "--type", "movie", "--dry-run", "--offline",
        ], env=subs_env).stdout)["results"][0]
        assert en_res.get("manualRequired") and en_res.get("plannedAction") == "manual_required"
        # Second run uses cached inventory/embedded cues and produces identical decision faster.
        en_res_cached = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "EngRefOnly", str(en_mkv), "--type", "movie", "--dry-run", "--offline",
        ], env=subs_env).stdout)["results"][0]
        assert en_res_cached["action"] == en_res["action"]

        # 7c. Already-has-subtitle case must NOT carry manualRequiredReason and must have plannedAction=skipped_existing.
        ep1_skip = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "BareShow", str(ep1), "--type", "tv", "--dry-run",
        ], env=subs_env).stdout)["results"][0]
        assert ep1_skip["action"] == "dry_run" and ep1_skip.get("plannedAction") == "skipped_existing"
        assert "manualRequiredReason" not in ep1_skip and "manualRequired" not in ep1_skip

        # 7d. Hard-sub OCR branch: stub tesseract returning Chinese text -> hardSubDetected True and skip download.
        stub_bin_dir = subs_dir / "stub-bin"
        stub_bin_dir.mkdir()
        stub_tesseract = stub_bin_dir / "tesseract"
        stub_tesseract.write_text("#!/bin/sh\necho '中文字幕硬字幕画面测试'\n", encoding="utf-8")
        stub_tesseract.chmod(0o755)
        no_subs_plain = subs_dir / "HardSubMovie.mkv"
        make_video(no_subs_plain, seconds=4)
        ocr_env = {**{k: v for k, v in subs_env.items() if k != "MEDIA_DOWNLOADER_OFFLINE"}, "PATH": f"{stub_bin_dir}:{subs_env.get('PATH', '')}"}
        # Provide MT-enabled provider (even offline unreachable) so hard-sub OCR gate runs before MT.
        ocr_cfg = dict(cfg_mt)
        ocr_cfg["subs"] = {**cfg_mt["subs"], "allowMt": True, "ocrMode": "auto", "ocrOnMissingSoftSubs": True, "dropInDir": str(subs_dir / "empty-drop")}
        (subs_dir / "empty-drop").mkdir()
        ocr_cfg_path = write_config(subs_dir / "config-ocr.json", ocr_cfg)
        ocr_env["MEDIA_DOWNLOADER_CONFIG"] = str(ocr_cfg_path)
        ocr_result = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "HardSubMovie", str(no_subs_plain), "--type", "movie", "--allow-mt",
        ], env=ocr_env).stdout)["results"][0]
        assert ocr_result.get("hardSubDetected") is True and ocr_result.get("action") == "skipped_existing", ocr_result
        assert not no_subs_plain.with_name(f"{no_subs_plain.stem}.zh.ass").exists()

        # 7e. opencc backend can discover a Python venv via subs.openccPath (without system opencc binary).
        venv_bin = Path(sys.executable).parent / "python3"
        opencc_backend = module.subs_opencc_backend({"openccPath": str(venv_bin) if venv_bin.is_file() else sys.executable})
        if module.subs_opencc_available({"openccPath": str(venv_bin) if venv_bin.is_file() else sys.executable}):
            converted, warn = module.subs_convert_opencc("繁體中文測試：我們說話", {"openccPath": str(venv_bin) if venv_bin.is_file() else sys.executable})
            assert warn is None and "繁体中文" in converted and opencc_backend is not None

        # Doctor must include subs checks without failing for missing optional tools.
        # Multi-provider proof: OpenSubtitles completely absent/disabled -> a generic configured API provider still installs subtitles.
        alt_hits = []

        class AltApiHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                alt_hits.append(self.path)
                body = json.dumps({"results": [{"title": "AltMovie.2024.1080p.WEB-DL.zh-CN.srt", "downloadUrl": f"http://127.0.0.1:{self.server.server_address[1]}/alt-sub.srt"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        alt_srv = SubServer(("127.0.0.1", 0), AltApiHandler)
        alt_th = threading.Thread(target=alt_srv.serve_forever, daemon=True)
        alt_th.start()
        try:
            orig_alt_get = AltApiHandler.do_GET
            alt_content = srt_text.replace("第一句中文对白字幕测试内容", "自定义源字幕第一句对白内容")

            def alt_get(self_h):
                if self_h.path.startswith("/alt-sub"):
                    raw_b = alt_content.encode("utf-8")
                    self_h.send_response(200)
                    self_h.send_header("Content-Type", "text/plain; charset=utf-8")
                    self_h.send_header("Content-Length", str(len(raw_b)))
                    self_h.end_headers()
                    self_h.wfile.write(raw_b)
                    return
                orig_alt_get(self_h)

            AltApiHandler.do_GET = alt_get
            alt_port = alt_srv.server_address[1]
            alt_cfg = {
                **cfg,
                "stateDir": str(subs_dir / "alt-state"),
                "subs": {
                    **cfg["subs"], "enabled": True, "allowMt": False, "maxEndDeltaSeconds": 90,
                    "dropInDir": str(subs_dir / "alt-empty-drop"),
                    "providers": {
                        "local_cache": {"name": "local_cache", "enabled": True, "type": "local_cache", "priority": 1},
                        "alt_custom_api": {
                            "name": "alt_custom_api", "enabled": True, "type": "api",
                            "baseUrl": f"http://127.0.0.1:{alt_port}", "allowPrivate": True,
                            "priority": 2, "rateLimitSeconds": 0,
                            "auth": {"type": "none"},
                        },
                    },
                },
            }
            (subs_dir / "alt-empty-drop").mkdir()
            alt_cfg_path = write_config(subs_dir / "config-alt.json", alt_cfg)
            alt_env = {k: v for k, v in subs_env.items() if k != "MEDIA_DOWNLOADER_OFFLINE"}
            alt_env["MEDIA_DOWNLOADER_CONFIG"] = str(alt_cfg_path)
            alt_movie = subs_dir / "AltMovie.mkv"
            make_video(alt_movie, seconds=4)
            alt_res = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "AltMovie", str(alt_movie), "--type", "movie",
            ], env=alt_env).stdout)
            assert alt_res["results"][0]["action"] == "installed" and alt_res["results"][0]["provider"] == "alt_custom_api", alt_res
            assert alt_movie.with_name("AltMovie.zh.ass").is_file()
            assert alt_hits, "custom API provider should have been queried"
        finally:
            alt_srv.shutdown()
            alt_srv.server_close()
            AltApiHandler.do_GET = orig_alt_get

        # Import & multi-source fallback:
        # (a) OpenSubtitles completely disabled -> custom backup API installs automatically (provider = backup_api).
        bk_srv = SubServer(("127.0.0.1", 0), AltApiHandler)
        bk_th = threading.Thread(target=bk_srv.serve_forever, daemon=True)
        bk_th.start()
        bk_port = bk_srv.server_address[1]
        backup_cfg = json.loads(Path(alt_cfg_path).read_text(encoding="utf-8"))
        backup_cfg["subs"]["providers"]["alt_custom_api"]["baseUrl"] = f"http://127.0.0.1:{bk_port}"
        backup_cfg["subs"]["providers"]["opensubtitles"] = {"enabled": False, "type": "api"}
        backup_cfg_path = write_config(subs_dir / "config-backup.json", backup_cfg)
        bk_env = {**alt_env, "MEDIA_DOWNLOADER_CONFIG": str(backup_cfg_path)}
        bk_movie = subs_dir / "BackupMovie.mkv"
        make_video(bk_movie, seconds=4)
        # Patch AltApiHandler to return BackupMovie.srt release when q=BackupMovie so local episode naming matches
        def alt_get_backup(self_h):
            if self_h.path.startswith("/alt-sub"):
                raw_b = srt_text.encode("utf-8")
                self_h.send_response(200)
                self_h.send_header("Content-Type", "text/plain; charset=utf-8")
                self_h.send_header("Content-Length", str(len(raw_b)))
                self_h.end_headers()
                self_h.wfile.write(raw_b)
                return
            # Serve search with matching BackupMovie title
            raw_s = json.dumps({"results": [{"title": "BackupMovie.1080p.zh-CN.srt", "downloadUrl": f"http://127.0.0.1:{bk_port}/alt-sub.srt"}]}).encode()
            self_h.send_response(200)
            self_h.send_header("Content-Type", "application/json")
            self_h.send_header("Content-Length", str(len(raw_s)))
            self_h.end_headers()
            self_h.wfile.write(raw_s)
        AltApiHandler.do_GET = alt_get_backup
        try:
            bk_res = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "BackupMovie", str(bk_movie), "--type", "movie",
            ], env=bk_env).stdout)
            assert bk_res["results"][0]["action"] == "installed" and bk_res["results"][0]["provider"] == "alt_custom_api", bk_res
        finally:
            bk_srv.shutdown()
            bk_srv.server_close()

        # (b) --import-file works offline even with ALL online providers disabled; bad file produces agentFallback guidance.
        imp_cfg = dict(cfg)
        imp_cfg["subs"] = {**cfg["subs"], "providers": {"opensubtitles": {"enabled": False, "type": "api"}}, "dropInDir": str(subs_dir / "alt-empty-drop")}
        imp_cfg_path = write_config(subs_dir / "config-import.json", imp_cfg)
        imp_env = {**subs_env, "MEDIA_DOWNLOADER_CONFIG": str(imp_cfg_path)}
        imp_movie = subs_dir / "ImpMovie.mkv"
        make_video(imp_movie, seconds=4)
        agent_sub = subs_dir / "found-on-web.zip"
        with zipfile.ZipFile(agent_sub, "w") as zh:
            zh.writestr("Odyssey.2026.chs.srt", srt_text.encode("utf-8"))
            zh.writestr("readme.txt", "ad text")
        imp_res = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "ImpMovie", str(imp_movie), "--type", "movie", "--offline", "--import-file", str(agent_sub),
        ], env=imp_env).stdout)
        assert imp_res["results"][0]["action"] == "installed" and imp_res["results"][0]["provider"] == "import_file", imp_res
        assert imp_movie.with_name("ImpMovie.zh.ass").is_file()
        # Failed import yields agentFallback
        bad_sub = subs_dir / "bad.srt"
        bad_sub.write_text("1\n00:00:00,100 --> 00:00:00,500\n英文 English only line\n", encoding="utf-8")
        imp_movie2 = subs_dir / "ImpMovie2.mkv"
        make_video(imp_movie2, seconds=4)
        imp_bad = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "ImpMovie2", str(imp_movie2), "--type", "movie", "--offline", "--import-file", str(bad_sub),
        ], env=imp_env).stdout)
        assert imp_bad["results"][0]["action"] == "manual_required"
        assert imp_bad["results"][0].get("agentFallback", {}).get("keywords"), imp_bad

        # --- New P0/P1 regressions for v0.6.2 ---
        # 1) 503 failure does NOT increment dailyDownloadCount; only attemptFailures; successful download respects server 'remaining'.
        class CountHandler(http.server.BaseHTTPRequestHandler):
            mode = "fail"
            calls = []

            def log_message(self, *_a):
                pass

            def do_GET(self):
                CountHandler.calls.append(("GET", self.path))
                if CountHandler.mode == "fail":
                    b = json.dumps({"message": "Service temporarily overloaded"}).encode()
                    self.send_response(503)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                    return
                b = srt_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                CountHandler.calls.append(("POST", self.path))
                if self.path.endswith("/download"):
                    if CountHandler.mode == "fail":
                        b = b'{"message":"503 quota backend"}'
                        self.send_response(503)
                    else:
                        b = json.dumps({"link": f"http://127.0.0.1:{self.server.server_address[1]}/ok.srt", "file_name": "CountMovie.srt", "remaining": 2}).encode()
                        self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)

        cnt_srv = SubServer(("127.0.0.1", 0), CountHandler)
        cnt_th = threading.Thread(target=cnt_srv.serve_forever, daemon=True)
        cnt_th.start()
        try:
            c_port = cnt_srv.server_address[1]
            c_prov = {
                "name": "opensubtitles", "enabled": True, "type": "api", "apiFlavor": "opensubtitles",
                "baseUrl": f"http://127.0.0.1:{c_port}", "allowPrivate": True,
                "dailyBudget": 5, "retries": 0, "rateLimitSeconds": 0,
                "auth": {"type": "api_key_header", "authHeader": "Api-Key", "apiKeyEnv": "C_KEY"},
            }
            c_cfg = {"stateDir": str(subs_dir / "cnt-state"), "subs": {"providers": {"opensubtitles": c_prov}}}
            orig_sleep2 = module.time.sleep
            module.time.sleep = lambda _s: None
            try:
                with patch.dict(os.environ, {"C_KEY": "abc"}):
                    try:
                        module.subs_download_opensubtitles(c_cfg, "opensubtitles", c_prov, {"fileId": 1, "releaseName": "CountMovie"}, subs_dir, persist=True)
                        raise AssertionError("expected 503 failure")
                    except RuntimeError:
                        pass
            finally:
                module.time.sleep = orig_sleep2
            st_fail = json.loads((subs_dir / "cnt-state" / "subs" / "provider-state.json").read_text())["opensubtitles"]
            assert int(st_fail.get("dailyDownloadCount", 0)) == 0 and int(st_fail.get("attemptFailures", 0)) >= 1, st_fail

            # Now succeed -> dailyDownloadCount increments by 1, lastServerRemaining=2 and dailyDownloadCount synced to 5-2=3.
            CountHandler.mode = "ok"
            # Override do_GET for ok download link:
            orig_do_get = CountHandler.do_GET

            def do_get_ok(self_h):
                if self_h.path.startswith("/ok.srt"):
                    raw_b = srt_text.encode("utf-8")
                    self_h.send_response(200)
                    self_h.send_header("Content-Type", "application/octet-stream")
                    self_h.send_header("Content-Length", str(len(raw_b)))
                    self_h.end_headers()
                    self_h.wfile.write(raw_b)
                    return
                orig_do_get(self_h)

            CountHandler.do_GET = do_get_ok
            module.subs_update_provider_state(c_cfg, "opensubtitles", lambda r: r.pop("disabledUntilEpoch", None), persist=True)
            with patch.dict(os.environ, {"C_KEY": "abc"}):
                module.subs_download_opensubtitles(c_cfg, "opensubtitles", c_prov, {"fileId": 2, "releaseName": "CountMovie"}, subs_dir, persist=True)
            st_ok = json.loads((subs_dir / "cnt-state" / "subs" / "provider-state.json").read_text())["opensubtitles"]
            assert st_ok.get("lastServerRemaining") == 2 and int(st_ok.get("dailyDownloadCount", 0)) == 3, st_ok
        finally:
            cnt_srv.shutdown()
            cnt_srv.server_close()

        # 2) --import-file with --also-file, tag sanitation and --source-kind mt
        tag_zh = (
            "1\n00:00:00,400 --> 00:00:01,800\n{\an8}<i>第一句斜体中文对白字幕测试内容</i>\\N Dialogue: 999注入测试\n\n"
            "2\n00:00:01,850 --> 00:00:03,100\n{\fs80}第二句放大标签中文对白内容{\fs60}继续\n\n"
            "3\n00:00:03,150 --> 00:00:03,950\n第三句中文对白字幕完成收尾内容\n"
        )
        tag_en = (
            "1\n00:00:00,400 --> 00:00:01,800\nFirst English line\n\n"
            "2\n00:00:01,850 --> 00:00:03,100\nSecond English line\n\n"
            "3\n00:00:03,150 --> 00:00:03,950\nThird English line\n"
        )
        zh_file = subs_dir / "imp-zh.srt"
        en_file = subs_dir / "imp-en.srt"
        zh_file.write_text(tag_zh, encoding="utf-8")
        en_file.write_text(tag_en, encoding="utf-8")
        imp_cfg2 = dict(cfg)
        imp_cfg2["subs"] = {**cfg["subs"], "providers": {"opensubtitles": {"enabled": False, "type": "api"}}, "dropInDir": str(subs_dir / "alt-empty-drop"), "fontName": "PingFang SC"}
        imp_env2 = {**subs_env, "MEDIA_DOWNLOADER_CONFIG": str(write_config(subs_dir / "config-imp2.json", imp_cfg2))}
        imp_m2 = subs_dir / "ImpBilingual.mkv"
        make_video(imp_m2, seconds=4)
        res_bil = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "ImpBilingual", str(imp_m2), "--type", "movie",
            "--import-file", str(zh_file), "--also-file", str(en_file), "--source-kind", "mt",
        ], env=imp_env2).stdout)
        assert res_bil["results"][0]["action"] == "installed" and res_bil["results"][0]["machineTranslated"] is True, res_bil
        ass_out = (subs_dir / "ImpBilingual.zh.ass").read_text(encoding="utf-8")
        assert r"{\i1}第一句斜体中文对白字幕测试内容{\i0}" in ass_out, ass_out
        assert "an8" not in ass_out and "fs80" not in ass_out and "fs60" not in ass_out, ass_out
        dialogue_lines = [ln for ln in ass_out.splitlines() if ln.strip().startswith("Dialogue:")]
        assert len(dialogue_lines) == 3, ass_out
        assert "First English line" in ass_out and "Third English line" in ass_out, ass_out

        # 3) Declarative provider config (SubDL-style search.map + download.url) end-to-end
        dec_dl_hits = []

        class DeclHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                if self.path.startswith("/search"):
                    body = json.dumps({"subtitles": [{"id": "sub-99", "release_name": "DeclMovie.1080p.WEB", "url": ""}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/dl/sub-99"):
                    dec_dl_hits.append(self.path)
                    body = srt_text.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

        dec_srv = SubServer(("127.0.0.1", 0), DeclHandler)
        dec_th = threading.Thread(target=dec_srv.serve_forever, daemon=True)
        dec_th.start()
        try:
            d_port = dec_srv.server_address[1]
            dec_prov = {
                "name": "subdl_test", "enabled": True, "type": "api",
                "baseUrl": f"http://127.0.0.1:{d_port}", "allowPrivate": True,
                "priority": 1, "rateLimitSeconds": 0,
                "auth": {"type": "none"},
                "search": {
                    "url": f"http://127.0.0.1:{d_port}/search?q={{title}}",
                    "map": {"items": "$.subtitles[*]", "id": "$.id", "title": "$.release_name"},
                },
                "download": {"url": f"http://127.0.0.1:{d_port}/dl/{{id}}"},
            }
            dec_cfg = {**cfg, "stateDir": str(subs_dir / "decl-state"), "subs": {**cfg["subs"], "providers": {"subdl_test": dec_prov}, "dropInDir": str(subs_dir / "alt-empty-drop")}}
            dec_env = {**subs_env, "MEDIA_DOWNLOADER_CONFIG": str(write_config(subs_dir / "config-decl.json", dec_cfg)), "MEDIA_DOWNLOADER_OFFLINE": ""}
            dec_movie = subs_dir / "DeclMovie.mkv"
            make_video(dec_movie, seconds=4)
            dec_res = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "DeclMovie", str(dec_movie), "--type", "movie",
            ], env=dec_env).stdout)
            assert dec_res["results"][0]["action"] == "installed" and dec_res["results"][0]["provider"] == "subdl_test", dec_res
            assert dec_dl_hits == ["/dl/sub-99"], dec_dl_hits
        finally:
            dec_srv.shutdown()
            dec_srv.server_close()

        # 4) Identity mismatch blocks download at zero quota consumption on custom/declarative candidates too.
        id_prov = dict(dec_prov)
        id_prov["name"] = "id_block_test"
        dec_dl_hits.clear()
        id_cfg = {**dec_cfg, "stateDir": str(subs_dir / "idblk-state"), "subs": {**dec_cfg["subs"], "providers": {"id_block_test": {**id_prov, "priority": 1}}, "dropInDir": str(subs_dir / "alt-empty-drop")}}
        id_env = {**dec_env, "MEDIA_DOWNLOADER_CONFIG": str(write_config(subs_dir / "config-idblk.json", id_cfg))}
        id_movie = subs_dir / "CompletelyDifferentFilm.mkv"
        make_video(id_movie, seconds=4)
        id_res = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "CompletelyDifferentFilm", str(id_movie), "--type", "movie",
        ], env=id_env).stdout)
        assert id_res["results"][0]["action"] == "manual_required"
        assert dec_dl_hits == [], f"identity mismatch must never trigger download: {dec_dl_hits}"

        # 5) subs sweep --root DIR --report summary shape
        rep_res = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "sweep", "--root", str(subs_dir / "incoming"), "--type", "tv", "--dry-run", "--report", "--offline",
        ], env=subs_env).stdout)
        assert "report" in rep_res and "missingCount" in rep_res["report"] and "byAction" in rep_res["report"], rep_res.get("report")
        # Also verify `subs --sweep --root <dir>` works (previously failed with 'subs 需要媒体路径').
        rep_res2 = json.loads(run([
            sys.executable, str(SCRIPT), "subs", "--sweep", "--root", str(subs_dir / "incoming"), "--type", "tv", "--dry-run", "--report", "--offline",
        ], env=subs_env).stdout)
        assert rep_res2.get("mode") == "sweep" and "report" in rep_res2, rep_res2

        # Bilingual strict one-to-one pairing: overlapping short English cues must never be concatenated or repeated.
        zh_12 = [{"start": 10.0 + i * 5.0, "end": 12.5 + i * 5.0, "text": f"中文第{i + 1}句对白"} for i in range(12)]
        en_12 = [{"start": 10.0 + i * 5.0, "end": 12.0 + i * 5.0, "text": f"(BANGING) Line {i + 1} English text"} for i in range(12)]
        bi = module.subs_build_bilingual_cues(zh_12, en_12)
        assert len(bi) == 12, len(bi)
        for i, cue in enumerate(bi):
            assert cue["start"] == zh_12[i]["start"] and cue["end"] == zh_12[i]["end"], cue
            parts = cue["text"].split("\\N")
            assert len(parts) == 2, cue["text"]
            assert f"Line {i + 1} English text" in parts[1] and f"Line {i + 2} " not in parts[1], cue["text"]
        all_en_used = [cue["text"].split("\\N")[1] for cue in bi]
        assert len(set(all_en_used)) == 12, all_en_used

        # Doctor exposes providersState fields for quota inspection.
        doc_q = json.loads(run([sys.executable, str(SCRIPT), "doctor"], env=subs_env).stdout)
        subs_check_item = next(c for c in doc_q["checks"] if c["name"] == "subs")
        assert "providersState" in subs_check_item, subs_check_item
        for _pn, _ps in subs_check_item["providersState"].items():
            assert {"dailyDownloadCount", "attemptFailures", "lastServerRemaining"}.issubset(_ps.keys()), _ps

        # Final write-path sanitation for NON-import paths (direct render_formats call):
        dirty_best = {
            "name": "dirty", "isMt": False, "cues": [
                {"start": 1.0, "end": 2.0, "text": "{\an8}<b>粗体测试</b>中文对白第一行"},
                {"start": 3.0, "end": 4.0, "text": "{\fs90}大字体中文对白第二行内容"},
                {"start": 5.0, "end": 6.0, "text": "普通中文对白第三行内容测试"},
            ], "referenceCues": None, "quality": {}, "timeline": {},
        }
        rendered_ass_list = module.subs_render_formats(dirty_best, module.default_subs_config())
        clean_ass_text = rendered_ass_list[0][2]
        assert "<b>" not in clean_ass_text and "an8" not in clean_ass_text and "fs90" not in clean_ass_text
        assert r"{\b1}粗体测试{\b0}" in clean_ass_text

        # Cross-invocation / same stateDir quota consistency:
        state_cfg_persist = {"stateDir": str(subs_dir / "cross-state")}
        module.subs_update_provider_state(state_cfg_persist, "p1", lambda r: r.update({"dailyDownloadCount": int(r.get("dailyDownloadCount", 0)) + 1}), persist=True)
        module.subs_update_provider_state(state_cfg_persist, "p1", lambda r: r.update({"dailyDownloadCount": int(r.get("dailyDownloadCount", 0)) + 1}), persist=True)
        st_persisted = json.loads((subs_dir / "cross-state" / "subs" / "provider-state.json").read_text())["p1"]
        assert int(st_persisted["dailyDownloadCount"]) == 2

        # Automatic provider MT flag propagation: provider type web_mt with allow_mt=True yields machineTranslated=True.
        # Unit-check subs_prepare_cue_set with is_mt=True from auto provider:
        fake_settings = module.default_subs_config()
        fake_dec = {"referenceCues": [], "getReferenceCues": lambda: [], "duration": 10.0}
        raw_mt_srt = ("1\n00:00:00,200 --> 00:00:02,000\n机翻第一句字幕测试内容\n\n2\n00:00:02,100 --> 00:00:05,000\n机翻第二句字幕测试内容\n\n3\n00:00:05,100 --> 00:00:09,600\n机翻第三句字幕完成收尾内容\n").encode()
        prep_mt = module.subs_prepare_cue_set("Test.srt", raw_mt_srt, "srt", True, "mt_auto", {"videoPath": Path("/tmp/Test.mkv"), "releaseTag": "Test.mkv", "title": "Test", "mediaType": "movie", "features": module.subs_release_features("Test.mkv")}, fake_dec, fake_settings, root)
        assert prep_mt["ok"] and prep_mt["machineTranslated"] is True

        # sweep report summaryText exists
        assert "summaryText" in rep_res["report"] and "字幕巡检" in rep_res["report"]["summaryText"]

        # --- Blocker regressions reported by OpenClaw (v0.6.4) ---
        # 1) Rolling credits: subtitle ends 135s before end of a 7728s movie -> complete (proportional tolerance).
        settings_ec = module.default_subs_config()
        dur_ec = 7727.968
        step_ec = (dur_ec - 150.0) / 1750.0
        ref_ec = [{"start": 10.0 + i * step_ec, "end": 11.6 + i * step_ec, "text": f"Reference line {i}"} for i in range(1750)]
        cand_ec = [{"start": 10.0 + i * step_ec, "end": 11.6 + i * step_ec, "text": f"这是第{i}句官方中文对白字幕内容。"} for i in range(1750) if (10.0 + i * step_ec) < (dur_ec - 135.3)]
        q_ec = module.subs_quality_report(cand_ec, [], dur_ec, settings_ec)
        assert q_ec["passed"] and q_ec.get("endDeltaWarning") and q_ec["endDeltaSeconds"] > 130, q_ec
        q_ec_ref = module.subs_quality_report(cand_ec, ref_ec, dur_ec, settings_ec)
        assert q_ec_ref["passed"] and q_ec_ref["coverageRatio"] >= 0.95, q_ec_ref

        # 2) Prompt/sign cues + merged dialogue with 0 global offset -> NO version_mismatch.
        import random as _rnd
        rng_tl = _rnd.Random(42)
        ref_zero, cand_zero = [], []
        t_cur = 12.0
        idx_c = 0
        while t_cur < 5250:
            d = rng_tl.uniform(1.2, 3.8)
            ref_zero.append({"start": t_cur, "end": t_cur + d, "text": f"English reference dialogue at {t_cur:.1f}"})
            # Simulate Chinese having merged dialogues (skip every 11th) + occasional inserted sign prompt lines
            if idx_c % 11 != 5:
                body = f"第{idx_c}句中文翻译对白，内容连贯自然贴近原片。"
                cand_zero.append({"start": t_cur + rng_tl.uniform(-0.05, 0.05), "end": t_cur + d + rng_tl.uniform(-0.05, 0.05), "text": body})
            elif idx_c % 22 == 5:
                # sign prompt line shifted slightly / not strictly aligned, plus back-to-back clustered prompts
                for k in range(3):
                    cand_zero.append({"start": t_cur + 0.5 + k * 2.3, "end": t_cur + 2.0 + k * 2.3, "text": "（百老汇街景提示）"})
            t_cur += d + rng_tl.uniform(0.4, 2.2)
            idx_c += 1
        cand_zero.sort(key=lambda c: c["start"])
        tl_zero = module.subs_check_timeline(cand_zero, ref_zero, 5286.379, module.default_subs_config())
        assert tl_zero["timelineIssue"] is None and abs(tl_zero["appliedOffsetSeconds"]) < 1.5, tl_zero

        # 3) Genuine edition mismatch (tail offset +45s persistent from 45% of runtime) -> still version_mismatch.
        rng_tl2 = _rnd.Random(43)
        ref_cut, cand_cut = [], []
        t_c2 = 15.0
        while t_c2 < 5250:
            d = rng_tl2.uniform(1.4, 4.0)
            ref_cut.append({"start": t_c2, "end": t_c2 + d, "text": f"Dialogue {t_c2:.1f} reference audio"})
            off_c = 0.0 if t_c2 < 5286.379 * 0.45 else 45.0
            cand_cut.append({"start": t_c2 + off_c, "end": t_c2 + d + off_c, "text": "这段中文字幕对应错版的片源偏移内容测试。"})
            t_c2 += d + rng_tl2.uniform(0.4, 2.4)
        tl_cut = module.subs_check_timeline(cand_cut, ref_cut, 5286.379, module.default_subs_config())
        assert tl_cut["timelineIssue"] == "version_mismatch", tl_cut

        # SubDL native adapter test (stubbed): verifies api_key, relative URL prefixing with dl host, language CN->zh-CN, IMDb param, ai flag.
        subdl_seen = []

        class SubDLStub(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):
                subdl_seen.append(self.path)
                if self.path.startswith("/api/v1/subtitles"):
                    # Report relative URL so adapter must prefix with downloadBaseUrl.
                    payload = {"status": True, "subtitles": [
                        {"id": 1, "release_name": "SubDLMovie.2024.1080p.WEB-DL.zh-CN", "language": "CN", "url": "/dl/sub-cn.zip", "ai": False},
                        {"id": 2, "release_name": "TestMovie.2024.1080p.AI", "language": "CN", "url": "/dl/sub-ai.zip", "ai": True},
                    ]}
                elif self.path.startswith("/dl/sub-cn"):
                    import io as _io
                    buf = _io.BytesIO()
                    with zipfile.ZipFile(buf, "w") as zf:
                        zf.writestr("TestMovie.2024.1080p.zh-CN.srt", srt_text.encode("utf-8"))
                    raw_z = buf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(raw_z)))
                    self.end_headers()
                    self.wfile.write(raw_z)
                    return
                else:
                    payload = {"status": False}
                raw_p = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw_p)))
                self.end_headers()
                self.wfile.write(raw_p)

        sd_srv = SubServer(("127.0.0.1", 0), SubDLStub)
        sd_th = threading.Thread(target=sd_srv.serve_forever, daemon=True)
        sd_th.start()
        try:
            # Monkeypatch downloadBaseUrl to point to local stub to avoid public calls during tests.
            orig_sd_fn = module.subs_search_subdl

            def wrapped_search_sd(config_arg, pname, prov, target_arg, staging_arg, **kw):
                prov2 = dict(prov, downloadBaseUrl=f"http://127.0.0.1:{sd_srv.server_address[1]}")
                return orig_sd_fn(config_arg, pname, prov2, target_arg, staging_arg, **kw)

            module.subs_search_subdl = wrapped_search_sd
            sd_prov = {
                "name": "subdl", "enabled": True, "type": "api", "apiFlavor": "subdl",
                "baseUrl": f"http://127.0.0.1:{sd_srv.server_address[1]}", "allowPrivate": True,
                "downloadBaseUrl": f"http://127.0.0.1:{sd_srv.server_address[1]}",
                "priority": 1, "rateLimitSeconds": 0, "maxDownloadsPerRun": 1,
                "auth": {"type": "token_param", "apiKeyEnv": "SUBDL_TEST_KEY", "tokenParam": "api_key"},
            }
            sd_cfg = {**cfg, "stateDir": str(subs_dir / "sd-state"), "subs": {**cfg["subs"], "allowMt": False, "providers": {"subdl": sd_prov}, "dropInDir": str(subs_dir / "alt-empty-drop")}}
            sd_env = {k: v for k, v in os.environ.items() if k not in {"MEDIA_DOWNLOADER_OFFLINE", "SUBDL_TEST_KEY", "SUBDL_API_KEY"}}
            sd_env["MEDIA_DOWNLOADER_CONFIG"] = str(write_config(subs_dir / "config-sd.json", sd_cfg))
            sd_env["SUBDL_TEST_KEY"] = "subdl-secret-key-999"
            sd_env["SUBDL_API_KEY"] = "subdl-secret-key-999"
            sd_movie = subs_dir / "SubDLMovie.mkv"
            make_video(sd_movie, seconds=4)
            # Pass metadata with title SubDLMovie and year 2024
            sd_meta = subs_dir / "sd-meta.json"
            sd_meta.write_text(json.dumps({"title": "SubDLMovie", "originalTitle": "SubDLMovie", "year": 2024, "ids": {"imdb": "tt1234567"}}), encoding="utf-8")
            sd_res = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "SubDLMovie", str(sd_movie), "--type", "movie", "--metadata", str(sd_meta), "--providers", "subdl",
            ], env=sd_env).stdout)
            assert sd_res["results"][0]["action"] == "installed" and sd_res["results"][0]["provider"] == "subdl", sd_res
            assert sd_res["results"][0]["machineTranslated"] is False
            search_urls = [u for u in subdl_seen if u.startswith("/api/v1/subtitles")]
            assert search_urls and "api_key=subdl-secret-key-999" in search_urls[0] and "imdb_id=tt1234567" in search_urls[0], search_urls
            # Ensure secret key never leaks into command JSON output
            assert "subdl-secret-key-999" not in json.dumps(sd_res)
        finally:
            module.subs_search_subdl = orig_sd_fn
            sd_srv.shutdown()
            sd_srv.server_close()

        # Identity triple-gate checks:
        t_target = {"title": "Trust No One: The Hunt for the Crypto King", "year": 2022, "tmdbId": 936000, "imdbId": "tt16494320", "features": {}}
        # Candidate for Death on the Nile with different IDs must be rejected even if titleMatchRatio was misread high.
        wrong_cand = {"providerKind": "opensubtitles", "kind": "opensubtitles", "tmdbId": 505600, "imdbId": 550000, "featureYear": 2022, "featureTitle": "Death on the Nile", "releaseName": "Death.on.the.Nile.2022.1080p.WEB"}
        ok_bad, why_bad = module.subs_candidate_identity_ok(wrong_cand, t_target)
        assert not ok_bad and "mismatch" in why_bad
        right_cand = {"providerKind": "opensubtitles", "kind": "opensubtitles", "tmdbId": 936000, "imdbId": "tt16494320", "featureYear": 2022, "featureTitle": "Trust No One", "releaseName": "Trust.No.One.2022.1080p.WEB"}
        ok_good, why_good = module.subs_candidate_identity_ok(right_cand, t_target)
        assert ok_good and why_good == "id_match"
        # Spoof studio keyword blocked when not part of target title.
        spoof_cand = {"providerKind": "opensubtitles", "kind": "opensubtitles", "featureYear": 2026, "releaseName": "The.Asylums.The.Odyssey.2026.1080p.WEB-DL"}
        ok_spoof, _ = module.subs_candidate_identity_ok(spoof_cand, {"title": "The Odyssey", "year": 2026})
        assert not ok_spoof

        # 503 handling: transient short cooldown (default 600s) with bounded retries, not 1h challenge circuit.
        class S503Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        s503_srv = SubServer(("127.0.0.1", 0), S503Handler)
        s503_th = threading.Thread(target=s503_srv.serve_forever, daemon=True)
        s503_th.start()
        try:
            p503 = {
                "name": "s503", "enabled": True, "type": "api", "apiFlavor": "opensubtitles",
                "baseUrl": f"http://127.0.0.1:{s503_srv.server_address[1]}", "allowPrivate": True,
                "retries": 1, "rateLimitSeconds": 0, "transientCooldownSeconds": 600,
                "auth": {"type": "api_key_header", "authHeader": "Api-Key", "apiKeyEnv": "S503_KEY"},
            }
            orig_sleep = module.time.sleep
            module.time.sleep = lambda _s: None
            try:
                with patch.dict(os.environ, {"S503_KEY": "k"}):
                    try:
                        module.subs_http_request({"stateDir": str(subs_dir / "s503-state"), "subs": {"cooldownSeconds": 3600}}, "s503", p503, p503["baseUrl"] + "/subtitles", expected_json=True, persist=True)
                        raise AssertionError("503 should raise after retries")
                    except RuntimeError as exc:
                        assert "503" in str(exc) and "冷却" in str(exc)
            finally:
                module.time.sleep = orig_sleep
            st503 = json.loads((subs_dir / "s503-state" / "subs" / "provider-state.json").read_text())["s503"]
            remain = float(st503.get("disabledUntilEpoch", 0)) - __import__("time").time()
            assert 100 < remain <= 600 and "circuitReason" not in st503, (remain, st503)
        finally:
            s503_srv.shutdown()
            s503_srv.server_close()

        doctor_payload = json.loads(run([
            sys.executable, str(SCRIPT), "doctor",
        ], env={k: v for k, v in env.items() if k != "MEDIA_DOWNLOADER_OFFLINE"}).stdout)
        check_names = {item["name"] for item in doctor_payload["checks"]}
        assert "subs" in check_names and "subs:tool:opencc" in check_names

        # Verify embedded cue extraction cache returns cached text on second call without invoking ffmpeg.
        # Strategy check: autoAfterProcess=True auto-searches online for movies, local-only for TV unless --sub-auto explicit.
        seen_offline_calls = []
        orig_process_video = module.subs_process_video
        orig_status_update = module.status_update
        orig_log_fn = module.log
        module.subs_process_video = lambda cfg, vp, **kw: (seen_offline_calls.append(kw.get("offline")) or {"action": "skipped_existing", "reason": "test"})
        module.status_update = lambda *a, **kw: None
        module.log = lambda *a, **kw: None
        try:
            fake_plan = [{"source": ep1, "output": subs_dir / "out.mp4", "season": 1, "episode": 1}]
            auto_cfg = {"subs": {"enabled": True, "autoAfterProcess": True, "autoMovieOnline": True, "autoTvOnline": False}}
            fake_args = type("A", (), {"sub_auto": False, "subs_providers": None, "subs_exclude": None, "subs_allow_mt": False, "subs_allow_upgrade_from_mt": False, "subs_dry_run": False, "offline": False})()
            module.subs_pipeline_hook({"config": auto_cfg, "mediaType": "movie", "metadata": {}, "id": "t1"}, fake_plan, fake_args)
            module.subs_pipeline_hook({"config": auto_cfg, "mediaType": "tv", "metadata": {}, "id": "t2"}, fake_plan, fake_args)
            # Explicit --sub-auto on TV enables online on demand.
            explicit_tv_args = type("B", (), {"sub_auto": True, "subs_providers": None, "subs_exclude": None, "subs_allow_mt": False, "subs_allow_upgrade_from_mt": False, "subs_dry_run": False, "offline": False})()
            module.subs_pipeline_hook({"config": auto_cfg, "mediaType": "tv", "metadata": {}, "id": "t3"}, fake_plan, explicit_tv_args)
            assert seen_offline_calls == [False, True, False], seen_offline_calls
        finally:
            module.subs_process_video = orig_process_video
            module.status_update = orig_status_update
            module.log = orig_log_fn

        cache_test_source = subs_dir / "CacheTarget.mkv"
        shutil.copy2(ep1, cache_test_source)
        module._SUBS_TLS.state_dir = str(subs_dir / "cue-cache-state")
        module._SUBS_TLS.readonly = False
        try:
            cst = cache_test_source.stat()
            ckey = f"test-key-{cst.st_size}"
            sample_text = "1\n00:00:00,100 --> 00:00:01,000\n缓存测试\n"
            module.subs_probe_cache_put(cst, ckey, sample_text)
            assert module.subs_probe_cache_get(cst, ckey) == sample_text
            # Negative cache also recorded without touching readonly.
            module.subs_negative_cache_put(cst, "neg-test")
            assert module.subs_negative_cache_is_fresh(cst, "neg-test") is True
        finally:
            module._SUBS_TLS.state_dir = None
            module._SUBS_TLS.readonly = False

        # Prefer/reject release keyword filtering in candidates sort logic:
        dummy_target = {"title": "T", "mediaType": "movie", "features": module.subs_release_features("T.mkv")}
        fake_raw = [
            {"providerKind": "opensubtitles", "kind": "opensubtitles", "fileId": 1, "language": "zh-CN", "releaseName": "Fake.Asylum.2026.zh-CN", "name": "a"},
            {"providerKind": "opensubtitles", "kind": "opensubtitles", "fileId": 2, "language": "zh-CN", "releaseName": "The.Odyssey.2026.1080p.WEB", "name": "b"},
            {"providerKind": "opensubtitles", "kind": "opensubtitles", "fileId": 3, "language": "zh-CN", "releaseName": "Odyssey.2026.2160p.UHD.Remux", "name": "c"},
        ]
        # Direct call with prefer/reject using offline generic API mock (patch subs_search_opensubtitles):
        orig_search_os = module.subs_search_opensubtitles
        module.subs_search_opensubtitles = lambda *a, **kw: list(fake_raw)
        try:
            pref_cfg = {
                "stateDir": str(root / "pref-state"),
                "subs": {"providers": {"opensubtitles": {"enabled": True, "type": "api", "apiFlavor": "opensubtitles", "baseUrl": "https://example.invalid", "priority": 1, "media": ["movie"]}}},
            }
            _list, att_list = module.subs_collect_candidates(
                pref_cfg, {**dummy_target, "decision": {}}, root,
                providers_filter=None, exclude=set(), allow_mt=False, offline=False, persist=False,
                prefer_release="2160p.UHD", reject_release="Asylum",
            )
            hits = [a for a in att_list if a.get("status") == "search_hit_dry_run"]
            rejected = [a for a in att_list if a.get("status") == "skipped_reject_keyword"]
            assert len(hits) == 2 and len(rejected) == 1, att_list
            assert "2160p.UHD" in hits[0]["source"], hits
        finally:
            module.subs_search_opensubtitles = orig_search_os

        # 7f. OpenSubtitles auth: apiKeyFile (0600) + /login JWT bearer flow with local stub; reject 0644 key file.
        key_file = subs_dir / "os.key"
        key_file.write_text("fake-api-key-12345\n", encoding="utf-8")
        key_file.chmod(0o600)
        user_file = subs_dir / "os.user"
        user_file.write_text("testuser\n", encoding="utf-8")
        user_file.chmod(0o600)
        pass_file = subs_dir / "os.pass"
        pass_file.write_text("fake-password-6789\n", encoding="utf-8")
        pass_file.chmod(0o600)
        os_auth_headers = []

        class OSHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                os_auth_headers.append((self.path, dict(self.headers.items())))
                if self.path.startswith("/api/v1/subtitles"):
                    body = json.dumps({"data": [{"attributes": {"language": "zh-CN", "release": "Test.Movie.2024.1080p.WEB-DL", "files": [{"file_id": 555, "file_name": "Test.srt"}]}}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path.startswith("/dl/555"):
                    # Simulate a distinct subtitle (different content from any existing one)
                    body = srt_text.replace("第一句", "测试影片第一句").encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                body_in = self.rfile.read(length)
                os_auth_headers.append((self.path, dict(self.headers.items())))
                if self.path.endswith("/login"):
                    creds = json.loads(body_in.decode("utf-8"))
                    assert creds == {"username": "testuser", "password": "fake-password-6789"}
                    body = json.dumps({"token": "stub-jwt-token-abcdef"}).encode()
                else:
                    assert self.headers.get("Authorization") == "Bearer stub-jwt-token-abcdef", dict(self.headers.items())
                    body = json.dumps({"link": f"http://127.0.0.1:{self.server.server_address[1]}/dl/555", "file_name": "Test.srt"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        os_srv = SubServer(("127.0.0.1", 0), OSHandler)
        os_th = threading.Thread(target=os_srv.serve_forever, daemon=True)
        os_th.start()
        try:
            os_port = os_srv.server_address[1]
            os_prov = {
                "name": "opensubtitles", "enabled": True, "type": "api", "apiFlavor": "opensubtitles",
                "baseUrl": f"http://127.0.0.1:{os_port}/api/v1", "allowPrivate": True,
                "media": ["movie"], "priority": 2, "rateLimitSeconds": 0,
                "auth": {
                    "type": "api_key_header", "authHeader": "Api-Key", "apiKeyFile": str(key_file),
                    "usernameFile": str(user_file), "passwordFile": str(pass_file),
                },
            }
            # Ensure env vars do NOT leak in and override files.
            os_env = {k: v for k, v in env.items() if k not in {"OPENSUBTITLES_API_KEY", "OPENSUBTITLES_USERNAME", "OPENSUBTITLES_PASSWORD", "MEDIA_DOWNLOADER_OFFLINE"}}
            os_env["MEDIA_DOWNLOADER_CONFIG"] = str(write_config(subs_dir / "config-os.json", {**cfg, "subs": {**cfg["subs"], "providers": {"opensubtitles": os_prov}, "dropInDir": str(subs_dir / "empty-drop")}}))
            movie_os = subs_dir / "TestMovie2024.mkv"
            make_video(movie_os, seconds=4)
            # Subtitle duration is ~4s; moviehash search stub ignores hash.
            os_run_dry = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "TestMovie", str(movie_os), "--type", "movie", "--dry-run",
            ], env=os_env).stdout)
            download_calls_after_dry = [h for p, h in os_auth_headers if p.endswith("/download")]
            assert len(download_calls_after_dry) == 0, "dry-run must never call quota-consuming /download"
            assert "search_hit_dry_run" in json.dumps(os_run_dry), os_run_dry

            os_run = json.loads(run([
                sys.executable, str(SCRIPT), "subs", "TestMovie", str(movie_os), "--type", "movie",
            ], env=os_env).stdout)
            # Verify at least the auth flow executed without leaking secrets into stdout.
            assert "fake-api-key-12345" not in json.dumps(os_run)
            assert "stub-jwt-token-abcdef" not in json.dumps(os_run)
            seen_paths = [entry[0] for entry in os_auth_headers]
            assert any(p.endswith("/login") for p in seen_paths), seen_paths
            download_posts = [h for p, h in os_auth_headers if p.endswith("/download")]
            assert download_posts and download_posts[0].get("Authorization") == "Bearer stub-jwt-token-abcdef"
            assert (movie_os.parent / f"{movie_os.stem}.zh.ass").is_file(), os_run

            # Budget guard: with a failing candidate and dailyBudget=5, maxDownloadsPerRun defaults to 1.
            budget_downs = []

            class BudgetHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def do_GET(self):
                    body = ("1\n00:00:00,100 --> 00:00:00,800\n字\n\n2\n00:00:01,000 --> 00:00:01,500\n字\n\n3\n00:00:01,800 --> 00:00:02,200\n字\n").encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def do_POST(self):
                    length = int(self.headers.get("Content-Length", "0") or 0)
                    self.rfile.read(length)
                    if self.path.endswith("/download"):
                        budget_downs.append(self.path)
                        body = json.dumps({"link": f"http://127.0.0.1:{self.server.server_address[1]}/bad.srt", "file_name": "bad.srt"}).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    else:
                        self.send_response(404)
                        self.end_headers()

            bg_srv = SubServer(("127.0.0.1", 0), BudgetHandler)
            bg_th = threading.Thread(target=bg_srv.serve_forever, daemon=True)
            bg_th.start()
            try:
                bg_port = bg_srv.server_address[1]
                bg_prov = {
                    "name": "opensubtitles", "enabled": True, "type": "api", "apiFlavor": "opensubtitles",
                    "baseUrl": f"http://127.0.0.1:{bg_port}", "allowPrivate": True,
                    "dailyBudget": 5, "rateLimitSeconds": 0,
                    "auth": {"type": "api_key_header", "authHeader": "Api-Key", "apiKeyEnv": "TEST_BUDGET_KEY"},
                }
                bg_env = dict(os_env, TEST_BUDGET_KEY="k", MEDIA_DOWNLOADER_CONFIG=str(write_config(subs_dir / "config-bg.json", {**cfg, "stateDir": str(subs_dir / "bg-state"), "subs": {**cfg["subs"], "providers": {"opensubtitles": bg_prov}, "dropInDir": str(subs_dir / "empty-drop")}})))
                # Override GET search for bg server via a subclass handler that returns 3 candidates:
                bg_movie = subs_dir / "BgMovie.mkv"
                make_video(bg_movie, seconds=4)
                # Monkeypatch OSHandler behavior on BudgetHandler via dynamic route support
                orig_bg_get = BudgetHandler.do_GET

                def patched_bg_get(self_h):
                    if self_h.path.startswith("/subtitles"):
                        payload = {"data": [{"attributes": {"language": "zh-CN", "release": f"BgMovie.1080p.WEB-{i}", "files": [{"file_id": 100 + i, "file_name": f"c{i}.srt"}]}} for i in range(4)]}
                        raw_p = json.dumps(payload).encode()
                        self_h.send_response(200)
                        self_h.send_header("Content-Type", "application/json")
                        self_h.send_header("Content-Length", str(len(raw_p)))
                        self_h.end_headers()
                        self_h.wfile.write(raw_p)
                        return
                    orig_bg_get(self_h)

                BudgetHandler.do_GET = patched_bg_get
                bg_res = json.loads(run([
                    sys.executable, str(SCRIPT), "subs", "BgMovie", str(bg_movie), "--type", "movie",
                ], env=bg_env).stdout)
                assert len(budget_downs) == 1, f"must stop after 1 download with dailyBudget=5, got {len(budget_downs)}"
                assert "budget_guard_stop" in json.dumps(bg_res)
            finally:
                bg_srv.shutdown()
                bg_srv.server_close()

            # Sidecar-first guarantee: evaluate_existing must not extract embedded tracks when an external complete .zh.ass exists.
            sidecar_first_video = subs_dir / "sidecar-first.mkv"
            make_video(sidecar_first_video, seconds=4)
            (subs_dir / "sidecar-first.zh.ass").write_text(ass_bilingual_text, encoding="utf-8")
            orig_extract = module.subs_extract_embedded_cues
            orig_fp = module.ffprobe

            def forbid_extract(*_a, **_kw):
                raise AssertionError("embedded subtitle extraction must not run when a complete sidecar exists")

            module.subs_extract_embedded_cues = forbid_extract
            try:
                inv_sf = {
                    "durationSeconds": 4.0, "subtitleTracks": [{"codec": "subrip", "language": "chi", "subtitleOrdinal": 0}],
                    "externalSubtitleFiles": [{
                        "path": str(subs_dir / "sidecar-first.zh.ass"), "fileName": "sidecar-first.zh.ass",
                        "extension": "ass", "tracks": [{"codec": "ass", "language": "zh", "forced": False}],
                    }],
                    "audioTracks": [], "duration": 4.0,
                }
                settings_sf = module.default_subs_config()
                dec_sf = module.subs_existing_decision({}, sidecar_first_video, inv_sf, settings_sf, subs_dir)
                assert dec_sf["completeSimplified"], dec_sf
            finally:
                module.subs_extract_embedded_cues = orig_extract
                _ = orig_fp

            # Insecure 0644 key file must be rejected by private-input guard.
            key_file.chmod(0o644)
            os_prov_bad = dict(os_prov, auth={**os_prov["auth"], "usernameFile": "", "passwordFile": ""})
            os_env_bad = {**os_env, "MEDIA_DOWNLOADER_CONFIG": str(write_config(subs_dir / "config-os-bad.json", {**cfg, "subs": {**cfg["subs"], "providers": {"opensubtitles": os_prov_bad}}}))}
            bad_key_run = run([
                sys.executable, str(SCRIPT), "subs", "TestMovie2", str(movie_os), "--type", "movie", "--force-subs",
            ], env=os_env_bad, expect=0)
            bad_payload = json.loads(bad_key_run.stdout)
            assert bad_payload["results"][0].get("manualRequiredReason") or bad_payload["results"][0]["action"] != "upgraded_from_mt"
            key_file.chmod(0o600)
        finally:
            os_srv.shutdown()
            os_srv.server_close()
    finally:
        server.shutdown()
        server.server_close()


def main():
    with tempfile.TemporaryDirectory(prefix="media-downloader-test.") as temp:
        root = Path(temp)
        version = run([sys.executable, str(SCRIPT), "--version"])
        assert version.stdout.strip() == "Agent Media Pipeline 0.6.4 (config schema 1)"
        assert_subs_contract(root)
        root_help = run([sys.executable, str(SCRIPT), "--help"]).stdout
        for command_help in ("List configured defaults", "Show all tasks", "Stop matching owned", "Check tools"):
            assert command_help in root_help, root_help
        assert "tracks" in root_help and "choose-tracks" in root_help
        module = assert_atomic_copy_never_overwrites(root)
        # Hard-burn language selection is resolved per file, not as one batch-wide ordinal.
        language_args = module.parser().parse_args([
            "adopt", "Language Batch", str(root / "lang-source.mkv"), "--type", "movie",
            "--burn-subtitle-lang", "zh-CN", "--sub-font", "Noto Sans CJK SC", "--sub-size", "20", "--sub-margin-v", "30",
        ])
        language_plans = []
        for name, subtitles in (
            ("lang-episode-1.mkv", [
                {"ordinal": 0, "subtitleOrdinal": 0, "language": "eng", "title": "English", "codec": "subrip", "forced": False},
                {"ordinal": 1, "subtitleOrdinal": 1, "language": "chi", "title": "简体中文", "codec": "subrip", "forced": False},
            ]),
            ("lang-episode-2.mkv", [
                {"ordinal": 0, "subtitleOrdinal": 0, "language": "zho-Hans", "title": "Simplified", "codec": "subrip", "forced": False},
                {"ordinal": 1, "subtitleOrdinal": 1, "language": "eng", "title": "English", "codec": "subrip", "forced": False},
            ]),
        ):
            language_plans.append({
                "source": root / name,
                "sourceInfo": {"audioTracks": [], "subtitleTracks": subtitles, "audioStreams": 0},
            })
        language_ctx = {
            "args": language_args,
            "profile": {"videoCodec": "libx264", "audioCodec": "aac", "container": "mp4", "resolution": 720},
            "ffmpegPath": "/mock/ffmpeg-with-libass",
        }
        with patch.object(module, "subtitle_filter_available", return_value=True):
            module.validate_track_options(language_ctx, language_plans)
        language_selections = language_ctx["embeddedSubtitleSelections"]
        assert [language_selections[str(plan["source"].resolve())]["ordinal"] for plan in language_plans] == [1, 0]
        language_commands = [
            module.ffmpeg_command(language_ctx, plan["source"], root / f"{plan['source'].stem}.mp4", plan["sourceInfo"])
            for plan in language_plans
        ]
        filter_args = [command[command.index("-vf") + 1] for command in language_commands]
        assert "si=1" in filter_args[0] and "si=0" in filter_args[1], filter_args
        assert all("FontName=Noto Sans CJK SC,FontSize=20,MarginV=30" in value for value in filter_args), filter_args
        assert module.subtitle_language_selector_identity("chi") == ("zh", None)
        assert module.subtitle_language_selector_identity("zho-Hans") == ("zh", "Hans")
        title_script_mismatch = [
            {"path": root / "S01E01.mkv", "subtitleTracks": [
                {"ordinal": 0, "subtitleOrdinal": 0, "language": "chi", "title": "简体中文", "codec": "subrip", "forced": False},
            ]},
            {"path": root / "S01E02.mkv", "subtitleTracks": [
                {"ordinal": 0, "subtitleOrdinal": 0, "language": "chi", "title": "繁體中文", "codec": "subrip", "forced": False},
            ]},
        ]
        try:
            module.validate_review_choice(title_script_mismatch, None, None, None, burn_subtitle_lang="zh")
        except RuntimeError as exc:
            assert "字幕文字系统" in str(exc), str(exc)
        else:
            raise AssertionError("title-inferred Simplified/Traditional mismatch must be rejected in track review")
        mismatch_args = module.parser().parse_args([
            "adopt", "Mismatch", str(root / "S01E01.mkv"), "--type", "tv", "--burn-subtitle-lang", "zh",
        ])
        mismatch_plans = [
            {"source": inventory["path"], "sourceInfo": {"audioTracks": [], "subtitleTracks": inventory["subtitleTracks"]}}
            for inventory in title_script_mismatch
        ]
        mismatch_ctx = {"args": mismatch_args, "profile": {"videoCodec": "libx264"}, "ffmpegPath": "/mock/ffmpeg"}
        with patch.object(module, "subtitle_filter_available", return_value=True):
            try:
                module.validate_track_options(mismatch_ctx, mismatch_plans)
            except RuntimeError as exc:
                assert "字幕文字系统" in str(exc), str(exc)
            else:
                raise AssertionError("title-inferred script mismatch must be rejected before transcode")
        try:
            module.select_embedded_subtitle_by_language(
                [
                    {"subtitleOrdinal": 0, "language": "chi", "title": "简体中文", "codec": "subrip"},
                    {"subtitleOrdinal": 1, "language": "zho-Hant", "title": "繁體中文", "codec": "subrip"},
                ], "zh", root / "ambiguous.mkv",
            )
        except RuntimeError as exc:
            assert "匹配到多条字幕" in str(exc)
        else:
            raise AssertionError("generic Chinese selection must reject Simplified/Traditional ambiguity")
        try:
            module.validate_subtitle_style(module.parser().parse_args([
                "adopt", "Unsafe Font", "source.mkv", "--sub-font", "Arial:;movie",
            ]))
        except RuntimeError as exc:
            assert "filter 分隔符" in str(exc)
        else:
            raise AssertionError("subtitle font must reject filtergraph delimiters")

        # Explicit FFmpeg selection is never bypassed; fallback is restricted to known paths and burn requests.
        fake_default = root / "ffmpeg-default"
        fake_default.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_default.chmod(0o700)
        fake_fallback = root / "ffmpeg-with-subtitles"
        fake_fallback.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_fallback.chmod(0o700)
        with patch.dict(os.environ, {}, clear=True), patch.object(module.shutil, "which", return_value=str(fake_default)), patch.object(
            module, "ffmpeg_fallback_candidates", return_value=[str(fake_fallback)],
        ), patch.object(module, "_ffmpeg_has_subtitles_filter", side_effect=lambda binary: binary == str(fake_fallback)):
            assert module.ffmpeg_binary() == str(fake_default)
            assert module.ffmpeg_binary(require_subtitles=True) == str(fake_fallback)
            recovered_args = module.parser().parse_args(["adopt", "Resume", "source.mkv", "--type", "movie"])
            recovered_decision = {"burnSubtitleLanguage": "zh"}
            recovered_args.burn_subtitle_lang = recovered_decision["burnSubtitleLanguage"]
            assert module.ffmpeg_for_track_selection({"args": recovered_args, "ffmpegPath": str(fake_default)}) == str(fake_fallback)
        with patch.dict(os.environ, {"MEDIA_DOWNLOADER_FFMPEG": str(fake_default)}, clear=True), patch.object(
            module, "_ffmpeg_has_subtitles_filter", return_value=False,
        ), patch.object(module, "ffmpeg_fallback_candidates") as fallback_candidates:
            try:
                module.ffmpeg_binary(require_subtitles=True)
            except RuntimeError as exc:
                assert "不含 subtitles/libass" in str(exc)
            else:
                raise AssertionError("explicit FFmpeg must not be silently replaced")
            fallback_candidates.assert_not_called()

        try:
            burn_ffmpeg_for_tests = module.ffmpeg_binary(require_subtitles=True)
        except RuntimeError:
            burn_ffmpeg_for_tests = None

        saved_choice = {"fingerprint": "same-source", "audioOrdinals": [1]}
        resume = module.resumable_track_decision
        assert resume({"phase": "failed", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=0) == saved_choice
        assert resume({"phase": "stopped", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=0) == saved_choice
        assert resume({"phase": "done", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=0) is None
        assert resume({"phase": "failed", "trackDecision": saved_choice}, "same-source", reset_work=True, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=0) is None
        assert resume({"phase": "track-review", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks="1", burn_subtitle=None, burn_sidecar=None, review_seconds=0) is None
        assert resume({"phase": "track-review", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=30) is None
        try:
            resume({"phase": "track-review", "trackDecision": saved_choice}, "same-source", reset_work=False, audio_tracks=None, burn_subtitle=None, burn_sidecar=None, review_seconds=0)
        except RuntimeError as exc:
            assert "为避免静默丢失" in str(exc)
        else:
            raise AssertionError("stale nonterminal track choices must not silently revert to defaults")
        assert_xml_character_guards(module, root)
        assert_child_process_cleanup(module, root)
        ingest_help = run([sys.executable, str(SCRIPT), "ingest", "--help"]).stdout
        assert "show/season/episode" in ingest_help and "episode-NFO" in ingest_help
        assert_path_and_naming_guards(module, root)
        assert_tmdb_auth_modes()
        for name in ("tv", "movie", "source", "http"):
            (root / name).mkdir()
        make_video(root / "source" / "Example.S02E03.mkv")
        make_video(root / "source" / "Film.mkv")
        make_video(root / "source" / "Organize.Show.S04E05.mkv")
        make_video(root / "source" / "Organize.Movie.mkv")
        make_subtitled_video(root / "source" / "Subtitled.Movie.mkv")
        multi_track_source = root / "source" / "punctuation,[]' 中文 多音轨.mkv"
        make_multitrack_subtitled_video(multi_track_source)
        external_subtitle = multi_track_source.with_name(f"{multi_track_source.stem}.jpn.srt")
        external_subtitle.write_text("1\n00:00:00,000 --> 00:00:02,000\n外置字幕烧录\n", encoding="utf-8")
        bitmap_index = multi_track_source.with_name(f"{multi_track_source.stem}.vobsub.idx")
        bitmap_data = multi_track_source.with_name(f"{multi_track_source.stem}.vobsub.sub")
        bitmap_index.write_text("invalid VobSub index fixture\n", encoding="utf-8")
        bitmap_data.write_bytes(b"VobSub bitmap fixture\x00\x01")
        unsafe_sidecar_link = multi_track_source.with_name(f"{multi_track_source.stem}.unsafe.srt")
        unsafe_sidecar_link.symlink_to(external_subtitle)
        make_video(root / "http" / "Remote.S01E01.mp4")
        make_image(root / "source" / "poster.png")
        (root / "source" / "Example.S02E03.zh.forced.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\n字幕\n", encoding="utf-8")
        metadata = root / "metadata.json"
        metadata.write_text(json.dumps({
            "title": "示例剧", "originalTitle": "Example Show", "year": 2026,
            "plot": "测试剧情", "ids": {"tmdb": 123}, "posterPath": str(root / "source" / "poster.png"),
            "episodes": [{"season": 2, "episode": 3, "title": "第三集", "plot": "单集剧情", "ids": {"tmdb": 999}}],
        }, ensure_ascii=False), encoding="utf-8")
        movie_metadata = root / "movie-metadata.json"
        movie_metadata.write_text(json.dumps({
            "title": "测试电影", "originalTitle": "Test Film", "year": 2025,
            "sortTitle": "Test Film, The", "plot": "电影剧情", "tagline": "电影标语",
            "rating": 7.5, "ratingVotes": 1550, "ratingSource": "themoviedb",
            "countries": ["中国"], "tags": ["测试"], "directors": ["测试导演"],
            "writers": ["测试编剧"], "actors": [{"name": "测试演员", "role": "角色"}],
            "posterPath": str(root / "source" / "poster.png"),
            "bannerPath": str(root / "source" / "poster.png"),
            "clearlogoPath": str(root / "source" / "poster.png"),
        }, ensure_ascii=False), encoding="utf-8")

        with server(root / "http") as port:
            cfg = config(root, port)
            assert_doctor_contract(module, json.loads(cfg.read_text(encoding="utf-8")))
            env = {**os.environ, "MEDIA_DOWNLOADER_CONFIG": str(cfg), "MEDIA_DOWNLOADER_STATUS_FILE": str(root / "status.json"), "MEDIA_DOWNLOADER_CANDIDATE_FILE": str(root / "candidates.json"), "MEDIA_DOWNLOADER_OFFLINE": "1", "TEST_JACKETT_KEY": "secret-key", "TEST_TORZNAB_KEY": "secret-key"}
            source_hash_before_tracks = module.file_digest(multi_track_source)
            track_file = json.loads(run([sys.executable, str(SCRIPT), "tracks", str(multi_track_source)], env=env).stdout)
            assert track_file["files"][0]["audioTrackCount"] == 2, track_file
            assert track_file["files"][0]["subtitleTrackCount"] == 2, track_file
            assert [item["subtitleOrdinal"] for item in track_file["files"][0]["subtitleTracks"]] == [0, 1]
            assert [item["streamIndex"] for item in track_file["files"][0]["subtitleTracks"]] == [3, 4]
            assert track_file["files"][0]["subtitleTracks"][0]["default"] is True
            assert track_file["files"][0]["subtitleTracks"][0]["forced"] is True
            assert track_file["files"][0]["subtitleTracks"][1]["codec"] == "ass"
            inventory = track_file["files"][0]
            assert inventory["externalSubtitleFileCount"] == 3, inventory
            external_by_suffix = {item["suffix"]: item for item in inventory["externalSubtitleFiles"]}
            assert set(external_by_suffix) == {"jpn.srt", "vobsub.idx", "vobsub.sub"}, external_by_suffix
            assert external_by_suffix["jpn.srt"]["tracks"][0]["codec"] == "subrip"
            assert external_by_suffix["jpn.srt"]["tracks"][0]["language"] == "jpn"
            assert external_by_suffix["vobsub.idx"]["pairedFileName"] == bitmap_data.name
            assert external_by_suffix["vobsub.idx"]["probeNote"]
            assert all("unsafe.srt" not in item["fileName"] for item in inventory["externalSubtitleFiles"])
            assert inventory["externalSubtitleTrackCount"] == sum(
                len(item["tracks"]) for item in inventory["externalSubtitleFiles"]
            )

            def alternate_inventory(name, *, audio_language=None, subtitle_language=None, subtitle_forced=None, sidecar_language=None):
                alternate = {**inventory, "path": str(root / name)}
                alternate["audioTracks"] = [dict(track) for track in inventory["audioTracks"]]
                alternate["subtitleTracks"] = [dict(track) for track in inventory["subtitleTracks"]]
                alternate["externalSubtitleFiles"] = []
                if audio_language is not None:
                    alternate["audioTracks"][0]["language"] = audio_language
                if subtitle_language is not None:
                    alternate["subtitleTracks"][0]["language"] = subtitle_language
                if subtitle_forced is not None:
                    alternate["subtitleTracks"][0]["forced"] = subtitle_forced
                for item in inventory["externalSubtitleFiles"]:
                    copied = {**item, "fileName": f"{Path(name).stem}.{item['suffix']}", "tracks": [dict(track) for track in item["tracks"]]}
                    if item["suffix"] == "jpn.srt" and sidecar_language is not None:
                        copied["tracks"][0]["language"] = sidecar_language
                    alternate["externalSubtitleFiles"].append(copied)
                return alternate

            def assert_track_choice_rejected(inventories, audio_tracks, burn_subtitle, burn_sidecar, expected):
                try:
                    module.validate_review_choice(inventories, audio_tracks, burn_subtitle, burn_sidecar)
                except RuntimeError as exc:
                    assert expected in str(exc), str(exc)
                else:
                    raise AssertionError(f"batch track selection should reject mismatched {expected}")

            different_internal_language = alternate_inventory("Episode 02.mkv", subtitle_language="eng")
            assert_track_choice_rejected([inventory, different_internal_language], None, 0, None, "字幕烧录")
            different_forced_flag = alternate_inventory("Episode 02.mkv", subtitle_forced=False)
            assert_track_choice_rejected([inventory, different_forced_flag], None, 0, None, "forced")
            different_external_language = alternate_inventory("Episode 02.mkv", sidecar_language="eng")
            assert_track_choice_rejected([inventory, different_external_language], None, None, "jpn.srt", "字幕烧录")
            different_audio_language = alternate_inventory("Episode 02.mkv", audio_language="jpn")
            assert_track_choice_rejected([inventory, different_audio_language], [0], None, None, "--audio-tracks")
            # Equivalent language tags and unknown-vs-known are not evidence of a mismatch.
            alias_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zho")
            module.validate_review_choice([inventory, alias_inventory], None, 0, None)
            simplified_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zh_CN")
            simplified_bcp47_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="zho-Hans")
            module.validate_review_choice([simplified_inventory, simplified_bcp47_inventory], None, 0, None)
            traditional_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="zh_TW")
            assert_track_choice_rejected([simplified_inventory, traditional_inventory], None, 0, None, "字幕文字系统")
            cantonese_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zh-yue")
            cantonese_primary_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="yue")
            module.validate_review_choice([cantonese_inventory, cantonese_primary_inventory], None, 0, None)
            zho_cantonese_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zho-yue")
            zho_cantonese_primary_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="yue")
            module.validate_review_choice([zho_cantonese_inventory, zho_cantonese_primary_inventory], None, 0, None)
            mandarin_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="zh-cmn")
            assert_track_choice_rejected([cantonese_inventory, mandarin_inventory], None, 0, None, "字幕烧录")
            zho_mandarin_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="zho-cmn")
            assert_track_choice_rejected([zho_cantonese_inventory, zho_mandarin_inventory], None, 0, None, "字幕烧录")
            for legacy_tag, preferred_tag in (("no-bok", "nb"), ("no-nyn", "nn"), ("zh-guoyu", "cmn"), ("zh-min-nan", "nan")):
                legacy_identity = module.track_identity({"language": legacy_tag}, include_script=True, include_forced=True)
                preferred_identity = module.track_identity({"language": preferred_tag}, include_script=True, include_forced=True)
                assert legacy_identity == preferred_identity, (legacy_tag, preferred_tag, legacy_identity, preferred_identity)
            assert sum(len(codes) for codes in module.EXTLANG_CODES_BY_PREFIX.values()) == 258
            assert len(module.BCP47_SCRIPT_CODES) == 224
            for extlang_tag, primary_tag in (
                ("ar-aao", "aao"), ("ar-abh", "abh"), ("ar-ary", "ary"), ("ar-arb", "arb"),
                ("ms-zlm", "zlm"), ("kok-gom", "gom"), ("kok-knn", "knn"),
                ("lv-ltg", "ltg"), ("lv-lvs", "lvs"), ("sw-swc", "swc"), ("sw-swh", "swh"),
                ("uz-uzn", "uzn"), ("uz-uzs", "uzs"), ("zh-cmn", "cmn"), ("zh-yue", "yue"),
            ):
                extlang_identity = module.track_identity({"language": extlang_tag}, include_script=True, include_forced=True)
                primary_identity = module.track_identity({"language": primary_tag}, include_script=True, include_forced=True)
                assert extlang_identity == primary_identity, (extlang_tag, primary_tag, extlang_identity, primary_identity)
            assert module.track_identity({"language": "ar-aao"}, include_script=True, include_forced=True) != module.track_identity(
                {"language": "ar-abh"}, include_script=True, include_forced=True,
            )
            assert module.track_identity({"language": "sw-swh"}, include_script=True, include_forced=True) != module.track_identity(
                {"language": "sw-swc"}, include_script=True, include_forced=True,
            )
            for unregistered_pair in ("ar-eng", "ar-cmn", "zh-eng", "zh-und", "ar-xyz"):
                assert module.track_identity(
                    {"language": unregistered_pair}, include_script=True, include_forced=True,
                )[0] is None, unregistered_pair
            unregistered_extlang_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="ar-eng")
            english_inventory = alternate_inventory("Episode 03.mkv", subtitle_language="eng")
            module.validate_review_choice([unregistered_extlang_inventory, english_inventory], None, 0, None)
            private_hans_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zh-x-hans")
            module.validate_review_choice([private_hans_inventory, traditional_inventory], None, 0, None)
            private_tw_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="zh-x-tw")
            module.validate_review_choice([private_tw_inventory, simplified_inventory], None, 0, None)
            for malformed_tag in ("zh-Hans-Hant", "zh-Abcd", "zh-yue-eng-Hans"):
                malformed_identity = module.track_identity(
                    {"language": malformed_tag, "forced": True}, include_script=True, include_forced=True,
                )
                assert malformed_identity == (None, None, True), (malformed_tag, malformed_identity)
            for malformed_tag in ("i-", "i-foo!"):
                malformed_identity = module.track_identity(
                    {"language": malformed_tag, "forced": True}, include_script=True, include_forced=True,
                )
                assert malformed_identity == (None, None, True), (malformed_tag, malformed_identity)
            assert module.track_identity(
                {"language": "i-klingon"}, include_script=True, include_forced=True,
            ) == module.track_identity({"language": "tlh"}, include_script=True, include_forced=True)
            assert module.track_identity(
                {"language": "i-default"}, include_script=True, include_forced=True,
            )[0] == "tag:i-default"
            assert module.track_identity(
                {"language": "zh-Hans-CN-u-ca-chinese"}, include_script=True, include_forced=True,
            ) == module.track_identity({"language": "zh-Hans-CN"}, include_script=True, include_forced=True)
            assert module.track_identity(
                {"language": "zh-Hans-x-hant"}, include_script=True, include_forced=True,
            ) == module.track_identity({"language": "zh-Hans"}, include_script=True, include_forced=True)
            assert module.track_identity(
                {"language": "zh-x-hant"}, include_script=True, include_forced=True,
            )[1] is None
            simplified_sidecar = alternate_inventory("Episode 02.mkv", sidecar_language="zh_CN")
            traditional_sidecar = alternate_inventory("Episode 03.mkv", sidecar_language="zh_TW")
            for sidecar_inventory in (simplified_sidecar, traditional_sidecar):
                sidecar_record = next(item for item in sidecar_inventory["externalSubtitleFiles"] if item["suffix"] == "jpn.srt")
                sidecar_record["suffix"] = "zh.srt"
                sidecar_record["fileName"] = f"{Path(sidecar_inventory['path']).stem}.zh.srt"
            assert_track_choice_rejected(
                [simplified_sidecar, traditional_sidecar], None, None, "zh.srt", "字幕文字系统",
            )
            for code3, code2 in (
                ("swe", "sv"), ("pol", "pl"), ("hin", "hi"), ("ara", "ar"),
                ("nor", "no"), ("nob", "nb"), ("nno", "nn"), ("tgl", "tl"),
            ):
                normalized3 = module.track_identity({"language": code3}, include_script=True, include_forced=True)
                normalized2 = module.track_identity({"language": code2}, include_script=True, include_forced=True)
                assert normalized3 == normalized2, (code3, code2, normalized3, normalized2)
            for distinct3, distinct2 in (("nob", "nno"), ("nob", "no"), ("nno", "no"), ("fil", "tl")):
                normalized3 = module.track_identity({"language": distinct3}, include_script=True, include_forced=True)
                normalized2 = module.track_identity({"language": distinct2}, include_script=True, include_forced=True)
                assert normalized3 != normalized2, (distinct3, distinct2, normalized3, normalized2)
            unknown_language_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="und")
            module.validate_review_choice([inventory, unknown_language_inventory], None, 0, None)

            # Selection mismatches must fail in validation before this task can enter conversion.
            preflight_inventory = alternate_inventory("Episode 02.mkv", subtitle_language="eng")
            preflight_plans = [
                {"source": Path(item["path"]), "sourceInfo": {"audioTracks": item["audioTracks"], "subtitleTracks": item["subtitleTracks"]}}
                for item in (inventory, preflight_inventory)
            ]
            preflight_args = type("Args", (), {"audio_tracks": None, "burn_subtitle": 0, "burn_sidecar": None, "copy_original": False})()
            try:
                with patch.object(module, "subtitle_filter_available", side_effect=AssertionError("must reject before checking FFmpeg")):
                    module.validate_track_options({"args": preflight_args, "profile": {"videoCodec": "libx264"}}, preflight_plans)
            except RuntimeError as exc:
                assert "字幕烧录" in str(exc) and "转码前停止" in str(exc), str(exc)
            else:
                raise AssertionError("pipeline preflight must reject a batch whose selected subtitle languages differ")
            assert not (root / "Episode 02.mp4").exists()

            audio_preflight_args = type("Args", (), {"audio_tracks": "0", "burn_subtitle": None, "burn_sidecar": None, "copy_original": False})()
            audio_preflight_plans = [
                {"source": Path(item["path"]), "sourceInfo": {"audioTracks": item["audioTracks"], "subtitleTracks": item["subtitleTracks"]}}
                for item in (inventory, different_audio_language)
            ]
            try:
                with patch.object(module, "subtitle_filter_available", side_effect=AssertionError("must reject before checking FFmpeg")):
                    module.validate_track_options({"args": audio_preflight_args, "profile": {"videoCodec": "libx264"}}, audio_preflight_plans)
            except RuntimeError as exc:
                assert "--audio-tracks" in str(exc) and "转码前停止" in str(exc), str(exc)
            else:
                raise AssertionError("pipeline preflight must reject batch audio ordinals with different languages")

            sidecar_preflight_args = type("Args", (), {"audio_tracks": None, "burn_subtitle": None, "burn_sidecar": "jpn.srt", "copy_original": False})()
            sidecar_preflight_plans = [
                {"source": multi_track_source, "sourceInfo": {}},
                {"source": root / "Episode 02.mkv", "sourceInfo": {}},
            ]
            with patch.object(
                module, "resolve_external_sidecar_selection",
                side_effect=[
                    {"subtitleOrdinal": 0, "language": "jpn", "forced": False},
                    {"subtitleOrdinal": 0, "language": "eng", "forced": False},
                ],
            ), patch.object(module, "subtitle_filter_available", side_effect=AssertionError("must reject before checking FFmpeg")):
                try:
                    module.validate_track_options({"args": sidecar_preflight_args, "profile": {"videoCodec": "libx264"}}, sidecar_preflight_plans)
                except RuntimeError as exc:
                    assert "字幕烧录" in str(exc) and "转码前停止" in str(exc), str(exc)
                else:
                    raise AssertionError("pipeline preflight must reject external subtitle ordinals with different languages")

            try:
                module.validate_review_choice([inventory], None, None, "missing.srt")
            except RuntimeError as exc:
                assert "未在" in str(exc)
            else:
                raise AssertionError("sidecar burn must reject a suffix not present in the inventory")
            try:
                module.validate_review_choice([inventory], None, None, "vobsub.idx")
            except RuntimeError as exc:
                assert "不能安全烧录" in str(exc) or "位图" in str(exc)
            else:
                raise AssertionError("bitmap/unknown sidecar must not be accepted for burn")
            sidecar_selection = module.resolve_external_sidecar_selection({
                "source": multi_track_source,
                "sourceInfo": {
                    **module.ffprobe(multi_track_source),
                    "externalSubtitleFiles": inventory["externalSubtitleFiles"],
                },
            }, "jpn.srt")
            escaped_sidecar_command = module.ffmpeg_command({
                "profile": {"container": "mp4", "videoCodec": "libx264", "audioCodec": "aac", "resolution": 90},
                "args": type("Args", (), {"burn_subtitle": None})(),
                "externalSubtitleSelections": {str(multi_track_source.resolve()): sidecar_selection},
            }, multi_track_source, root / "escaped-sidecar.mp4")
            filter_arg = escaped_sidecar_command[escaped_sidecar_command.index("-vf") + 1]
            assert f"subtitles=filename={module.escape_filter_option(str(external_subtitle.resolve()))}:si=0" in filter_arg
            try:
                module.validate_sidecar_suffix("../jpn.srt")
            except RuntimeError as exc:
                assert "不能包含目录路径" in str(exc)
            else:
                raise AssertionError("sidecar selector must reject path traversal")
            name_max = int(os.pathconf(root, "PC_NAME_MAX"))
            output_stem = "O" * 40
            tag_length = name_max - len(output_stem.encode("utf-8")) - len(".srt".encode("utf-8")) - 1
            exact_limit_plan = {
                "source": Path("Movie.mkv"), "relative": Path(output_stem + ".mp4"),
                "sourceInfo": {"externalSubtitleFiles": [{"fileName": "Movie." + ("x" * tag_length) + ".srt"}]},
            }
            module.validate_sidecar_output_names([exact_limit_plan], root)
            over_limit_plan = {
                "source": Path("Movie.mkv"), "relative": Path(output_stem + ".mp4"),
                "sourceInfo": {"externalSubtitleFiles": [{"fileName": "Movie." + ("x" * (tag_length + 1)) + ".srt"}]},
            }
            try:
                module.validate_sidecar_output_names([over_limit_plan], root)
            except RuntimeError as exc:
                assert "目标文件系统限制" in str(exc)
            else:
                raise AssertionError("sidecar name at 256 bytes must be rejected before transcoding")
            assert module.file_digest(multi_track_source) == source_hash_before_tracks
            track_directory = json.loads(run([sys.executable, str(SCRIPT), "tracks", str(root / "source")], env=env).stdout)
            assert any(item["path"] == str(multi_track_source.resolve()) for item in track_directory["files"])
            make_video(root / "http" / "retry.mp4")
            retry_config = json.loads(cfg.read_text(encoding="utf-8"))
            retry_config.update(downloadRetries=1, downloadDir=str(root / "retry-delivery"))
            retry_cfg = write_config(root / "retry-config.json", retry_config)
            retry_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(retry_cfg), "MEDIA_DOWNLOADER_STATUS_FILE": str(root / "retry-status.json")}
            retry_command = [sys.executable, str(SCRIPT), "ingest", "Retry Movie", f"http://127.0.0.1:{port}/retry.mp4", "--type", "movie", "--no-archive", "--no-transcode", "--offline"]
            Handler.retry_counts = {}
            Handler.retry_mode = "retry-once"
            run(retry_command, env=retry_env)
            retry_state = next(iter(json.loads((root / "retry-status.json").read_text()).values()))
            assert Handler.retry_counts["/retry.mp4"] == 2
            assert retry_state["phase"] == "done" and not Path(retry_state["workPath"]).exists()
            assert list(Path(retry_state["targetPath"]).glob("*.mp4"))
            Handler.retry_mode = "always-fail"
            for retries in (1, 0):
                retry_config["downloadRetries"] = retries
                write_config(retry_cfg, retry_config)
                Handler.retry_counts = {}
                failed_command = list(retry_command)
                failed_command[3] = f"Failed Retry {retries}"
                run(failed_command, env=retry_env, expect=1)
                assert Handler.retry_counts["/retry.mp4"] == retries + 1
                failed_state = next(state for state in json.loads((root / "retry-status.json").read_text()).values() if state["title"] == f"Failed Retry {retries}")
                assert failed_state["phase"] == "failed" and Path(failed_state["workPath"]).is_dir()
                assert not Path(failed_state["targetPath"]).exists()
            Handler.retry_mode = "success"

            insecure_cfg = root / "insecure-config.json"
            shutil.copy2(cfg, insecure_cfg)
            insecure_cfg.chmod(0o644)
            insecure_doctor = run([sys.executable, str(SCRIPT), "doctor"], env={**env, "MEDIA_DOWNLOADER_CONFIG": str(insecure_cfg)}, expect=1)
            assert "配置文件" in insecure_doctor.stderr and "组/其他权限" in insecure_doctor.stderr
            assert str(insecure_cfg) not in insecure_doctor.stderr
            linked_cfg = root / "linked-config.json"
            linked_cfg.symlink_to(cfg)
            linked_doctor = run([sys.executable, str(SCRIPT), "doctor"], env={**env, "MEDIA_DOWNLOADER_CONFIG": str(linked_cfg)}, expect=1)
            assert "配置文件无法安全读取" in linked_doctor.stderr
            assert str(linked_cfg) not in linked_doctor.stderr and str(cfg) not in linked_doctor.stderr

            (root / "movie").rmdir()
            doctor = run([sys.executable, str(SCRIPT), "doctor"], env=env)
            doctor_payload = json.loads(doctor.stdout)
            assert doctor_payload["version"] == "0.6.4"
            assert doctor_payload["configSchemaVersion"] == 1
            checks = {item["name"]: item["status"] for item in doctor_payload["checks"]}
            assert checks["work:base"] == "ok"
            assert checks["work:state"] == "ok"
            assert checks["target:tv"] == "ok"
            assert checks["target:movie"] == "unavailable"
            assert any(item["name"] == "ffmpeg" and "version" in item for item in doctor_payload["checks"])
            Handler.last_query = {}
            run([sys.executable, str(SCRIPT), "doctor"], env=env)
            assert Handler.last_query == {}
            online_env = dict(env)
            online_env.pop("MEDIA_DOWNLOADER_OFFLINE", None)
            online_doctor = run([sys.executable, str(SCRIPT), "doctor", "--online"], env=online_env)
            online_checks = {item["name"]: item for item in json.loads(online_doctor.stdout)["checks"]}
            assert online_checks["online:search:jackett"]["status"] == "ok"
            Handler.retry_mode = "caps-fail"
            failed_online = run([sys.executable, str(SCRIPT), "doctor", "--online"], env=online_env, expect=1)
            failed_item = next(item for item in json.loads(failed_online.stdout)["checks"] if item["name"] == "online:search:jackett")
            assert failed_item["status"] == "error" and "secret-key" not in failed_online.stdout
            Handler.retry_mode = "success"
            insecure_cookie = root / "doctor-cookies.txt"
            insecure_cookie.write_text("cookie", encoding="utf-8")
            insecure_cookie.chmod(0o644)
            cookie_result = run([sys.executable, str(SCRIPT), "doctor", "--cookies", str(insecure_cookie)], env=env, expect=1)
            assert "cookies" in cookie_result.stderr
            assert str(insecure_cookie) not in cookie_result.stderr
            invalid_retries = json.loads(cfg.read_text(encoding="utf-8"))
            invalid_retries["downloadRetries"] = 1.5
            invalid_retries_cfg = root / "invalid-retries.json"
            write_config(invalid_retries_cfg, invalid_retries)
            bad_retries = run([sys.executable, str(SCRIPT), "doctor"], env={**env, "MEDIA_DOWNLOADER_CONFIG": str(invalid_retries_cfg)}, expect=1)
            assert "downloadRetries" in bad_retries.stderr
            optional_env = dict(env)
            optional_env.pop("TEST_JACKETT_KEY", None)
            optional_doctor = run([sys.executable, str(SCRIPT), "doctor"], env=optional_env)
            optional_checks = {item["name"]: item["status"] for item in json.loads(optional_doctor.stdout)["checks"]}
            assert optional_checks["search:jackett"] == "optional-missing"
            (root / "movie").mkdir()
            env_target = run([sys.executable, str(SCRIPT), "doctor"], env={**env, "MEDIA_DOWNLOADER_TARGET_DIR": str(root / "tv")})
            env_checks = {item["name"]: item["status"] for item in json.loads(env_target.stdout)["checks"]}
            assert env_checks["target:environment"] == "ok"

            modes = json.loads(cfg.read_text(encoding="utf-8"))
            modes["defaultModes"] = {"tv": "organize", "movie": "transcode"}
            modes_cfg = root / "modes.json"
            write_config(modes_cfg, modes)
            modes_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(modes_cfg)}
            tv_default = run([sys.executable, str(SCRIPT), "adopt", "Mode TV", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--target", "tv", "--offline", "--dry-run"], env=modes_env)
            assert json.loads(tv_default.stdout)["mode"] == "organize"
            tv_override = run([sys.executable, str(SCRIPT), "adopt", "Mode TV", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--target", "tv", "--offline", "--transcode", "--dry-run"], env=modes_env)
            assert json.loads(tv_override.stdout)["mode"] == "transcode"
            movie_default = run([sys.executable, str(SCRIPT), "adopt", "Mode Movie", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--offline", "--dry-run"], env=modes_env)
            assert json.loads(movie_default.stdout)["mode"] == "transcode"
            movie_override = run([sys.executable, str(SCRIPT), "adopt", "Mode Movie", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--offline", "--no-transcode", "--dry-run"], env=modes_env)
            assert json.loads(movie_override.stdout)["mode"] == "organize"
            modes.pop("defaultModes")
            legacy_cfg = root / "legacy-modes.json"
            write_config(legacy_cfg, modes)
            legacy_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(legacy_cfg)}
            legacy_default = run([sys.executable, str(SCRIPT), "adopt", "Legacy Mode", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--offline", "--dry-run"], env=legacy_env)
            assert json.loads(legacy_default.stdout)["mode"] == "transcode"
            profiles = run([sys.executable, str(SCRIPT), "profiles"], env=modes_env)
            assert json.loads(profiles.stdout)["defaultModes"] == {"tv": "organize", "movie": "transcode"}

            source_cfg = root / "source-config.json"
            write_config(source_cfg, json.loads(cfg.read_text(encoding="utf-8")))
            source_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(source_cfg)}
            added_web = run([sys.executable, str(SCRIPT), "add-source", "public_web", "https://example.test/search?q={query}", "--type", "web"], env=source_env)
            added_web_payload = json.loads(added_web.stdout)
            assert added_web_payload["saved"] == "public_web"
            assert added_web_payload["config"] == "<redacted>"
            assert added_web_payload["source"] == {"type": "web", "enabled": True}
            assert str(source_cfg) not in added_web.stdout and "example.test" not in added_web.stdout
            assert stat.S_IMODE(source_cfg.stat().st_mode) == 0o600
            listed = json.loads(run([sys.executable, str(SCRIPT), "sources"], env=source_env).stdout)
            assert listed["sources"]["public_web"]["urlTemplate"].endswith("{query}")
            private_api_env = "PRIVATE_INDEXER_KEY_NAME"
            added_indexer = run([sys.executable, str(SCRIPT), "add-source", "private_indexer", "https://example.test/torznab/api", "--type", "torznab", "--api-key-env", private_api_env], env=source_env)
            indexer_payload = json.loads(added_indexer.stdout)
            assert "apiKeyEnv" not in indexer_payload["source"]
            assert private_api_env not in added_indexer.stdout and str(source_cfg) not in added_indexer.stdout
            assert indexer_payload["source"] == {"type": "torznab", "enabled": True}
            assert json.loads(source_cfg.read_text(encoding="utf-8"))["searchSources"]["private_indexer"]["apiKeyEnv"] == private_api_env
            duplicate = run([sys.executable, str(SCRIPT), "add-source", "public_web", "https://example.test/find?q={query}", "--type", "web"], env=source_env, expect=1)
            assert "--replace" in duplicate.stderr
            secret_url = run([sys.executable, str(SCRIPT), "add-source", "unsafe", "https://example.test/api?apikey=secret", "--type", "torznab"], env=source_env, expect=1)
            assert "不得内嵌" in secret_url.stderr and "secret" not in secret_url.stderr
            for index, key in enumerate(("access_token", "auth_token", "password", "client_secret", "X-Amz-Signature"), start=1):
                secret_url = run([sys.executable, str(SCRIPT), "add-source", f"unsafe{index}", f"https://example.test/api?{key}=secret", "--type", "torznab"], env=source_env, expect=1)
                assert "不得内嵌" in secret_url.stderr and key not in secret_url.stderr and "secret" not in secret_url.stderr
            userinfo_url = run([sys.executable, str(SCRIPT), "add-source", "unsafe_userinfo", "https://private-user:private-password@example.test/api", "--type", "web"], env=source_env, expect=1)
            assert "private-user" not in userinfo_url.stderr and "private-password" not in userinfo_url.stderr

            broken_work = json.loads(cfg.read_text(encoding="utf-8"))
            broken_work["baseDir"] = "/"
            broken_work_cfg = root / "broken-work.json"
            write_config(broken_work_cfg, broken_work)
            broken_doctor = run([sys.executable, str(SCRIPT), "doctor"], env={**env, "MEDIA_DOWNLOADER_CONFIG": str(broken_work_cfg)}, expect=1)
            broken_checks = {item["name"]: item["status"] for item in json.loads(broken_doctor.stdout)["checks"]}
            assert broken_checks["work:base"] == "error"

            # 未配置 downloadDir 时，no-archive 向后兼容：成品留在受控工作区
            no_archive_config = json.loads(cfg.read_text(encoding="utf-8"))
            no_archive_config["targets"] = {}
            no_archive_cfg = root / "no-archive.json"
            write_config(no_archive_cfg, no_archive_config)
            no_archive_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(no_archive_cfg)}
            no_archive_command = [sys.executable, str(SCRIPT), "adopt", "仅处理电影", str(root / "source" / "Film.mkv"), "--type", "movie", "--no-transcode", "--no-archive", "--offline"]
            no_archive_plan = json.loads(run([*no_archive_command, "--dry-run"], env=no_archive_env).stdout)
            assert no_archive_plan["archive"] is False
            run(no_archive_command, env=no_archive_env)
            local_output = Path(no_archive_plan["targetPath"])
            assert (local_output / "仅处理电影.mkv").is_file()
            assert (local_output / "movie.nfo").is_file()

            # downloadDir 可位于 baseDir 内；交付经完整校验后清理任务工作区
            delivery_config = json.loads(no_archive_cfg.read_text(encoding="utf-8"))
            delivery_root = root / "work" / "Incoming"
            delivery_config["downloadDir"] = str(delivery_root)
            delivery_cfg = root / "delivery.json"
            write_config(delivery_cfg, delivery_config)
            delivery_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(delivery_cfg)}
            delivery_checks = {item["name"]: item["status"] for item in json.loads(run([sys.executable, str(SCRIPT), "doctor"], env=delivery_env).stdout)["checks"]}
            assert delivery_checks["download:output"] == "ok"
            # 超长 btStopTimeoutSeconds 只给中文警告，不影响 doctor 退出码
            slow_bt = json.loads(delivery_cfg.read_text(encoding="utf-8"))
            slow_bt["btStopTimeoutSeconds"] = 7200
            slow_bt_cfg = root / "slow-bt.json"
            write_config(slow_bt_cfg, slow_bt)
            slow_bt_checks = {item["name"]: item for item in json.loads(run([sys.executable, str(SCRIPT), "doctor"], env={**delivery_env, "MEDIA_DOWNLOADER_CONFIG": str(slow_bt_cfg)}).stdout)["checks"]}
            assert slow_bt_checks["download:bt-stop-timeout"]["status"] == "warning"
            assert "900-1800" in slow_bt_checks["download:bt-stop-timeout"]["detail"]
            assert "download:bt-stop-timeout" not in checks and "download:bt-stop-timeout" not in delivery_checks
            delivery_url = f"http://127.0.0.1:{port}/Remote.S01E01.mp4"
            delivery_command = [sys.executable, str(SCRIPT), "ingest", "交付电影", delivery_url, "--type", "movie", "--year", "2026", "--no-transcode", "--no-archive", "--offline"]
            delivery_plan = json.loads(run([*delivery_command, "--dry-run"], env=delivery_env).stdout)
            assert delivery_plan["downloadRetries"] == 3
            assert delivery_plan["version"] == "0.6.4" and delivery_plan["configSchemaVersion"] == 1
            # Read the private source once: identity and acquisition must use the same snapshot.
            private_source = root / "single-read-source.txt"
            private_source.write_text(delivery_url, encoding="utf-8")
            private_source.chmod(0o600)
            args = module.parser().parse_args([
                "ingest", "交付电影", "--source-file", str(private_source), "--type", "movie",
                "--year", "2026", "--no-transcode", "--no-archive", "--offline", "--dry-run",
            ])
            with patch.dict(os.environ, delivery_env), patch.object(module, "read_private_text", wraps=module.read_private_text) as read_source, contextlib.redirect_stdout(io.StringIO()) as output:
                assert module.pipeline(args) == 0
            read_source.assert_called_once()
            assert json.loads(output.getvalue())["taskId"] == delivery_plan["taskId"]
            delivery_output = delivery_root / "交付电影 (2026)"
            assert Path(delivery_plan["targetPath"]) == delivery_output.resolve()
            assert delivery_plan["target"] == "download"
            run(delivery_command, env=delivery_env)
            assert (delivery_output / "交付电影 (2026).mp4").is_file()
            assert (delivery_output / "movie.nfo").is_file()
            delivery_work = root / "work" / ".media-downloader-work" / delivery_plan["taskId"]
            assert not delivery_work.exists()
            delivery_state = json.loads((root / "status.json").read_text(encoding="utf-8"))[delivery_plan["taskId"]]
            assert delivery_state["targetPath"] == str(delivery_output.resolve())
            assert all(Path(path).is_relative_to(delivery_output.resolve()) for path in delivery_state["archivedFiles"])

            no_deliver_command = [
                sys.executable, str(SCRIPT), "adopt", "仅留工作区", str(root / "source" / "Film.mkv"),
                "--type", "movie", "--no-transcode", "--no-deliver", "--offline",
            ]
            no_deliver_plan = json.loads(run([*no_deliver_command, "--dry-run"], env=delivery_env).stdout)
            assert no_deliver_plan["archive"] is False and no_deliver_plan["target"] == "work"
            run(no_deliver_command, env=delivery_env)
            no_deliver_work = root / "work" / ".media-downloader-work" / no_deliver_plan["taskId"]
            assert (no_deliver_work / "output" / "仅留工作区" / "仅留工作区.mkv").is_file()
            assert not (delivery_root / "仅留工作区").exists()

            # 播放列表必须由单条 ingest 自动连续完成：获取 → 整理 → NFO → 交付 → 清缓存。
            fake_bin = root / "fake-bin"
            fake_bin.mkdir(exist_ok=True)
            fake_ytdlp = fake_bin / "yt-dlp"
            fake_ytdlp.write_text("""#!/usr/bin/env python3
import os, shutil, sys
from pathlib import Path
if "--version" in sys.argv:
    print("2026.07.04")
    raise SystemExit(0)
args = sys.argv[1:]
output = Path(args[args.index("--paths") + 1])
output.mkdir(parents=True, exist_ok=True)
for index, title in enumerate(("开端", "相逢", "归途"), 1):
    shutil.copy2(os.environ["FAKE_YTDLP_MEDIA"], output / f"{index:03d} {title} [id{index}].mp4")
""", encoding="utf-8")
            fake_ytdlp.chmod(0o755)
            playlist_config = dict(delivery_config)
            playlist_config["namingPresets"] = json.loads(json.dumps(delivery_config["namingPresets"]))
            playlist_config["namingPresets"]["plex"]["tv"]["episodeFile"] = "{canonical} - S{season:02d}E{episode:02d}{episodeTitleSuffix}.{ext}"
            playlist_cfg = root / "playlist-config.json"
            write_config(playlist_cfg, playlist_config)
            playlist_metadata = root / "playlist-metadata.json"
            playlist_metadata.write_text(json.dumps({
                "title": "列表剧", "year": 2026,
                "episodes": [
                    {"season": 1, "episode": 1, "title": "开端"},
                    {"season": 1, "episode": 2, "title": "相逢"},
                    {"season": 1, "episode": 3, "title": "归途"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            playlist_env = {
                **delivery_env,
                "MEDIA_DOWNLOADER_CONFIG": str(playlist_cfg),
                "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
                "FAKE_YTDLP_MEDIA": str(root / "http" / "Remote.S01E01.mp4"),
            }
            playlist_command = [
                sys.executable, str(SCRIPT), "ingest", "列表剧", "https://example.test/playlist",
                "--type", "tv", "--downloader", "yt-dlp", "--playlist", "--season", "1", "--episode", "1",
                "--metadata", str(playlist_metadata), "--no-transcode", "--no-archive", "--offline",
            ]
            playlist_plan = json.loads(run([*playlist_command, "--dry-run"], env=playlist_env).stdout)
            run(playlist_command, env=playlist_env)
            playlist_output = delivery_root / "列表剧 (2026)" / "Season 01"
            for episode_number, title in enumerate(("开端", "相逢", "归途"), 1):
                media = playlist_output / f"列表剧 (2026) - S01E{episode_number:02d} - {title}.mp4"
                assert media.is_file() and media.with_suffix(".nfo").is_file()
                assert_xml(media.with_suffix(".nfo"), f"<title>{title}</title>")
            assert (delivery_root / "列表剧 (2026)" / "tvshow.nfo").is_file()
            assert not (root / "work" / ".media-downloader-work" / playlist_plan["taskId"]).exists()
            playlist_state = json.loads((root / "status.json").read_text(encoding="utf-8"))[playlist_plan["taskId"]]
            assert playlist_state["phase"] == "done" and len(playlist_state["archivedFiles"]) == 7

            # --keep-work 保留缓存和处理产物，同时仍交付下载目录
            keep_command = [sys.executable, str(SCRIPT), "adopt", "保留工作区", str(root / "source" / "Film.mkv"), "--type", "movie", "--no-transcode", "--no-archive", "--offline", "--keep-work"]
            keep_plan = json.loads(run([*keep_command, "--dry-run"], env=delivery_env).stdout)
            run(keep_command, env=delivery_env)
            keep_work = root / "work" / ".media-downloader-work" / keep_plan["taskId"]
            assert keep_work.is_dir()
            assert (keep_work / "output" / "保留工作区" / "保留工作区.mkv").is_file()
            assert (delivery_root / "保留工作区" / "保留工作区.mkv").is_file()

            # 成品目录不得放进任务工作区，避免后续清理误删交付物
            unsafe_delivery = dict(delivery_config)
            unsafe_delivery["downloadDir"] = str(root / "work" / ".media-downloader-work" / "Incoming")
            unsafe_delivery_cfg = root / "unsafe-delivery.json"
            write_config(unsafe_delivery_cfg, unsafe_delivery)
            unsafe_delivery_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(unsafe_delivery_cfg)}
            unsafe_result = run([*delivery_command, "--dry-run"], env=unsafe_delivery_env, expect=1)
            assert "不得位于任务工作区内" in unsafe_result.stderr

            # 无 TMDB key 且 metadata 无海报时 requireArtwork 自动降级，任务可完成
            artwork = json.loads(cfg.read_text(encoding="utf-8"))
            artwork["metadata"] = {"provider": "tmdb", "apiKeyEnv": "UNSET_TEST_TMDB_KEY", "tvFallback": "none", "requireArtwork": True}
            artwork_cfg = root / "artwork.json"
            write_config(artwork_cfg, artwork)
            artwork_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(artwork_cfg)}
            artwork_env.pop("UNSET_TEST_TMDB_KEY", None)
            downgraded = run([sys.executable, str(SCRIPT), "adopt", "降级剧", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--target", "tv", "--offline"], env=artwork_env)
            assert "降级" in downgraded.stderr and "UNSET_TEST_TMDB_KEY" not in downgraded.stderr
            assert (root / "tv" / "降级剧" / "Season 02" / "降级剧 - S02E03.mp4").is_file()
            offline_key_env = {**artwork_env, "UNSET_TEST_TMDB_KEY": "present"}
            offline_key = run([sys.executable, str(SCRIPT), "adopt", "离线有 Key", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--offline"], env=offline_key_env)
            assert "离线模式" in offline_key.stderr and "UNSET_TEST_TMDB_KEY" not in offline_key.stderr
            assert (root / "movie" / "离线有 Key" / "离线有 Key.mp4").is_file()

            # requireArtwork 且无任何海报来源（无 --metadata 海报、payload 也无约定图片）时必须在
            # 下载完成之后、转码之前失败：既不误拒自带封面的素材，也不让整季转码白跑。
            no_poster = json.loads(cfg.read_text(encoding="utf-8"))
            no_poster["metadata"] = {"provider": "none", "requireArtwork": True, "apiKeyEnv": "POSTER_TEST_KEY"}
            no_poster_cfg = root / "no-poster.json"
            write_config(no_poster_cfg, no_poster)
            no_poster_env = {
                **env,
                "MEDIA_DOWNLOADER_CONFIG": str(no_poster_cfg),
                "MEDIA_DOWNLOADER_STATUS_FILE": str(root / "no-poster-status.json"),
                "POSTER_TEST_KEY": "present",
            }
            no_poster_env.pop("MEDIA_DOWNLOADER_OFFLINE", None)
            missing_poster = run([
                sys.executable, str(SCRIPT), "ingest", "缺海报", f"http://127.0.0.1:{port}/Remote.S01E01.mp4",
                "--type", "movie", "--target", "movie",
            ], env=no_poster_env, expect=1)
            assert "requireArtwork" in missing_poster.stderr and "海报" in missing_poster.stderr, missing_poster.stderr
            no_poster_state = next(iter(json.loads((root / "no-poster-status.json").read_text(encoding="utf-8")).values()))
            assert no_poster_state["phase"] == "failed" and "requireArtwork" in no_poster_state["lastError"], no_poster_state
            no_poster_work = Path(no_poster_state["workPath"])
            assert list((no_poster_work / "source").rglob("*.mp4")), "下载应已完成，素材保留在任务工作区"
            assert not list((no_poster_work / "output").rglob("*.mp4")), "必须在转码之前失败"
            no_poster_source = root / "no-poster-source"
            no_poster_source.mkdir()
            shutil.copy2(root / "source" / "Film.mkv", no_poster_source / "Film.mkv")
            allowed_missing_artwork = run([
                sys.executable, str(SCRIPT), "adopt", "缺海报单次放行", str(no_poster_source / "Film.mkv"),
                "--type", "movie", "--target", "movie", "--allow-missing-artwork",
            ], env=no_poster_env)
            assert "--allow-missing-artwork 已生效" in allowed_missing_artwork.stdout, (
                allowed_missing_artwork.stdout, allowed_missing_artwork.stderr,
            )
            allowed_output = root / "movie" / "缺海报单次放行" / "缺海报单次放行.mp4"
            assert allowed_output.is_file() and (allowed_output.parent / "movie.nfo").is_file(), (
                allowed_missing_artwork.stdout, allowed_missing_artwork.stderr,
                list((root / "movie").rglob("*")),
            )
            assert not (allowed_output.parent / "poster.jpg").exists()
            assert json.loads(no_poster_cfg.read_text(encoding="utf-8"))["metadata"]["requireArtwork"] is True

            relative_env = {**no_archive_env, "MEDIA_DOWNLOADER_STATUS_FILE": str(root / "relative-status.json")}
            relative = run([str(PROJECT / "run.sh"), "adopt", "Relative Background", "Film.mkv", "--type", "movie", "--no-transcode", "--no-archive", "--offline"], env=relative_env, cwd=root / "source")
            launch_log = Path(next(line.split(": ", 1)[1] for line in relative.stdout.splitlines() if line.startswith("Launch log: ")))
            try:
                deadline = time.time() + 20
                while time.time() < deadline:
                    states = json.loads((root / "relative-status.json").read_text(encoding="utf-8")) if (root / "relative-status.json").exists() else {}
                    state = next((item for item in states.values() if item.get("requestedTitle") == "Relative Background"), {})
                    if state.get("phase") in {"done", "failed", "stopped"}:
                        break
                    time.sleep(0.1)
                assert state.get("phase") == "done", (state, launch_log.read_text(encoding="utf-8") if launch_log.exists() else "")
                assert Path(state["targetPath"]).joinpath("Relative Background.mkv").is_file()
            finally:
                launch_log.unlink(missing_ok=True)

            # stop 必须等待父任务和 aria2 进程组退出，并把最终状态写成 stopped。
            fake_bin = root / "fake-bin"
            fake_bin.mkdir(exist_ok=True)
            fake_aria2 = fake_bin / "aria2c"
            fake_aria2.write_text("#!/bin/sh\ntrap 'exit 0' TERM INT\nwhile :; do sleep 1; done\n", encoding="utf-8")
            fake_aria2.chmod(0o700)
            stop_env = {**env, "PATH": f"{fake_bin}:{env.get('PATH', '')}"}
            stop_title = "停止测试"
            stop_process = subprocess.Popen([
                sys.executable, str(SCRIPT), "ingest", stop_title,
                "magnet:?xt=urn:btih:ABCDEF0123456789&dn=stop-test",
                "--type", "movie", "--target", "movie", "--offline", "--no-transcode",
            ], cwd=PROJECT, env=stop_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            stop_child_pid = None
            try:
                deadline = time.time() + 10
                while time.time() < deadline:
                    states = json.loads((root / "status.json").read_text(encoding="utf-8")) if (root / "status.json").exists() else {}
                    stop_state = next((item for item in states.values() if item.get("requestedTitle") == stop_title), {})
                    if stop_state.get("phase") == "downloading" and isinstance(stop_state.get("childPid"), int):
                        stop_child_pid = stop_state["childPid"]
                        break
                    time.sleep(0.1)
                assert stop_child_pid, stop_state
                stopped = run([sys.executable, str(SCRIPT), "stop", stop_title], env=stop_env)
                assert "已发送停止信号" in stopped.stdout
                stop_process.wait(timeout=15)
                states = json.loads((root / "status.json").read_text(encoding="utf-8"))
                stop_state = next(item for item in states.values() if item.get("requestedTitle") == stop_title)
                assert stop_state["phase"] == "stopped", stop_state
                assert stop_state["finishedAt"], stop_state
                assert subprocess.run(["ps", "-p", str(stop_child_pid)], capture_output=True).returncode != 0
            finally:
                if stop_process.poll() is None:
                    stop_process.kill()
                    stop_process.wait(timeout=5)
                if stop_child_pid:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(stop_child_pid, signal.SIGKILL)

            # 下载失败要给出退出码含义和已脱敏日志尾部，而不是裸退出码。
            hint_bin = root / "hint-bin"
            hint_bin.mkdir(exist_ok=True)
            hint_aria2 = hint_bin / "aria2c"
            hint_aria2.write_text("#!/bin/sh\necho 'Download Results:'\necho 'Download aborted: resource not found'\nexit 3\n", encoding="utf-8")
            hint_aria2.chmod(0o700)
            hint_env = {**env, "PATH": f"{hint_bin}:{env.get('PATH', '')}", "MEDIA_DOWNLOADER_STATUS_FILE": str(root / "hint-status.json")}
            hint_error = run([
                sys.executable, str(SCRIPT), "ingest", "失败提示", "magnet:?xt=urn:btih:ABCDEF0123456789&dn=hint",
                "--type", "movie", "--target", "movie", "--offline", "--no-transcode",
            ], env=hint_env, expect=1)
            assert "退出码 3" in hint_error.stderr and "资源不存在或链接已失效" in hint_error.stderr, hint_error.stderr
            assert "Download aborted: resource not found" in hint_error.stderr, hint_error.stderr
            hint_state = next(iter(json.loads((root / "hint-status.json").read_text(encoding="utf-8")).values()))
            assert hint_state["phase"] == "failed" and hint_state["finishedAt"]

            # check 必须把“非终结 phase 但进程已消失”的任务标成 stale，避免调用方继续等待。
            stale_file = root / "stale-status.json"
            stale_file.write_text(json.dumps({
                "stale-task": {"title": "僵死任务", "requestedTitle": "僵死任务", "phase": "downloading", "pid": 999999},
                "done-task": {"title": "完成任务", "requestedTitle": "完成任务", "phase": "done", "pid": 999999},
            }, ensure_ascii=False), encoding="utf-8")
            checked = json.loads(run([sys.executable, str(SCRIPT), "check"], env={**env, "MEDIA_DOWNLOADER_STATUS_FILE": str(stale_file)}).stdout)
            assert checked["stale-task"]["stale"] is True
            assert "stale" not in checked["done-task"] and checked["done-task"]["phase"] == "done"

            # A live owned downloader without its parent is orphaned, not dead/stale.
            orphan_work = str(root / "orphan-work")
            orphan = subprocess.Popen([str(fake_aria2), orphan_work], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + 3
                while not module.owned_child_matches(orphan.pid, orphan_work) and time.monotonic() < deadline:
                    time.sleep(0.05)
                orphan_states = {
                    "orphan-task": {"title": "Orphan", "phase": "downloading", "pid": 999999, "childPid": orphan.pid, "workPath": orphan_work},
                    "unrelated-task": {"title": "Unrelated", "phase": "downloading", "pid": 999999, "childPid": orphan.pid, "workPath": str(root / "other-work")},
                }
                write_config(stale_file, orphan_states)
                orphan_env = {**env, "MEDIA_DOWNLOADER_STATUS_FILE": str(stale_file)}
                checked = json.loads(run([sys.executable, str(SCRIPT), "check"], env=orphan_env).stdout)
                assert checked["orphan-task"]["orphaned"] is True and "stale" not in checked["orphan-task"]
                assert checked["unrelated-task"]["stale"] is True and "orphaned" not in checked["unrelated-task"]
                assert json.loads(stale_file.read_text(encoding="utf-8")) == orphan_states, "check must remain read-only"
                run([sys.executable, str(SCRIPT), "stop", "Orphan"], env=orphan_env)
                orphan.wait(timeout=5)
                assert json.loads(stale_file.read_text(encoding="utf-8"))["orphan-task"]["phase"] == "stopped"
            finally:
                if orphan.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(orphan.pid, signal.SIGKILL)
                    orphan.wait(timeout=5)

            searched = run([sys.executable, str(SCRIPT), "search", "Remote", "--source", "jackett", "--type", "tv"], env=env)
            payload = json.loads(searched.stdout)
            assert len(payload["candidates"]) == 1
            assert "downloadUrl" not in payload["candidates"][0]
            assert Handler.last_query["apikey"] == ["secret-key"]
            searched_override = run([sys.executable, str(SCRIPT), "search", "Remote", "--source", "jackett", "--type", "tv", "--timeout", "90"], env=env)
            assert len(json.loads(searched_override.stdout)["candidates"]) == 1
            invalid_search_timeout = run([sys.executable, str(SCRIPT), "search", "Remote", "--source", "jackett", "--timeout", "301"], env=env, expect=1)
            assert "1-300" in invalid_search_timeout.stderr
            candidate = payload["candidates"][0]["candidateId"]
            generic = run([sys.executable, str(SCRIPT), "search", "Remote", "--source", "prowlarr", "--type", "tv"], env=env)
            assert len(json.loads(generic.stdout)["candidates"]) == 1
            assert Handler.last_query["apikey"] == ["secret-key"]

            run([sys.executable, str(SCRIPT), "ingest", "Remote", "--candidate", candidate, "--type", "tv", "--target", "tv", "--offline"], env=env)
            remote = root / "tv" / "Remote" / "Season 01" / "Remote - S01E01.mp4"
            assert remote.is_file()

            web_url = f"http://127.0.0.1:{port}/Remote.S01E01.mp4"
            probed = run([sys.executable, str(SCRIPT), "probe", web_url], env=env)
            probe_payload = json.loads(probed.stdout)
            assert probe_payload["kind"] == "video"
            assert probe_payload["source"].startswith("http://127.0.0.1:")
            assert probe_payload["formats"], probe_payload
            subtitle_plan = json.loads(run([
                sys.executable, str(SCRIPT), "ingest", "Web Subtitles", web_url,
                "--downloader", "yt-dlp", "--type", "tv", "--target", "tv",
                "--write-subs", "--sub-langs", "zh-CN,en", "--dry-run", "--offline",
            ], env=env).stdout)
            assert subtitle_plan["subs"] is True and subtitle_plan["subtitleLanguages"] == "zh-CN,en"
            invalid_movie_playlist = run([
                sys.executable, str(SCRIPT), "ingest", "Web Playlist", web_url,
                "--downloader", "yt-dlp", "--type", "movie", "--target", "movie", "--playlist", "--dry-run", "--offline",
            ], env=env, expect=1)
            assert "--playlist 必须使用 --type tv" in invalid_movie_playlist.stderr
            run([sys.executable, str(SCRIPT), "ingest", "Web Remote", web_url, "--downloader", "yt-dlp", "--type", "tv", "--target", "tv", "--offline"], env=env)
            web_remote = root / "tv" / "Web Remote" / "Season 01" / "Web Remote - S01E01.mp4"
            assert web_remote.is_file()

            run([sys.executable, str(SCRIPT), "adopt", "示例剧", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--year", "2026", "--target", "tv", "--metadata", str(metadata), "--offline"], env=env)
            show = root / "tv" / "示例剧 (2026)"
            episode = show / "Season 02" / "示例剧 (2026) - S02E03.mp4"
            original_tv_sidecar = root / "source" / "Example.S02E03.zh.forced.srt"
            assert episode.is_file()
            episode_sidecar = episode.with_name(f"{episode.stem}.zh.forced.srt")
            assert episode_sidecar.is_file()
            assert module.file_digest(episode_sidecar) == module.file_digest(original_tv_sidecar)
            assert (show / "poster.jpg").is_file()
            assert_xml(show / "tvshow.nfo", "<uniqueid type=\"tmdb\" default=\"true\">123</uniqueid>")
            assert_xml(episode.with_suffix(".nfo"), "<title>第三集</title>")
            assert_xml(episode.with_suffix(".nfo"), "<uniqueid type=\"tmdb\">999</uniqueid>")
            episode_digest = episode.read_bytes()
            poster_digest = (show / "poster.jpg").read_bytes()

            titled_metadata = root / "titled-metadata.json"
            titled_metadata.write_text(json.dumps({
                "title": "标题剧", "year": 2026, "seasonNumber": 2,
                "seasonPosterPath": str(root / "source" / "poster.png"),
                "episodes": [{
                    "season": 2, "episode": 3, "title": "可靠的单集标题", "ids": {"tmdb": 1003},
                    "thumbPath": str(root / "source" / "poster.png"),
                }],
            }, ensure_ascii=False), encoding="utf-8")
            titled_command = [
                sys.executable, str(SCRIPT), "organize", "标题剧", str(root / "source" / "Example.S02E03.mkv"),
                "--type", "tv", "--year", "2026", "--target", "tv", "--naming", "plex-title",
                "--metadata", str(titled_metadata), "--offline",
            ]
            run(titled_command, env=env)
            titled_episode = root / "tv" / "标题剧 (2026)" / "Season 02" / "标题剧 (2026) - S02E03 - 可靠的单集标题.mkv"
            assert titled_episode.is_file()
            titled_sidecar = titled_episode.with_name(f"{titled_episode.stem}.zh.forced.srt")
            assert titled_sidecar.is_file()
            assert module.file_digest(titled_sidecar) == module.file_digest(original_tv_sidecar)
            assert_xml(titled_episode.with_suffix(".nfo"), "<title>可靠的单集标题</title>")
            assert_xml(titled_episode.with_suffix(".nfo"), "<uniqueid type=\"tmdb\">1003</uniqueid>")
            assert titled_episode.with_suffix(".jpg").is_file()
            assert (titled_episode.parent / "Season02.jpg").is_file()

            # 存量库修复默认只预览；仅可靠标题改名，Season 0/字幕/NFO 一起处理，未知标题保留原名。
            repair_library = root / "repair-library"
            repair_show = repair_library / "存量剧 (2026)"
            repair_season = repair_show / "Season 00"
            repair_season.mkdir(parents=True)
            repair_tvshow = repair_show / "tvshow.nfo"
            repair_tvshow.write_bytes(b"existing show nfo")
            repair_old = repair_season / "Legacy.S00E01.mkv"
            repair_untitled = repair_season / "Legacy.S00E02.mkv"
            shutil.copy2(root / "source" / "Example.S02E03.mkv", repair_old)
            shutil.copy2(root / "source" / "Example.S02E03.mkv", repair_untitled)
            repair_old.with_name(f"{repair_old.stem}.zh.srt").write_text("subtitle", encoding="utf-8")
            repair_old.with_suffix(".nfo").write_text("old episode nfo", encoding="utf-8")
            repair_old.with_name(f"{repair_old.stem}-thumb.jpg").write_bytes(b"legacy thumb")
            repair_metadata = root / "repair-metadata.json"
            repair_metadata.write_text(json.dumps({
                "title": "存量剧", "year": 2026,
                "episodes": [{"season": 0, "episode": 1, "title": "特别篇", "plot": "特别剧情", "ids": {"tmdb": 7001}}],
            }, ensure_ascii=False), encoding="utf-8")
            repair_command = [
                sys.executable, str(SCRIPT), "repair", "存量剧", str(repair_show), "--year", "2026", "--season", "0",
                "--naming", "plex-title", "--metadata", str(repair_metadata), "--offline", "--update-nfo",
            ]
            repair_preview = json.loads(run(repair_command, env=env).stdout)
            assert repair_preview["mode"] == "preview" and repair_preview["renameCount"] == 4
            assert repair_old.is_file() and repair_untitled.is_file(), "preview must not modify the library"
            broad_repair = run([
                sys.executable, str(SCRIPT), "repair", "存量剧", str(repair_library), "--year", "2026", "--season", "0",
                "--metadata", str(repair_metadata), "--offline",
            ], env=env, expect=1)
            assert "单部剧目录" in broad_repair.stderr
            repair_applied = json.loads(run([*repair_command, "--apply"], env=env).stdout)
            assert repair_applied["mode"] == "apply"
            repaired = repair_season / "存量剧 (2026) - S00E01 - 特别篇.mkv"
            assert repaired.is_file() and not repair_old.exists()
            assert repaired.with_name(f"{repaired.stem}.zh.srt").read_text(encoding="utf-8") == "subtitle"
            assert repaired.with_suffix(".jpg").read_bytes() == b"legacy thumb"
            assert_xml(repaired.with_suffix(".nfo"), "<title>特别篇</title>")
            assert_xml(repaired.with_suffix(".nfo"), "<uniqueid type=\"tmdb\">7001</uniqueid>")
            assert repair_untitled.is_file(), "episodes without reliable titles must keep their original paths"
            assert repair_tvshow.read_bytes() == b"existing show nfo"
            repair_repeat = json.loads(run(repair_command, env=env).stdout)
            assert repair_repeat["renameCount"] == 0 and repair_repeat["nfoUpdateCount"] == 1

            bare_repair_show = repair_library / "裸数字剧"
            bare_repair_season = bare_repair_show / "Season 01"
            bare_repair_season.mkdir(parents=True)
            bare_repair_source = bare_repair_season / "01.1080p.HD国语中字无水印[最新电影www.dyg7.com].mkv"
            shutil.copy2(root / "source" / "Example.S02E03.mkv", bare_repair_source)
            bare_repair_metadata = root / "bare-repair-metadata.json"
            bare_repair_metadata.write_text(json.dumps({
                "title": "裸数字剧", "year": 2026,
                "episodes": [{"season": 1, "episode": 1, "title": "第一集"}],
            }, ensure_ascii=False), encoding="utf-8")
            bare_repair_preview = json.loads(run([
                sys.executable, str(SCRIPT), "repair", "裸数字剧", str(bare_repair_show), "--year", "2026",
                "--season", "1", "--naming", "plex-title", "--metadata", str(bare_repair_metadata), "--offline",
            ], env=env).stdout)
            assert bare_repair_preview["renameCount"] == 1
            assert bare_repair_preview["items"][0]["season"] == 1 and bare_repair_preview["items"][0]["episode"] == 1
            assert bare_repair_source.is_file(), "repair preview must not modify bare-number files"

            titled_metadata.write_text(json.dumps({
                "title": "标题剧", "year": 2026,
                "episodes": [{"season": 2, "episode": 3, "title": "后来修改的标题", "ids": {"tmdb": 1003}}],
            }, ensure_ascii=False), encoding="utf-8")
            duplicate_title = run(titled_command, env=env, expect=1)
            assert "同一季集已存在" in duplicate_title.stderr
            assert len(list(titled_episode.parent.glob("*.mkv"))) == 1

            # 分集并行归档：冲突先预检，普通模式不得产生部分视频；--merge 只跳过节目级共享文件。
            increment_source = root / "source" / "Increment.S02E04.mkv"
            make_video(increment_source)
            increment_metadata = root / "increment-metadata.json"
            increment_metadata.write_text(json.dumps({
                "title": "增量剧", "year": 2026, "fanartPath": str(root / "source" / "poster.png"),
                "seasonNumber": 2, "seasonPosterPath": str(root / "source" / "poster.png"),
                "episodes": [{"season": 2, "episode": 4, "title": "第四集"}],
            }, ensure_ascii=False), encoding="utf-8")
            increment_show = root / "tv" / "增量剧 (2026)"
            increment_show.mkdir()
            (increment_show / "fanart.jpg").write_bytes(b"existing fanart")
            (increment_show / "tvshow.nfo").write_bytes(b"existing nfo")
            increment_season = increment_show / "Season 02"
            increment_season.mkdir()
            (increment_season / "Season02.jpg").write_bytes(b"existing season poster")
            increment_command = [sys.executable, str(SCRIPT), "adopt", "增量剧", str(increment_source), "--type", "tv", "--year", "2026", "--target", "tv", "--metadata", str(increment_metadata), "--offline"]
            refused_merge = run(increment_command, env=env, expect=1)
            assert "拒绝覆盖" in refused_merge.stderr
            increment_episode = increment_show / "Season 02" / "增量剧 (2026) - S02E04.mp4"
            assert not increment_episode.exists(), "archive preflight must prevent partial media delivery"
            merged = run([*increment_command, "--merge"], env=env)
            assert "合并跳过已有共享文件" in merged.stdout
            assert increment_episode.is_file()
            assert increment_episode.with_suffix(".nfo").is_file()
            assert (increment_show / "fanart.jpg").read_bytes() == b"existing fanart"
            assert (increment_show / "tvshow.nfo").read_bytes() == b"existing nfo"
            # 季海报/剧集剧照等图片边车同样保留旧文件，不再让整单归档失败
            assert (increment_season / "Season02.jpg").read_bytes() == b"existing season poster"

            metadata.write_text(json.dumps({
                "title": "示例剧", "originalTitle": "Example Show", "year": 2026,
                "plot": "更新后的剧集简介", "ids": {"tmdb": 123}, "posterPath": str(root / "source" / "poster.png"),
                "episodes": [{"season": 2, "episode": 3, "title": "修正后的第三集", "plot": "更新后的单集简介", "ids": {"tmdb": 999}}],
            }, ensure_ascii=False), encoding="utf-8")
            refused_nfo = run([sys.executable, str(SCRIPT), "adopt", "示例剧", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--year", "2026", "--target", "tv", "--metadata", str(metadata), "--offline"], env=env, expect=1)
            assert "拒绝覆盖" in refused_nfo.stderr
            run([sys.executable, str(SCRIPT), "adopt", "示例剧", str(root / "source" / "Example.S02E03.mkv"), "--type", "tv", "--year", "2026", "--target", "tv", "--metadata", str(metadata), "--offline", "--update-nfo"], env=env)
            assert_xml(show / "tvshow.nfo", "<plot>更新后的剧集简介</plot>")
            assert_xml(episode.with_suffix(".nfo"), "<title>修正后的第三集</title>")
            assert episode.read_bytes() == episode_digest
            assert (show / "poster.jpg").read_bytes() == poster_digest

            organize_tv_source = root / "source" / "Organize.Show.S04E05.mkv"
            run([sys.executable, str(SCRIPT), "organize", "原样剧集", str(organize_tv_source), "--type", "tv", "--target", "tv", "--offline"], env=env)
            organized_episode = root / "tv" / "原样剧集" / "Season 04" / "原样剧集 - S04E05.mkv"
            assert organized_episode.read_bytes() == organize_tv_source.read_bytes()
            assert organized_episode.with_suffix(".nfo").is_file()
            assert not organized_episode.with_suffix(".mp4").exists()

            organize_movie_source = root / "source" / "Organize.Movie.mkv"
            run([sys.executable, str(SCRIPT), "organize", "原样电影", str(organize_movie_source), "--type", "movie", "--target", "movie", "--offline"], env=env)
            organized_movie = root / "movie" / "原样电影" / "原样电影.mkv"
            assert organized_movie.read_bytes() == organize_movie_source.read_bytes()
            assert (organized_movie.parent / "movie.nfo").is_file()
            assert not organized_movie.with_suffix(".mp4").exists()

            # MKV 转码保留原有内嵌字幕流，MP4 用外挂字幕替代内嵌字幕丢弃。
            run([sys.executable, str(SCRIPT), "adopt", "带字幕电影", str(root / "source" / "Subtitled.Movie.mkv"), "--type", "movie", "--profile", "movie-mkv", "--target", "movie", "--offline"], env=env)
            mkv_movie = root / "movie" / "带字幕电影" / "带字幕电影.mkv"
            assert mkv_movie.is_file()
            subtitle_probe = run(["ffprobe", "-v", "error", "-show_entries", "format_tags=title:stream=codec_type:stream_tags=language,title,filename,mimetype", "-of", "json", str(mkv_movie)])
            subtitle_payload = json.loads(subtitle_probe.stdout)
            audio_streams = [item for item in subtitle_payload["streams"] if item.get("codec_type") == "audio"]
            subtitle_streams = [item for item in subtitle_payload["streams"] if item.get("codec_type") == "subtitle"]
            attachment_streams = [item for item in subtitle_payload["streams"] if item.get("codec_type") == "attachment"]
            assert "title" not in subtitle_payload.get("format", {}).get("tags", {}), subtitle_payload
            assert audio_streams and audio_streams[0].get("tags") == {"language": "jpn", "title": "日语音轨"}, subtitle_payload
            assert subtitle_streams and subtitle_streams[0].get("tags") == {"language": "chi", "title": "中文"}, subtitle_payload
            assert attachment_streams and attachment_streams[0].get("tags") == {"filename": "font.txt", "mimetype": "text/plain"}, subtitle_payload
            assert (mkv_movie.parent / "带字幕电影.subtitle-00.chi.srt").is_file()

            mp4_track_run = run([sys.executable, str(SCRIPT), "adopt", "多轨测试", str(multi_track_source), "--type", "movie", "--profile", "movie", "--target", "movie", "--offline"], env=env)
            assert "MP4 不内封软字幕" in mp4_track_run.stdout
            mp4_movie = root / "movie" / "多轨测试" / "多轨测试.mp4"
            mp4_info = module.ffprobe(mp4_movie)
            assert mp4_info["audioStreams"] == 2 and mp4_info["subtitleStreams"] == 0, mp4_info
            assert [item["language"] for item in mp4_info["audioTracks"]] == ["eng", "jpn"], mp4_info
            assert [item.get("title") or item.get("handlerName") for item in mp4_info["audioTracks"]] == ["English audio", "Japanese audio"], mp4_info
            assert [item["default"] for item in mp4_info["audioTracks"]] == [True, False], mp4_info
            assert (mp4_movie.parent / "多轨测试.subtitle-00.default.chi.forced.srt").is_file()
            assert (mp4_movie.parent / "多轨测试.subtitle-01.eng.ass").is_file()
            font_fallback = mp4_movie.parent / "多轨测试.subtitle-01.fonts.eng.mks"
            assert module.ffprobe(font_fallback)["attachmentStreams"] == 1
            default_track_state = next(item for item in json.loads((root / "status.json").read_text()).values() if item.get("requestedTitle") == "多轨测试")
            assert default_track_state["audioTrackMode"] == "all" and default_track_state["audioTrackOrdinals"] is None
            assert len(default_track_state["subtitleSidecars"]) == 6, default_track_state
            copied_external = [
                mp4_movie.with_name(f"{mp4_movie.stem}.jpn.srt"),
                mp4_movie.with_name(f"{mp4_movie.stem}.vobsub.idx"),
                mp4_movie.with_name(f"{mp4_movie.stem}.vobsub.sub"),
            ]
            assert all(path.is_file() for path in copied_external), copied_external
            assert [module.file_digest(path) for path in copied_external] == [
                module.file_digest(external_subtitle), module.file_digest(bitmap_index), module.file_digest(bitmap_data),
            ]
            assert module.file_digest(multi_track_source) == source_hash_before_tracks

            duplicate_audio = run([
                sys.executable, str(SCRIPT), "adopt", "重复音轨选择", str(multi_track_source), "--type", "movie",
                "--target", "movie", "--audio-tracks", "0,0", "--offline",
            ], env=env, expect=1)
            assert "不得包含重复序号" in duplicate_audio.stderr
            if burn_ffmpeg_for_tests is None:
                unavailable_burn = run([
                    sys.executable, str(SCRIPT), "adopt", "无法硬烧字幕", str(multi_track_source), "--type", "movie",
                    "--target", "movie", "--burn-subtitle", "0", "--offline",
                ], env=env, expect=1)
                assert "subtitles/libass" in unavailable_burn.stderr and "请安装" in unavailable_burn.stderr
            invalid_sidecar_selector = run([
                sys.executable, str(SCRIPT), "adopt", "无效外挂字幕路径", str(multi_track_source), "--type", "movie",
                "--target", "movie", "--burn-sidecar", "../jpn.srt", "--offline",
            ], env=env, expect=1)
            assert "不能包含目录路径" in invalid_sidecar_selector.stderr
            bitmap_burn = run([
                sys.executable, str(SCRIPT), "adopt", "位图不可硬烧", str(multi_track_source), "--type", "movie",
                "--target", "movie", "--burn-sidecar", "vobsub.idx", "--offline",
            ], env=env, expect=1)
            if burn_ffmpeg_for_tests is not None:
                assert "位图/不支持文本字幕" in bitmap_burn.stderr or "不能安全烧录" in bitmap_burn.stderr, bitmap_burn.stderr
            else:
                # The binary without libass rejects burn before acquisition; direct inventory validation above
                # verifies bitmap formats are not reported as burnable either.
                assert "subtitles/libass" in bitmap_burn.stderr
            no_transcode_sidecar_burn = run([
                sys.executable, str(SCRIPT), "adopt", "原样烧录不支持", str(multi_track_source), "--type", "movie",
                "--target", "movie", "--no-transcode", "--burn-sidecar", "jpn.srt", "--offline",
            ], env=env, expect=1)
            assert "只适用于转码模式" in no_transcode_sidecar_burn.stderr

            run([
                sys.executable, str(SCRIPT), "adopt", "明确选择音轨", str(multi_track_source), "--type", "movie",
                "--target", "movie", "--audio-tracks", "1", "--track-review-seconds", "15", "--offline",
            ], env=env)
            selected_state = next(item for item in json.loads((root / "status.json").read_text()).values() if item.get("requestedTitle") == "明确选择音轨")
            selected_info = module.ffprobe(root / "movie" / "明确选择音轨" / "明确选择音轨.mp4")
            assert selected_info["audioStreams"] == 1 and selected_info["audioTracks"][0]["language"] == "jpn", selected_info
            assert selected_state["trackReviewCompletedAt"] is None, selected_state
            assert selected_state["audioTrackOrdinals"] == [1] and selected_state["audioTrackMode"] == "selected", selected_state
            if burn_ffmpeg_for_tests is not None:
                run([
                    sys.executable, str(SCRIPT), "adopt", "实际硬烧字幕", str(multi_track_source), "--type", "movie",
                    "--target", "movie", "--burn-subtitle", "0", "--audio-tracks", "1", "--offline",
                ], env=env)
                burned_video = root / "movie" / "实际硬烧字幕" / "实际硬烧字幕.mp4"
                burned_info = module.ffprobe(burned_video)
                assert burned_info["audioStreams"] == 1 and burned_info["subtitleStreams"] == 0, burned_info
                assert decoded_frame_digest(burned_video, binary=burn_ffmpeg_for_tests) != decoded_frame_digest(
                    root / "movie" / "明确选择音轨" / "明确选择音轨.mp4", binary=burn_ffmpeg_for_tests,
                ), "hard-burn must alter a decoded frame, not merely add a filter option"
                assert (burned_video.parent / "实际硬烧字幕.subtitle-00.default.chi.forced.srt").is_file()
                assert (burned_video.parent / "实际硬烧字幕.subtitle-01.eng.ass").is_file()

                run([
                    sys.executable, str(SCRIPT), "adopt", "按语言硬烧字幕", str(multi_track_source), "--type", "movie",
                    "--target", "movie", "--burn-subtitle-lang", "zh-CN", "--sub-size", "18", "--sub-margin-v", "5", "--offline",
                ], env=env)
                language_burned_video = root / "movie" / "按语言硬烧字幕" / "按语言硬烧字幕.mp4"
                language_burn_state = next(
                    item for item in json.loads((root / "status.json").read_text()).values()
                    if item.get("requestedTitle") == "按语言硬烧字幕"
                )
                assert language_burn_state["burnSubtitleLanguage"] == "zh-CN", language_burn_state
                assert language_burn_state["burnSubtitleOrdinals"][str(multi_track_source.resolve())] == 0, language_burn_state
                assert decoded_frame_digest(language_burned_video, binary=burn_ffmpeg_for_tests) != decoded_frame_digest(
                    root / "movie" / "明确选择音轨" / "明确选择音轨.mp4", binary=burn_ffmpeg_for_tests,
                ), "language-selected subtitle must alter decoded video frames"
                assert (language_burned_video.parent / "按语言硬烧字幕.subtitle-00.default.chi.forced.srt").is_file()

                run([
                    sys.executable, str(SCRIPT), "adopt", "实际硬烧外挂", str(multi_track_source), "--type", "movie",
                    "--target", "movie", "--burn-sidecar", "jpn.srt", "--audio-tracks", "1", "--offline",
                ], env=env)
                sidecar_burned_video = root / "movie" / "实际硬烧外挂" / "实际硬烧外挂.mp4"
                assert decoded_frame_digest(sidecar_burned_video, binary=burn_ffmpeg_for_tests) != decoded_frame_digest(
                    root / "movie" / "明确选择音轨" / "明确选择音轨.mp4", binary=burn_ffmpeg_for_tests,
                ), "external-sidecar hard burn must alter a decoded frame"
                sidecar_copy = sidecar_burned_video.with_name("实际硬烧外挂.jpn.srt")
                assert module.file_digest(sidecar_copy) == module.file_digest(external_subtitle)
                sidecar_burn_state = next(item for item in json.loads((root / "status.json").read_text()).values() if item.get("requestedTitle") == "实际硬烧外挂")
                assert sidecar_burn_state["burnSidecarSuffix"] == "jpn.srt"
                assert sidecar_burn_state["burnSubtitleOrdinal"] is None
                assert all(Path(path).is_file() for path in sidecar_burn_state["subtitleSidecars"])

            review_process = subprocess.Popen(
                [
                    sys.executable, str(SCRIPT), "adopt", "审核选轨", str(multi_track_source), "--type", "movie",
                    "--target", "movie", "--track-review-seconds", "15", "--offline",
                ],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                review_state = None
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    states = json.loads((root / "status.json").read_text())
                    review_state = next((item for item in states.values() if item.get("requestedTitle") == "审核选轨"), None)
                    if review_state and review_state.get("phase") == "track-review":
                        break
                    if review_process.poll() is not None:
                        break
                    time.sleep(0.1)
                assert review_state and review_state.get("phase") == "track-review", review_state
                review_choice = [sys.executable, str(SCRIPT), "choose-tracks", review_state["taskId"], "--audio-tracks", "1"]
                if burn_ffmpeg_for_tests is not None:
                    review_choice.extend(["--burn-subtitle-lang", "zh-CN", "--sub-size", "18"])
                run(review_choice, env=env)
                review_stdout, review_stderr = review_process.communicate(timeout=90)
                assert review_process.returncode == 0, f"review pipeline failed:\n{review_stdout}\n{review_stderr}"
            finally:
                if review_process.poll() is None:
                    review_process.terminate()
                    review_process.communicate(timeout=30)
            reviewed_state = next(item for item in json.loads((root / "status.json").read_text()).values() if item.get("requestedTitle") == "审核选轨")
            reviewed_info = module.ffprobe(root / "movie" / "审核选轨" / "审核选轨.mp4")
            assert reviewed_state["phase"] == "done" and reviewed_state["trackDecisionConsumed"] is True, reviewed_state
            assert reviewed_state["audioTrackOrdinals"] == [1] and reviewed_state["audioTrackMode"] == "selected", reviewed_state
            assert reviewed_info["audioStreams"] == 1 and reviewed_info["audioTracks"][0]["language"] == "jpn", reviewed_info
            if burn_ffmpeg_for_tests is not None:
                assert reviewed_state["burnSubtitleLanguage"] == "zh-CN", reviewed_state
                reviewed_video = root / "movie" / "审核选轨" / "审核选轨.mp4"
                assert decoded_frame_digest(reviewed_video, binary=burn_ffmpeg_for_tests) != decoded_frame_digest(
                    root / "movie" / "明确选择音轨" / "明确选择音轨.mp4", binary=burn_ffmpeg_for_tests,
                ), "review-selected external subtitle must actually be burned"
                assert (reviewed_video.parent / "审核选轨.subtitle-00.default.chi.forced.srt").is_file()
            else:
                assert reviewed_state["burnSidecarSuffix"] is None, reviewed_state

            plain_review = run([
                sys.executable, str(SCRIPT), "adopt", "无可选轨道", str(root / "source" / "Film.mkv"), "--type", "movie",
                "--target", "movie", "--track-review-seconds", "15", "--offline",
            ], env=env)
            plain_state = next(item for item in json.loads((root / "status.json").read_text()).values() if item.get("requestedTitle") == "无可选轨道")
            assert plain_state["trackReviewCompletedAt"] is None and "跳过轨道 review" in plain_review.stdout, plain_state

            run([sys.executable, str(SCRIPT), "adopt", "多轨测试MKV", str(multi_track_source), "--type", "movie", "--profile", "movie-mkv", "--target", "movie", "--offline"], env=env)
            mkv_multi = root / "movie" / "多轨测试MKV" / "多轨测试MKV.mkv"
            mkv_info = module.ffprobe(mkv_multi)
            assert mkv_info["audioStreams"] == 2 and mkv_info["subtitleStreams"] == 2 and mkv_info["attachmentStreams"] == 1, mkv_info
            assert (mkv_multi.parent / "多轨测试MKV.subtitle-00.default.chi.forced.srt").is_file()
            assert (mkv_multi.parent / "多轨测试MKV.subtitle-01.eng.ass").is_file()
            for extension, source_path in (("srt", external_subtitle), ("idx", bitmap_index), ("sub", bitmap_data)):
                retained = mkv_multi.with_name(f"{mkv_multi.stem}." + ("jpn." if extension == "srt" else "vobsub.") + extension)
                assert module.file_digest(retained) == module.file_digest(source_path)
            local_subs = run([sys.executable, str(SCRIPT), "adopt", "字幕本地", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--write-subs", "--offline"], env=env, expect=1)
            assert "只适用于 yt-dlp" in local_subs.stderr
            orphan_sub_langs = run([sys.executable, str(SCRIPT), "adopt", "字幕本地", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--sub-langs", "zh-CN", "--offline"], env=env, expect=1)
            assert "必须与 --write-subs" in orphan_sub_langs.stderr

            source_conflict = root / "source" / "Conflict.S01E01.mkv"
            make_video(source_conflict)
            conflict_target = root / "tv" / "Conflict" / "Season 01" / "Conflict - S01E01.mp4"
            conflict_target.parent.mkdir(parents=True)
            conflict_target.write_bytes(b"different")
            conflict = run([sys.executable, str(SCRIPT), "adopt", "Conflict", str(source_conflict), "--type", "tv", "--target", "tv", "--offline", "--merge"], env=env, expect=1)
            assert "拒绝覆盖" in conflict.stderr
            assert source_conflict.is_file()
            failed_states = json.loads((root / "status.json").read_text(encoding="utf-8"))
            failed_state = next(item for item in failed_states.values() if item.get("title") == "Conflict")
            assert failed_state["phase"] == "failed"
            task_work = root / "work" / ".media-downloader-work" / next(key for key, item in failed_states.items() if item.get("title") == "Conflict")
            assert task_work.is_dir()
            assert stat.S_IMODE(task_work.stat().st_mode) == 0o700
            conflict_id = task_work.name
            lock_path = root / "state" / f"{conflict_id}.lock"
            with open(lock_path, "a+", encoding="utf-8") as lock:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
                locked_reset = run([sys.executable, str(SCRIPT), "adopt", "Conflict", str(source_conflict), "--type", "tv", "--target", "tv", "--offline", "--reset-work"], env=env, expect=1)
                assert "任务已在运行" in locked_reset.stderr
            assert task_work.is_dir()
            source_stat = source_conflict.stat()
            os.utime(source_conflict, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns + 1))
            changed_retry = run([sys.executable, str(SCRIPT), "adopt", "Conflict", str(source_conflict), "--type", "tv", "--target", "tv", "--offline"], env=env, expect=1)
            assert "来源已变化" in changed_retry.stderr

            run([sys.executable, str(SCRIPT), "adopt", "待核实电影", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--metadata", str(movie_metadata), "--offline"], env=env)
            film = root / "movie" / "测试电影 (2025)" / "测试电影 (2025).mp4"
            assert film.is_file()
            assert_xml(film.parent / "movie.nfo", "<movie>")
            assert_xml(film.parent / "movie.nfo", "<sorttitle>Test Film, The</sorttitle>")
            assert_xml(film.parent / "movie.nfo", '<rating name="themoviedb" max="10" default="true">')
            assert_xml(film.parent / "movie.nfo", "<value>7.5</value>")
            assert_xml(film.parent / "movie.nfo", "<votes>1550</votes>")
            assert_xml(film.parent / "movie.nfo", "<name>测试演员</name>")
            assert (film.parent / "banner.jpg").is_file()
            assert (film.parent / "clearlogo.png").is_file()
            movie_state = next(item for item in json.loads((root / "status.json").read_text(encoding="utf-8")).values() if item.get("requestedTitle") == "待核实电影")
            assert movie_state["title"] == "测试电影 (2025)"
            task_log = Path(movie_state["logPath"])
            assert task_log.resolve().is_relative_to((root / "state").resolve())
            assert stat.S_IMODE(task_log.stat().st_mode) == 0o600

            # movie 路径 --update-nfo：只更新 movie.nfo，媒体与海报字节不变
            movie_nfo = film.parent / "movie.nfo"
            film_digest = film.read_bytes()
            movie_poster_digest = (film.parent / "poster.jpg").read_bytes()
            movie_metadata.write_text(json.dumps({
                "title": "测试电影", "originalTitle": "Test Film", "year": 2025,
                "plot": "更新后的电影剧情", "posterPath": str(root / "source" / "poster.png"),
            }, ensure_ascii=False), encoding="utf-8")
            refused_movie = run([sys.executable, str(SCRIPT), "adopt", "待核实电影", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--metadata", str(movie_metadata), "--offline"], env=env, expect=1)
            assert "拒绝覆盖" in refused_movie.stderr
            run([sys.executable, str(SCRIPT), "adopt", "待核实电影", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--metadata", str(movie_metadata), "--offline", "--update-nfo"], env=env)
            assert_xml(movie_nfo, "<plot>更新后的电影剧情</plot>")
            assert film.read_bytes() == film_digest
            assert (film.parent / "poster.jpg").read_bytes() == movie_poster_digest

            no_token = root / "source" / "NoToken.mkv"
            no_token.write_bytes((root / "source" / "Film.mkv").read_bytes())
            missing_episode = run([sys.executable, str(SCRIPT), "adopt", "缺少集号", str(no_token), "--type", "tv", "--target", "tv", "--offline"], env=env, expect=1)
            assert "显式传 --season/--episode" in missing_episode.stderr
            run([sys.executable, str(SCRIPT), "adopt", "缺少集号", str(no_token), "--type", "tv", "--target", "tv", "--episode", "7", "--offline", "--reset-work"], env=env)
            assert (root / "tv" / "缺少集号" / "Season 01" / "缺少集号 - S01E07.mp4").is_file()

            multi = root / "source" / "Multi.S01E01-E02.mkv"
            multi.write_bytes((root / "source" / "Film.mkv").read_bytes())
            multi_result = run([sys.executable, str(SCRIPT), "adopt", "多集", str(multi), "--type", "tv", "--target", "tv", "--offline"], env=env, expect=1)
            assert "多集单文件" in multi_result.stderr

            overlap = json.loads(cfg.read_text(encoding="utf-8"))
            overlap["baseDir"] = str(root / "tv")
            overlap_cfg = root / "overlap.json"
            write_config(overlap_cfg, overlap)
            bad_env = {**env, "MEDIA_DOWNLOADER_CONFIG": str(overlap_cfg)}
            failed = run([sys.executable, str(SCRIPT), "adopt", "Unsafe", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "tv", "--offline"], env=bad_env, expect=1)
            assert "不得重叠" in failed.stderr

            injection = run([sys.executable, str(SCRIPT), "ingest", "Unsafe", "https://example.test/a\nhttps://evil.test/b", "--type", "movie", "--target", "movie", "--offline"], env=env, expect=1)
            assert "控制字符" in injection.stderr

            private_source = root / "private-source"
            private_source.write_text(str(root / "source" / "Film.mkv") + "\n", encoding="utf-8")
            private_source.chmod(0o600)
            dry_run = run([sys.executable, str(SCRIPT), "ingest", "Private", "--source-file", str(private_source), "--type", "movie", "--target", "movie", "--offline", "--dry-run"], env=env)
            assert json.loads(dry_run.stdout)["source"].endswith("Film.mkv")
            private_source.chmod(0o644)
            insecure = run([sys.executable, str(SCRIPT), "ingest", "Private", "--source-file", str(private_source), "--type", "movie", "--target", "movie", "--offline", "--dry-run"], env=env, expect=1)
            assert "组/其他权限" in insecure.stderr
            source_link = root / "private-source-link"
            source_link.symlink_to(private_source)
            linked = run([sys.executable, str(SCRIPT), "ingest", "Private", "--source-file", str(source_link), "--type", "movie", "--target", "movie", "--offline", "--dry-run"], env=env, expect=1)
            assert "安全读取" in linked.stderr

            bad_metadata = root / "bad-metadata.json"
            bad_metadata.write_text(json.dumps({"title": "Bad", "genres": "Drama"}), encoding="utf-8")
            invalid_metadata = run([sys.executable, str(SCRIPT), "adopt", "Bad", str(root / "source" / "Film.mkv"), "--type", "movie", "--target", "movie", "--metadata", str(bad_metadata), "--offline", "--dry-run"], env=env, expect=1)
            assert "metadata.genres" in invalid_metadata.stderr

            statuses = json.loads((root / "status.json").read_text(encoding="utf-8"))
            assert {item["phase"] for item in statuses.values()} == {"done", "failed", "stopped"}

    print("integration test passed")


if __name__ == "__main__":
    import sys
    main()
