#!/usr/bin/env python3
"""Agent-friendly media ingest pipeline using only the Python standard library."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import datetime as dt
import errno
import fcntl
from functools import lru_cache
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath


SKILL_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = SKILL_DIR / ".runtime"
DEFAULT_CONFIG_FILE = SKILL_DIR / "config.json"
VERSION = "0.6.4"
CONFIG_SCHEMA_VERSION = 1
USER_AGENT = f"agent-media-pipeline/{VERSION}"
VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".mpg", ".mpeg", ".ts", ".m2ts", ".vob", ".rm", ".rmvb", ".3gp"}
SUBTITLE_EXTS = {".srt", ".smi", ".ass", ".ssa", ".vtt", ".mks", ".sup", ".sub", ".idx"}
TEXT_SUBTITLE_CODECS = {"subrip", "ass", "ssa", "mov_text", "webvtt", "text"}
# Compare common ISO 639-2 and BCP-47 spellings as one language in batch choices.
TRACK_LANGUAGE_ALIASES = {
    "chi": "zh", "zho": "zh",
    "eng": "en", "jpn": "ja", "kor": "ko", "fre": "fr", "fra": "fr", "ger": "de", "deu": "de",
    "spa": "es", "ita": "it", "por": "pt", "rus": "ru",
    "ara": "ar", "nld": "nl", "dut": "nl", "ces": "cs", "cze": "cs", "ell": "el", "gre": "el",
    "ron": "ro", "rum": "ro", "slk": "sk", "slo": "sk", "sqi": "sq", "alb": "sq", "hye": "hy", "arm": "hy",
    "eus": "eu", "baq": "eu", "mya": "my", "bur": "my", "fas": "fa", "per": "fa", "isl": "is", "ice": "is",
    "mkd": "mk", "mac": "mk", "mri": "mi", "mao": "mi", "msa": "ms", "may": "ms", "bod": "bo", "tib": "bo",
    "cym": "cy", "wel": "cy", "swe": "sv", "pol": "pl", "hin": "hi", "dan": "da", "ukr": "uk",
    "vie": "vi", "tur": "tr", "tha": "th", "heb": "he", "ind": "id", "hrv": "hr", "scr": "hr",
    "srp": "sr", "scc": "sr", "bul": "bg", "hun": "hu", "fin": "fi", "cat": "ca", "tgl": "tl",
    "nor": "no", "nob": "nb", "nno": "nn",
}
GRANDFATHERED_LANGUAGE_TAGS = {
    "art-lojban": "jbo", "en-gb-oed": "en-gb-oxendict", "i-ami": "ami", "i-bnn": "bnn", "i-hak": "hak",
    "i-klingon": "tlh", "i-lux": "lb", "i-navajo": "nv", "i-pwn": "pwn", "i-tao": "tao", "i-tay": "tay",
    "i-tsu": "tsu", "no-bok": "nb", "no-nyn": "nn", "sgn-be-fr": "sfb", "sgn-be-nl": "vgt", "sgn-ch-de": "sgg",
    "zh-guoyu": "cmn", "zh-hakka": "hak", "zh-min-nan": "nan", "zh-xiang": "hsn",
}
UNRESOLVED_GRANDFATHERED_TAGS = {"cel-gaulish", "i-default", "i-enochian", "i-mingo", "zh-min"}
# IANA language-subtag registry File-Date 2026-09-17. Only registered
# prefix/extlang pairs are canonicalized; a three-letter shape alone is not enough.
EXTLANG_CODES_BY_PREFIX = {
    "ar": frozenset(
        """\
        aao abh abv acm acq acw acx acy adf aeb aec afb ajp apc apd arb arq ars ary arz auz
        avl ayh ayl ayn ayp bbz pga shu ssh
        """.split()
    ),
    "kok": frozenset("gom knn".split()),
    "lv": frozenset("ltg lvs".split()),
    "ms": frozenset(
        """\
        bjn btj bve bvu coa dup hji jak jax kvb kvr kxd lce lcf liw max meo mfa mfb min mqg
        msi mui orn ors pel pse tmw urk vkk vkt xmm zlm zmi zsm
        """.split()
    ),
    "sgn": frozenset(
        """\
        ads aed aen afg ajs ase asf asp asq asw bfi bfk bog bqn bqy bvl bzs cds csc csd cse
        csf csg csl csn csq csr csx doq dse dsl dsz dyl ecs ehs esl esn eso eth fcs fse fsl
        fss gds gse gsg gsm gss gus hab haf hds hks hos hps hsh hsl icl iks ils inl ins ise
        isg isr jcs jhs jks jls jos jsl jus kgi kvk lbs lgs lls lsb lsc lsg lsl lsn lso lsp
        lst lsv lsw lsy lws mdl mfs mre msd msr mzc mzg mzy nbs ncs nsi nsl nsp nsr nzs okl
        pgz pks prl prz psc psd psg psl pso psp psr pys rib rms rnb rsi rsl rsm rsn sdl sfb
        sfs sgg sgx slf sls sqk sqs sqx ssp ssr svk swl syy szs tse tsm tsq tss tsy tza ugn
        ugy ukl uks vgt vsi vsl vsv wbs xki xml xms yds ygs yhs ysl ysm zhk zib zsl
        """.split()
    ),
    "sw": frozenset("swc swh".split()),
    "uz": frozenset("uzn uzs".split()),
    "zh": frozenset(
        """\
        cdo cjy cmn cnp cpx csp czh czo gan hak hnm hsn luh lzh mnp nan sjc wuu yue
        """.split()
    ),
}
# IANA language-subtag registry File-Date 2026-09-17; qaaa–qabx is private use.
BCP47_SCRIPT_CODES = frozenset(
    """\
    adlm afak aghb ahom arab aran armi armn avst bali bamu bass batk beng berf bhks blis bopo brah brai bugi
    buhd cakm cans cari cham cher chis chrs cirt copt cpmn cprt cyrl cyrs deva diak dogr dsrt dupl egyd egyh
    egyp elba elym ethi gara geok geor glag gong gonm goth gran grek gujr gukh guru hanb hang hani hano hans
    hant hatr hebr hira hluw hmng hmnp hntl hrkt hung inds ital jamo java jpan jurc kali kana kawi khar khmr khoj
    kitl kits knda kore kpel krai kthi lana laoo latf latg latn leke lepc limb lina linb lisu loma lyci lydi
    mahj maka mand mani marc maya medf mend merc mero mlym modi mong moon mroo mtei mult mymr nagm nand narb
    nbat newa nkdb nkgb nkoo nshu ogam olck onao orkh orya osge osma ougr palm pauc pcun pelm perm phag phli
    phlp phlv phnx piqd plrd prti psin ranj rjng rohg roro runr samr sara sarb saur seal sgnw shaw
    shrd shui sidd sidt sind sinh sogd sogo sora soyo sund sunu sylo syrc syre syrj syrn tagb takr tale talu
    taml tang tavt tayo telu teng tfng tglg thaa thai tibt tirh tnsa todr tols toto tutg ugar vaii visp vith
    wara wcho wole xpeo xsux yezi yiii zanb zinh zmth zsye zsym zxxx zyyy zzzz
    """.split()
)
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tbn"}
ARCHIVE_EXTS = VIDEO_EXTS | SUBTITLE_EXTS | IMAGE_EXTS | {".nfo"}
OUTPUT_CONTAINERS = {"mp4", "mkv"}
REPAIR_SIDECAR_EXTS = SUBTITLE_EXTS | IMAGE_EXTS | {".nfo"}
# 约定名称的本地海报候选；--metadata 的 posterPath/posterUrl 优先于它
POSTER_SOURCE_STEMS = {"poster", "folder", "cover", "default", "movie"}
ARIA2_EXIT_HINTS = {3: "资源不存在或链接已失效", 7: "仍有未完成的下载项", 9: "磁盘空间不足"}
YTDLP_BROWSERS = {"brave", "chrome", "chromium", "edge", "firefox", "opera", "safari", "vivaldi", "whale"}
MAX_COMPONENT_BYTES = 200
XML_INVALID_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
STOP_REQUESTED = False


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default=None):
    if not path.exists():
        return {} if default is None else default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"JSON 文件无效: {path}: {exc}") from exc


def atomic_json(path: Path, data, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    try:
        if private:
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def ensure_private_file(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags, 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        os.close(descriptor)
        raise RuntimeError(f"日志文件不安全: {path}")
    os.fchmod(descriptor, 0o600)
    os.set_blocking(descriptor, True)
    os.close(descriptor)


def write_private_text(path: Path, value: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o077
        ):
            raise RuntimeError(f"私有文件不安全: {path}")
        os.ftruncate(descriptor, 0)
        os.fchmod(descriptor, 0o600)
        os.set_blocking(descriptor, True)
        handle = os.fdopen(descriptor, "w", encoding="utf-8")
        descriptor = -1
        with handle:
            handle.write(value)
    except Exception:
        if descriptor >= 0:
            os.close(descriptor)
        raise


def open_private_input(path: Path, label: str, max_size: int) -> int:
    # O_NONBLOCK matters before fstat: opening a FIFO read-only otherwise waits
    # forever for a writer, preventing the privacy/type guard from running.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > max_size
        ):
            raise RuntimeError(f"{label}：必须是当前用户拥有、单硬链接、无组/其他权限且不超过 {max_size // 1024}KB 的普通文件")
        os.set_blocking(descriptor, True)
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def require_private_input(path: Path, label: str, max_size: int) -> Path:
    os.close(open_private_input(path, label, max_size))
    return path


def read_private_text(path: Path) -> str:
    descriptor = open_private_input(path, "--source-file", 64 * 1024)
    with os.fdopen(descriptor, encoding="utf-8") as handle:
        return handle.read().strip()


def config_input_file() -> Path:
    """Keep the unresolved path so load_config can reject symlinked config files."""
    return Path(os.environ.get("MEDIA_DOWNLOADER_CONFIG", DEFAULT_CONFIG_FILE)).expanduser()


def config_file() -> Path:
    return config_input_file().resolve()


def validate_config(data: dict) -> None:
    profiles = data.get("profiles")
    targets = data.get("targets", {})
    naming = data.get("namingPresets")
    if not isinstance(profiles, dict) or not profiles:
        raise RuntimeError("配置缺少 profiles")
    if not isinstance(targets, dict):
        raise RuntimeError("targets 必须是对象")
    if not isinstance(naming, dict) or not naming:
        raise RuntimeError("配置缺少 namingPresets")
    try:
        timeout_hours = float(data.get("timeoutHours", 24))
        minimum_duration = float(data.get("minMediaDurationSeconds", 120))
        bt_stop_timeout = int(data.get("btStopTimeoutSeconds", 600))
        raw_retries = data.get("downloadRetries", 3)
        if isinstance(raw_retries, bool) or not isinstance(raw_retries, int):
            raise ValueError("downloadRetries must be integer")
        download_retries = raw_retries
    except (TypeError, ValueError) as exc:
        raise RuntimeError("timeoutHours/minMediaDurationSeconds/btStopTimeoutSeconds/downloadRetries 必须是数字") from exc
    if timeout_hours <= 0 or minimum_duration < 0 or not 0 <= bt_stop_timeout <= 86400 or not 0 <= download_retries <= 10:
        raise RuntimeError("timeoutHours 必须大于 0，minMediaDurationSeconds 不得小于 0，btStopTimeoutSeconds 必须在 0-86400 秒，downloadRetries 必须在 0-10")
    download_dir = data.get("downloadDir")
    if download_dir not in (None, "") and (not isinstance(download_dir, str) or not download_dir.strip()):
        raise RuntimeError("downloadDir 必须是非空路径字符串")
    defaults = data.get("defaultProfiles", {})
    if not isinstance(defaults, dict):
        raise RuntimeError("defaultProfiles 必须是对象")
    for media_type in ("tv", "movie"):
        profile_name = defaults.get(media_type)
        profile = profiles.get(profile_name)
        if not isinstance(profile, dict) or profile.get("type") != media_type:
            raise RuntimeError(f"defaultProfiles.{media_type} 未指向有效的 {media_type} 预设")
    default_modes = data.get("defaultModes", {})
    if not isinstance(default_modes, dict):
        raise RuntimeError("defaultModes 必须是对象")
    for media_type in ("tv", "movie"):
        if default_modes.get(media_type, "transcode") not in {"transcode", "organize"}:
            raise RuntimeError(f"defaultModes.{media_type} 必须是 transcode 或 organize")
    for name, profile in profiles.items():
        if not isinstance(profile, dict) or profile.get("type") not in {"tv", "movie"}:
            raise RuntimeError(f"profile 无效: {name}")
        naming_name = profile.get("naming") or data.get("defaultNaming") or "plex"
        if naming_name not in naming:
            raise RuntimeError(f"profile {name} 引用了未知 naming: {naming_name}")
        container = str(profile.get("container", "mp4")).lower().lstrip(".")
        if container not in OUTPUT_CONTAINERS:
            raise RuntimeError(f"profile {name} 容器无效: {container}")
        codec = profile.get("videoCodec", "libx264")
        audio_codec = profile.get("audioCodec", "aac")
        if not isinstance(codec, str) or not codec or not isinstance(audio_codec, str) or not audio_codec:
            raise RuntimeError(f"profile {name} codec 无效")
        if codec != "copy":
            try:
                resolution = int(profile.get("resolution", 1080))
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"profile {name} resolution 无效") from exc
            if not 64 <= resolution <= 4320:
                raise RuntimeError(f"profile {name} resolution 超出范围: {resolution}")
        if profile.get("crf") is not None:
            try:
                crf = float(profile["crf"])
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"profile {name} CRF 无效") from exc
            if not 0 <= crf <= 63:
                raise RuntimeError(f"profile {name} CRF 超出范围: {crf}")
    for name, value in targets.items():
        raw = value.get("path") if isinstance(value, dict) else value
        if not isinstance(raw, str) or not raw.strip():
            raise RuntimeError(f"target 路径无效: {name}")
    sources = data.get("searchSources", {})
    if not isinstance(sources, dict):
        raise RuntimeError("searchSources 必须是对象")
    for name, source in sources.items():
        if not isinstance(source, dict) or source.get("type") not in {"jackett", "torznab", "web"}:
            raise RuntimeError(f"搜索源无效: {name}")
        try:
            search_timeout = int(source.get("timeoutSeconds", 90))
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"搜索源 {name} timeoutSeconds 必须是整数") from exc
        if not 1 <= search_timeout <= 300:
            raise RuntimeError(f"搜索源 {name} timeoutSeconds 必须在 1-300 秒")
        if source["type"] == "jackett":
            value = str(source.get("url", ""))
            parsed = urllib.parse.urlsplit(validate_public_source_url(value))
        elif source["type"] == "torznab":
            value = str(source.get("url", ""))
            parsed = urllib.parse.urlsplit(validate_public_source_url(value))
        else:
            template = str(source.get("urlTemplate", ""))
            parsed = urllib.parse.urlsplit(validate_public_source_url(template, template=True).replace("{query}", "test"))
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise RuntimeError(f"搜索源 URL 无效: {name}")
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        raise RuntimeError("metadata 必须是对象")
    if metadata.get("subtitleLanguages") is not None:
        validate_subtitle_languages(metadata["subtitleLanguages"])
    words = data.get("customWords", {})
    if not isinstance(words, dict):
        raise RuntimeError("customWords 必须是对象")
    for field in ("ignore", "replace", "episodeOffset"):
        if field in words and not isinstance(words[field], list):
            raise RuntimeError(f"customWords.{field} 必须是数组")
    for item in words.get("ignore", []):
        if not isinstance(item, str) or not item:
            raise RuntimeError("customWords.ignore 每项必须是非空字符串")
    for item in words.get("replace", []):
        if not isinstance(item, dict) or not isinstance(item.get("from"), str) or not isinstance(item.get("to"), str) or not item["from"]:
            raise RuntimeError('customWords.replace 每项必须是 {"from": ..., "to": ...}')
    for item in words.get("episodeOffset", []):
        if not isinstance(item, dict) or not isinstance(item.get("pattern"), str) or not item["pattern"]:
            raise RuntimeError('customWords.episodeOffset 每项必须是 {"pattern": ..., "offset": ±整数}')
        try:
            re.compile(item["pattern"])
            offset = int(item.get("offset", 0))
        except (TypeError, ValueError, re.error) as exc:
            raise RuntimeError(f"customWords.episodeOffset 项无效: {item}") from exc
        if not -10000 <= offset <= 10000:
            raise RuntimeError(f"customWords.episodeOffset 偏移超出范围: {offset}")
    validate_subs_config(data.get("subs", {}))


def load_config() -> dict:
    input_path = config_input_file()
    display_path = config_file()
    if not input_path.is_file():
        raise RuntimeError(f"配置不存在: {display_path}；请复制 config.example.json 为 config.json")
    try:
        descriptor = open_private_input(input_path, "配置文件", 10 * 1024 * 1024)
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise RuntimeError(f"配置文件无法安全读取: {display_path}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"JSON 文件无效: {display_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("配置根节点必须是对象")
    validate_config(data)
    return data


def load_diagnostic_config() -> dict:
    """Load config for commands whose CLI diagnostics must not expose local paths."""
    try:
        return load_config()
    except (OSError, RuntimeError, ValueError) as exc:
        message = str(exc).replace(str(config_file()), "<redacted>")
        raise RuntimeError(message) from exc


def validate_public_source_url(value: str, *, template: bool = False) -> str:
    parsed = urllib.parse.urlsplit(value.replace("{query}", "test") if template else value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("来源 URL 必须是无内嵌凭据的 HTTP(S) URL")
    if any(is_sensitive_name(key) for key, _value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)):
        raise ValueError("来源 URL 不得内嵌密钥或签名；请使用 apiKeyEnv")
    if template and "{query}" not in value:
        raise ValueError("网页来源 URL 模板必须包含 {query}")
    return value


def is_sensitive_name(value: str) -> bool:
    normalized = re.sub(r"[-_]", "", value).casefold()
    return normalized in {"key", "auth", "authorization", "sig"} or normalized.endswith(
        ("apikey", "token", "password", "passwd", "secret", "signature")
    )


def runtime_file(env_name: str, filename: str) -> Path:
    return Path(os.environ.get(env_name, RUNTIME_DIR / filename)).expanduser().resolve()


def status_file() -> Path:
    return runtime_file("MEDIA_DOWNLOADER_STATUS_FILE", "status.json")


def candidate_file() -> Path:
    return runtime_file("MEDIA_DOWNLOADER_CANDIDATE_FILE", "candidates.json")


@contextlib.contextmanager
def json_lock(path: Path):
    lock_path = path.with_name(f".{path.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(f"锁文件不安全: {lock_path}")
        os.fchmod(descriptor, 0o600)
        os.set_blocking(descriptor, True)
        handle = os.fdopen(descriptor, "a+", encoding="utf-8")
        descriptor = -1
        with handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def status_update(task_id: str, **fields) -> dict:
    path = status_file()
    with json_lock(path):
        states = read_json(path, {})
        state = states.get(task_id, {})
        state.update(fields)
        state["updatedAt"] = now()
        states[task_id] = state
        atomic_json(path, states, private=True)
    return state


def status_read() -> dict:
    path = status_file()
    with json_lock(path):
        return read_json(path, {})


def sanitize_component(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", value or "")
    value = re.sub(r"\s+", " ", value).strip(" .")
    if not value or value in {".", ".."}:
        raise ValueError("名称清理后为空")
    if len(value.encode("utf-8")) > MAX_COMPONENT_BYTES:
        raise ValueError(f"名称超过 {MAX_COMPONENT_BYTES} 字节: {value[:40]}…")
    return value


def validate_title(title: str) -> str:
    if not title or title.strip() in {".", ".."}:
        raise ValueError("请提供有效标题")
    if len(title) > 200 or any(ord(char) < 32 for char in title) or "/" in title or "\\" in title:
        raise ValueError("标题包含不安全字符")
    return sanitize_component(title)


def resolve_path(value: str | Path) -> Path:
    return Path(os.path.expandvars(str(value))).expanduser().resolve(strict=False)


def configured_download_root(config: dict) -> Path | None:
    value = os.environ.get("MEDIA_DOWNLOADER_DOWNLOAD_DIR") or config.get("downloadDir")
    return resolve_path(value) if value else None


def contains_path(parent: Path, child: Path) -> bool:
    return child == parent or child.is_relative_to(parent)


def paths_overlap(left: Path, right: Path) -> bool:
    return contains_path(left, right) or contains_path(right, left)


def require_mounted_volume(path: Path, label: str) -> None:
    parts = path.parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        volume_root = Path("/Volumes") / parts[2]
        if not os.path.ismount(volume_root):
            raise RuntimeError(f"{label}所在磁盘未挂载: {volume_root}")


def require_target_root(path: Path) -> None:
    forbidden = {Path("/"), Path.home().resolve(), Path("/Volumes")}
    if path in forbidden:
        raise RuntimeError(f"目标目录范围过大，拒绝使用: {path}")
    require_mounted_volume(path, "目标目录")
    if not path.is_dir():
        raise RuntimeError(f"目标预设目录不可用: {path}")
    if not os.access(path, os.W_OK):
        raise RuntimeError(f"目标预设目录不可写: {path}")


def require_work_root(path: Path, label: str) -> None:
    if path in {Path("/"), Path.home().resolve(), Path("/Volumes")}:
        raise RuntimeError(f"{label}范围过大，拒绝使用: {path}")
    require_mounted_volume(path, label)
    existing = path
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    if not existing.is_dir() or not os.access(existing, os.W_OK):
        raise RuntimeError(f"{label}不可写: {path}")


def validate_download_root(base_root: Path, download_root: Path) -> None:
    require_work_root(download_root, "下载成品目录")
    work_parent = (base_root / ".media-downloader-work").resolve(strict=False)
    if contains_path(work_parent, download_root.resolve(strict=False)):
        raise RuntimeError(f"下载成品目录不得位于任务工作区内: {download_root}")


def directory_identity(path: Path) -> tuple[int, int]:
    stat = path.lstat()
    return stat.st_dev, stat.st_ino


def ensure_target_parent(ctx: dict, parent: Path) -> None:
    root = ctx["targetRoot"]
    require_target_root(root)
    if directory_identity(root) != ctx["targetIdentity"]:
        raise RuntimeError(f"目标目录在任务期间发生变化: {root}")
    try:
        relative = parent.relative_to(root)
    except ValueError as exc:
        raise RuntimeError(f"归档目标逃逸: {parent}") from exc
    current = root
    for part in relative.parts:
        current = current / part
        try:
            current.mkdir()
        except FileExistsError:
            pass
        if current.is_symlink() or not current.is_dir() or not current.resolve().is_relative_to(root):
            raise RuntimeError(f"归档目录不安全: {current}")
    if directory_identity(root) != ctx["targetIdentity"]:
        raise RuntimeError(f"目标目录在任务期间发生变化: {root}")


def normalize_year(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"年份无效: {value}") from exc
    if not 1000 <= year <= 2999:
        raise ValueError(f"年份超出范围: {year}")
    return year


def canonical_name(title: str, year: int | None) -> str:
    title = sanitize_component(title)
    if year and not re.search(rf"\({year}\)$", title):
        return f"{title} ({year})"
    return title


def pipeline_task_id(ctx: dict, source: str) -> str:
    # 下载/转换/整理任务：身份含来源，同标题换源重下互不覆盖
    digest = hashlib.sha256(f"{ctx['mediaType']}\0{ctx['canonical']}\0{ctx['targetRoot']}\0{source}".encode()).hexdigest()[:12]
    return f"{ctx['mediaType']}-{digest}"


def default_profile_name(config: dict, media_type: str) -> str:
    return str(config["defaultProfiles"][media_type])


def select_profile(config: dict, media_type: str, name: str | None) -> tuple[str, dict]:
    profiles = config.get("profiles", {})
    name = name or default_profile_name(config, media_type)
    profile = profiles.get(name) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise RuntimeError(f"转码预设不存在: {name}")
    if profile.get("type", media_type) != media_type:
        raise RuntimeError(f"预设 {name} 不适用于 {media_type}")
    container = str(profile.get("container", "mp4")).lower().lstrip(".")
    if container not in OUTPUT_CONTAINERS:
        raise RuntimeError(f"预设 {name} 容器不受支持: {container}")
    return name, {**profile, "container": container}


def select_target(config: dict, profile: dict, requested: str | None) -> tuple[str, Path]:
    env_target = os.environ.get("MEDIA_DOWNLOADER_TARGET_DIR")
    if env_target:
        return "environment", resolve_path(env_target)
    targets = config.get("targets", {})
    name = requested or profile.get("target")
    if name:
        raw = targets.get(name) if isinstance(targets, dict) else None
        if isinstance(raw, dict):
            raw = raw.get("path")
        if not raw:
            raise RuntimeError(f"目标预设不存在: {name}")
        return str(name), resolve_path(raw)
    raise RuntimeError("未配置目标预设")


def select_naming(config: dict, profile: dict, media_type: str, requested: str | None) -> tuple[str, dict]:
    name = requested or profile.get("naming") or config.get("defaultNaming") or "plex"
    presets = config.get("namingPresets", {})
    preset = presets.get(name) if isinstance(presets, dict) else None
    settings = preset.get(media_type) if isinstance(preset, dict) else None
    if not isinstance(settings, dict):
        raise RuntimeError(f"命名预设不存在或不支持 {media_type}: {name}")
    required = {"showDir", "episodeFile", "seasonDir"} if media_type == "tv" else {"showDir", "movieFile"}
    missing = sorted(required - settings.keys())
    if missing:
        raise RuntimeError(f"命名预设 {name} 缺少: {', '.join(missing)}")
    return str(name), settings


def render_path(template: str, fields: dict) -> Path:
    try:
        rendered = str(template).format_map(fields)
    except (KeyError, ValueError) as exc:
        raise RuntimeError(f"命名模板无效: {template}: {exc}") from exc
    raw = Path(rendered)
    if raw.is_absolute() or any(part in {"", ".", ".."} for part in raw.parts):
        raise RuntimeError(f"命名模板产生不安全路径: {rendered}")
    return Path(*(sanitize_component(part) for part in raw.parts))


def metadata_from_file(path: str | None) -> dict:
    if not path:
        return {}
    resolved = resolve_path(path)
    if not resolved.is_file():
        raise RuntimeError(f"metadata JSON 文件不存在或不是普通文件: {resolved}")
    try:
        data = json.loads(resolved.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"metadata JSON 文件无效: {resolved}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError("metadata JSON 必须是对象")
    return data


def read_response(response, limit: int, label: str) -> bytes:
    payload = response.read(limit + 1)
    if len(payload) > limit:
        raise RuntimeError(f"{label} 响应超过 {limit // (1024 * 1024)}MB")
    return payload


def _normalized_hostname(hostname: str) -> str:
    hostname = hostname.rstrip(".")
    try:
        address = ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        try:
            return hostname.encode("idna").decode("ascii").casefold()
        except UnicodeError as exc:
            raise RuntimeError("外部请求主机名无效") from exc
    return address.compressed.casefold()


def _http_endpoint(url: str) -> tuple[str, str, int]:
    try:
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme.casefold()
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
        port = parsed.port
    except ValueError as exc:
        raise RuntimeError("外部请求 URL 无效") from exc
    if scheme not in {"http", "https"} or not hostname or username or password:
        raise RuntimeError("外部请求 URL 无效")
    return scheme, _normalized_hostname(hostname), port or (443 if scheme == "https" else 80)


def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None) is not None:
        address = address.ipv4_mapped
    return bool(address.is_global)


def validate_public_http_url(url: str) -> str:
    """Reject literal or DNS-resolved local/private HTTP(S) destinations."""
    _scheme, hostname, port = _http_endpoint(url)
    try:
        ipaddress.ip_address(hostname)
        addresses = [hostname]
    except ValueError:
        try:
            resolved = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise RuntimeError("外部请求主机无法解析") from exc
        addresses = sorted({str(item[4][0]) for item in resolved if item[4]})
    if not addresses or any(not _is_public_address(address) for address in addresses):
        raise RuntimeError("外部请求目标不得指向本地或内网地址")
    return url


def validate_redirect_target(original_url: str, target_url: str, *, allow_private: bool = True) -> str:
    target_url = urllib.parse.urljoin(original_url, target_url)
    old_scheme, old_host, old_port = _http_endpoint(original_url)
    new_scheme, new_host, new_port = _http_endpoint(target_url)
    upgrade_port = old_scheme == "http" and new_scheme == "https" and old_port == 80 and new_port == 443
    if old_host != new_host or (old_port != new_port and not upgrade_port) or (old_scheme == "https" and new_scheme != "https"):
        raise RuntimeError("禁止外部请求跨主机或 HTTPS 降级重定向")
    if not allow_private:
        validate_public_http_url(target_url)
    return target_url


class SameHostRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def __init__(self, allow_private: bool):
        super().__init__()
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url = validate_redirect_target(req.full_url, newurl, allow_private=self.allow_private)
        return super().redirect_request(req, fp, code, msg, headers, safe_url)


HTTP_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), SameHostRedirectHandler(allow_private=True)
)
PUBLIC_HTTP_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), SameHostRedirectHandler(allow_private=False)
)


def http_open(request, timeout: int, *, allow_private: bool = False):
    if not allow_private:
        validate_public_http_url(request.full_url)
    opener = HTTP_OPENER if allow_private else PUBLIC_HTTP_OPENER
    return opener.open(request, timeout=timeout)


def http_json(url: str, params: dict, headers: dict | None = None, timeout: int = 20):
    query = urllib.parse.urlencode({key: value for key, value in params.items() if value not in (None, "")})
    request = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with http_open(request, timeout=timeout) as response:
            return json.loads(read_response(response, 5 * 1024 * 1024, urllib.parse.urlsplit(url).netloc).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"{urllib.parse.urlsplit(url).netloc} 连接失败: {exc.reason}") from exc


def tmdb_auth(config: dict) -> tuple[dict, dict] | None:
    metadata_config = config.get("metadata", {})
    key_env = str(metadata_config.get("apiKeyEnv", "TMDB_API_KEY"))
    api_key = os.environ.get(key_env, "")
    if not api_key:
        return None
    # TMDB read tokens use Bearer auth; v3 API keys use the query parameter.
    if api_key.startswith("eyJ"):
        return {"Authorization": f"Bearer {api_key}"}, {}
    return {}, {"api_key": api_key}


def fetch_tmdb(config: dict, media_type: str, title: str, year: int | None, season: int | None = None) -> dict:
    metadata_config = config.get("metadata", {})
    auth_info = tmdb_auth(config)
    if not auth_info:
        return {}
    auth, auth_params = auth_info
    language = metadata_config.get("language", "zh-CN")
    kind = "tv" if media_type == "tv" else "movie"
    # 用户常输入带年份的标题（"The Odyssey 2026"），TMDB 的 query 是全文匹配会 0 命中；
    # 剥离末尾年份单独走 year 过滤参数，标题回到干净检索词。
    query = title
    match = re.match(r"^(?P<name>.+?)(?:\s+|\s*[\(\[])(?P<year>(?:19|20)\d{2})[\)\]]?$", title.strip())
    if match:
        query = match.group("name").strip()
        if year is None:
            year = int(match.group("year"))
    params = {**auth_params, "language": language, "query": query}
    params["first_air_date_year" if kind == "tv" else "year"] = year
    search = http_json(f"https://api.themoviedb.org/3/search/{kind}", params, auth)
    date_key = "first_air_date" if kind == "tv" else "release_date"
    name_key = "name" if kind == "tv" else "title"
    original_key = "original_name" if kind == "tv" else "original_title"
    results = [entry for entry in (search.get("results") or []) if isinstance(entry, dict) and entry.get("id")] if isinstance(search, dict) else []
    if not results:
        return {}
    # 同名优先、其次热度：TMDB 是全文检索，短标题（如中文剧名）容易把同名热门条目排到前面。
    wanted = re.sub(r"\W", "", query).casefold()
    item = max(results, key=lambda entry: (
        int(re.sub(r"\W", "", str(entry.get(name_key) or entry.get(original_key) or "")).casefold() == wanted),
        float(entry.get("popularity") or 0),
    ))
    tmdb_id = item.get("id")
    detail = http_json(
        f"https://api.themoviedb.org/3/{kind}/{tmdb_id}",
        {**auth_params, "language": language, "append_to_response": "external_ids,credits"},
        auth,
    )
    date = detail.get(date_key) or item.get(date_key) or ""
    externals = detail.get("external_ids", {}) if isinstance(detail.get("external_ids"), dict) else {}
    credits = detail.get("credits", {}) if isinstance(detail.get("credits"), dict) else {}
    crew = credits.get("crew", []) if isinstance(credits.get("crew"), list) else []
    countries = detail.get("production_countries", []) if isinstance(detail.get("production_countries"), list) else []
    episodes = []
    season_poster_url = ""
    if kind == "tv" and season is not None:
        try:
            season_detail = http_json(
                f"https://api.themoviedb.org/3/tv/{tmdb_id}/season/{season}",
                {**auth_params, "language": language}, auth,
            )
            if season_detail.get("poster_path"):
                season_poster_url = f"https://image.tmdb.org/t/p/original{season_detail['poster_path']}"
            for episode in season_detail.get("episodes", []) if isinstance(season_detail, dict) else []:
                episode_crew = episode.get("crew", []) if isinstance(episode.get("crew"), list) else []
                episodes.append({
                    "season": int(episode.get("season_number", season)),
                    "episode": int(episode["episode_number"]),
                    "title": episode.get("name") or "",
                    "plot": episode.get("overview") or "",
                    "aired": episode.get("air_date") or "",
                    "runtime": episode.get("runtime"),
                    "rating": episode.get("vote_average"),
                    "directors": [person.get("name") for person in episode_crew if person.get("job") == "Director" and person.get("name")],
                    "writers": [person.get("name") for person in episode_crew if person.get("department") == "Writing" and person.get("name")],
                    "ids": {"tmdb": episode.get("id")},
                    "thumbUrl": f"https://image.tmdb.org/t/p/original{episode.get('still_path')}" if episode.get("still_path") else "",
                })
        except (KeyError, TypeError, ValueError, RuntimeError) as exc:
            print(f"警告: TMDB 第 {season} 季分集详情查询失败: {exc}", file=sys.stderr)
    return {
        "title": detail.get(name_key) or item.get(name_key),
        "originalTitle": detail.get(original_key) or item.get(original_key),
        "year": int(date[:4]) if str(date)[:4].isdigit() else None,
        "premiered": date,
        "plot": detail.get("overview") or item.get("overview") or "",
        "tagline": detail.get("tagline") or "",
        "rating": detail.get("vote_average"),
        "ratingVotes": detail.get("vote_count"),
        "ratingSource": "themoviedb",
        "runtime": detail.get("runtime") or next(iter(detail.get("episode_run_time") or []), None),
        "status": detail.get("status") or "",
        "genres": [genre.get("name") for genre in detail.get("genres", []) if genre.get("name")],
        "countries": [country.get("name") for country in countries if country.get("name")],
        "directors": [person.get("name") for person in crew if person.get("job") == "Director" and person.get("name")],
        "writers": [person.get("name") for person in crew if person.get("department") == "Writing" and person.get("name")],
        "actors": [{"name": person.get("name"), "role": person.get("character")} for person in (credits.get("cast") or [])[:20] if person.get("name")],
        "studio": next((company.get("name") for company in detail.get("production_companies", []) if company.get("name")), ""),
        "ids": {"tmdb": tmdb_id, "imdb": externals.get("imdb_id"), "tvdb": externals.get("tvdb_id")},
        "posterUrl": f"https://image.tmdb.org/t/p/original{detail.get('poster_path')}" if detail.get("poster_path") else "",
        "fanartUrl": f"https://image.tmdb.org/t/p/original{detail.get('backdrop_path')}" if detail.get("backdrop_path") else "",
        "seasonNumber": season,
        "seasonPosterUrl": season_poster_url,
        "episodes": episodes,
    }


def fetch_tvmaze(title: str, season: int | None = None) -> dict:
    payload = http_json("https://api.tvmaze.com/search/shows", {"q": title})
    candidates = [item.get("show") for item in payload if isinstance(item, dict) and isinstance(item.get("show"), dict)] if isinstance(payload, list) else []
    if not candidates:
        return {}
    normalized = re.sub(r"\W", "", title).casefold()
    show = max(candidates, key=lambda item: int(re.sub(r"\W", "", str(item.get("name", ""))).casefold() == normalized) * 100 + int(bool(item.get("image"))))
    premiered = show.get("premiered") or ""
    image = show.get("image") if isinstance(show.get("image"), dict) else {}
    externals = show.get("externals") if isinstance(show.get("externals"), dict) else {}
    summary = re.sub(r"<[^>]+>", "", show.get("summary") or "")
    episodes = []
    if season is not None and show.get("id"):
        try:
            items = http_json(f"https://api.tvmaze.com/shows/{show['id']}/episodes", {})
            episodes = [{
                "season": int(item["season"]), "episode": int(item["number"]),
                "title": item.get("name") or "", "plot": re.sub(r"<[^>]+>", "", item.get("summary") or ""),
                "aired": item.get("airdate") or "", "runtime": item.get("runtime"),
                "ids": {"tvmaze": item.get("id")},
            } for item in items if isinstance(item, dict) and item.get("season") == season and item.get("number")]
        except (TypeError, ValueError, RuntimeError) as exc:
            print(f"警告: TVMaze 第 {season} 季分集详情查询失败: {exc}", file=sys.stderr)
    return {
        "title": show.get("name"),
        "originalTitle": show.get("name"),
        "year": int(premiered[:4]) if premiered[:4].isdigit() else None,
        "premiered": premiered,
        "plot": summary,
        "genres": show.get("genres", []),
        "studio": (show.get("network") or show.get("webChannel") or {}).get("name", ""),
        "ids": {"tvmaze": show.get("id"), "imdb": externals.get("imdb"), "tvdb": externals.get("thetvdb")},
        "posterUrl": image.get("original") or image.get("medium") or "",
        "episodes": episodes,
    }


def resolve_metadata(config: dict, args) -> dict:
    supplied = metadata_from_file(args.metadata)
    # 识别词作用于检索词，让 "狂飙.全39集" 这类标题能命中 TMDB；不改写 metadata.title 存储
    query_title, episode_offset = apply_custom_words(config, args.media_type, args.title)
    args.episode_offset = episode_offset
    query_title = query_title or args.title
    fetched = {}
    offline = bool(args.offline or os.environ.get("MEDIA_DOWNLOADER_OFFLINE") == "1")
    metadata_config = config.get("metadata") if isinstance(config.get("metadata"), dict) else {}
    provider = metadata_config.get("provider")
    if not offline and provider == "tmdb":
        try:
            fetched = fetch_tmdb(config, args.media_type, query_title, args.year, args.season if args.media_type == "tv" else None)
        except Exception as exc:
            print(f"警告: TMDB 元数据查询失败: {exc}", file=sys.stderr)
    # An explicit provider=none is a provider contract.  Otherwise TVMaze is
    # opt-in when configured; the old implicit default would surprise local runs.
    tv_fallback = metadata_config.get("tvFallback", "tvmaze" if provider == "tmdb" else None)
    fallback_enabled = provider != "none" and tv_fallback == "tvmaze"
    if not fetched and not offline and args.media_type == "tv" and fallback_enabled:
        try:
            fetched = fetch_tvmaze(query_title, args.season)
        except Exception as exc:
            print(f"警告: TVMaze 元数据查询失败: {exc}", file=sys.stderr)
    metadata = {**fetched, **supplied}
    metadata["title"] = metadata.get("title") or args.title
    if not isinstance(metadata["title"], str) or not metadata["title"].strip():
        raise ValueError("metadata.title 必须是非空字符串")
    metadata["year"] = normalize_year(args.year if args.year is not None else metadata.get("year"))
    metadata["originalTitle"] = metadata.get("originalTitle") or metadata["title"]
    metadata.setdefault("plot", "")
    metadata["premiered"] = metadata.get("premiered") or (f"{metadata['year']}-01-01" if metadata.get("year") else "")
    genres = metadata.get("genres") or []
    if not isinstance(genres, list):
        raise ValueError("metadata.genres 必须是数组")
    metadata["genres"] = genres
    metadata["studio"] = metadata.get("studio") or ""
    for field in ("countries", "tags", "directors", "writers"):
        values = metadata.get(field) or []
        if not isinstance(values, list):
            raise ValueError(f"metadata.{field} 必须是数组")
        metadata[field] = values
    actors = metadata.get("actors") or []
    if not isinstance(actors, list) or any(not isinstance(item, (str, dict)) for item in actors):
        raise ValueError("metadata.actors 必须是字符串或对象数组")
    metadata["actors"] = actors
    ids = metadata.get("ids") or {}
    if not isinstance(ids, dict):
        raise ValueError("metadata.ids 必须是对象")
    metadata["ids"] = ids
    if args.media_type == "tv":
        episodes = metadata.get("episodes") or []
        if not isinstance(episodes, list):
            raise ValueError("metadata.episodes 必须是数组")
        for item in episodes:
            if not isinstance(item, dict):
                raise ValueError("metadata.episodes 每项必须是对象")
            try:
                season = int(item["season"])
                episode = int(item["episode"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("metadata.episodes 每项必须包含整数 season/episode") from exc
            if season < 0 or episode < 1:
                raise ValueError(f"metadata.episodes 季集号无效: S{season:02d}E{episode:02d}")
            for field in ("directors", "writers"):
                if field in item and not isinstance(item[field], list):
                    raise ValueError(f"metadata.episodes.{field} 必须是数组")
            if "ids" in item and not isinstance(item["ids"], dict):
                raise ValueError("metadata.episodes.ids 必须是对象")
            item["season"], item["episode"] = season, episode
        metadata["episodes"] = episodes
    return metadata


def build_context(config: dict, args, source: str) -> dict:
    title = validate_title(args.title)
    profile_name, profile = select_profile(config, args.media_type, args.profile)
    metadata = resolve_metadata(config, args)
    metadata_config = config.setdefault("metadata", {})
    offline = bool(args.offline or os.environ.get("MEDIA_DOWNLOADER_OFFLINE") == "1")
    if metadata_config.get("requireArtwork") and not metadata.get("posterPath") and not metadata.get("posterUrl"):
        key_env = str(metadata_config.get("apiKeyEnv", "TMDB_API_KEY"))
        if offline or not os.environ.get(key_env):
            metadata_config["requireArtwork"] = False
            reason = "离线模式" if offline else "未配置元数据 API 凭据"
            print(f"警告: {reason}，requireArtwork 降级为海报可选", file=sys.stderr)
    canonical = canonical_name(metadata.get("title") or title, metadata.get("year"))
    naming_name, naming = select_naming(config, profile, args.media_type, args.naming)
    base_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_BASE_DIR") or config.get("baseDir") or (SKILL_DIR / "work"))
    state_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_STATE_DIR") or config.get("stateDir") or (base_root / ".state"))
    download_root = None if args.no_deliver else configured_download_root(config)
    if args.no_archive:
        target_name, target_root = ("download", download_root) if download_root is not None else ("work", base_root)
    else:
        target_name, target_root = select_target(config, profile, args.target)
    require_work_root(base_root, "工作目录")
    require_work_root(state_root, "状态目录")
    if args.no_archive and download_root is not None:
        validate_download_root(base_root, download_root)
    elif not args.no_archive:
        require_target_root(target_root)
        if paths_overlap(base_root, target_root):
            raise RuntimeError(f"工作区与目标目录不得重叠: {base_root} / {target_root}")
        if paths_overlap(state_root, target_root):
            raise RuntimeError(f"状态目录与目标目录不得重叠: {state_root} / {target_root}")
    identifier = pipeline_task_id({"mediaType": args.media_type, "canonical": canonical, "targetRoot": target_root}, source)
    work_parent = base_root / ".media-downloader-work"
    work_root = work_parent / identifier
    if not contains_path(work_parent.resolve(strict=False), work_root.resolve(strict=False)):
        raise RuntimeError("任务工作目录逃逸")
    naming_fields = {
        "title": sanitize_component(metadata.get("title") or title),
        "canonical": canonical,
        "year": metadata.get("year") or "",
        "ext": profile["container"],
    }
    show_subdir = render_path(naming["showDir"], naming_fields)
    # no-archive 也让 output 直接是 Plex 就绪结构（套片名目录），拖进库即用，无需手动建目录
    output_root = work_root / "output" / show_subdir if args.no_archive else work_root / "output"
    if args.no_archive:
        target_show = download_root / show_subdir if download_root is not None else output_root
    else:
        target_show = target_root / show_subdir
    if not args.no_archive and not contains_path(target_root, target_show):
        raise RuntimeError("目标目录逃逸")
    return {
        "id": identifier,
        "title": title,
        "canonical": canonical,
        "mediaType": args.media_type,
        "profileName": profile_name,
        "profile": profile,
        "targetName": target_name,
        "namingName": naming_name,
        "naming": naming,
        "namingFields": naming_fields,
        "targetRoot": target_root,
        "targetIdentity": None if args.no_archive else directory_identity(target_root),
        "targetShow": target_show,
        "downloadRoot": download_root,
        "baseRoot": base_root,
        "stateRoot": state_root,
        "workRoot": work_root,
        "sourceRoot": work_root / "source",
        "outputRoot": output_root,
        "marker": work_root / ".media-downloader-owned.json",
        "logPath": state_root / "logs" / f"{identifier}.log",
        "metadata": metadata,
        "args": args,
        "config": config,
    }


def local_source_snapshot(source: str) -> dict | None:
    """Return a cheap, deterministic snapshot for a local source.

    The snapshot deliberately uses inode/size/mtime rather than hashing an entire
    media file on every retry.  It still catches replacement, truncation, rename,
    sidecar, and directory-content changes without making a multi-gigabyte local
    adopt pay an extra full read before processing starts.
    """
    if not is_plausible_path(source):
        return None
    path = resolve_path(source)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"kind": "missing", "path": str(path)}

    def record(item: Path, relative: str) -> tuple:
        item_info = item.lstat()
        mode = stat.S_IMODE(item_info.st_mode)
        if stat.S_ISLNK(item_info.st_mode):
            return ("symlink", relative, os.readlink(item), mode)
        if stat.S_ISREG(item_info.st_mode):
            return ("file", relative, item_info.st_ino, item_info.st_size, item_info.st_mtime_ns, mode)
        if stat.S_ISDIR(item_info.st_mode):
            return ("directory", relative, item_info.st_ino, item_info.st_mtime_ns, mode)
        return ("other", relative, item_info.st_ino, item_info.st_size, item_info.st_mtime_ns, mode)

    if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        records = [record(path, path.name)]
        if stat.S_ISREG(info.st_mode) and path.suffix.lower() in VIDEO_EXTS:
            # copy_sidecars consumes same-stem subtitles; artwork inference also
            # scans these conventional shared names. Track both on local retry.
            artwork_stems = {"poster", "folder", "cover", "default", "movie", "fanart", "backdrop", "background", "art", "banner", "clearlogo", "logo"}
            for sibling in sorted(path.parent.iterdir(), key=lambda item: item.name):
                if (
                    sibling != path
                    and is_safe_file(path.parent, sibling)
                    and (
                        (sibling.name.startswith(f"{path.stem}.") and sibling.suffix.lower() in SUBTITLE_EXTS)
                        or (sibling.stem.casefold() in artwork_stems and sibling.suffix.lower() in IMAGE_EXTS)
                    )
                ):
                    records.append(record(sibling, sibling.name))
        encoded = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        result = {"kind": "file", "path": str(path), "record": records[0]}
        if len(records) > 1:
            result["siblingsDigest"] = hashlib.sha256(encoded).hexdigest()
        return result
    if not stat.S_ISDIR(info.st_mode):
        return {"kind": "other", "path": str(path), "record": record(path, path.name)}

    records = [record(path, ".")]
    for current, directories, files in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_directories = []
        for name in sorted(directories):
            child = current_path / name
            if child.is_symlink():
                records.append(record(child, str(child.relative_to(path))))
            else:
                kept_directories.append(name)
        directories[:] = kept_directories
        for name in sorted(files):
            child = current_path / name
            records.append(record(child, str(child.relative_to(path))))
    encoded = json.dumps(records, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {
        "kind": "directory",
        "path": str(path),
        "entryCount": len(records),
        "digest": hashlib.sha256(encoded).hexdigest(),
    }


def source_fingerprint(
    ctx: dict,
    source: str,
    *,
    include_track_options: bool = True,
    include_new_track_options: bool = True,
) -> str:
    payload = {
        "source": source,
        "localSource": local_source_snapshot(source),
        "canonical": ctx["canonical"],
        "mediaType": ctx["mediaType"],
        "profile": ctx["profile"],
        "naming": ctx["naming"],
        "metadata": ctx["metadata"],
        "metadataPolicy": ctx["config"].get("metadata", {}),
        "downloader": ctx["args"].downloader,
        "copyOriginal": ctx["args"].copy_original,
        "season": ctx["args"].season,
        "episode": ctx["args"].episode,
        "playlist": ctx["args"].playlist,
        "format": getattr(ctx["args"], "format", None),
        "cookies": getattr(ctx["args"], "cookies", None),
        "writeSubs": bool(getattr(ctx["args"], "write_subs", False)),
        "subtitleLanguages": subtitle_languages(ctx["config"], ctx["args"]),
    }
    if include_track_options:
        payload.update({
            "burnSubtitle": getattr(ctx["args"], "burn_subtitle", None),
            "burnSidecar": getattr(ctx["args"], "burn_sidecar", None),
            "audioTracks": getattr(ctx["args"], "audio_tracks", None),
        })
        if include_new_track_options:
            for key, attribute in (
                ("burnSubtitleLanguage", "burn_subtitle_lang"),
                ("subtitleFont", "sub_font"),
                ("subtitleFontSize", "sub_size"),
                ("subtitleMarginV", "sub_margin_v"),
            ):
                value = getattr(ctx["args"], attribute, None)
                if value is not None:
                    payload[key] = value
    value = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode()).hexdigest()


def remove_owned_work(ctx: dict) -> None:
    require_mounted_volume(ctx["baseRoot"], "工作目录")
    work = ctx["workRoot"].resolve()
    parent = (ctx["baseRoot"] / ".media-downloader-work").resolve()
    marker = ctx["marker"]
    ownership = read_json(marker, {}) if marker.exists() else {}
    if not work.is_relative_to(parent) or work == parent or ownership.get("taskId") != ctx["id"]:
        raise RuntimeError(f"拒绝清理未验证目录: {work}")
    shutil.rmtree(work)


def prepare_download_root(ctx: dict) -> None:
    root = ctx["downloadRoot"]
    validate_download_root(ctx["baseRoot"], root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    require_target_root(root)
    ctx["targetIdentity"] = directory_identity(root)


def ensure_work(ctx: dict, source: str) -> None:
    if ctx["args"].no_archive and ctx["downloadRoot"] is not None:
        prepare_download_root(ctx)
    work = ctx["workRoot"]
    marker = ctx["marker"]
    fingerprint = source_fingerprint(ctx, source)
    work_fingerprint = source_fingerprint(ctx, source, include_track_options=False)
    legacy_fingerprint = source_fingerprint(ctx, source, include_new_track_options=False)
    work_parent = ctx["baseRoot"] / ".media-downloader-work"
    require_mounted_volume(work_parent, "工作目录")
    work_parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if work_parent.is_symlink() or not work_parent.is_dir():
        raise RuntimeError(f"工作目录不安全: {work_parent}")
    os.chmod(work_parent, 0o700)
    if work.exists() and ctx["args"].reset_work:
        remove_owned_work(ctx)
    if work.exists():
        existing = read_json(marker, {}) if marker.exists() else {}
        if existing.get("taskId") != ctx["id"]:
            raise RuntimeError(f"拒绝接管无所有权标记的工作目录: {work}")
        if existing.get("workFingerprint"):
            compatible = existing.get("workFingerprint") == work_fingerprint
        else:
            # Upgrade markers written before workFingerprint existed. The legacy
            # fingerprint intentionally retains the old track-selection fields.
            compatible = existing.get("sourceFingerprint") in {fingerprint, legacy_fingerprint}
        if not compatible:
            raise RuntimeError("失败任务的来源已变化；确认后使用 --reset-work 重建工作区")
        atomic_json(marker, {
            **existing,
            "taskId": ctx["id"],
            "title": ctx["title"],
            "sourceFingerprint": fingerprint,
            "workFingerprint": work_fingerprint,
            "createdAt": existing.get("createdAt") or now(),
        }, private=True)
    else:
        work.mkdir(parents=True, mode=0o700)
        atomic_json(marker, {
            "taskId": ctx["id"], "title": ctx["title"], "sourceFingerprint": fingerprint,
            "workFingerprint": work_fingerprint, "createdAt": now(),
        }, private=True)
    os.chmod(work, 0o700)
    ctx["sourceRoot"].mkdir(parents=True, exist_ok=True, mode=0o700)
    ctx["outputRoot"].mkdir(parents=True, exist_ok=True, mode=0o700)
    require_mounted_volume(ctx["stateRoot"], "状态目录")
    ctx["stateRoot"].mkdir(parents=True, exist_ok=True, mode=0o700)
    for path in (ctx["sourceRoot"], ctx["outputRoot"]):
        os.chmod(path, 0o700)
    ensure_private_file(ctx["logPath"])


@contextlib.contextmanager
def task_lock(ctx: dict):
    path = ctx["stateRoot"] / f"{ctx['id']}.lock"
    require_mounted_volume(path, "状态目录")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(f"任务锁不安全: {path}")
        os.fchmod(descriptor, 0o600)
        os.set_blocking(descriptor, True)
        handle = os.fdopen(descriptor, "a+", encoding="utf-8")
        descriptor = -1
        with handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"任务已在运行: {ctx['title']}") from exc
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()))
            handle.flush()
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def log(ctx: dict, message: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {message}"
    print(line, flush=True)
    require_mounted_volume(ctx["stateRoot"], "状态目录")
    ensure_private_file(ctx["logPath"])
    with open(ctx["logPath"], "a", encoding="utf-8", errors="replace") as handle:
        handle.write(line + "\n")


def redacted_source(source: str) -> str:
    if source.startswith("magnet:"):
        match = re.search(r"btih:([A-Za-z0-9]+)", source)
        return f"magnet:{match.group(1)[:12] if match else 'provided'}"
    parsed = urllib.parse.urlsplit(source)
    if parsed.scheme in {"http", "https"}:
        host = parsed.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        netloc = f"{host}:{parsed.port}" if parsed.port else host
        return f"{parsed.scheme}://{netloc}/…"
    return str(Path(source).expanduser())


def redacted_path(path: str | os.PathLike | None) -> str:
    return "<redacted>" if path else ""


# macOS 路径总长通常上限 1024 字节、单个组件上限 255 字节；两者都要检查，
# 否则 827 字节的 magnet 会被当成一个合法路径组件并在 stat 时触发 ENAMETOOLONG。
def is_plausible_path(value: str) -> bool:
    if urllib.parse.urlsplit(value).scheme.casefold() in {"magnet", "http", "https"}:
        return False
    return (
        "\x00" not in value
        and len(os.fsencode(value)) <= 1024
        and all(len(os.fsencode(part)) <= 255 for part in Path(value).parts)
    )


def validate_source(source: str, allow_local: bool = True) -> str:
    if not source or source != source.strip() or any(ord(char) < 32 for char in source):
        raise RuntimeError("来源包含不安全控制字符")
    if source.startswith("magnet:"):
        parsed = urllib.parse.urlsplit(source)
        if "xt=urn:btih:" not in parsed.query.casefold():
            raise RuntimeError("magnet 来源缺少 BTIH")
        return source
    local = Path(source).expanduser() if is_plausible_path(source) else None
    if allow_local and local is not None and local.exists():
        return source
    parsed = urllib.parse.urlsplit(source)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError("来源只允许本地路径、magnet 或 HTTP(S)")
    if parsed.username or parsed.password:
        raise RuntimeError("来源 URL 不得内嵌用户名或密码")
    return source


def signal_handler(_signum, _frame):
    global STOP_REQUESTED
    STOP_REQUESTED = True


def scrub_source_text(text: str, source: str) -> str:
    text = text.replace(source, redacted_source(source))
    parsed = urllib.parse.urlsplit(source)
    if parsed.scheme in {"http", "https"}:
        parts = {parsed.query, urllib.parse.unquote(parsed.query), parsed.fragment, urllib.parse.unquote(parsed.fragment)}
        path = parsed.path.lstrip("/")
        if len(path) > 1:
            parts.update({path, urllib.parse.unquote(path)})
        parts.update(value for _key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True) if len(value) > 2)
        for part in sorted((part for part in parts if part), key=len, reverse=True):
            text = text.replace(part, "…")
        text = re.sub(r"https?://[^\s\"']+", lambda match: redacted_source(match.group(0)), text)
    return text


def scrub_log(path: Path, secrets: list[str]) -> None:
    secrets = [value for value in secrets if value]
    if not secrets or not path.exists():
        return
    # mkstemp 直接以 0600 创建，避免重写期间出现一个默认权限、可被他人读取的日志副本。
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".scrub", dir=path.parent)
    temp = Path(temp_name)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as source, os.fdopen(descriptor, "w", encoding="utf-8") as target:
            for line in source:
                for secret in secrets:
                    line = scrub_source_text(line, secret)
                target.write(line)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def log_tail(path: Path, lines: int = 5, limit: int = 600) -> str:
    """已脱敏日志的最后几行非空内容；读取失败或为空时返回空串。"""
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    tail = [line.strip() for line in content.splitlines() if line.strip()][-lines:]
    return " | ".join(tail)[:limit]


def run_child(ctx: dict, command: list[str], operation: str, timeout_seconds: int | None = None, redactions: list[str] | None = None) -> None:
    require_mounted_volume(ctx["stateRoot"], "状态目录")
    ensure_private_file(ctx["logPath"])
    status_update(ctx["id"], phase=operation, currentOperation=operation, childPid=None, childExecutable=None)
    code = -1
    try:
        with open(ctx["logPath"], "a", encoding="utf-8", errors="replace") as handle:
            child = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                status_update(ctx["id"], childPid=child.pid, childExecutable=str(command[0]))
                started = time.monotonic()
                while child.poll() is None:
                    if STOP_REQUESTED:
                        raise InterruptedError("任务已停止")
                    if timeout_seconds and time.monotonic() - started > timeout_seconds:
                        raise TimeoutError(f"{operation} 超时")
                    time.sleep(0.25)
                code = child.returncode
            finally:
                stop_child(child)
    finally:
        scrub_log(ctx["logPath"], redactions or [])
    status_update(ctx["id"], childPid=None, childExecutable=None)
    if STOP_REQUESTED:
        raise InterruptedError("任务已停止")
    if code != 0:
        hint = ""
        if os.path.basename(str(command[0])) == "aria2c" and code in ARIA2_EXIT_HINTS:
            hint = f"（{ARIA2_EXIT_HINTS[code]}）"
        tail = log_tail(ctx["logPath"])
        summary = f"，日志末尾: {tail}" if tail else ""
        raise RuntimeError(f"{operation} 失败，退出码 {code}{hint}{summary}，日志: {ctx['logPath']}")


def stop_child(process: subprocess.Popen) -> None:
    pgid = process.pid
    if process.poll() is not None and not process_group_running(pgid):
        return
    signal_owned_child(pgid, "", signal.SIGTERM, verified=True)
    deadline = time.monotonic() + 10
    while process_group_running(pgid) and time.monotonic() < deadline:
        process.poll()
        time.sleep(0.1)
    if process_group_running(pgid):
        signal_owned_child(pgid, "", signal.SIGKILL, verified=True)
        deadline = time.monotonic() + 10
        while process_group_running(pgid) and time.monotonic() < deadline:
            process.poll()
            time.sleep(0.1)
    if process_group_running(pgid):
        raise RuntimeError(f"进程组未能停止: pgid={pgid}")
    process.wait()


def process_group_running(pid: int) -> bool:
    """Return whether a process group has any non-zombie members; unknown is live."""
    try:
        os.killpg(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    except OSError:
        return True
    try:
        result = subprocess.run(["ps", "-A", "-o", "pgid=,stat="], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return True
    if result.returncode != 0:
        return True
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].isdigit() and int(fields[0]) == pid and not fields[1].startswith("Z"):
            return True
    return False


def ytdlp_supports_no_remote_components() -> bool:
    # --no-remote-components 从 yt-dlp 2025.11 才有；旧版（含最后一个支持 Python 3.9 的 2025.10）不认识会 exit 2。
    # 旧版没有远程组件机制，不加该参数本身即安全。
    try:
        output = subprocess.run(
            ["yt-dlp", "--version"], capture_output=True, text=True, timeout=10, check=True
        ).stdout.strip()
        parts = output.split(".")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return (int(parts[0]), int(parts[1])) >= (2025, 11)
    except Exception:
        pass
    return False


def ytdlp_auth_args(value: str | None) -> list[str]:
    if not value:
        return []
    if value != value.strip() or any(ord(char) < 32 for char in value):
        raise RuntimeError("--cookies 包含不安全控制字符")
    browser = re.split(r"[+:]", value, maxsplit=1)[0].casefold()
    if browser in YTDLP_BROWSERS:
        return ["--cookies-from-browser", value]
    expanded = os.path.expandvars(str(Path(value).expanduser()))
    path = Path(os.path.abspath(expanded))
    try:
        require_private_input(path, "--cookies 文件", 10 * 1024 * 1024)
    except OSError as exc:
        raise RuntimeError(f"--cookies 文件无法安全读取: {path}") from exc
    return ["--cookies", str(path)]


def ytdlp_base_command(cookies: str | None = None) -> list[str]:
    command = ["yt-dlp", "--ignore-config"]
    if ytdlp_supports_no_remote_components():
        command.append("--no-remote-components")
    return command + ytdlp_auth_args(cookies)


def validate_ytdlp_format(value: str | None) -> str | None:
    if value and (value != value.strip() or len(value) > 2048 or any(ord(char) < 32 for char in value)):
        raise RuntimeError("--format 无效")
    return value


def validate_subtitle_languages(value: str) -> str:
    codes = [item.strip() for item in str(value).split(",") if item.strip()]
    if not codes:
        raise ValueError("字幕语言不能为空")
    for code in codes:
        if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{1,8})*", code):
            raise ValueError(f"字幕语言代码无效: {code}")
    return ",".join(codes)


def subtitle_languages(config: dict, args) -> str | None:
    if not getattr(args, "write_subs", False):
        return None
    value = (
        getattr(args, "sub_langs", None)
        or config.get("metadata", {}).get("subtitleLanguages")
        or config.get("metadata", {}).get("language")
        or "zh-CN"
    )
    return validate_subtitle_languages(value)


def probe_summary(data: dict, playlist: bool) -> dict:
    if playlist:
        entries = data.get("entries") if isinstance(data.get("entries"), list) else []
        return {
            "kind": "playlist",
            "id": data.get("id"),
            "title": data.get("title"),
            "entryCount": len(entries),
            "entries": [
                {
                    "index": item.get("playlist_index") or position,
                    "id": item.get("id"),
                    "title": item.get("title"),
                    "duration": item.get("duration"),
                }
                for position, item in enumerate(entries, 1)
                if isinstance(item, dict)
            ],
        }
    formats = data.get("formats") if isinstance(data.get("formats"), list) else []
    return {
        "kind": "video",
        "id": data.get("id"),
        "title": data.get("title"),
        "duration": data.get("duration"),
        "extractor": data.get("extractor_key") or data.get("extractor"),
        "formats": [
            {
                key: item.get(key)
                for key in ("format_id", "ext", "resolution", "fps", "vcodec", "acodec", "filesize", "filesize_approx", "tbr", "protocol")
                if item.get(key) is not None
            }
            for item in formats
            if isinstance(item, dict)
        ],
    }


def is_safe_file(root: Path, path: Path) -> bool:
    return path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve())


def media_files(root: Path) -> list[Path]:
    if root.is_file():
        return [root] if root.suffix.lower() in VIDEO_EXTS and not root.is_symlink() else []
    return sorted(path for path in root.rglob("*") if is_safe_file(root, path) and path.suffix.lower() in VIDEO_EXTS)


def load_candidates() -> dict:
    path = candidate_file()
    with json_lock(path):
        return read_json(path, {})


def save_candidates(entries: list[dict]) -> None:
    path = candidate_file()
    cutoff = time.time() - 7 * 86400
    with json_lock(path):
        data = read_json(path, {})
        data = {key: value for key, value in data.items() if float(value.get("createdEpoch", 0)) >= cutoff}
        for entry in entries:
            data[entry["candidateId"]] = entry
        atomic_json(path, data, private=True)


def torznab_attr(item: ET.Element, name: str):
    for attr in item.findall(".//{*}attr"):
        if attr.attrib.get("name") == name:
            return attr.attrib.get("value")
    return None


def torznab_endpoint(source: dict) -> str:
    base = str(source.get("url", "")).rstrip("/")
    if source.get("type") == "jackett":
        indexer = urllib.parse.quote(str(source.get("indexer", "all")), safe="")
        return f"{base}/api/v2.0/indexers/{indexer}/results/torznab/api"
    return base


def torznab_search(name: str, source: dict, query: str, media_type: str, limit: int, timeout: int | None = None) -> list[dict]:
    key_env = str(source.get("apiKeyEnv", "JACKETT_API_KEY"))
    api_key = os.environ.get(key_env)
    if not api_key:
        raise RuntimeError(f"搜索源 {name} 缺少环境变量 {key_env}")
    url = torznab_endpoint(source)
    if not url.startswith(("http://", "https://")):
        raise RuntimeError(f"搜索源 {name} URL 无效")
    search_type = "tvsearch" if media_type == "tv" else "movie"
    params = {"apikey": api_key, "t": search_type, "q": query}
    if source.get("categories"):
        params["cat"] = ",".join(str(value) for value in source["categories"])
    request = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers={"User-Agent": USER_AGENT})
    try:
        with http_open(request, timeout=timeout or int(source.get("timeoutSeconds", 90)), allow_private=True) as response:
            root = ET.fromstring(read_response(response, 10 * 1024 * 1024, f"Torznab {name}"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Torznab {name} 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Torznab {name} 连接失败: {exc.reason}") from exc
    results = []
    for item in root.findall(".//item")[:limit]:
        enclosure = item.find("enclosure")
        download_url = enclosure.attrib.get("url") if enclosure is not None else ""
        download_url = download_url or item.findtext("link", "")
        if not download_url:
            continue
        try:
            validate_source(download_url, allow_local=False)
        except RuntimeError:
            continue
        title = item.findtext("title", "").strip()
        size_text = torznab_attr(item, "size") or (enclosure.attrib.get("length") if enclosure is not None else "0") or "0"
        seeders_text = torznab_attr(item, "seeders") or "0"
        identifier = hashlib.sha256(f"{name}\0{download_url}".encode()).hexdigest()[:16]
        results.append({
            "candidateId": identifier,
            "source": name,
            "title": title,
            "sizeBytes": int(size_text) if str(size_text).isdigit() else 0,
            "seeders": int(seeders_text) if str(seeders_text).isdigit() else 0,
            "published": item.findtext("pubDate", ""),
            "tracker": torznab_attr(item, "tracker") or "",
            "kind": "torrent",
            "downloadUrl": download_url,
            "createdAt": now(),
            "createdEpoch": time.time(),
        })
    return results


def command_search(args) -> int:
    config = load_config()
    if args.timeout is not None and not 1 <= args.timeout <= 300:
        raise ValueError("timeout 必须在 1-300 秒之间")
    sources = config.get("searchSources", {})
    if not isinstance(sources, dict):
        raise RuntimeError("searchSources 必须是对象")
    selected = args.source or [name for name, value in sources.items() if isinstance(value, dict) and value.get("enabled", True)]
    candidates: list[dict] = []
    browse: list[dict] = []
    errors: list[dict] = []
    limit = max(1, min(args.limit, 100))
    for name in selected:
        source = sources.get(name)
        if not isinstance(source, dict):
            errors.append({"source": name, "error": "搜索源不存在"})
            continue
        try:
            kind = source.get("type")
            if kind in {"jackett", "torznab"}:
                candidates.extend(torznab_search(name, source, args.query, args.media_type, limit, args.timeout))
            elif kind == "web":
                template = str(source.get("urlTemplate", ""))
                if not template:
                    raise RuntimeError("缺少 urlTemplate")
                browse_url = template.replace("{query}", urllib.parse.quote_plus(args.query))
                validate_source(browse_url, allow_local=False)
                browse.append({"source": name, "browseUrl": browse_url, "requiresAgent": True})
            else:
                raise RuntimeError(f"不支持的搜索源类型: {kind}")
        except Exception as exc:
            errors.append({"source": name, "error": str(exc)})
    candidates.sort(key=lambda item: (-item["seeders"], item["title"].casefold()))
    candidates = candidates[:limit]
    save_candidates(candidates)
    public = [{key: value for key, value in item.items() if key not in {"downloadUrl", "createdEpoch"}} for item in candidates]
    print(json.dumps({"query": args.query, "mediaType": args.media_type, "candidates": public, "browse": browse, "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if public or browse else 1


def command_sources(_args) -> int:
    config = load_config()
    public = {}
    for name, source in config.get("searchSources", {}).items():
        public[name] = {key: value for key, value in source.items() if not is_sensitive_name(key)}
    print(json.dumps({"config": str(config_file()), "sources": public}, ensure_ascii=False, indent=2))
    return 0


def command_probe(args) -> int:
    if not shutil.which("yt-dlp"):
        raise RuntimeError("网页媒体探测需要 yt-dlp；请先运行 doctor")
    if bool(args.source) == bool(args.source_file):
        raise RuntimeError("请且仅提供一个来源：位置参数或 --source-file")
    source = args.source
    if args.source_file:
        expanded = os.path.expandvars(str(Path(args.source_file).expanduser()))
        try:
            source = read_private_text(Path(os.path.abspath(expanded)))
        except OSError as exc:
            raise RuntimeError("--source-file 无法安全读取") from exc
    source = validate_source(source, allow_local=False)
    if not 1 <= args.timeout <= 300:
        raise RuntimeError("--timeout 必须在 1-300 秒之间")
    descriptor, batch_name = tempfile.mkstemp(prefix="agent-media-probe-", suffix=".txt")
    batch_path = Path(batch_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(source + "\n")
        command = ytdlp_base_command(args.cookies) + [
            "--simulate", "--dump-single-json",
            "--flat-playlist" if args.playlist else "--no-playlist",
            "--batch-file", str(batch_path),
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"yt-dlp 探测超过 {args.timeout} 秒") from exc
    finally:
        batch_path.unlink(missing_ok=True)
    if result.returncode != 0:
        detail = scrub_source_text((result.stderr or result.stdout or "yt-dlp 探测失败").strip()[-2000:], source)
        raise RuntimeError(detail)
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("yt-dlp 返回了无效 JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("yt-dlp 返回的 JSON 结构无效")
    output = {"source": redacted_source(source), "authenticated": bool(args.cookies), **probe_summary(data, args.playlist)}
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


def external_sidecar_files(video_path: Path) -> list[dict]:
    prefix = f"{video_path.stem}."
    files = []
    if not video_path.parent.is_dir() or video_path.parent.is_symlink():
        return files
    for sidecar in sorted(video_path.parent.iterdir(), key=lambda item: item.name.casefold()):
        if not sidecar.name.startswith(prefix) or sidecar.suffix.lower() not in SUBTITLE_EXTS:
            continue
        if not is_safe_file(video_path.parent, sidecar):
            continue
        probe_error = None
        try:
            info = ffprobe(sidecar)
        except (RuntimeError, json.JSONDecodeError):
            # Bitmap formats (notably VobSub .sub files) are not always
            # independently probeable. Inventory/copy must still succeed.
            info = {"subtitleTracks": []}
            probe_error = f"ffprobe 无法识别字幕流；原文件仍会保留，不能确认可烧录（{sidecar.suffix.lower()}）"
        suffix = sidecar.name[len(prefix):]
        extension = sidecar.suffix.lower()
        suffix_tags = suffix[:-len(extension)].split(".") if extension else []
        tracks = []
        for track in info.get("subtitleTracks", []):
            entry = dict(track)
            if entry.get("language") == "und":
                for token in reversed(suffix_tags):
                    if re.fullmatch(r"(?i)[a-z]{2,3}(?:-[a-z0-9]{1,8})?", token) and token.casefold() not in {"sdh", "cc", "hi"}:
                        entry["language"] = token
                        break
            entry["default"] = bool(entry.get("default") or any(token.casefold() == "default" for token in suffix_tags))
            entry["forced"] = bool(entry.get("forced") or any(token.casefold() == "forced" for token in suffix_tags))
            delivery = subtitle_delivery(entry)
            entry["sidecarFormat"] = delivery["extension"].lstrip(".")
            entry["plexCompatibleSidecar"] = delivery["plexCompatible"]
            tracks.append(entry)
        stat_result = sidecar.stat()
        paired_name = None
        if extension in {".idx", ".sub"}:
            paired_extension = ".sub" if extension == ".idx" else ".idx"
            paired = sidecar.with_suffix(paired_extension)
            if is_safe_file(video_path.parent, paired):
                paired_name = paired.name
        record = {
            "externalOrdinal": len(files),
            "path": str(sidecar.resolve()),
            "fileName": sidecar.name,
            "suffix": suffix,
            "extension": extension.lstrip("."),
            "sizeBytes": stat_result.st_size,
            "mtimeNs": stat_result.st_mtime_ns,
            "tracks": tracks,
            "subtitleTrackCount": len(tracks),
        }
        if paired_name:
            record["pairedFileName"] = paired_name
        if probe_error:
            record["probeNote"] = probe_error
        elif not tracks:
            record["probeNote"] = "未检测到字幕流；原文件仍会保留，不能用 --burn-sidecar 选择"
        files.append(record)
    return files


def track_inventory_from_info(path: Path, info: dict, *, probe_sidecars: bool = True) -> dict:
    subtitles = []
    for track in info.get("subtitleTracks", []):
        entry = dict(track)
        delivery = subtitle_delivery(track)
        entry["sidecarFormat"] = delivery["extension"].lstrip(".")
        entry["plexCompatibleSidecar"] = delivery["plexCompatible"]
        if delivery["extension"] == ".mks":
            entry["note"] = "编码无法直接外挂；转码时将保留为 Matroska .mks 字幕侧车，不保证 Plex 兼容，不进行 OCR"
        elif str(track.get("codec", "")).casefold() in {"ass", "ssa"} and info.get("attachmentStreams", 0):
            entry["fontFallbackSidecar"] = True
        subtitles.append(entry)
    external_files = info.get("externalSubtitleFiles")
    if external_files is None and probe_sidecars:
        external_files = external_sidecar_files(path)
    elif external_files is None:
        external_files = []
    return {
        "path": str(path.resolve()),
        "durationSeconds": info["duration"],
        "audioTracks": info.get("audioTracks", []),
        "subtitleTracks": subtitles,
        "externalSubtitleFiles": external_files,
        "externalSubtitleFileCount": len(external_files),
        "externalSubtitleTrackCount": sum(len(item.get("tracks", [])) for item in external_files),
        "audioTrackCount": len(info.get("audioTracks", [])),
        "subtitleTrackCount": len(subtitles),
        "attachmentStreams": info.get("attachmentStreams", 0),
    }


def track_inventory(path: Path) -> dict:
    return track_inventory_from_info(path, ffprobe(path))


def command_tracks(args) -> int:
    path = Path(args.path).expanduser()
    try:
        path_info = path.lstat()
    except FileNotFoundError as exc:
        raise RuntimeError(f"媒体路径不存在: {path}") from exc
    if stat.S_ISLNK(path_info.st_mode):
        raise RuntimeError(f"tracks 不接受符号链接: {path}")
    if stat.S_ISREG(path_info.st_mode):
        media_paths = [path]
    elif stat.S_ISDIR(path_info.st_mode):
        media_paths = media_files(path)
    else:
        raise RuntimeError(f"媒体路径必须是普通文件或目录: {path}")
    payload = {"path": str(path.resolve()), "files": [track_inventory(item) for item in media_paths]}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def update_task_state(task_id: str, transform):
    path = status_file()
    with json_lock(path):
        states = read_json(path, {})
        if task_id not in states:
            raise RuntimeError(f"任务状态不存在: {task_id}")
        state = states[task_id]
        result = transform(state)
        state["updatedAt"] = now()
        states[task_id] = state
        atomic_json(path, states, private=True)
        return result


def validate_sidecar_suffix(value: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value.encode("utf-8")) > 255
        or "/" in value
        or "\\" in value
        or Path(value).name != value
        or value in {".", ".."}
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
        or Path(value).suffix.lower() not in SUBTITLE_EXTS
    ):
        raise RuntimeError("--burn-sidecar 必须是 tracks 显示的同名字幕后缀（如 zh.srt），不能包含目录路径")
    return value


def sidecar_burn_record(inventory: dict, suffix: str) -> tuple[dict, dict]:
    records = inventory.get("externalSubtitleFiles", [])
    matching = [item for item in records if item.get("suffix") == suffix]
    video_path = Path(inventory.get("path", "unknown"))
    if not matching:
        raise RuntimeError(f"--burn-sidecar {suffix} 未在 {video_path.name} 的轨道清单中找到同名字幕")
    if len(matching) != 1:
        raise RuntimeError(f"--burn-sidecar {suffix} 在 {video_path.name} 中匹配到多个外挂字幕，拒绝歧义选择")
    record = matching[0]
    expected_name = f"{video_path.stem}.{suffix}"
    if record.get("fileName") != expected_name:
        raise RuntimeError(f"--burn-sidecar {suffix} 与 {video_path.name} 的安全同名规则不符")
    tracks = record.get("tracks", [])
    if len(tracks) != 1:
        note = record.get("probeNote") or "字幕流数量不是 1"
        raise RuntimeError(f"--burn-sidecar {suffix} 不能安全烧录：{note}")
    track = tracks[0]
    codec = str(track.get("codec", "unknown")).casefold()
    if codec not in TEXT_SUBTITLE_CODECS:
        raise RuntimeError(f"--burn-sidecar {suffix} 的编码 {codec} 是位图/不支持文本字幕；不会 OCR 或忽略该选择")
    return record, track


def resolve_external_sidecar_selection(plan: dict, suffix: str) -> dict:
    inventory = track_inventory_from_info(plan["source"], plan["sourceInfo"])
    record, track = sidecar_burn_record(inventory, suffix)
    source = plan["source"]
    expected = source.parent / f"{source.stem}.{suffix}"
    path = Path(record.get("path", ""))
    try:
        info = expected.lstat()
    except OSError as exc:
        raise RuntimeError(f"--burn-sidecar {suffix} 在转码前已不可用: {expected.name}") from exc
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or not is_safe_file(source.parent, expected)
        or path != expected.resolve()
        or record.get("fileName") != expected.name
    ):
        raise RuntimeError(f"--burn-sidecar {suffix} 必须是源视频邻近、同名且非符号链接的普通文件")
    if info.st_size != record.get("sizeBytes") or info.st_mtime_ns != record.get("mtimeNs"):
        raise RuntimeError(f"--burn-sidecar {suffix} 自轨道清单生成后发生变化；为避免烧录错误已拒绝")
    return {
        "path": str(path),
        "fileName": record["fileName"],
        "suffix": suffix,
        "subtitleOrdinal": int(track.get("subtitleOrdinal", track.get("ordinal", 0))),
        "codec": track.get("codec", "unknown"),
        "language": track.get("language", "und"),
        "forced": bool(track.get("forced", False)),
        "sizeBytes": info.st_size,
        "mtimeNs": info.st_mtime_ns,
    }


def verify_sidecar_snapshot(path: Path, expected_size: int, expected_mtime_ns: int) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise RuntimeError(f"外挂字幕在转码期间已不可用: {path.name}") from exc
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or not is_safe_file(path.parent, path):
        raise RuntimeError(f"外挂字幕在转码期间不再是安全普通文件: {path.name}")
    if info.st_size != expected_size or info.st_mtime_ns != expected_mtime_ns:
        raise RuntimeError(f"外挂字幕在转码期间发生变化，已拒绝输出: {path.name}")


def parse_bcp47_script_region(parts: list[str], position: int) -> tuple[str | None, str | None] | None:
    """Validate tag structure around script/region and return those subtags, if present."""
    script = None
    region = None
    if position < len(parts) and re.fullmatch(r"[a-z]{4}", parts[position]):
        candidate = parts[position]
        if candidate not in BCP47_SCRIPT_CODES and not "qaaa" <= candidate <= "qabx":
            return None
        script = candidate.title()
        position += 1
    if position < len(parts) and re.fullmatch(r"(?:[a-z]{2}|[0-9]{3})", parts[position]):
        region = parts[position].upper()
        position += 1

    variants = set()
    extensions = set()
    while position < len(parts):
        part = parts[position]
        if part == "x":
            private_use = parts[position + 1:]
            if not private_use or any(not re.fullmatch(r"[a-z0-9]{1,8}", item) for item in private_use):
                return None
            return script, region
        if re.fullmatch(r"[a-wy-z0-9]", part):
            if part in extensions:
                return None
            extensions.add(part)
            position += 1
            first_extension_subtag = position
            while position < len(parts) and re.fullmatch(r"[a-z0-9]{2,8}", parts[position]):
                position += 1
            if position == first_extension_subtag:
                return None
            continue
        if re.fullmatch(r"(?:[a-z0-9]{5,8}|[0-9][a-z0-9]{3})", part):
            if part in variants:
                return None
            variants.add(part)
            position += 1
            continue
        return None
    return script, region


def track_identity(
    track: dict,
    *,
    include_script: bool,
    include_forced: bool,
) -> tuple[str | None, str | None, bool | None]:
    if "_resolvedLanguage" in track:
        language = track.get("_resolvedLanguage")
        script = track.get("_resolvedScript")
        return language, script if include_script else None, bool(track.get("forced")) if include_forced else None
    tag = str(track.get("language") or "und").strip().casefold().replace("_", "-") or "und"
    tag = GRANDFATHERED_LANGUAGE_TAGS.get(tag, tag)
    if tag in UNRESOLVED_GRANDFATHERED_TAGS:
        language = f"tag:{tag}"
        return language, None, bool(track.get("forced")) if include_forced else None
    parts = tag.split("-")
    primary = parts[0]
    if primary == "x":
        return None, None, bool(track.get("forced")) if include_forced else None
    if not re.fullmatch(r"(?:[a-z]{2,3}|[a-z]{4}|[a-z]{5,8})", primary):
        return None, None, bool(track.get("forced")) if include_forced else None
    primary = TRACK_LANGUAGE_ALIASES.get(primary, primary)
    position = 1
    # Extlangs are accepted only for registered prefix/code pairs. If metadata
    # looks like an unregistered extlang, keep it unknown instead of stripping
    # the prefix and accidentally equating it with an unrelated primary language.
    if primary in EXTLANG_CODES_BY_PREFIX and position < len(parts) and len(parts[position]) == 3 and parts[position].isalpha():
        if parts[position] not in EXTLANG_CODES_BY_PREFIX[primary]:
            return None, None, bool(track.get("forced")) if include_forced else None
        primary = parts[position]
        position += 1
    language = TRACK_LANGUAGE_ALIASES.get(primary, primary)
    parsed_suffix = parse_bcp47_script_region(parts, position)
    if parsed_suffix is None:
        return None, None, bool(track.get("forced")) if include_forced else None
    script, region = parsed_suffix
    if not include_script:
        script = None
    if include_script and language == "zh" and script is None:
        script = {"CN": "Hans", "SG": "Hans", "TW": "Hant", "HK": "Hant", "MO": "Hant"}.get(region)
    known_language = None if language == "und" else language
    if known_language is None:
        script = None
    return known_language, script, bool(track.get("forced")) if include_forced else None


def subtitle_language_selector_identity(value: str) -> tuple[str, str | None]:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError("--burn-subtitle-lang 需要语言代码或字幕标题语言名")
    normalized_name = re.sub(r"[\s_-]+", " ", value.strip().casefold())
    chinese_names = {
        "chinese": ("zh", None), "中文": ("zh", None), "chi": ("zh", None),
        "simplified": ("zh", "Hans"), "simplified chinese": ("zh", "Hans"),
        "chinese simplified": ("zh", "Hans"), "简体": ("zh", "Hans"),
        "简中": ("zh", "Hans"), "简体中文": ("zh", "Hans"),
        "traditional": ("zh", "Hant"), "traditional chinese": ("zh", "Hant"),
        "chinese traditional": ("zh", "Hant"), "繁体": ("zh", "Hant"),
        "繁體": ("zh", "Hant"), "繁中": ("zh", "Hant"),
        "繁体中文": ("zh", "Hant"), "繁體中文": ("zh", "Hant"),
    }
    if normalized_name in chinese_names:
        return chinese_names[normalized_name]
    identity = track_identity({"language": value}, include_script=True, include_forced=False)
    if identity[0] is None:
        raise RuntimeError(f"--burn-subtitle-lang 不是可识别的语言标签: {value!r}")
    return identity[0], identity[1]


def subtitle_title_language_identity(value: str | None) -> tuple[str, str | None] | None:
    title = str(value or "").strip().casefold()
    if not title:
        return None
    simplified = any(token in title for token in ("simplified", "简体", "简中"))
    traditional = any(token in title for token in ("traditional", "繁体", "繁體", "繁中"))
    chinese = simplified or traditional or any(token in title for token in ("chinese", "中文", "简体", "简中", "繁体", "繁體", "繁中"))
    if not chinese or (simplified and traditional):
        return None
    return "zh", "Hans" if simplified else "Hant" if traditional else None


def resolved_embedded_subtitle_track(track: dict) -> dict:
    """Return a copy whose identity includes safe language/script hints from its title."""
    language, script, _forced = track_identity(track, include_script=True, include_forced=True)
    title_identity = subtitle_title_language_identity(track.get("title"))
    raw_language = str(track.get("language") or "").strip().casefold().replace("_", "-")
    if language is None and raw_language in {"", "und"} and title_identity is not None:
        language, script = title_identity
    elif language == "zh" and script is None and title_identity is not None:
        script = title_identity[1]
    resolved = dict(track)
    resolved["_resolvedLanguage"] = language
    resolved["_resolvedScript"] = script
    return resolved


def select_embedded_subtitle_by_language(subtitles: list[dict], selector: str, source: Path) -> dict:
    requested_language, requested_script = subtitle_language_selector_identity(selector)
    language_matches = []
    for track in subtitles:
        resolved_track = resolved_embedded_subtitle_track(track)
        language, script = resolved_track["_resolvedLanguage"], resolved_track["_resolvedScript"]
        if language != requested_language:
            continue
        if requested_script is not None and script is not None and script != requested_script:
            continue
        language_matches.append(resolved_track)

    burnable = [track for track in language_matches if str(track.get("codec", "unknown")).casefold() in TEXT_SUBTITLE_CODECS]
    def describe(track: dict) -> str:
        ordinal = track.get("subtitleOrdinal", track.get("ordinal", "?"))
        return f"#{ordinal} {track.get('language') or 'und'} {track.get('title') or ''} [{track.get('codec', 'unknown')}]".strip()

    if not burnable:
        if language_matches:
            details = "; ".join(describe(track) for track in language_matches)
            raise RuntimeError(f"{source.name} 中匹配到的字幕不是可硬烧文本格式: {details}")
        raise RuntimeError(f"{source.name} 中没有匹配 --burn-subtitle-lang {selector!r} 的可硬烧字幕")
    if len(burnable) != 1:
        details = "; ".join(describe(track) for track in burnable)
        raise RuntimeError(f"{source.name} 中 --burn-subtitle-lang {selector!r} 匹配到多条字幕，请按序号选择: {details}")
    return burnable[0]


def ffmpeg_for_track_selection(ctx: dict) -> str:
    args = ctx["args"]
    burn_requested = any(getattr(args, name, None) is not None for name in (
        "burn_subtitle", "burn_subtitle_lang", "burn_sidecar",
    ))
    if burn_requested:
        return ffmpeg_binary(require_subtitles=True)
    return str(ctx.get("ffmpegPath") or ffmpeg_binary())


def validate_subtitle_style(args) -> None:
    font = getattr(args, "sub_font", None)
    size = getattr(args, "sub_size", None)
    margin = getattr(args, "sub_margin_v", None)
    if font is not None and (
        not str(font).strip() or len(str(font)) > 100
        or any(ord(char) < 32 or ord(char) == 127 or char in ":,;'\\[]" for char in str(font))
    ):
        raise RuntimeError("--sub-font 不能为空或超过 100 字符，且不能包含 FFmpeg filter 分隔符")
    if size is not None and not 1 <= int(size) <= 200:
        raise RuntimeError("--sub-size 必须在 1-200 之间")
    if margin is not None and not 0 <= int(margin) <= 1000:
        raise RuntimeError("--sub-margin-v 必须在 0-1000 之间")


def validate_batch_track_consistency(
    selections: list[dict],
    label: str,
    *,
    include_forced: bool,
    include_script: bool = False,
) -> None:
    if len(selections) < 2:
        return
    identities = []
    descriptions = []
    for selection in selections:
        tracks = selection["tracks"]
        identities.append(tuple(
            track_identity(track, include_script=include_script, include_forced=include_forced)
            for track in tracks
        ))
        details = ", ".join(
            f"#{track.get('ordinal', track.get('audioOrdinal', track.get('subtitleOrdinal', '?')))} "
            f"{track.get('language') or 'und'}" + (" forced" if include_forced and track.get("forced") else "")
            for track in tracks
        )
        descriptions.append(f"{Path(selection['path']).name}=[{details}]")
    inconsistent = any(
        len({identity[position][0] for identity in identities if identity[position][0] is not None}) > 1
        or (include_script and len({identity[position][1] for identity in identities if identity[position][1] is not None}) > 1)
        or (include_forced and len({identity[position][2] for identity in identities}) > 1)
        for position in range(len(identities[0]))
    )
    if inconsistent:
        fields = ["语言"]
        if include_script:
            fields.append("字幕文字系统")
        if include_forced:
            fields.append("forced 标志")
        raise RuntimeError(
            f"批次选择的 {label} 在文件间{'/'.join(fields)}不一致，已在转码前停止: {'; '.join(descriptions)}。"
            "请按每集核对轨道后拆分任务，或选择在所有文件中语义一致的轨道"
        )


def validate_review_choice(
    inventories: list[dict],
    audio_tracks: list[int] | None,
    burn_subtitle: int | None,
    burn_sidecar: str | None,
    burn_subtitle_lang: str | None = None,
) -> None:
    if sum(value is not None for value in (burn_subtitle, burn_subtitle_lang, burn_sidecar)) > 1:
        raise RuntimeError("--burn-subtitle/--burn-subtitle-lang/--burn-sidecar 互斥")
    audio_selections = []
    subtitle_selections = []
    for inventory in inventories:
        audio = inventory.get("audioTracks", [])
        if audio_tracks is not None:
            invalid = [ordinal for ordinal in audio_tracks if ordinal >= len(audio)]
            if invalid:
                raise RuntimeError(f"--audio-tracks 超出 {Path(inventory['path']).name} 的音轨范围 (0-{len(audio) - 1}): {invalid}")
            audio_selections.append({"path": inventory["path"], "tracks": [audio[ordinal] for ordinal in audio_tracks]})
        if burn_subtitle is not None:
            subtitles = inventory.get("subtitleTracks", [])
            if burn_subtitle < 0 or burn_subtitle >= len(subtitles):
                raise RuntimeError(f"--burn-subtitle 超出 {Path(inventory['path']).name} 的字幕范围 (0-{len(subtitles) - 1}): {burn_subtitle}")
            codec = str(subtitles[burn_subtitle].get("codec", "unknown")).casefold()
            if codec not in TEXT_SUBTITLE_CODECS:
                raise RuntimeError(f"--burn-subtitle {burn_subtitle} 的编码 {codec} 是位图/不支持文本字幕；不会 OCR 或忽略该选择")
            subtitle_selections.append({"path": inventory["path"], "tracks": [resolved_embedded_subtitle_track(subtitles[burn_subtitle])]})
        if burn_subtitle_lang is not None:
            track = select_embedded_subtitle_by_language(
                inventory.get("subtitleTracks", []), burn_subtitle_lang, Path(inventory["path"]),
            )
            subtitle_selections.append({"path": inventory["path"], "tracks": [track]})
        if burn_sidecar is not None:
            _record, track = sidecar_burn_record(inventory, burn_sidecar)
            subtitle_selections.append({"path": inventory["path"], "tracks": [track]})
    validate_batch_track_consistency(audio_selections, "--audio-tracks", include_forced=False)
    validate_batch_track_consistency(subtitle_selections, "字幕烧录", include_forced=True, include_script=True)


def command_choose_tracks(args) -> int:
    if args.audio_tracks is None and args.burn_subtitle is None and args.burn_subtitle_lang is None and args.burn_sidecar is None:
        raise RuntimeError("choose-tracks 至少需要 --audio-tracks、--burn-subtitle、--burn-subtitle-lang 或 --burn-sidecar")
    selected_audio = parse_track_indices(args.audio_tracks, "--audio-tracks") if args.audio_tracks is not None else None
    if args.burn_subtitle is not None and args.burn_subtitle < 0:
        raise RuntimeError("--burn-subtitle 必须是非负零基序号")
    if sum(value is not None for value in (args.burn_subtitle, args.burn_subtitle_lang, args.burn_sidecar)) > 1:
        raise RuntimeError("--burn-subtitle/--burn-subtitle-lang/--burn-sidecar 互斥")
    validate_subtitle_style(args)
    if any(getattr(args, name, None) is not None for name in ("sub_font", "sub_size", "sub_margin_v")) and not (
        args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None
    ):
        raise RuntimeError("--sub-font/--sub-size/--sub-margin-v 需要本次选择硬烧字幕")
    if args.burn_sidecar is not None:
        validate_sidecar_suffix(args.burn_sidecar)

    def record(state):
        if state.get("phase") != "track-review":
            raise RuntimeError(f"任务不在 track-review 阶段，当前阶段: {state.get('phase', 'unknown')}")
        deadline = float(state.get("trackReviewDeadlineEpoch", 0))
        if not deadline or time.time() >= deadline:
            raise RuntimeError("轨道 review 已超时，未提交选择；任务将按默认保留所有音轨、输出全部外挂字幕继续")
        inventories = state.get("trackInventories", [])
        validate_review_choice(inventories, selected_audio, args.burn_subtitle, args.burn_sidecar, args.burn_subtitle_lang)
        if args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None:
            if str(state.get("profileVideoCodec", "libx264")) == "copy":
                raise RuntimeError("硬烧字幕不能与 videoCodec=copy 一起使用")
            if not state.get("trackBurnAvailable", False):
                raise RuntimeError("硬烧字幕需要带 subtitles/libass 滤镜的 FFmpeg；当前任务使用的 FFmpeg 未提供该滤镜，请安装启用 libass 的构建后重试")
        decision = state.get("trackDecision") or {}
        if args.burn_subtitle is not None and decision.get("burnSidecarSuffix") is not None:
            raise RuntimeError("硬烧内封字幕与外挂字幕互斥；本次 review 已选择 --burn-sidecar")
        if args.burn_subtitle is not None and decision.get("burnSubtitleLanguage") is not None:
            raise RuntimeError("硬烧内封字幕与外挂字幕选择互斥；本次 review 已选择 --burn-subtitle-lang")
        if args.burn_subtitle_lang is not None and decision.get("burnSubtitleOrdinal") is not None:
            raise RuntimeError("硬烧内封字幕选择互斥；本次 review 已选择 --burn-subtitle")
        if args.burn_subtitle_lang is not None and decision.get("burnSidecarSuffix") is not None:
            raise RuntimeError("硬烧内封字幕与外挂字幕互斥；本次 review 已选择 --burn-sidecar")
        if args.burn_sidecar is not None and decision.get("burnSubtitleOrdinal") is not None:
            raise RuntimeError("硬烧内封字幕与外挂字幕互斥；本次 review 已选择 --burn-subtitle")
        if args.burn_sidecar is not None and decision.get("burnSubtitleLanguage") is not None:
            raise RuntimeError("硬烧内封字幕与外挂字幕互斥；本次 review 已选择 --burn-subtitle-lang")
        if selected_audio is not None:
            decision["audioOrdinals"] = selected_audio
        if args.burn_subtitle is not None:
            decision["burnSubtitleOrdinal"] = args.burn_subtitle
        if args.burn_subtitle_lang is not None:
            decision["burnSubtitleLanguage"] = args.burn_subtitle_lang
        if args.burn_sidecar is not None:
            decision["burnSidecarSuffix"] = args.burn_sidecar
        for argument, key in (("sub_font", "subFont"), ("sub_size", "subSize"), ("sub_margin_v", "subMarginV")):
            value = getattr(args, argument, None)
            if value is not None:
                decision[key] = value
        decision["receivedAt"] = now()
        decision["fingerprint"] = state.get("sourceFingerprint")
        state["trackDecision"] = decision
        return {"taskId": args.task_id, "accepted": True, "trackDecision": decision}

    print(json.dumps(update_task_state(args.task_id, record), ensure_ascii=False, indent=2))
    return 0


def track_inventories_for_plans(plans: list[dict]) -> list[dict]:
    return [track_inventory_from_info(plan["source"], plan["sourceInfo"]) for plan in plans]


def has_actionable_track_choices(inventories: list[dict]) -> bool:
    return any(
        inventory.get("subtitleTracks")
        or inventory.get("externalSubtitleFiles")
        or len(inventory.get("audioTracks", [])) > 1
        for inventory in inventories
    )


def log_track_inventories(ctx: dict, inventories: list[dict]) -> None:
    for inventory in inventories:
        labels = []
        for kind in ("audio", "subtitle"):
            for track in inventory[f"{kind}Tracks"]:
                label = f"{kind}#{track['ordinal']} stream={track['streamIndex']} {track['codec']} lang={track['language']}"
                if track.get("title"):
                    label += f" title={track['title']}"
                if track.get("default"):
                    label += " default"
                if track.get("forced"):
                    label += " forced"
                labels.append(label)
        for sidecar in inventory.get("externalSubtitleFiles", []):
            path_label = f"external={sidecar['fileName']} suffix={sidecar['suffix']} path={sidecar['path']}"
            if sidecar.get("pairedFileName"):
                path_label += f" paired={sidecar['pairedFileName']}"
            if sidecar.get("tracks"):
                for track in sidecar["tracks"]:
                    label = f"{path_label} {track['codec']} lang={track['language']}"
                    if track.get("title"):
                        label += f" title={track['title']}"
                    if track.get("default"):
                        label += " default"
                    if track.get("forced"):
                        label += " forced"
                    labels.append(label)
            else:
                labels.append(f"{path_label} unprobed/non-burnable: {sidecar.get('probeNote', 'no subtitle stream')}")
        summary = "; ".join(labels) if labels else "无音轨/字幕轨"
        log(ctx, f"轨道清单 {Path(inventory['path']).name}: {summary}")
    if (
        not getattr(ctx.get("args"), "copy_original", False)
        and ctx.get("profile", {}).get("container") == "mp4"
        and any(item.get("subtitleTracks") or item.get("externalSubtitleFiles") for item in inventories)
    ):
        log(ctx, "MP4 不内封软字幕；内封轨与同名外挂字幕会作为外挂文件随成品交付，硬字幕需明确选择 burn 选项")


def wait_for_track_review(ctx: dict, inventories: list[dict], seconds: int) -> dict | None:
    if seconds <= 0:
        return None
    burn_available = subtitle_filter_available(ctx.get("ffmpegPath"))
    deadline = time.time() + seconds
    deadline_at = dt.datetime.fromtimestamp(deadline).astimezone().isoformat(timespec="seconds")
    status_update(
        ctx["id"], phase="track-review", currentOperation="track-review",
        trackInventories=inventories, trackDecision=None, trackDecisionConsumed=False,
        trackBurnAvailable=burn_available,
        trackReviewDeadlineEpoch=deadline, trackReviewDeadlineAt=deadline_at,
    )
    log(ctx, f"轨道选择窗口开启 {seconds} 秒；可执行 choose-tracks {ctx['id']} 提交选择")
    decision = None
    while time.time() < deadline:
        if STOP_REQUESTED:
            raise InterruptedError("任务已停止")
        state = status_read().get(ctx["id"], {})
        if state.get("phase") != "track-review":
            raise RuntimeError(f"轨道 review 阶段被意外改变: {state.get('phase', 'unknown')}")
        decision = state.get("trackDecision")
        if decision:
            break
        time.sleep(min(0.25, max(0, deadline - time.time())))

    # Take the decision and close review under the same lock used by choose-tracks.
    def consume(state):
        if state.get("phase") != "track-review":
            raise RuntimeError(f"轨道 review 阶段被意外改变: {state.get('phase', 'unknown')}")
        chosen = state.get("trackDecision")
        if not chosen and time.time() < float(state.get("trackReviewDeadlineEpoch", 0)):
            raise RuntimeError("轨道 review 尚未结束")
        state["phase"] = "transcoding"
        state["currentOperation"] = "transcoding"
        state["trackReviewCompletedAt"] = now()
        state["trackDecisionConsumed"] = bool(chosen)
        return chosen

    return update_task_state(ctx["id"], consume)


def command_add_source(args) -> int:
    path = config_file()
    if not path.is_file():
        raise RuntimeError("配置不存在；请先复制 config.example.json")
    config = load_diagnostic_config()
    sources = config.setdefault("searchSources", {})
    if args.name in sources and not args.replace:
        raise RuntimeError(f"搜索源已存在: {args.name}；确认替换后使用 --replace")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", args.name):
        raise ValueError("来源名只能包含小写字母、数字、下划线和连字符")
    if args.kind == "web":
        source = {"type": "web", "enabled": True, "urlTemplate": validate_public_source_url(args.url, template=True)}
    else:
        if not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,127}", args.api_key_env):
            raise ValueError("apiKeyEnv 必须是大写环境变量名")
        if not 1 <= args.timeout <= 300:
            raise ValueError("timeout 必须在 1-300 秒之间")
        source = {
            "type": "torznab", "enabled": True,
            "url": validate_public_source_url(args.url),
            "apiKeyEnv": args.api_key_env,
            "categories": args.category or [],
            "timeoutSeconds": args.timeout,
        }
    sources[args.name] = source
    validate_config(config)
    atomic_json(path, config, private=True)
    display_source = {"type": source["type"], "enabled": True}
    print(json.dumps({"saved": args.name, "config": redacted_path(path), "source": display_source}, ensure_ascii=False, indent=2))
    return 0


def resolve_source(args) -> tuple[str, str]:
    provided = int(bool(args.candidate)) + int(bool(args.source)) + int(bool(args.source_file))
    if provided != 1:
        raise RuntimeError("请且仅提供一个来源：位置参数、--source-file 或 --candidate")
    if args.candidate:
        entry = load_candidates().get(args.candidate)
        if not entry:
            raise RuntimeError(f"候选不存在或已过期: {args.candidate}")
        if float(entry.get("createdEpoch", 0)) < time.time() - 7 * 86400:
            raise RuntimeError(f"候选不存在或已过期: {args.candidate}")
        return validate_source(str(entry["downloadUrl"]), allow_local=False), "aria2"
    source = args.source
    if args.source_file:
        expanded = os.path.expandvars(str(Path(args.source_file).expanduser()))
        path = Path(os.path.abspath(expanded))
        try:
            source = read_private_text(path)
        except OSError as exc:
            raise RuntimeError(f"--source-file 无法安全读取: {path}") from exc
    return validate_source(source), args.downloader


def classify_downloader(source: str, requested: str) -> str:
    if requested != "auto":
        return requested
    if source.startswith("magnet:"):
        return "aria2"
    local = Path(source).expanduser() if is_plausible_path(source) else None
    if local is not None and local.exists():
        return "aria2" if local.suffix.lower() == ".torrent" else "local"
    parsed = urllib.parse.urlsplit(source)
    if parsed.scheme not in {"http", "https"}:
        raise RuntimeError(f"不支持的来源协议: {parsed.scheme or 'unknown'}")
    suffix = Path(parsed.path).suffix.lower()
    return "aria2" if suffix in VIDEO_EXTS | {".torrent"} else "yt-dlp"


def task_timeout_seconds(config: dict) -> int:
    return max(1, int(float(config.get("timeoutHours", 24)) * 3600))


def acquire(ctx: dict, source: str, requested: str) -> list[Path]:
    downloader = classify_downloader(source, requested)
    log(ctx, f"获取来源: {redacted_source(source)} downloader={downloader}")
    if downloader == "local":
        root = resolve_path(source)
        if not root.exists():
            raise RuntimeError(f"本地来源不存在: {root}")
        files = media_files(root)
    elif downloader == "aria2":
        if not shutil.which("aria2c"):
            raise RuntimeError("缺少 aria2c")
        command = [
            "aria2c", "--no-conf=true", f"--dir={ctx['sourceRoot']}", "--continue=true",
            "--auto-file-renaming=false", "--allow-overwrite=false", "--file-allocation=none",
            "--check-integrity=true", "--seed-time=0", "--summary-interval=10",
        ]
        retries = int(ctx["config"].get("downloadRetries", 3))
        command += [f"--max-tries={retries + 1}", "--retry-wait=3"]
        bt_stop_timeout = int(ctx["config"].get("btStopTimeoutSeconds", 600))
        if bt_stop_timeout:
            command.append(f"--bt-stop-timeout={bt_stop_timeout}")
        input_file = None
        local_source = Path(source).expanduser() if is_plausible_path(source) else None
        if local_source is not None and local_source.exists():
            command.append(str(local_source.resolve()))
        else:
            input_file = ctx["workRoot"] / ".aria2-input.txt"
            write_private_text(input_file, source + "\n")
            command.append(f"--input-file={input_file}")
        try:
            run_child(ctx, command, "downloading", task_timeout_seconds(ctx["config"]), [source])
        finally:
            if input_file:
                input_file.unlink(missing_ok=True)
        files = media_files(ctx["sourceRoot"])
    elif downloader == "yt-dlp":
        if not shutil.which("yt-dlp"):
            raise RuntimeError("网页媒体来源需要 yt-dlp；请先运行 doctor")
        parsed = urllib.parse.urlsplit(source)
        if parsed.scheme not in {"http", "https"}:
            raise RuntimeError("yt-dlp 只接受 HTTP(S) URL")
        playlist_flag = "--yes-playlist" if ctx["args"].playlist else "--no-playlist"
        input_file = ctx["workRoot"] / ".yt-dlp-input.txt"
        write_private_text(input_file, source + "\n")
        command = ytdlp_base_command(ctx["args"].cookies)
        selected_format = validate_ytdlp_format(ctx["args"].format)
        if selected_format:
            command += ["--format", selected_format]
        if ctx["args"].write_subs:
            command += [
                "--write-subs", "--write-auto-subs",
                "--sub-format", "srt/best",
                "--sub-langs", subtitle_languages(ctx["config"], ctx["args"]),
                "--convert-subs", "srt",
            ]
        command += [
            playlist_flag, "--continue",
            "--no-overwrites", "--newline", "--abort-on-unavailable-fragments",
            "--paths", str(ctx["sourceRoot"]),
            "--output", "%(playlist_index,autonumber)03d %(title).180B [%(id)s].%(ext)s", "--batch-file", str(input_file),
        ]
        retries = int(ctx["config"].get("downloadRetries", 3))
        command += [
            "--retries", str(retries), "--fragment-retries", str(retries), "--extractor-retries", str(retries),
            "--retry-sleep", "http:exp=1:8", "--retry-sleep", "fragment:exp=1:8", "--retry-sleep", "extractor:exp=1:8",
        ]
        try:
            run_child(ctx, command, "downloading", task_timeout_seconds(ctx["config"]), [source])
        finally:
            input_file.unlink(missing_ok=True)
        files = media_files(ctx["sourceRoot"])
    else:
        raise RuntimeError(f"不支持的下载器: {downloader}")
    if not files:
        raise RuntimeError("来源中未发现媒体文件")
    return files


EPISODE_PATTERNS = [
    re.compile(r"(?i)S(?P<season>\d{1,2})[ ._-]*E(?P<episode>\d{1,3})"),
    re.compile(r"(?i)(?P<season>\d{1,2})x(?P<episode>\d{1,3})"),
    re.compile(r"(?i)(?:^|[ ._\-\[])EP?(?P<episode>\d{1,3})(?:$|[ ._\-\]])"),
    re.compile(r"第\s*(?P<episode>\d{1,3})\s*集"),
    # Keep this last: it is intentionally lower priority than explicit episode markers.
    re.compile(r"^(?P<episode>\d{1,3})(?:[._ -]|$)"),
]
MULTI_EPISODE_PATTERN = re.compile(r"(?i)S\d{1,2}[ ._-]*E\d{1,3}(?:[ ._-]*(?:-|E)E?\d{1,3}(?![0-9p]))+")


def apply_custom_words(config: dict, media_type: str, title: str) -> tuple[str, int]:
    """识别词预处理：屏蔽 → 替换 → 集数偏移（作用于识别前，不改用户标题存储）。"""
    words = config.get("customWords", {})
    for item in words.get("ignore", []):
        title = title.replace(item, " ")
    for item in words.get("replace", []):
        title = title.replace(item["from"], item["to"])
    offset = 0
    key = f"{media_type}:{title.casefold()}"
    for item in words.get("episodeOffset", []):
        if re.search(item["pattern"], key, re.IGNORECASE):
            offset = int(item.get("offset", 0))
    return re.sub(r"\s+", " ", title).strip(), offset


def episode_from_name(
    path: Path, default_season: int, offset: int = 0, *, allow_bare_number: bool = True,
) -> tuple[int, int] | None:
    texts = (path.stem, path.parent.name)
    explicit_patterns = EPISODE_PATTERNS[:-1]
    for text in texts:
        if MULTI_EPISODE_PATTERN.search(text):
            raise RuntimeError(f"暂不支持多集单文件: {path.name}；请先拆分为单集文件")
        for pattern in explicit_patterns:
            match = pattern.search(text)
            if match:
                season = int(match.groupdict().get("season") or default_season)
                episode = int(match.group("episode")) + offset
                if episode < 1:
                    raise RuntimeError(f"集数偏移后无效: {path.name} (E{int(match.group('episode'))}{offset:+d})")
                return season, episode
    if allow_bare_number:
        for text in texts:
            match = EPISODE_PATTERNS[-1].search(text)
            if match:
                episode = int(match.group("episode")) + offset
                if episode < 1:
                    raise RuntimeError(f"集数偏移后无效: {path.name} (E{int(match.group('episode'))}{offset:+d})")
                return default_season, episode
    return None


def ffprobe(path: Path) -> dict:
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration,size:stream=index,codec_type,codec_name,codec_long_name:stream_tags=language,title,handler_name:stream_disposition",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=60,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffprobe 读取超时: {path.name}") from exc
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe 无法读取: {path.name}")
    data = json.loads(result.stdout or "{}")
    streams = data.get("streams", [])
    duration = float((data.get("format") or {}).get("duration") or 0)
    tracks = {"audio": [], "subtitle": []}
    for stream in sorted(streams, key=lambda item: int(item.get("index", 0))):
        kind = stream.get("codec_type")
        if kind not in tracks:
            continue
        ordinal = len(tracks[kind])
        tags = stream.get("tags") or {}
        disposition = stream.get("disposition") or {}
        handler_name = tags.get("handler_name") or None
        title = tags.get("title") or None
        if not title and handler_name and str(handler_name).strip().casefold() not in {"soundhandler", "videohandler", "datahandler", "subtitlehandler"}:
            title = handler_name
        record = {
            "streamIndex": int(stream.get("index", -1)),
            "ordinal": ordinal,
            "codec": stream.get("codec_name") or "unknown",
            "codecLongName": stream.get("codec_long_name") or None,
            "language": tags.get("language") or "und",
            "title": title,
            "handlerName": handler_name,
            "default": bool(int(disposition.get("default", 0) or 0)),
            "forced": bool(int(disposition.get("forced", 0) or 0)),
            "dispositions": sorted(key for key, value in disposition.items() if bool(int(value or 0))),
        }
        record["audioOrdinal" if kind == "audio" else "subtitleOrdinal"] = ordinal
        tracks[kind].append(record)
    return {
        "duration": duration,
        "hasVideo": any(item.get("codec_type") == "video" for item in streams),
        "hasAudio": any(item.get("codec_type") == "audio" for item in streams),
        "videoStreams": sum(item.get("codec_type") == "video" for item in streams),
        "audioStreams": sum(item.get("codec_type") == "audio" for item in streams),
        "subtitleStreams": sum(item.get("codec_type") == "subtitle" for item in streams),
        "attachmentStreams": sum(item.get("codec_type") == "attachment" for item in streams),
        "audioTracks": tracks["audio"],
        "subtitleTracks": tracks["subtitle"],
    }


def validate_video(path: Path, minimum_duration: float) -> dict:
    if not path.is_file() or path.stat().st_size <= 0:
        raise RuntimeError(f"媒体文件为空: {path}")
    info = ffprobe(path)
    if not info["hasVideo"]:
        raise RuntimeError(f"媒体缺少视频流: {path.name}")
    if info["duration"] < minimum_duration:
        raise RuntimeError(f"媒体时长过短: {path.name} ({info['duration']:.1f}s)")
    return info


def resolved_episode_title(ctx: dict, source: Path, season: int, episode: int) -> str | None:
    details = next((
        item for item in ctx.get("metadata", {}).get("episodes", [])
        if item.get("season") == season and item.get("episode") == episode
    ), {})
    title = details.get("title")
    if not title and getattr(ctx["args"], "playlist", False):
        title = re.sub(r"^\d+\s+|\s+\[[^]]+\]$", "", source.stem)
    return sanitize_component(str(title)) if title else None


def planned_outputs(ctx: dict, sources: list[Path]) -> list[dict]:
    media_type = ctx["mediaType"]
    minimum = float(ctx["config"].get("minMediaDurationSeconds", 120))
    plans = []
    seen = set()
    seen_episodes = set()
    for position, source in enumerate(sources, start=ctx["args"].episode or 1):
        source_info = validate_video(source, minimum)
        source_info["externalSubtitleFiles"] = external_sidecar_files(source)
        fields = {**ctx["namingFields"], "ext": source.suffix.lower().lstrip(".")} if ctx["args"].copy_original else ctx["namingFields"]
        if media_type == "movie":
            if len(sources) != 1:
                raise RuntimeError("电影任务必须明确提供单个主视频")
            relative = render_path(ctx["naming"]["movieFile"], fields)
            season = episode = None
        else:
            is_playlist = getattr(ctx["args"], "playlist", False)
            parsed = episode_from_name(
                source, ctx["args"].season, getattr(ctx["args"], "episode_offset", 0),
                allow_bare_number=not is_playlist,
            )
            if not parsed and is_playlist:
                parsed = (ctx["args"].season, position)
            if not parsed:
                if len(sources) == 1 and ctx["args"].episode is not None:
                    parsed = (ctx["args"].season, ctx["args"].episode)
                else:
                    raise RuntimeError(f"无法识别集号: {source.name}；请规范为 SxxExx/EPxx/行首数字+分隔符，或显式传 --season/--episode")
            season, episode = parsed
            if season < 0 or episode < 1:
                raise RuntimeError(f"季集号无效: S{season:02d}E{episode:02d}")
            if (season, episode) in seen_episodes:
                raise RuntimeError(f"多个来源映射到同一集: S{season:02d}E{episode:02d}")
            seen_episodes.add((season, episode))
            episode_title = resolved_episode_title(ctx, source, season, episode)
            episode_fields = {
                **fields,
                "season": season,
                "episode": episode,
                "episodeTitle": episode_title or "",
                "episodeTitleSuffix": f" - {episode_title}" if episode_title else "",
            }
            relative = render_path(ctx["naming"]["seasonDir"], episode_fields) / render_path(ctx["naming"]["episodeFile"], episode_fields)
        if relative in seen:
            raise RuntimeError(f"多个来源映射到同一输出: {relative}")
        seen.add(relative)
        stat = source.stat()
        plans.append({
            "source": source, "sourceInfo": source_info, "sourceSize": stat.st_size, "sourceMtimeNs": stat.st_mtime_ns,
            "relative": relative, "season": season, "episode": episode,
            "episodeTitle": episode_title if media_type == "tv" else None,
        })
    validate_sidecar_output_names(plans, ctx.get("outputRoot"))
    return plans


def validate_sidecar_output_names(plans: list[dict], output_root: Path | None) -> None:
    name_max = 255
    if output_root is not None and Path(output_root).is_dir():
        try:
            name_max = int(os.pathconf(output_root, "PC_NAME_MAX"))
        except (OSError, ValueError):
            pass
    for plan in plans:
        source = plan["source"]
        output = Path(plan["relative"])
        for record in plan["sourceInfo"].get("externalSubtitleFiles", []):
            file_name = record.get("fileName", "")
            extension = Path(file_name).suffix.lower()
            if not extension:
                continue
            prefix = f"{source.stem}."
            if not file_name.startswith(prefix):
                raise RuntimeError(f"外挂字幕不符合源视频同名规则，拒绝复制: {file_name}")
            # Match copy_sidecars exactly: the copied tag starts at source.stem,
            # so it includes the separator dot (if a language/tag is present).
            tag = file_name[len(source.stem):-len(Path(file_name).suffix)]
            target_name = f"{output.stem}{tag}{extension}"
            if len(target_name.encode("utf-8")) > name_max:
                raise RuntimeError(
                    f"重命名后的外挂字幕文件名超过目标文件系统限制 ({name_max} 字节): {target_name[:64]}…"
                )


def parse_track_indices(value: str, label: str) -> list[int]:
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(f"{label} 必须是逗号分隔的零基序号")
    result = []
    for item in value.split(","):
        token = item.strip()
        if not re.fullmatch(r"[0-9]+", token):
            raise RuntimeError(f"{label} 序号无效: {item!r}")
        ordinal = int(token)
        if ordinal in result:
            raise RuntimeError(f"{label} 不得包含重复序号: {ordinal}")
        result.append(ordinal)
    return result


def ffmpeg_fallback_candidates() -> list[str]:
    """Known, opt-in-by-context FFmpeg locations; never scan arbitrary applications."""
    return [
        "/opt/homebrew/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        str(Path.home() / "Library" / "Application Support" / "tinyMediaManager" / "addons" / "ffmpeg"),
    ]


@lru_cache(maxsize=32)
def _ffmpeg_has_subtitles_filter(binary: str) -> bool:
    try:
        result = subprocess.run(
            [binary, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(re.search(r"(?m)^\s*[.A-Z]{3}\s+subtitles\s+", result.stdout))


def ffmpeg_binary(*, require_subtitles: bool = False) -> str:
    configured = os.environ.get("MEDIA_DOWNLOADER_FFMPEG")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise RuntimeError("MEDIA_DOWNLOADER_FFMPEG 必须是存在且可执行的绝对路径")
        if require_subtitles and not _ffmpeg_has_subtitles_filter(str(path)):
            raise RuntimeError(
                f"MEDIA_DOWNLOADER_FFMPEG 显式指定的 FFmpeg 不含 subtitles/libass 滤镜: {path}；"
                "已尊重显式配置，不会自动换用其他构建"
            )
        return str(path)
    selected = shutil.which("ffmpeg") or "ffmpeg"
    if not require_subtitles or _ffmpeg_has_subtitles_filter(selected):
        return selected

    attempted = [selected]
    seen = {selected}
    for candidate in ffmpeg_fallback_candidates():
        if candidate in seen:
            continue
        seen.add(candidate)
        attempted.append(candidate)
        path = Path(candidate)
        if path.is_file() and os.access(path, os.X_OK) and _ffmpeg_has_subtitles_filter(candidate):
            return candidate
    raise RuntimeError(
        "硬烧字幕需要带 subtitles/libass 滤镜的 FFmpeg；探测过的候选路径: " + ", ".join(attempted)
        + "。请安装启用 libass 的构建，或通过 MEDIA_DOWNLOADER_FFMPEG 显式指定"
    )


def selected_audio_ordinals(ctx: dict, stream_counts: dict | None) -> list[int] | None:
    selected = ctx.get("audioTrackSelection")
    if selected is not None:
        return list(selected)
    if stream_counts is None:
        return None
    return list(range(int(stream_counts.get("audioStreams", 0))))


def subtitle_filter_available(binary: str | None = None) -> bool:
    try:
        return _ffmpeg_has_subtitles_filter(binary or ffmpeg_binary())
    except RuntimeError:
        return False


def validate_track_options(ctx: dict, plans: list[dict]) -> None:
    args = ctx["args"]
    raw_audio = getattr(args, "audio_tracks", None)
    selected_audio = parse_track_indices(raw_audio, "--audio-tracks") if raw_audio is not None else None
    burn_ordinal = getattr(args, "burn_subtitle", None)
    burn_language = getattr(args, "burn_subtitle_lang", None)
    burn_sidecar = getattr(args, "burn_sidecar", None)
    selected_burn_modes = sum(value is not None for value in (burn_ordinal, burn_language, burn_sidecar))
    if selected_burn_modes > 1:
        raise RuntimeError("--burn-subtitle/--burn-subtitle-lang/--burn-sidecar 互斥")
    if getattr(args, "copy_original", False) and (raw_audio is not None or selected_burn_modes):
        raise RuntimeError("--audio-tracks/--burn-subtitle/--burn-subtitle-lang/--burn-sidecar 只适用于转码模式")
    validate_subtitle_style(args)
    style_requested = any(getattr(args, name, None) is not None for name in ("sub_font", "sub_size", "sub_margin_v"))
    if style_requested and not selected_burn_modes and not getattr(args, "track_review_seconds", 0):
        raise RuntimeError("--sub-font/--sub-size/--sub-margin-v 需要本次任务选择硬烧字幕")
    if burn_sidecar is not None:
        validate_sidecar_suffix(burn_sidecar)
    if selected_burn_modes:
        if str(ctx["profile"].get("videoCodec", "libx264")) == "copy":
            raise RuntimeError("硬烧字幕不能与 videoCodec=copy 一起使用")
    sidecar_selections = {}
    audio_selections = []
    subtitle_selections = []
    embedded_selections = {}
    for plan in plans:
        info = plan["sourceInfo"]
        tracks = info.get("audioTracks", [])
        if selected_audio is not None:
            if not selected_audio:
                raise RuntimeError("--audio-tracks 至少需要一个音轨序号")
            invalid = [item for item in selected_audio if item >= len(tracks)]
            if invalid:
                raise RuntimeError(f"--audio-tracks 超出 {plan['source'].name} 的音轨范围 (0-{len(tracks) - 1}): {invalid}")
            audio_selections.append({"path": plan["source"], "tracks": [tracks[ordinal] for ordinal in selected_audio]})
        subtitles = info.get("subtitleTracks", [])
        if burn_ordinal is not None:
            if isinstance(burn_ordinal, bool) or int(burn_ordinal) < 0 or int(burn_ordinal) >= len(subtitles):
                raise RuntimeError(f"--burn-subtitle 超出 {plan['source'].name} 的字幕范围 (0-{len(subtitles) - 1}): {burn_ordinal}")
            track = subtitles[int(burn_ordinal)]
            if str(track.get("codec", "unknown")).casefold() not in TEXT_SUBTITLE_CODECS:
                raise RuntimeError(
                    f"--burn-subtitle {burn_ordinal} 的编码 {track.get('codec')} 是位图/不支持文本字幕；不会 OCR 或忽略该选择"
                )
            track = resolved_embedded_subtitle_track(track)
            subtitle_selections.append({"path": plan["source"], "tracks": [track]})
            embedded_selections[str(plan["source"].resolve())] = {
                "ordinal": int(track.get("subtitleOrdinal", track.get("ordinal", burn_ordinal))), "track": track,
            }
        if burn_language is not None:
            track = select_embedded_subtitle_by_language(subtitles, burn_language, plan["source"])
            ordinal = int(track.get("subtitleOrdinal", track.get("ordinal", -1)))
            subtitle_selections.append({"path": plan["source"], "tracks": [track]})
            embedded_selections[str(plan["source"].resolve())] = {"ordinal": ordinal, "track": track}
        if burn_sidecar is not None:
            selection = resolve_external_sidecar_selection(plan, burn_sidecar)
            sidecar_selections[str(plan["source"].resolve())] = selection
            subtitle_selections.append({"path": plan["source"], "tracks": [{
                "ordinal": selection["subtitleOrdinal"],
                "language": selection.get("language", "und"),
                "forced": selection.get("forced", False),
            }]})
    validate_batch_track_consistency(audio_selections, "--audio-tracks", include_forced=False)
    validate_batch_track_consistency(subtitle_selections, "字幕烧录", include_forced=True, include_script=True)
    if selected_burn_modes and not subtitle_filter_available(ctx.get("ffmpegPath")):
        raise RuntimeError("硬烧字幕需要带 subtitles/libass 滤镜的 FFmpeg；当前 FFmpeg 未提供该滤镜，请安装启用 libass 的构建后重试")
    ctx["audioTrackSelection"] = selected_audio
    ctx["externalSubtitleSelections"] = sidecar_selections
    ctx["embeddedSubtitleSelections"] = embedded_selections


def resumable_track_decision(
    previous_state: dict,
    current_fingerprint: str,
    *,
    reset_work: bool,
    audio_tracks: str | None,
    burn_subtitle: int | None,
    burn_sidecar: str | None,
    review_seconds: int,
    burn_subtitle_lang: str | None = None,
) -> dict | None:
    decision = previous_state.get("trackDecision") or {}
    phase = previous_state.get("phase")
    if reset_work:
        return None
    if phase in {"failed", "stopped"} and decision.get("fingerprint") == current_fingerprint:
        return decision
    has_explicit_selection = audio_tracks is not None or burn_subtitle is not None or burn_subtitle_lang is not None or burn_sidecar is not None
    if decision and phase not in {"done", "failed", "stopped"} and not has_explicit_selection and not review_seconds:
        raise RuntimeError(
            "发现未完成任务中已提交但未确认应用的轨道选择；为避免静默丢失，请显式传入 --audio-tracks/--burn-subtitle/--burn-subtitle-lang/--burn-sidecar、"
            "开启 --track-review-seconds 重新选择，或确认后使用 --reset-work"
        )
    return None


def escape_filter_option(value: str) -> str:
    """Escape one filter option value, then the enclosing filtergraph syntax."""
    option = "".join("\\" + char if char in "\\':" else char for char in value)
    return "".join("\\" + char if char in "\\'[],;" else char for char in option)


def append_subtitle_style(filter_expression: str, args) -> str:
    validate_subtitle_style(args)
    style = []
    font = getattr(args, "sub_font", None)
    size = getattr(args, "sub_size", None)
    margin = getattr(args, "sub_margin_v", None)
    if font is not None:
        style.append(f"FontName={font}")
    if size is not None:
        style.append(f"FontSize={int(size)}")
    if margin is not None:
        style.append(f"MarginV={int(margin)}")
    if not style:
        return filter_expression
    return f"{filter_expression}:force_style='{','.join(style)}'"


def ffmpeg_command(ctx: dict, source: Path, target: Path, stream_counts: dict | None = None) -> list[str]:
    profile = ctx["profile"]
    codec = str(profile.get("videoCodec", "libx264"))
    audio_codec = str(profile.get("audioCodec", "aac"))
    # -nostats：进度统计未被解析，只会淹没任务日志；结束摘要与错误仍保留在 -hide_banner 之外。
    audio_ordinals = selected_audio_ordinals(ctx, stream_counts)
    command = [ctx.get("ffmpegPath") or ffmpeg_binary(), "-hide_banner", "-nostats", "-nostdin", "-y", "-i", str(source), "-map", "0:v:0"]
    if audio_ordinals is None:
        command += ["-map", "0:a?"]
    else:
        for ordinal in audio_ordinals:
            command += ["-map", f"0:a:{ordinal}"]
    command += ["-dn"]
    if profile["container"] == "mkv":
        # MKV 支持字幕流原样保留（不重编码）；旁边仍会为所有来源字幕建立外挂副本。
        command += ["-map", "0:s?", "-c:s", "copy"]
    else:
        command += ["-sn"]
    if codec == "copy":
        command += ["-c:v", "copy"]
    else:
        resolution = int(profile.get("resolution", 1080))
        filters = []
        burn_ordinal = getattr(ctx.get("args"), "burn_subtitle", None)
        embedded_selections = ctx.get("embeddedSubtitleSelections", {})
        embedded_selection = embedded_selections.get(str(source.resolve()))
        sidecar_selections = ctx.get("externalSubtitleSelections", {})
        sidecar_selection = sidecar_selections.get(str(source.resolve()))
        if (burn_ordinal is not None or embedded_selection is not None) and sidecar_selection is not None:
            raise RuntimeError("内封字幕与外挂字幕硬烧配置互斥")
        if burn_ordinal is not None or embedded_selection is not None:
            selected_ordinal = int(embedded_selection["ordinal"]) if embedded_selection else int(burn_ordinal)
            subtitle_filter = f"subtitles=filename={escape_filter_option(str(source))}:si={selected_ordinal}"
            filters.append(append_subtitle_style(subtitle_filter, ctx.get("args")))
        if sidecar_selection is not None:
            subtitle_filter = f"subtitles=filename={escape_filter_option(sidecar_selection['path'])}:si={int(sidecar_selection['subtitleOrdinal'])}"
            filters.append(append_subtitle_style(subtitle_filter, ctx.get("args")))
        filters.append(f"scale=-2:min(ih\\,{resolution})")
        command += ["-vf", ",".join(filters), "-c:v", codec]
        if profile.get("preset"):
            command += ["-preset", str(profile["preset"])]
        if profile.get("crf") is not None:
            command += ["-crf", str(profile["crf"])]
        elif profile.get("videoBitrate"):
            command += ["-b:v", str(profile["videoBitrate"])]
    command += ["-c:a", audio_codec]
    if audio_codec != "copy" and profile.get("audioBitrate"):
        command += ["-b:a", str(profile["audioBitrate"])]
    command += ["-map_metadata", "-1", "-map_chapters", "-1"]
    counts = stream_counts or {}
    for index in range(min(int(counts.get("videoStreams", 0)), 1)):
        command += [f"-map_metadata:s:v:{index}", f"0:s:v:{index}"]
    for output_index, input_ordinal in enumerate(audio_ordinals or []):
        command += [f"-map_metadata:s:a:{output_index}", f"0:s:a:{input_ordinal}"]
        audio_tracks = counts.get("audioTracks", [])
        if input_ordinal < len(audio_tracks):
            audio_track = audio_tracks[input_ordinal]
            dispositions = audio_tracks[input_ordinal].get("dispositions", [])
            command += [f"-disposition:a:{output_index}", "+".join(dispositions) if dispositions else "0"]
            if profile["container"] == "mp4":
                display_label = audio_track.get("title") or audio_track.get("handlerName")
                if display_label and str(display_label).strip().casefold() not in {"soundhandler", "videohandler", "datahandler", "subtitlehandler"}:
                    command += [f"-metadata:s:a:{output_index}", f"handler_name={display_label}"]
    if profile["container"] == "mkv":
        if int(counts.get("attachmentStreams", 0)):
            command += ["-map", "0:t?", "-c:t", "copy"]
        for index in range(int(counts.get("subtitleStreams", 0))):
            command += [f"-map_metadata:s:s:{index}", f"0:s:s:{index}"]
            subtitle_tracks = counts.get("subtitleTracks", [])
            if index < len(subtitle_tracks):
                dispositions = subtitle_tracks[index].get("dispositions", [])
                command += [f"-disposition:s:{index}", "+".join(dispositions) if dispositions else "0"]
        for index in range(int(counts.get("attachmentStreams", 0))):
            command += [f"-map_metadata:s:t:{index}", f"0:s:t:{index}"]
    if profile["container"] == "mp4":
        command += ["-movflags", "+faststart"]
    command.append(str(target))
    return command


def validate_preserved_streams(
    source_info: dict,
    output_info: dict,
    container: str,
    expected_audio_streams: int | None = None,
) -> None:
    expected_audio_streams = int(source_info.get("audioStreams", 0)) if expected_audio_streams is None else expected_audio_streams
    if int(output_info.get("audioStreams", 0)) != expected_audio_streams:
        raise RuntimeError(f"转码输出音频流数量不符: 期望 {expected_audio_streams}，实际 {output_info.get('audioStreams', 0)}")
    if container == "mkv":
        for key, label in (("subtitleStreams", "字幕"), ("attachmentStreams", "附件")):
            if int(output_info.get(key, 0)) != int(source_info.get(key, 0)):
                raise RuntimeError(f"转码输出{label}流数量不符: 期望 {source_info.get(key, 0)}，实际 {output_info.get(key, 0)}")
    elif int(output_info.get("subtitleStreams", 0)):
        raise RuntimeError("MP4 输出不应包含内嵌字幕；字幕应保留为外挂文件")


def safe_track_token(value: str | None) -> str:
    token = re.sub(r"[^A-Za-z0-9_-]", "-", str(value or "und"))
    token = re.sub(r"-+", "-", token).strip("-_") or "und"
    return token[:12]


def subtitle_delivery(track: dict) -> dict:
    codec = str(track.get("codec", "unknown")).casefold()
    if codec == "subrip":
        return {"extension": ".srt", "codec": "copy", "plexCompatible": True}
    if codec in {"ass", "ssa"}:
        return {"extension": ".ass", "codec": "copy", "plexCompatible": True}
    if codec == "mov_text":
        return {"extension": ".srt", "codec": "srt", "plexCompatible": True}
    if codec == "webvtt":
        return {"extension": ".vtt", "codec": "copy", "plexCompatible": True}
    return {"extension": ".mks", "codec": "copy", "plexCompatible": False}


def embedded_subtitle_path(output: Path, track: dict, *, font_fallback: bool = False) -> Path:
    ordinal = int(track.get("subtitleOrdinal", track.get("ordinal", 0)))
    parts = [output.stem, f"subtitle-{ordinal:02d}"]
    if track.get("default"):
        parts.append("default")
    if font_fallback:
        parts.append("fonts")
    parts.append(safe_track_token(track.get("language")))
    if track.get("forced"):
        parts.append("forced")
    delivery = subtitle_delivery(track)
    return output.with_name(".".join(parts) + delivery["extension"])


def unique_partial_path(target: Path) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=".subtitle-partial-", suffix=target.suffix, dir=target.parent)
    os.close(descriptor)
    temp = Path(name)
    temp.unlink()
    return temp


def install_no_clobber(temp: Path, target: Path) -> None:
    try:
        os.link(temp, target)
    except FileExistsError as exc:
        raise RuntimeError(f"外挂字幕目标已存在，拒绝覆盖: {target}") from exc
    except OSError as exc:
        if exc.errno not in {errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP}:
            raise
        atomic_copy(temp, target, 0)
    temp.unlink()


def embedded_subtitle_command(source: Path, target: Path, track: dict, attachment_streams: int, *, font_fallback: bool = False, binary: str | None = None) -> list[str]:
    ordinal = int(track.get("subtitleOrdinal", track.get("ordinal", 0)))
    delivery = subtitle_delivery(track)
    command = [binary or ffmpeg_binary(), "-hide_banner", "-nostats", "-nostdin", "-n", "-i", str(source), "-map", f"0:s:{ordinal}"]
    if font_fallback or delivery["extension"] == ".mks":
        command += ["-c:s", "copy"]
        if attachment_streams:
            command += ["-map", "0:t?", "-c:t", "copy"]
            command += ["-map_metadata:s:s:0", f"0:s:s:{ordinal}"]
            for index in range(attachment_streams):
                command += [f"-map_metadata:s:t:{index}", f"0:s:t:{index}"]
    else:
        command += ["-c:s", delivery["codec"], "-map_metadata:s:s:0", f"0:s:s:{ordinal}"]
    command += ["-map_metadata", "-1", "-map_chapters", "-1"]
    if target.suffix.lower() == ".mks":
        command += ["-f", "matroska"]
    command.append(str(target))
    return command


def extract_embedded_subtitles(ctx: dict, plan: dict) -> list[Path]:
    output = plan["output"]
    source_info = plan["sourceInfo"]
    tracks = source_info.get("subtitleTracks", [])
    result = []
    for track in tracks:
        has_fonts = str(track.get("codec", "")).casefold() in {"ass", "ssa"} and int(source_info.get("attachmentStreams", 0)) > 0
        sidecar_paths = [(embedded_subtitle_path(output, track), False)]
        if has_fonts:
            sidecar_paths.append((embedded_subtitle_path(output, track, font_fallback=True).with_suffix(".mks"), True))
        for target, font_fallback in sidecar_paths:
            reuse_existing = os.path.lexists(target)
            if reuse_existing and (target.is_symlink() or not target.is_file()):
                raise RuntimeError(f"外挂字幕目标已存在但不是普通文件，拒绝覆盖: {target}")
            temp = unique_partial_path(target)
            ordinal = int(track.get("subtitleOrdinal", track.get("ordinal", 0)))
            operation = f"提取字幕 {ordinal} ({track.get('codec', 'unknown')})"
            log(ctx, f"{operation}: {plan['source'].name} -> {target.name}")
            run_child(
                ctx,
                embedded_subtitle_command(
                    plan["source"], temp, track, int(source_info.get("attachmentStreams", 0)),
                    font_fallback=font_fallback, binary=ctx.get("ffmpegPath"),
                ),
                operation,
                task_timeout_seconds(ctx["config"]),
            )
            if not temp.is_file() or temp.stat().st_size <= 0:
                raise RuntimeError(f"字幕提取输出为空: {target.name}")
            sidecar_info = ffprobe(temp)
            expected_attachments = int(source_info.get("attachmentStreams", 0)) if font_fallback or subtitle_delivery(track)["extension"] == ".mks" else 0
            if int(sidecar_info.get("subtitleStreams", 0)) != 1 or int(sidecar_info.get("attachmentStreams", 0)) != expected_attachments:
                raise RuntimeError(f"字幕侧车校验失败: {target.name}")
            if reuse_existing:
                if file_digest(temp) != file_digest(target):
                    raise RuntimeError(f"已有外挂字幕与本次提取结果不同，拒绝覆盖: {target}")
                temp.unlink()
            else:
                install_no_clobber(temp, target)
            result.append(target)
    return result


def copy_sidecars(plan: dict) -> list[str]:
    output = plan["output"]
    copied = []
    snapshots = {item["fileName"]: item for item in plan.get("sourceInfo", {}).get("externalSubtitleFiles", [])}
    copied_names = set()
    for sidecar in plan["source"].parent.iterdir():
        if not sidecar.name.startswith(f"{plan['source'].stem}.") or not is_safe_file(plan["source"].parent, sidecar) or sidecar.suffix.lower() not in SUBTITLE_EXTS:
            continue
        snapshot = snapshots.get(sidecar.name)
        if snapshot is None:
            raise RuntimeError(f"来源外挂字幕在轨道清单生成后新增，拒绝静默遗漏: {sidecar.name}")
        verify_sidecar_snapshot(sidecar, int(snapshot["sizeBytes"]), int(snapshot["mtimeNs"]))
        tag = sidecar.name[len(plan["source"].stem):-len(sidecar.suffix)]
        target = output.with_name(f"{output.stem}{tag}{sidecar.suffix.lower()}")
        if os.path.lexists(target):
            if target.is_symlink() or not target.is_file() or file_digest(sidecar) != file_digest(target):
                raise RuntimeError(f"外挂字幕目标已存在且内容不同，拒绝覆盖: {target}")
            verify_sidecar_snapshot(sidecar, int(snapshot["sizeBytes"]), int(snapshot["mtimeNs"]))
            copied.append(str(target))
            copied_names.add(sidecar.name)
            continue
        temp = unique_partial_path(target)
        shutil.copy2(sidecar, temp)
        install_no_clobber(temp, target)
        if file_digest(sidecar) != file_digest(target):
            raise RuntimeError(f"外挂字幕复制校验失败: {sidecar.name}")
        verify_sidecar_snapshot(sidecar, int(snapshot["sizeBytes"]), int(snapshot["mtimeNs"]))
        copied.append(str(target))
        copied_names.add(sidecar.name)
    missing = sorted(set(snapshots) - copied_names)
    if missing:
        raise RuntimeError(f"来源外挂字幕在轨道清单生成后消失，拒绝静默遗漏: {', '.join(missing)}")
    return copied


def transcode(ctx: dict, plans: list[dict]) -> None:
    minimum = float(ctx["config"].get("minMediaDurationSeconds", 120))
    subtitle_sidecars = []
    for plan in plans:
        require_mounted_volume(ctx["baseRoot"], "工作目录")
        output = ctx["outputRoot"] / plan["relative"]
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = output.with_name(f".{output.stem}.partial{output.suffix}")
        temp.unlink(missing_ok=True)
        status_update(ctx["id"], phase="transcoding", currentFile=plan["source"].name)
        log(ctx, f"转码: {plan['source'].name} -> {plan['relative']}")
        run_child(ctx, ffmpeg_command(ctx, plan["source"], temp, plan["sourceInfo"]), "transcoding", task_timeout_seconds(ctx["config"]))
        selection = ctx.get("externalSubtitleSelections", {}).get(str(plan["source"].resolve()))
        if selection:
            try:
                verify_sidecar_snapshot(Path(selection["path"]), int(selection["sizeBytes"]), int(selection["mtimeNs"]))
            except RuntimeError:
                temp.unlink(missing_ok=True)
                raise
        source_stat = plan["source"].stat()
        if source_stat.st_size != plan["sourceSize"] or source_stat.st_mtime_ns != plan["sourceMtimeNs"]:
            temp.unlink(missing_ok=True)
            raise RuntimeError(f"转码期间来源仍在变化: {plan['source'].name}")
        output_info = validate_video(temp, minimum)
        try:
            expected_audio = ctx.get("audioTrackSelection")
            expected_audio_count = len(expected_audio) if expected_audio is not None else int(plan["sourceInfo"].get("audioStreams", 0))
            validate_preserved_streams(plan["sourceInfo"], output_info, ctx["profile"]["container"], expected_audio_count)
        except RuntimeError:
            temp.unlink(missing_ok=True)
            raise
        allowed_shortfall = max(2.0, min(10.0, plan["sourceInfo"]["duration"] * 0.001))
        if output_info["duration"] + allowed_shortfall < plan["sourceInfo"]["duration"]:
            temp.unlink(missing_ok=True)
            raise RuntimeError(f"转码输出疑似截断: {plan['source'].name}")
        os.replace(temp, output)
        plan["output"] = output
        subtitle_sidecars.extend(copy_sidecars(plan))
        plan["embeddedSubtitleSidecars"] = [str(path) for path in extract_embedded_subtitles(ctx, plan)]
        subtitle_sidecars.extend(plan["embeddedSubtitleSidecars"])
        status_update(ctx["id"], subtitleSidecars=subtitle_sidecars)
        source_stat = plan["source"].stat()
        if source_stat.st_size != plan["sourceSize"] or source_stat.st_mtime_ns != plan["sourceMtimeNs"]:
            raise RuntimeError(f"转码期间来源仍在变化: {plan['source'].name}")


def organize(ctx: dict, plans: list[dict]) -> None:
    minimum = float(ctx["config"].get("minMediaDurationSeconds", 120))
    for plan in plans:
        require_mounted_volume(ctx["baseRoot"], "工作目录")
        output = ctx["outputRoot"] / plan["relative"]
        output.parent.mkdir(parents=True, exist_ok=True)
        status_update(ctx["id"], phase="organizing", currentFile=plan["source"].name)
        log(ctx, f"整理原文件: {plan['source'].name} -> {plan['relative']}")
        atomic_copy(plan["source"], output, minimum)
        source_stat = plan["source"].stat()
        if source_stat.st_size != plan["sourceSize"] or source_stat.st_mtime_ns != plan["sourceMtimeNs"]:
            output.unlink(missing_ok=True)
            raise RuntimeError(f"整理期间来源仍在变化: {plan['source'].name}")
        plan["output"] = output
        copy_sidecars(plan)


def xml_text(parent: ET.Element, name: str, value) -> None:
    if value not in (None, "", []):
        ET.SubElement(parent, name).text = str(value)


def write_xml(path: Path, root: ET.Element) -> None:
    # Provider/file metadata may contain characters forbidden in XML 1.0.
    for element in root.iter():
        for field in ("text", "tail"):
            value = getattr(element, field)
            if value is not None:
                setattr(element, field, XML_INVALID_CHARS.sub("", value))
        element.attrib.update({key: XML_INVALID_CHARS.sub("", value) for key, value in element.attrib.items()})
    ET.indent(root, space="  ")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    ET.ElementTree(root).write(temp, encoding="utf-8", xml_declaration=True)
    os.replace(temp, path)


def episode_metadata(metadata: dict, season: int, episode: int) -> dict:
    return next((
        item for item in metadata.get("episodes", [])
        if item.get("season") == season and item.get("episode") == episode
    ), {})


def episode_nfo_root(season: int, episode: int, title: str | None, details: dict) -> ET.Element:
    root = ET.Element("episodedetails")
    xml_text(root, "title", title or f"Episode {episode}")
    xml_text(root, "season", season)
    xml_text(root, "episode", episode)
    xml_text(root, "aired", details.get("aired"))
    xml_text(root, "plot", details.get("plot"))
    xml_text(root, "runtime", details.get("runtime"))
    xml_text(root, "rating", details.get("rating"))
    for director in details.get("directors", []):
        xml_text(root, "director", director)
    for writer in details.get("writers", []):
        xml_text(root, "credits", writer)
    ids = details.get("ids", {}) if isinstance(details.get("ids"), dict) else {}
    for id_type, value in ids.items():
        if value:
            ET.SubElement(root, "uniqueid", {"type": str(id_type)}).text = str(value)
    return root


def write_nfo(ctx: dict, plans: list[dict]) -> None:
    require_mounted_volume(ctx["baseRoot"], "工作目录")
    metadata = ctx["metadata"]
    root_name = "tvshow" if ctx["mediaType"] == "tv" else "movie"
    root = ET.Element(root_name)
    xml_text(root, "title", metadata.get("title"))
    xml_text(root, "originaltitle", metadata.get("originalTitle"))
    xml_text(root, "sorttitle", metadata.get("sortTitle") or metadata.get("title"))
    xml_text(root, "year", metadata.get("year"))
    xml_text(root, "premiered", metadata.get("premiered"))
    xml_text(root, "plot", metadata.get("plot"))
    xml_text(root, "tagline", metadata.get("tagline"))
    xml_text(root, "mpaa", metadata.get("contentRating"))
    if metadata.get("rating") not in (None, ""):
        ratings = ET.SubElement(root, "ratings")
        source = metadata.get("ratingSource") or ("themoviedb" if metadata.get("ids", {}).get("tmdb") else "default")
        rating = ET.SubElement(ratings, "rating", {"name": str(source), "max": "10", "default": "true"})
        xml_text(rating, "value", metadata.get("rating"))
        xml_text(rating, "votes", metadata.get("ratingVotes"))
    xml_text(root, "runtime", metadata.get("runtime"))
    xml_text(root, "status", metadata.get("status"))
    xml_text(root, "studio", metadata.get("studio"))
    for genre in metadata.get("genres", []):
        xml_text(root, "genre", genre)
    for country in metadata.get("countries", []):
        xml_text(root, "country", country)
    for tag in metadata.get("tags", []):
        xml_text(root, "tag", tag)
    for director in metadata.get("directors", []):
        xml_text(root, "director", director)
    for writer in metadata.get("writers", []):
        xml_text(root, "credits", writer)
    for actor in metadata.get("actors", []):
        element = ET.SubElement(root, "actor")
        if isinstance(actor, str):
            xml_text(element, "name", actor)
        else:
            xml_text(element, "name", actor.get("name"))
            xml_text(element, "role", actor.get("role"))
            xml_text(element, "thumb", actor.get("thumb"))
    ids = metadata.get("ids", {}) if isinstance(metadata.get("ids"), dict) else {}
    first = True
    for id_type, value in ids.items():
        if value:
            element = ET.SubElement(root, "uniqueid", {"type": str(id_type), "default": "true" if first else "false"})
            element.text = str(value)
            first = False
    write_xml(ctx["outputRoot"] / f"{root_name}.nfo", root)
    if ctx["mediaType"] == "tv":
        for plan in plans:
            details = episode_metadata(metadata, plan["season"], plan["episode"])
            # 单集使用分集自身 ID；剧集 ID 只留在 tvshow.nfo，避免把整部剧误标成某一集。
            write_xml(
                plan["output"].with_suffix(".nfo"),
                episode_nfo_root(plan["season"], plan["episode"], plan.get("episodeTitle"), details),
            )


def download_image(source: str, destination: Path, ctx: dict) -> None:
    validate_source(source)
    temp_source = ctx["workRoot"] / f".artwork-source{Path(urllib.parse.urlsplit(source).path).suffix or '.img'}"
    if source.startswith(("http://", "https://")):
        request = urllib.request.Request(source, headers={"User-Agent": USER_AGENT})
        try:
            with http_open(request, timeout=30) as response, open(temp_source, "wb") as handle:
                remaining = 25 * 1024 * 1024
                while remaining > 0:
                    if STOP_REQUESTED:
                        raise InterruptedError("任务已停止")
                    chunk = response.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    handle.write(chunk)
                    remaining -= len(chunk)
                if response.read(1):
                    raise RuntimeError("图片超过 25MB")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"图片源返回 HTTP {exc.code}: {redacted_source(source)}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"图片源连接失败: {redacted_source(source)}: {exc.reason}") from exc
        source_path = temp_source
    else:
        source_path = resolve_path(source)
        if not source_path.is_file():
            raise RuntimeError(f"图片不存在: {source_path}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_destination = destination.with_name(f".{destination.stem}.{os.getpid()}.partial{destination.suffix}")
    temp_destination.unlink(missing_ok=True)
    try:
        run_child(
            ctx,
            [ffmpeg_binary(), "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-i", str(source_path), "-frames:v", "1", str(temp_destination)],
            "metadata",
            60,
        )
        if not temp_destination.is_file() or temp_destination.stat().st_size == 0:
            raise RuntimeError(f"图片转换失败: {source_path.name}")
        os.replace(temp_destination, destination)
    finally:
        temp_destination.unlink(missing_ok=True)
        temp_source.unlink(missing_ok=True)


def artwork_source_images(roots) -> list[Path]:
    """收集来源目录中的候选图片；目录不存在（纯下载任务）时返回空列表。"""
    images: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        images.update(path for path in root.rglob("*") if is_safe_file(root, path) and path.suffix.lower() in IMAGE_EXTS)
    return sorted(images)


def poster_artwork_source(metadata: dict, images: list[Path]) -> str:
    """海报来源判定：metadata.posterPath/posterUrl，其次约定名称的本地图片。"""
    return str(metadata.get("posterPath") or metadata.get("posterUrl") or next((str(path) for path in images if path.stem.casefold() in POSTER_SOURCE_STEMS), ""))


def local_artwork_roots(ctx: dict, source: str | None) -> list[Path]:
    """本地来源的图片目录（目录本身或单文件所在目录）；URL/magnet 来源视为无本地图片。"""
    roots = [ctx["sourceRoot"]]
    local = resolve_path(source) if source and is_plausible_path(source) else None
    if local is not None and local.exists():
        roots.append(local if local.is_dir() else local.parent)
    return roots


def ensure_required_artwork(ctx: dict, source: str) -> None:
    """requireArtwork 且没有任何海报来源时失败；在下载完成之后、转码之前调用。

    此时本地来源与下载 payload 都已可见，既不会误拒种子/播放列表自带封面的素材，
    也不会让整季转码白跑（历史故障：转码 45 分钟后才报缺海报）。
    """
    if not ctx["config"].get("metadata", {}).get("requireArtwork"):
        return
    if poster_artwork_source(ctx["metadata"], artwork_source_images(local_artwork_roots(ctx, source))):
        return
    if getattr(ctx.get("args"), "allow_missing_artwork", False):
        log(ctx, "警告: --allow-missing-artwork 已生效；当前任务在缺少海报时继续，NFO/媒体处理不受影响")
        return
    raise RuntimeError("requireArtwork 已开启但找不到任何海报来源；请用 --metadata 提供海报、修正标题/年份，或关闭 requireArtwork")


def write_artwork(ctx: dict, plans: list[dict]) -> None:
    require_mounted_volume(ctx["baseRoot"], "工作目录")
    metadata = ctx["metadata"]
    source_images = artwork_source_images([ctx["sourceRoot"], *(plan["source"].parent for plan in plans)])
    # ponytail: infer only conventional names; ambiguous libraries must provide metadata paths.
    poster = poster_artwork_source(metadata, source_images)
    fanart = metadata.get("fanartPath") or metadata.get("fanartUrl") or next((str(path) for path in source_images if path.stem.casefold() in {"fanart", "backdrop", "background", "art"}), "")
    banner = metadata.get("bannerPath") or metadata.get("bannerUrl") or next((str(path) for path in source_images if path.stem.casefold() == "banner"), "")
    clearlogo = metadata.get("clearlogoPath") or metadata.get("clearlogoUrl") or next((str(path) for path in source_images if path.stem.casefold() in {"clearlogo", "logo"}), "")
    required = bool(ctx["config"].get("metadata", {}).get("requireArtwork", False)) and not getattr(ctx.get("args"), "allow_missing_artwork", False)
    for kind, source, filename in (("poster", poster, "poster.jpg"), ("fanart", fanart, "fanart.jpg"), ("banner", banner, "banner.jpg"), ("clearlogo", clearlogo, "clearlogo.png")):
        if not source:
            if required and kind == "poster":
                raise RuntimeError("未找到必需的海报")
            continue
        try:
            download_image(str(source), ctx["outputRoot"] / filename, ctx)
        except InterruptedError:
            raise
        except Exception as exc:
            if required and kind == "poster":
                raise
            log(ctx, f"警告: {kind} 获取失败: {exc}")
    # Plex 单集图片必须与视频同名，只替换图片扩展名。
    if ctx["mediaType"] == "tv":
        for plan in plans:
            details = episode_metadata(metadata, plan["season"], plan["episode"])
            thumb = details.get("thumbPath") or details.get("thumbUrl")
            if not thumb:
                continue
            try:
                download_image(str(thumb), plan["output"].with_suffix(".jpg"), ctx)
            except InterruptedError:
                raise
            except Exception as exc:
                log(ctx, f"警告: S{plan['season']:02d}E{plan['episode']:02d} 剧照获取失败: {exc}")
        season_poster = metadata.get("seasonPosterPath") or metadata.get("seasonPosterUrl")
        season = metadata.get("seasonNumber")
        season = int(season) if season is not None else None
        season_plan = next((plan for plan in plans if plan["season"] == season), None)
        if season_poster and season_plan:
            filename = "season-specials-poster.jpg" if season == 0 else f"Season{season:02d}.jpg"
            try:
                download_image(str(season_poster), season_plan["output"].parent / filename, ctx)
            except InterruptedError:
                raise
            except Exception as exc:
                log(ctx, f"警告: S{season:02d} 季海报获取失败: {exc}")


def missing_episode_report(ctx: dict, plans: list[dict]) -> str | None:
    """剧集缺集检查：对本次覆盖到的季，按已知集数范围找空洞。只报告，不阻断。"""
    if ctx["mediaType"] != "tv" or ctx["args"].playlist or len(plans) < 2:
        return None
    known = {(item["season"], item["episode"]) for item in ctx["metadata"].get("episodes", [])}
    by_season: dict[int, set[int]] = {}
    for plan in plans:
        if plan["season"] is not None:
            by_season.setdefault(plan["season"], set()).add(plan["episode"])
    missing: dict[str, list[int]] = {}
    for season, episodes in sorted(by_season.items()):
        candidates = {episode for s, episode in known if s == season} or set(range(1, max(episodes) + 1))
        gaps = sorted(candidates - episodes)
        if gaps:
            missing[f"S{season:02d}"] = gaps
    return missing or None


def repair_root(value: str, apply: bool) -> Path:
    raw = Path(os.path.expandvars(value)).expanduser()
    if raw.is_symlink():
        raise RuntimeError(f"修复目录不得是符号链接: {raw}")
    root = raw.resolve()
    if root in {Path("/"), Path.home().resolve(), Path("/Volumes")} or not root.is_dir():
        raise RuntimeError(f"请指定一个已存在的单部剧目录: {root}")
    require_mounted_volume(root, "修复目录")
    if apply and not os.access(root, os.W_OK):
        raise RuntimeError(f"修复目录不可写: {root}")
    return root


def repair_sidecars(root: Path, video: Path) -> list[Path]:
    return sorted(
        path for path in video.parent.iterdir()
        if path != video
        and (path.name.startswith(f"{video.stem}.") or path.stem == f"{video.stem}-thumb")
        and path.suffix.lower() in REPAIR_SIDECAR_EXTS
        and is_safe_file(root, path)
    )


def build_repair_plan(config: dict, args) -> dict:
    if args.season < 0:
        raise ValueError("--season 不得小于 0")
    root = repair_root(args.root, args.apply)
    metadata = resolve_metadata(config, args)
    _profile_name, profile = select_profile(config, "tv", args.profile)
    naming_name, naming = select_naming(config, profile, "tv", args.naming)
    canonical = canonical_name(metadata.get("title") or args.title, metadata.get("year"))
    videos = media_files(root)
    if not videos:
        raise RuntimeError(f"修复目录没有媒体文件: {root}")
    looks_like_show = (root / "tvshow.nfo").is_file() or any(
        len(path.relative_to(root).parts) == 1
        or re.fullmatch(r"(?i)(?:season|s)\s*\d+|第\s*\d+\s*季", path.relative_to(root).parts[0])
        for path in videos
    )
    if not looks_like_show:
        raise RuntimeError(f"修复只接受单部剧目录，不能直接传媒体库或分类根目录: {root}")

    base_fields = {
        "title": sanitize_component(metadata.get("title") or args.title),
        "canonical": canonical,
        "year": metadata.get("year") or "",
    }
    seen_episodes = set()
    seen_sources = set()
    seen_targets = set()
    moves = []
    nfo_updates = []
    items = []
    for video in videos:
        parsed = episode_from_name(video, args.season, getattr(args, "episode_offset", 0))
        if not parsed:
            items.append({"source": str(video), "action": "keep", "reason": "unrecognized-episode"})
            continue
        season, episode = parsed
        if (season, episode) in seen_episodes:
            raise RuntimeError(f"同一季集存在多个媒体文件，拒绝修复: S{season:02d}E{episode:02d}")
        seen_episodes.add((season, episode))
        details = episode_metadata(metadata, season, episode)
        raw_title = details.get("title")
        if not raw_title:
            items.append({
                "source": str(video), "action": "keep", "reason": "no-reliable-title",
                "season": season, "episode": episode,
            })
            continue
        episode_title = sanitize_component(str(raw_title))
        fields = {
            **base_fields,
            "season": season,
            "episode": episode,
            "episodeTitle": episode_title,
            "episodeTitleSuffix": f" - {episode_title}",
            "ext": video.suffix.lower().lstrip("."),
        }
        relative = render_path(naming["seasonDir"], fields) / render_path(naming["episodeFile"], fields)
        target_video = root / relative
        if not target_video.resolve(strict=False).is_relative_to(root):
            raise RuntimeError(f"修复目标逃逸: {target_video}")
        action = "keep" if target_video == video else "rename"
        items.append({
            "source": str(video), "target": str(target_video), "action": action,
            "season": season, "episode": episode, "title": episode_title,
        })
        for source in [video, *repair_sidecars(root, video)]:
            if source == video:
                target = target_video
            else:
                tag = "" if source.stem == f"{video.stem}-thumb" else source.name[len(video.stem):-len(source.suffix)]
                target = target_video.with_name(f"{target_video.stem}{tag}{source.suffix.lower()}")
            if source == target:
                continue
            if source in seen_sources or target in seen_targets:
                raise RuntimeError(f"修复映射重复: {source} -> {target}")
            if target.exists():
                raise RuntimeError(f"修复目标已存在，拒绝覆盖: {target}")
            stat_info = source.stat()
            seen_sources.add(source)
            seen_targets.add(target)
            moves.append({
                "source": source, "target": target,
                "identity": (stat_info.st_dev, stat_info.st_ino, stat_info.st_size, stat_info.st_mtime_ns),
            })
        if args.update_nfo:
            nfo_target = target_video.with_suffix(".nfo")
            if nfo_target.is_symlink():
                raise RuntimeError(f"NFO 目标不安全: {nfo_target}")
            nfo_updates.append({
                "target": nfo_target,
                "root": episode_nfo_root(season, episode, episode_title, details),
            })

    return {
        "version": VERSION,
        "configSchemaVersion": CONFIG_SCHEMA_VERSION,
        "mode": "apply" if args.apply else "preview",
        "root": root,
        "rootIdentity": directory_identity(root),
        "canonical": canonical,
        "naming": naming_name,
        "moves": moves,
        "nfoUpdates": nfo_updates,
        "items": items,
    }


def apply_repair_plan(config: dict, plan: dict) -> None:
    root = plan["root"]
    state_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_STATE_DIR") or config.get("stateDir") or (RUNTIME_DIR / "repair"))
    require_work_root(state_root, "状态目录")
    lock_name = hashlib.sha256(str(root).encode()).hexdigest()[:16]
    with json_lock(state_root / f"repair-{lock_name}.json"):
        require_mounted_volume(root, "修复目录")
        if directory_identity(root) != plan["rootIdentity"]:
            raise RuntimeError(f"修复目录在预览后发生变化: {root}")
        for move in plan["moves"]:
            source, target = move["source"], move["target"]
            if not is_safe_file(root, source):
                raise RuntimeError(f"修复来源不安全或已变化: {source}")
            stat_info = source.stat()
            identity = (stat_info.st_dev, stat_info.st_ino, stat_info.st_size, stat_info.st_mtime_ns)
            if identity != move["identity"]:
                raise RuntimeError(f"修复来源在预览后发生变化: {source}")
            if target.exists() or target.is_symlink():
                raise RuntimeError(f"修复目标已存在，拒绝覆盖: {target}")
            if not target.resolve(strict=False).is_relative_to(root):
                raise RuntimeError(f"修复目标逃逸: {target}")

        for move in plan["moves"]:
            target = move["target"]
            ensure_target_parent({"targetRoot": root, "targetIdentity": plan["rootIdentity"]}, target.parent)
            try:
                os.link(move["source"], target, follow_symlinks=False)
            except FileExistsError as exc:
                raise RuntimeError(f"修复目标已存在，拒绝覆盖: {target}") from exc
            except OSError as exc:
                if exc.errno not in {errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP}:
                    raise
                # ponytail: SMB and some filesystems lack hard links; verified copy is the safe fallback.
                atomic_copy(move["source"], target, 0)

        if directory_identity(root) != plan["rootIdentity"]:
            raise RuntimeError(f"修复目录在执行期间发生变化: {root}")
        for move in plan["moves"]:
            source, target = move["source"], move["target"]
            if not existing_matches(source, target, 0):
                raise RuntimeError(f"修复副本校验失败，保留原文件: {target}")
        # 所有新路径都完成逐字节校验后才移除旧路径；中途失败最多留下副本，不会丢失媒体。
        for move in plan["moves"]:
            move["source"].unlink()

        for update in plan["nfoUpdates"]:
            target = update["target"]
            if not target.resolve(strict=False).is_relative_to(root):
                raise RuntimeError(f"NFO 目标逃逸: {target}")
            if target.is_symlink():
                raise RuntimeError(f"NFO 目标不安全: {target}")
            ensure_target_parent({"targetRoot": root, "targetIdentity": plan["rootIdentity"]}, target.parent)
            descriptor, temp_name = tempfile.mkstemp(prefix="repair-nfo-", suffix=".nfo", dir=state_root)
            os.close(descriptor)
            temp = Path(temp_name)
            try:
                write_xml(temp, update["root"])
                if target.exists():
                    atomic_replace_nfo(temp, target)
                else:
                    atomic_copy(temp, target, 0)
            finally:
                temp.unlink(missing_ok=True)


def command_repair(args) -> int:
    config = load_config()
    plan = build_repair_plan(config, args)
    if args.apply:
        apply_repair_plan(config, plan)
    output = {
        key: value for key, value in plan.items()
        if key not in {"rootIdentity", "moves", "nfoUpdates"}
    }
    output["root"] = str(plan["root"])
    output["renameCount"] = len(plan["moves"])
    output["nfoUpdateCount"] = len(plan["nfoUpdates"])
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Subtitle subsystem (subs)
# ---------------------------------------------------------------------------

SUBS_PROVIDER_TYPES = {"local_dir", "local_cache", "api", "web_cookie", "web_mt"}
SUBS_AUTH_TYPES = {"none", "api_key_header", "bearer_token", "token_param", "cookie_file"}
SUBS_FORMATS = {"bilingual_ass", "zh_srt"}
SUBS_CHALLENGE_CODES = {401, 402, 403, 429}
SUBS_CHALLENGE_MARKERS = ("turnstile", "hcaptcha", "g-recaptcha", "recaptcha", "微信验证", "安全验证", "cf-chl-")
SUBS_BITMAP_CODECS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "xsub", "ass_bitmap"}
SUBS_ASS_TAG_RE = re.compile(r"\{[^}]*\}")
SUBS_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
SUBS_PRIVATE_USE_RE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U0010ffff]")
SUBS_SUFFIX_TAG_RE = re.compile(r"(?i)^(zh(?:[-_](?:cn|tw|hk|hans|hant))?|zho|chi)$")
SUBS_VARIANT_TOKENS = {
    "director's cut": "directors", "directors cut": "directors", "director cut": "directors",
    "extended": "extended", "extended cut": "extended", "unrated": "unrated", "imax": "imax", "theatrical": "theatrical",
}
SUBS_ZH_HK_HINTS = ("粤语", "粵語", "港式", "广东话", "廣東話", "cantonese")


def subs_title_match_ratio(title: str, release_name: str) -> float:
    """Token overlap ratio between requested title and candidate release name."""
    stop = {"the", "a", "an", "of", "and", "to", "in", "on", "for", "with", "2018", "2019", "2020", "2021", "2022", "2023", "2024", "2025", "2026"}
    spaced_title = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(title or "")).casefold()
    title_tokens = {t for t in re.findall(r"[a-z0-9]+", spaced_title) if t not in stop and len(t) >= 2}
    rel_tokens = set(re.findall(r"[a-z0-9]+", str(release_name or "").casefold()))
    if not title_tokens:
        # Non-Latin title (e.g. Chinese): check substring presence of CJK substring or allow all with lower confidence.
        clean_title = re.sub(r"\s+", "", str(title or ""))
        return 1.0 if clean_title and clean_title[:3] in release_name else 0.4
    # Count each title token as matched if exact or contained in a longer release token (handles CamelCase joins like BgMovie).
    matched_count = 0
    for tt in title_tokens:
        if tt in rel_tokens or (len(tt) >= 3 and any(tt in rt for rt in rel_tokens)):
            matched_count += 1
    return matched_count / len(title_tokens)
SUBS_AD_PATTERNS = (
    re.compile(r"(?i)www\.[a-z0-9-]+\.(?:com|net|org|cc|me|io|tv)\b"),
    re.compile(r"(?:最新电影|蓝光电影|高清影视|字幕组官网|影视天堂|电影天堂)[^\n]{0,20}(?:下载|网址|www\.)"),
)


def default_subs_config() -> dict:
    return {
        "enabled": False,
        "autoAfterProcess": False,
        "autoMovieOnline": True,
        "autoTvOnline": False,
        "outputFormats": ["bilingual_ass"],
        "languageTagStyle": "zh",
        "secondaryLanguageTag": "zh-Hans",
        "playerProfile": "plex",
        "noClobber": True,
        "allowUpgradeFromMt": False,
        "allowMt": False,
        "acceptZhTw": True,
        "fontName": "PingFang SC",
        "fontSize": 52,
        "marginV": 36,
        "probeTimeoutSeconds": 45,
        "maxDownloadsPerRun": 1,
        "cjkRatioMin": 0.6,
        "coverageMin": 0.8,
        "maxEndDeltaSeconds": 90.0,
        "correlationMin": 0.35,
        "ocrMode": "auto",
        "ocrOnMissingSoftSubs": False,
        "assumeHardSubWhenOcrUnavailable": False,
        "retries": 2,
        "cooldownSeconds": 3600,
        "strict": False,
        "allowExternalAligner": False,
        "providers": {},
    }


def subs_settings(config: dict) -> dict:
    merged = default_subs_config()
    raw = config.get("subs", {})
    if isinstance(raw, dict):
        merged.update(raw)
        providers = dict(raw.get("providers") or {}) if isinstance(raw.get("providers"), dict) else {}
        merged["providers"] = providers
    return merged


def subs_state_dir(config: dict) -> Path:
    base_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_BASE_DIR") or config.get("baseDir") or (SKILL_DIR / "work"))
    state_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_STATE_DIR") or config.get("stateDir") or (base_root / ".state"))
    return state_root / "subs"


def subs_cache_dir(config: dict, settings: dict) -> Path:
    return resolve_path(settings["cacheDir"]) if settings.get("cacheDir") else subs_state_dir(config) / "cache"


def subs_drop_in_dir(config: dict, settings: dict) -> Path:
    return resolve_path(settings["dropInDir"]) if settings.get("dropInDir") else subs_state_dir(config) / "drop-in"


def subs_backup_dir(config: dict, settings: dict) -> Path:
    return resolve_path(settings["backupDir"]) if settings.get("backupDir") else subs_state_dir(config) / "backups"


def subs_manifest_path(config: dict) -> Path:
    return subs_state_dir(config) / "manifest.json"


def subs_provider_state_path(config: dict) -> Path:
    return subs_state_dir(config) / "provider-state.json"


def subs_manual_path(config: dict) -> Path:
    return subs_state_dir(config) / "manual-required.json"


def validate_subs_config(subs: dict) -> None:
    if not isinstance(subs, dict):
        raise RuntimeError("subs 必须是对象")
    for key in ("enabled", "autoAfterProcess", "autoMovieOnline", "autoTvOnline", "noClobber", "allowUpgradeFromMt", "allowMt", "acceptZhTw", "strict", "allowExternalAligner"):
        if key in subs and not isinstance(subs[key], bool):
            raise RuntimeError(f"subs.{key} 必须是布尔值")
    formats = subs.get("outputFormats", ["bilingual_ass"])
    if not isinstance(formats, list) or not formats or any(item not in SUBS_FORMATS for item in formats):
        raise RuntimeError(f"subs.outputFormats 只能是 {sorted(SUBS_FORMATS)} 的非空数组")
    if subs.get("languageTagStyle", "zh") not in {"zh", "chi", "zho", "zh-CN"}:
        raise RuntimeError("subs.languageTagStyle 必须是 zh、chi、zho 或 zh-CN")
    for key, minimum, maximum in (
        ("fontSize", 1, 300), ("marginV", 0, 1000), ("cooldownSeconds", 1, 864000), ("retries", 0, 5),
        ("probeTimeoutSeconds", 5, 300), ("maxDownloadsPerRun", 1, 5),
    ):
        if key in subs and (not isinstance(subs[key], int) or isinstance(subs[key], bool) or not minimum <= subs[key] <= maximum):
            raise RuntimeError(f"subs.{key} 超出范围 {minimum}-{maximum}")
    providers = subs.get("providers", {})
    if not isinstance(providers, dict):
        raise RuntimeError("subs.providers 必须是对象")
    for name, provider in providers.items():
        if not isinstance(provider, dict) or not isinstance(provider.get("type"), str) or provider["type"] not in SUBS_PROVIDER_TYPES:
            raise RuntimeError(f"subs.providers.{name}.type 无效")
        if not isinstance(provider.get("enabled", False), bool):
            raise RuntimeError(f"subs.providers.{name}.enabled 必须是布尔值")
        priority = provider.get("priority", 100)
        if not isinstance(priority, int) or isinstance(priority, bool):
            raise RuntimeError(f"subs.providers.{name}.priority 必须是整数")
        media = provider.get("media", ["movie", "tv"])
        if not isinstance(media, list) or any(item not in {"movie", "tv"} for item in media):
            raise RuntimeError(f"subs.providers.{name}.media 只能包含 movie/tv")
        if "baseUrl" in provider and provider["baseUrl"]:
            parsed = urllib.parse.urlsplit(str(provider["baseUrl"]))
            if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
                raise RuntimeError(f"subs.providers.{name}.baseUrl 必须是无凭据 HTTP(S) URL")
        auth = provider.get("auth", {"type": "none"})
        if not isinstance(auth, dict) or auth.get("type", "none") not in SUBS_AUTH_TYPES:
            raise RuntimeError(f"subs.providers.{name}.auth.type 无效")
        if auth.get("type") == "cookie_file":
            if "cookieFile" in auth and not isinstance(auth.get("cookieFile"), str):
                raise RuntimeError(f"subs.providers.{name}.auth.cookieFile 必须是路径字符串")
        on_challenge = provider.get("onChallenge", "circuit_break")
        if on_challenge != "circuit_break":
            raise RuntimeError(f"subs.providers.{name}.onChallenge 只支持 circuit_break")
        for block_name in ("search", "download"):
            block = provider.get(block_name)
            if block is not None:
                if not isinstance(block, dict) or not isinstance(block.get("url"), str):
                    raise RuntimeError(f"subs.providers.{name}.{block_name} 必须包含字符串 url 模板")


def subs_format_timestamp(seconds: float, separator: str = ",") -> str:
    milliseconds = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, ms = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{ms:03d}"


def subs_parse_timestamp(value: str) -> float:
    match = re.fullmatch(r"\s*(\d{1,3}):(\d{1,2}):(\d{1,2})[.,](\d{1,3})\s*", value)
    if not match:
        raise ValueError(f"无效字幕时间戳: {value}")
    hours, minutes, secs, fraction = (int(part) for part in match.groups())
    millis = fraction if len(match.group(4)) == 3 else fraction * 10
    return hours * 3600 + minutes * 60 + secs + millis / 1000.0


def subs_strip_ass_tags(text: str) -> str:
    clean = SUBS_ASS_TAG_RE.sub("", text.replace("\\N", "\n").replace("\\n", "\n")).strip()
    return clean


_SUBS_DROP_ASS_OVERRIDES = {
    "an", "a", "pos", "move", "fs", "bord", "shad", "blur", "be", "xbord", "ybord",
    "xshad", "yshad", "org", "fad", "fade", "t", "clip", "iclip", "p", "pbo", "fn",
}


def subs_sanitize_cue_text(raw_text: str) -> str:
    """Normalize tags safely for ASS output without allowing literal \\N injection or layout overrides."""
    text = str(raw_text or "").replace("\r\n", "\n").replace("\r", "\n")
    # Normalize ASS line breaks through real newlines; never let raw text emit unescaped backslash escapes into Dialogue.
    text = text.replace("\\N", "\n").replace("\\n", " ").replace("\\h", " ")
    # Translate common HTML/SRT italic/bold tags to ASS overrides.
    text = re.sub(r"(?i)<i>", lambda _m: "{\\i1}", text)
    text = re.sub(r"(?i)</i>", lambda _m: "{\\i0}", text)
    text = re.sub(r"(?i)<b>", lambda _m: "{\\b1}", text)
    text = re.sub(r"(?i)</b>", lambda _m: "{\\b0}", text)
    text = re.sub(r"(?i)</?(?:font|u|s|span|br)[^>]*>", "", text)

    def clean_override(match: re.Match) -> str:
        inner = match.group(1)
        parts = []
        for chunk in re.split(r"\\", inner):
            if not chunk:
                continue
            key_match = re.match(r"([a-zA-Z]+)", chunk)
            key = key_match.group(1).casefold() if key_match else ""
            if key in _SUBS_DROP_ASS_OVERRIDES:
                continue
            if key in {"i", "b", "u", "s"} and re.fullmatch(r"[ibus][01]", chunk, re.I):
                parts.append(chunk)
                continue
            if key in {"c", "1c", "2c", "3c", "4c", "alpha", "alpha1"}:
                continue
        return ("{" + "\\" + "\\".join(parts) + "}") if parts else ""

    text = re.sub(r"\{([^}]*)\}", clean_override, text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def subs_is_sound_effect(text: str) -> bool:
    plain = re.sub(r"\s+", "", text)
    if not plain:
        return True
    if re.fullmatch(r"[\[\(【]?[♪♫♬～~\-—·\s]+[\]\)】]?", plain):
        return True
    return bool(re.fullmatch(r"[\[\(【](?:music|applause|laughter|noise|sfx|sound|音乐|掌声|笑声|音效|嘈杂声)[^\]\)】]{0,12}[\]\)】]", plain, re.I))


def subs_parse_srt(text: str) -> list[dict]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n{2,}", normalized.strip()) if normalized.strip() else []
    cues = []
    for block in blocks:
        lines = block.splitlines()
        index = 0
        if lines and "-->" not in lines[0]:
            index = 1
        if index >= len(lines) or "-->" not in lines[index]:
            continue
        timing = lines[index].split("-->")
        try:
            start = subs_parse_timestamp(timing[0].strip().split()[0])
            end = subs_parse_timestamp(timing[1].strip().split()[0])
        except ValueError:
            continue
        body = "\n".join(lines[index + 1:]).strip()
        if end > start and body:
            cues.append({"start": start, "end": end, "text": body})
    return cues


def subs_parse_ass(text: str) -> tuple[dict, list[dict]]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    info: dict[str, str] = {}
    cues: list[dict] = []
    section = ""
    format_fields: list[str] = []
    for raw_line in normalized.splitlines():
        line = raw_line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].casefold()
            continue
        if section == "script info" and ":" in line and not line.startswith(";"):
            key, value = line.split(":", 1)
            info[key.strip().casefold()] = value.strip()
        elif section == "events" and line.casefold().startswith("format:"):
            format_fields = [part.strip().casefold() for part in line.split(":", 1)[1].split(",")]
        elif section == "events" and line.casefold().startswith("dialogue:") and format_fields:
            payload = line.split(":", 1)[1].strip()
            max_split = len(format_fields) - 1
            parts = [part.strip() for part in payload.split(",", max(max_split, 0))]
            if len(parts) < 3:
                continue
            row = dict(zip(format_fields, parts))
            try:
                start = subs_parse_timestamp(row.get("start", ""))
                end = subs_parse_timestamp(row.get("end", ""))
            except ValueError:
                continue
            body = row.get("text", "")
            if end > start and subs_strip_ass_tags(body):
                cues.append({"start": start, "end": end, "text": body})
    return info, cues


def subs_parse_text(text: str, extension: str = ".srt") -> tuple[dict, list[dict]]:
    if extension.lower() in {".ass", ".ssa"} or "[script info]" in text[:4096].casefold():
        return subs_parse_ass(text)
    return {}, subs_parse_srt(text)


def subs_is_cjk_visual_line(line: str) -> bool:
    clean = subs_strip_ass_tags(line)
    return bool(SUBS_CJK_RE.search(clean))


def subs_chinese_visual_lines(cues: list[dict]) -> list[str]:
    lines: list[str] = []
    for cue in cues:
        for visual in str(cue["text"]).replace("\\N", "\n").splitlines():
            if subs_is_cjk_visual_line(visual):
                lines.append(subs_strip_ass_tags(visual))
    return lines


def subs_cjk_ratio(cues: list[dict]) -> tuple[float, int]:
    chinese_lines = subs_chinese_visual_lines(cues)
    text = "".join(chinese_lines)
    cjk = len(SUBS_CJK_RE.findall(text))
    counted = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fffA-Za-z0-9]", text))
    ratio = (cjk / counted) if counted else 0.0
    return ratio, len(chinese_lines)


def subs_dialogue_intervals(cues: list[dict], chinese_only: bool = False) -> list[tuple[float, float]]:
    intervals = []
    for cue in cues:
        raw = str(cue["text"])
        lines = raw.replace("\\N", "\n").splitlines()
        if chinese_only:
            relevant = [line for line in lines if subs_is_cjk_visual_line(line)]
            if not relevant:
                continue
            probe = " ".join(subs_strip_ass_tags(line) for line in relevant)
        else:
            probe = subs_strip_ass_tags(raw)
        if not probe or subs_is_sound_effect(probe):
            continue
        intervals.append((float(cue["start"]), float(cue["end"])))
    intervals.sort()
    merged: list[list[float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def subs_interval_intersection(left: list[tuple[float, float]], right: list[tuple[float, float]]) -> float:
    total = 0.0
    i = j = 0
    while i < len(left) and j < len(right):
        start = max(left[i][0], right[j][0])
        end = min(left[i][1], right[j][1])
        if end > start:
            total += end - start
        if left[i][1] <= right[j][1]:
            i += 1
        else:
            j += 1
    return total


def subs_total_duration(intervals: list[tuple[float, float]]) -> float:
    return sum(end - start for start, end in intervals)


def subs_is_full_text_track(track: dict) -> tuple[bool, str]:
    codec = str(track.get("codec", "")).casefold()
    ext = "." + str(track.get("sidecarFormat", "")).lstrip(".").lower()
    if track.get("forced") or str(track.get("language", "")).casefold().endswith("forced"):
        return False, "forced"
    if codec in SUBS_BITMAP_CODECS or (codec not in TEXT_SUBTITLE_CODECS and ext not in {".srt", ".ass", ".ssa", ".vtt", ".mks"}):
        return False, "bitmap"
    language = str(track.get("language") or "und").casefold()
    if language == "und":
        return False, "und"
    if language not in {"zh", "zho", "chi", "zh-cn", "zh-hans", "zh-tw", "zh-hant", "zh-hk"}:
        return False, "other_language"
    return True, "candidate"


def subs_classify_inventory(inventory: dict) -> dict:
    simplified: list[dict] = []
    traditional: list[dict] = []
    hk: list[dict] = []
    und: list[dict] = []
    bitmaps: list[dict] = []
    english_refs: list[dict] = []
    for track in inventory.get("subtitleTracks", []):
        if track.get("forced"):
            continue
        language = str(track.get("language", "und")).casefold()
        if language.startswith("en") and not track.get("forced"):
            english_refs.append({"source": "embedded", "track": track})
        ok, reason = subs_is_full_text_track(track)
        if reason == "bitmap":
            bitmaps.append(track)
            continue
        if not ok and reason != "und":
            continue
        record = {"source": "embedded", "track": track}
        tag_text = f"{track.get('title') or ''} {track.get('handlerName') or ''}".casefold()
        tag_hk = any(hint in tag_text for hint in SUBS_ZH_HK_HINTS) or "cantonese" in tag_text
        tag_tw = any(hint in tag_text for hint in ("繁體", "繁体", "traditional"))
        if language == "zh-hk" or (tag_hk and (language.startswith("zh") or language in {"zho", "chi", "und"})):
            hk.append(record)
        elif language in {"zh-tw", "zh-hant"} or (tag_tw and (language.startswith("zh") or language in {"zho", "chi", "und"})):
            traditional.append(record)
        elif language == "und":
            und.append(record)
        elif ok:
            simplified.append(record)
    for sidecar in inventory.get("externalSubtitleFiles", []):
        ext = sidecar.get("extension", "").lower()
        if ext in {"sup", "sub", "idx"} or any(s.get("codec", "").casefold() in SUBS_BITMAP_CODECS for s in sidecar.get("tracks", [])):
            bitmaps.append({"source": "sidecar", "file": sidecar["fileName"]})
            continue
        tracks = sidecar.get("tracks") or [{"language": "und", "codec": "subrip" if ext == "srt" else "ass"}]
        for track in tracks:
            merged = dict(track)
            merged["codec"] = "subrip" if ext == "srt" else "ass"
            merged["sidecarFormat"] = ext
            language = str(merged.get("language", "und")).casefold()
            if language.startswith("en"):
                english_refs.append({"source": "sidecar", "sidecar": sidecar, "track": merged})
            ok, reason = subs_is_full_text_track(merged)
            record = {"source": "sidecar", "sidecar": sidecar, "track": merged}
            if not ok and reason != "und":
                continue
            if language == "zh-hk":
                hk.append(record)
            elif language in {"zh-tw", "zh-hant"}:
                traditional.append(record)
            elif language == "und":
                und.append(record)
            else:
                simplified.append(record)
    return {
        "simplified": simplified, "traditional": traditional, "hk": hk, "und": und,
        "bitmaps": bitmaps, "englishRefs": english_refs,
    }


def subs_extract_embedded_cues(source: Path, track: dict, work_dir: Path) -> list[dict]:
    delivery = subtitle_delivery(track)
    if delivery["extension"] == ".mks":
        return []
    source_stat = source.stat()
    ordinal = int(track.get("subtitleOrdinal", track.get("ordinal", 0)))
    cache_key = f"emb|{source.resolve()}|{source_stat.st_size}|{source_stat.st_mtime_ns}|{ordinal}|{delivery['extension']}"
    cached_text = subs_probe_cache_get(source_stat, cache_key)
    if cached_text is not None:
        _info, cached_cues = subs_parse_text(cached_text, delivery["extension"])
        return cached_cues
    if subs_negative_cache_is_fresh(source_stat, cache_key):
        return []
    target = work_dir / f"embedded-{ordinal}{delivery['extension']}"
    timeout_seconds = float(getattr(_SUBS_TLS, "extract_timeout", 45.0))
    command = [
        ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
        "-i", str(source), "-map", f"0:s:{ordinal}",
    ]
    if delivery["extension"] == ".ass":
        command += ["-c:s", "ass"]
    else:
        command += ["-c:s", delivery["codec"]]
    command += ["-map_metadata", "-1", "-map_chapters", "-1", str(target)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=max(5.0, timeout_seconds), check=False)
    except subprocess.TimeoutExpired:
        target.unlink(missing_ok=True)
        subs_negative_cache_put(source_stat, cache_key)
        return []
    if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
        subs_negative_cache_put(source_stat, cache_key)
        return []
    raw = target.read_bytes()
    decoded, _ = subs_decode_bytes(raw)
    _info, cues = subs_parse_text(decoded, delivery["extension"])
    subs_probe_cache_put(source_stat, cache_key, decoded)
    return cues


def subs_sidecar_cues(sidecar: dict) -> list[dict]:
    path = Path(sidecar["path"])
    source_stat = path.stat()
    cache_key = f"sc|{path.resolve()}|{source_stat.st_size}|{source_stat.st_mtime_ns}|{sidecar.get('extension', 'srt')}"
    cached_text = subs_probe_cache_get(source_stat, cache_key)
    if cached_text is not None:
        _info, cached_cues = subs_parse_text(cached_text, "." + sidecar.get("extension", "srt"))
        return cached_cues
    raw = path.read_bytes()
    decoded, _ = subs_decode_bytes(raw)
    _info, cues = subs_parse_text(decoded, "." + sidecar.get("extension", "srt"))
    subs_probe_cache_put(source_stat, cache_key, decoded)
    return cues


def subs_probe_cache_file(config: dict | None = None) -> Path:
    active_state = getattr(_SUBS_TLS, "state_dir", None)
    if active_state is not None:
        return Path(active_state) / "subs" / "probe-cache.json"
    if config is None:
        env_state = os.environ.get("MEDIA_DOWNLOADER_STATE_DIR")
        return (resolve_path(env_state) if env_state else subs_state_dir({"stateDir": ""})).joinpath("subs", "probe-cache.json")
    return subs_state_dir(config) / "probe-cache.json"


_SUBS_TLS = threading.local()


def subs_cache_readonly() -> bool:
    return bool(getattr(_SUBS_TLS, "readonly", False))


def subs_negative_cache_is_fresh(source_stat, cache_key: str) -> bool:
    cache_path = subs_probe_cache_file()
    try:
        data = read_json(cache_path, {})
        entry = data.get("neg:" + cache_key)
        if isinstance(entry, dict) and time.time() - float(entry.get("savedAt", 0)) < 86400.0:
            return True
    except Exception:
        pass
    return False


def subs_negative_cache_put(source_stat, cache_key: str) -> None:
    if subs_cache_readonly():
        return
    cache_path = subs_probe_cache_file()
    try:
        with json_lock(cache_path):
            data = read_json(cache_path, {})
            data["neg:" + cache_key] = {"savedAt": time.time()}
            atomic_json(cache_path, data, private=True)
    except OSError:
        pass


def subs_probe_cache_get(source_stat, cache_key: str) -> str | None:
    cache_path = subs_probe_cache_file()
    try:
        data = read_json(cache_path, {})
    except Exception:
        return None
    entry = data.get(cache_key)
    if isinstance(entry, dict) and isinstance(entry.get("text"), str):
        if len(entry["text"]) > 2_000_000:
            return None
        return entry["text"]
    return None


def subs_probe_cache_put(source_stat, cache_key: str, text: str) -> None:
    if subs_cache_readonly() or len(text) > 2_000_000:
        return
    cache_path = subs_probe_cache_file()
    try:
        with json_lock(cache_path):
            data = read_json(cache_path, {})
            data.pop("neg:" + cache_key, None)
            if len(data) >= 3000 and cache_key not in data:
                items = list(data.items())[:1500]
                data = dict(items)
            data[cache_key] = {"text": text, "savedAt": time.time()}
            atomic_json(cache_path, data, private=True)
    except Exception:
        pass


def subs_inventory_cached(config: dict, video_path: Path) -> dict:
    source_stat = video_path.stat()
    identity = f"inv|{video_path.resolve()}|{source_stat.st_size}|{source_stat.st_mtime_ns}"
    cache_path = subs_state_dir(config) / "inventory-cache.json"

    # Fast external sidecar listing WITHOUT running ffprobe per subtitle file (only 1 stat per same-stem file).
    prefix = f"{video_path.stem}."
    sidecar_dir_sig = []
    sidecars_info = []
    try:
        for entry in sorted(os.scandir(video_path.parent), key=lambda e: e.name.casefold()):
            name = entry.name
            if not name.startswith(prefix) or name.startswith("."):
                continue
            ext = Path(name).suffix.lower()
            if ext not in SUBTITLE_EXTS:
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            sidecar_dir_sig.append(f"{name}:{st.st_size}:{st.st_mtime_ns}")
            tags = name[len(prefix):-len(ext)].split(".") if name != prefix + ext.lstrip(".") else []
            lowered_tags = [t.casefold() for t in tags]
            forced = "forced" in lowered_tags
            lang_tag = None
            for token in reversed(lowered_tags):
                if SUBS_SUFFIX_TAG_RE.match(token) or token in {"en", "eng"}:
                    lang_tag = token
                    break
            if lang_tag is None:
                # Check Chinese/TW/HK characters in tag for tags like 简体/繁体/简中/粤语
                raw_tags = name[len(prefix):-len(ext)]
                if any(k in raw_tags for k in ("简体", "简中", "国语中字")):
                    lang_tag = "zh"
                elif any(k in raw_tags for k in ("繁体", "繁體")):
                    lang_tag = "zh-TW"
                elif any(k in raw_tags for k in ("粤语", "粵語")):
                    lang_tag = "zh-HK"
                elif any(k in raw_tags for k in ("英文", "英字")) or "English" in raw_tags:
                    lang_tag = "en"
            ext_clean = ext.lstrip(".").lower()
            codec_guess = "subrip" if ext_clean in {"srt", "vtt"} else ("ass" if ext_clean in {"ass", "ssa"} else "bitmap")
            tracks = [] if codec_guess == "bitmap" else [{"codec": codec_guess, "language": lang_tag or "und", "forced": forced}]
            sidecars_info.append({
                "path": str((video_path.parent / name).resolve()), "fileName": name,
                "suffix": name[len(prefix):], "extension": ext_clean, "sizeBytes": st.st_size,
                "mtimeNs": st.st_mtime_ns, "tracks": tracks,
            })
    except OSError:
        pass
    sig_value = "|".join(sidecar_dir_sig)
    try:
        data = read_json(cache_path, {})
        cached = data.get(identity)
        if isinstance(cached, dict) and cached.get("_sidecarSig") == sig_value and cached.get("subtitleTracks") is not None:
            return cached
    except Exception:
        pass
    base_info = ffprobe(video_path)
    base_info["externalSubtitleFiles"] = sidecars_info
    info = track_inventory_from_info(video_path, base_info, probe_sidecars=False)
    info["_sidecarSig"] = sig_value
    if subs_cache_readonly():
        return info
    try:
        with json_lock(cache_path):
            data = read_json(cache_path, {})
            if len(data) >= 2000:
                data = dict(list(data.items())[-1000:])
            data[identity] = info
            atomic_json(cache_path, data, private=True)
    except Exception:
        pass
    return info


def subs_detect_zh_variant(text: str) -> str | None:
    lowered = text[:4000].casefold()
    if any(hint in lowered for hint in SUBS_ZH_HK_HINTS):
        return "zh-HK"
    if re.search(r"(?i)zh[-_]hk|cantonese", lowered):
        return "zh-HK"
    if re.search(r"(?i)zh[-_]tw|zh[-_]hant|繁體|繁体", lowered):
        return "zh-TW"
    return None


def subs_score_decoded(text: str) -> float:
    if not text.strip():
        return -1e9
    replacement = text.count("\ufffd")
    private_use = len(SUBS_PRIVATE_USE_RE.findall(text))
    control_chars = sum(1 for ch in text if ord(ch) < 32 and ch not in "\n\r\t")
    # Penalize rare CJK Extension B+ blocks and PUA heavily: mis-decoded Big5 as GB18030 lands in PUA/rare blocks.
    rare_cjk = len(re.findall(r"[\U00020000-\U0002ffff\u3400-\u4dbf]", text))
    common = len(re.findall(r"[的一是在不了有和人这中大来上国为个我它们时到用生说对就子那着也如道想要里好去出会能过所没多看天家学些心都而做可成还小自之因年得你明力动机日开长下于事法者然同现从经题起当家部发当种间命与定把分后内点老重其制身果加最行间代名讲度共门位想她实回理便质据员安指公外且体关结解因少至千话门正条清持张别特包万争流紧空论步进际图细速断满相红处深题极即术北达目照感声空山感]", text))
    cjk = len(SUBS_CJK_RE.findall(text))
    return cjk * 1.0 + common * 2.5 - replacement * 200.0 - private_use * 80.0 - control_chars * 20.0 - rare_cjk * 4.0


def subs_decode_bytes(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16"), "utf-16"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    candidates = []
    for encoding in ("gb18030", "big5"):
        try:
            decoded = raw.decode(encoding, errors="replace")
        except UnicodeDecodeError:
            continue
        candidates.append((subs_score_decoded(decoded), encoding, decoded))
    if not candidates:
        raise RuntimeError("字幕文件编码无法识别")
    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score, best_encoding, best_text = candidates[0]
    if best_score < -1000 or best_text.count("\ufffd") > max(2, len(best_text) * 0.005):
        raise RuntimeError("字幕文件编码损坏或无法可靠解码")
    return best_text, best_encoding


def subs_filter_ad_cues(cues: list[dict]) -> tuple[list[dict], int]:
    kept: list[dict] = []
    removed = 0
    for cue in cues:
        plain = subs_strip_ass_tags(str(cue["text"])).strip()
        is_ad = False
        if len(plain) <= 80 and "http" in plain.casefold() and SUBS_AD_PATTERNS[0].search(plain):
            is_ad = True
        elif len(plain) <= 40 and SUBS_AD_PATTERNS[0].search(plain) and len(plain.split()) <= 3:
            is_ad = True
        if is_ad:
            removed += 1
        else:
            kept.append(cue)
    return kept, removed


def subs_shift_cues(cues: list[dict], offset_seconds: float) -> list[dict]:
    shifted = []
    for cue in cues:
        start = max(0.0, float(cue["start"]) + offset_seconds)
        end = float(cue["end"]) + offset_seconds
        if end <= 0.05 or end - start < 0.08:
            continue
        shifted.append({"start": round(start, 3), "end": round(end, 3), "text": cue["text"]})
    return shifted


def subs_window_offset(
    candidate: list[tuple[float, float]], reference: list[tuple[float, float]], window: tuple[float, float],
    search_limit: float = 120.0, anchor_window: bool = True,
) -> tuple[float | None, float]:
    w_start, w_end = window
    step = 0.25
    ref_bins = set()
    for start, end in reference:
        if end < w_start - search_limit or start > w_end + search_limit:
            continue
        lo = max(0, int((start - w_start) / step))
        hi = min(int((w_end - w_start) / step), int((end - w_start) / step))
        ref_bins.update(range(lo, hi + 1))
    if len(ref_bins) < 4:
        return None, 0.0
    cand_offsets = []
    for start, end in candidate:
        if end < w_start - search_limit or start > w_end + search_limit:
            continue
        lo = int((start - w_start) / step)
        hi = int((end - w_start) / step)
        cand_offsets.append(range(lo, hi + 1))
    best_score = 0.0
    best_shift = 0.0
    max_bin = int((w_end - w_start) / step)
    max_shift_bin = int(search_limit / step)
    for shift_bin in range(-max_shift_bin, max_shift_bin + 1):
        overlap = 0
        for bins in cand_offsets:
            for b in bins:
                target = b + shift_bin
                if 0 <= target <= max_bin and target in ref_bins:
                    overlap += 1
        if overlap > best_score:
            best_score = overlap
            best_shift = shift_bin * step
    total_cand = sum(len(set(bins)) for bins in cand_offsets)
    if total_cand == 0:
        return None, 0.0
    union = len(ref_bins) + total_cand - overlap
    score = overlap / union if union else 0.0
    # Refine within +/-0.5s on 0.05s grid.
    fine_best = score
    fine_shift = best_shift
    fine_bins = []
    fine_step = 0.05
    fine_ref = set()
    for start, end in reference:
        if end < w_start - search_limit or start > w_end + search_limit:
            continue
        lo = int((start - w_start) / fine_step)
        hi = int((end - w_start) / fine_step)
        fine_ref.update(range(lo, hi + 1))
    for start, end in candidate:
        if end < w_start - search_limit or start > w_end + search_limit:
            continue
        lo = int((start - w_start) / fine_step)
        hi = int((end - w_start) / fine_step)
        fine_bins.append(set(range(lo, hi + 1)))
    cand_fine_union = len(set().union(*fine_bins)) if fine_bins else 0
    base_bin = int(round(best_shift / fine_step))
    for delta in range(-10, 11):
        shift = base_bin + delta
        hits = 0
        for bins in fine_bins:
            for b in bins:
                if b + shift in fine_ref:
                    hits += 1
        union_f = len(fine_ref) + cand_fine_union - hits
        ratio = hits / union_f if union_f else 0.0
        if ratio > fine_best:
            fine_best = ratio
            fine_shift = shift * fine_step
    return (round(fine_shift, 3) if fine_best > 0 else None), round(fine_best, 4)


def subs_window_mode_offset(candidate: list[tuple[float, float]], reference: list[tuple[float, float]], window: tuple[float, float]) -> tuple[float | None, float]:
    lo, hi = window
    ref_slice = [(s, e) for s, e in reference if e >= lo and s <= hi]
    if len(ref_slice) < 2:
        return None, 0.0
    # Histogram candidate-start minus reference-start deltas in 0.4s buckets over +/-120s.
    bins: dict[int, float] = {}
    for rs, ref_end in ref_slice:
        for cs, _ce in candidate:
            delta = cs - rs
            if abs(delta) > 120.0:
                continue
            b = int(round(delta / 0.4))
            bins[b] = bins.get(b, 0.0) + min(ref_end - rs, 5.0)
    if not bins:
        return None, 0.0
    best_center = None
    best_score = 0.0
    for center in bins:
        score = sum(bins.get(center + off, 0.0) for off in range(-2, 3))
        if score > best_score:
            best_score = score
            best_center = center
    if best_center is None:
        return None, 0.0
    nearby = [(b * 0.4, w) for b, w in bins.items() if abs(b - best_center) <= 2]
    total_w = sum(w for _d, w in nearby) or 1.0
    offset = sum(d * w for d, w in nearby) / total_w
    expected_weight = sum(min(ref_end - rs, 5.0) for rs, ref_end in ref_slice)
    support = min(1.0, best_score / max(1.0, expected_weight * 0.65))
    return round(offset, 3), round(support, 4)


def subs_fit_line(points: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Least-squares line y = slope*x + intercept; return (slope, intercept, max_abs_residual)."""
    if len(points) < 2:
        return 0.0, 0.0, 0.0
    mean_x = sum(p[0] for p in points) / len(points)
    mean_y = sum(p[1] for p in points) / len(points)
    denom = sum((p[0] - mean_x) ** 2 for p in points)
    slope = sum((p[0] - mean_x) * (p[1] - mean_y) for p in points) / denom if denom else 0.0
    intercept = mean_y - slope * mean_x
    max_residual = max(abs(p[1] - (slope * p[0] + intercept)) for p in points)
    return slope, intercept, max_residual


def subs_rhythm_anchor_offset(candidate: list[tuple[float, float]], reference: list[tuple[float, float]], duration: float) -> float | None:
    # Use non-constant inter-cue gap pattern from the early portion as a rhythm fingerprint.
    ref_early = [p for p in reference if p[0] < duration * 0.35][:22]
    if len(ref_early) < 10:
        ref_early = reference[:14]
    if len(ref_early) < 8:
        return None
    ref_deltas = [ref_early[i + 1][0] - ref_early[i][0] for i in range(len(ref_early) - 1)]
    cand_starts = sorted(p[0] for p in candidate)
    best_score = None
    best_offset = None
    # Slide candidate start position across full candidate timeline; normalize rate ratio from window span ratio.
    ref_span = ref_early[-1][0] - ref_early[0][0]
    if ref_span <= 0:
        return None
    for start_idx in range(0, max(1, len(cand_starts) - 8), max(1, (len(cand_starts) // 90) or 1)):
        anchor_cs = cand_starts[start_idx]
        offset = anchor_cs - ref_early[0][0]
        # Map each ref_early cue time into candidate time via offset, find nearest cue start within window.
        mapped = []
        for rs, _re in ref_early:
            predicted = rs + offset
            nearest = min(cand_starts, key=lambda cs: abs(cs - predicted))
            mapped.append(nearest)
        # Compute normalized correlation of deltas under best linear rate fit.
        cand_deltas = [mapped[i + 1] - mapped[i] for i in range(len(mapped) - 1)]
        pairs_rate = [(ref_deltas[i], cand_deltas[i]) for i in range(len(ref_deltas)) if ref_deltas[i] > 0.4]
        if len(pairs_rate) < 5:
            continue
        num = sum(a * b for a, b in pairs_rate)
        den = sum(a * a for a, _b in pairs_rate)
        rate = num / den if den else 1.0
        if not 0.85 <= rate <= 1.15:
            continue
        residuals = [abs(rate * a - b) for a, b in pairs_rate]
        residuals.sort()
        median_err = residuals[len(residuals) // 2]
        if best_score is None or median_err < best_score:
            # Refit offset as median(cs - rate*rs) from these matched positions.
            refined_offsets = sorted(cs - rate * rs for (rs, _re), cs in zip(ref_early, mapped))
            refined_offset = refined_offsets[len(refined_offsets) // 2]
            best_score = median_err
            best_offset = refined_offset
    return best_offset


def subs_segmented_offsets(candidate: list[tuple[float, float]], reference: list[tuple[float, float]], duration: float, segments: int = 25) -> dict:
    """Non-recursive local (rate, offset) search at anchors: handles merged cues, sign prompts, FPS drift and cuts."""
    import bisect

    out = {"issue": None, "appliedOffset": 0.0, "summaryOffsets": {}, "supports": {}, "driftRatio": 0.0}
    cand_starts = sorted(p[0] for p in candidate)
    if not cand_starts or len(reference) < 12 or duration <= 60:
        out["issue"] = "offset_unreliable"
        return out

    lo_t = max(20.0, duration * 0.04)
    hi_t = min(duration - 30.0, duration * 0.92)
    count = max(9, segments)
    if hi_t <= lo_t:
        lo_t, hi_t = 10.0, max(30.0, duration * 0.85)
    anchors = [lo_t + (hi_t - lo_t) * i / max(1, count - 1) for i in range(count)]
    half_win = min(40.0, max(22.0, duration * 0.02))
    rates = [1.0 + k * 0.001 for k in range(-60, 61, 4)]

    samples: list[tuple[float, float, float]] = []
    for t_ref in anchors:
        win_ref = [(s, e) for s, e in reference if abs((s + e) / 2.0 - t_ref) <= half_win]
        if len(win_ref) < 6:
            continue
        best = None
        for rate in rates:
            hist: dict[int, int] = {}
            for rs, _re in win_ref:
                pred = t_ref + rate * (rs - t_ref)
                for cs in cand_starts:
                    d = cs - pred
                    if abs(d) > 115.0:
                        continue
                    b = int(round(d / 0.4))
                    hist[b] = hist.get(b, 0) + 1
            for b in hist:
                density = sum(hist.get(b + o, 0) for o in (-1, 0, 1))
                key = (density, -abs(rate - 1.0), -abs(b))
                if best is None or key > best[0]:
                    best = (key, rate, b * 0.4)
        if best is None:
            continue
        _key, rate, off_est = best
        residuals = []
        for rs, _re in win_ref:
            pred = t_ref + rate * (rs - t_ref) + off_est
            blo = bisect.bisect_left(cand_starts, pred - 1.6)
            bhi = bisect.bisect_right(cand_starts, pred + 1.6)
            if blo < bhi:
                cs = min((cand_starts[k] for k in range(blo, bhi)), key=lambda x: abs(x - pred))
                residuals.append(cs - rs)
        if not residuals:
            continue
        residuals.sort()
        med_off = residuals[len(residuals) // 2]
        support = len(residuals) / len(win_ref)
        if support >= 0.5:
            samples.append((t_ref, med_off, support))

    out["supports"] = {"reliableAnchors": len(samples), "totalAnchors": len(anchors)}
    if len(samples) < 4:
        out["issue"] = "offset_unreliable"
        return out

    out["summaryOffsets"] = {
        label: round(sorted(off for t, off, _s in samples if cond(t))[len([1 for t, _o, _s in samples if cond(t)]) // 2], 3)
        for label, cond in (
            ("head", lambda t: t < duration / 3),
            ("middle", lambda t: duration / 3 <= t < 2 * duration / 3),
            ("tail", lambda t: t >= 2 * duration / 3),
        ) if any(cond(t) for t, _o, _s in samples)
    }

    ordered = sorted(samples, key=lambda item: item[0])
    seg_n = max(2, len(ordered) // 4)
    early_vals = sorted(off for _t, off, _s in ordered[:seg_n])
    late_vals = sorted(off for _t, off, _s in ordered[-seg_n:])
    early_med = early_vals[len(early_vals) // 2]
    late_med = late_vals[len(late_vals) // 2]

    # Fit robust line through anchor offsets to classify linear drift vs step cut vs constant.
    pts = [(t, off) for t, off, _s in samples]
    slopes = []
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            dt = pts[j][0] - pts[i][0]
            if dt >= duration * 0.2:
                slopes.append((pts[j][1] - pts[i][1]) / dt)
    slope = sorted(slopes)[len(slopes) // 2] if slopes else 0.0
    residuals = sorted(off - slope * t for t, off in pts)
    center_res = residuals[len(residuals) // 2]
    mad = sorted(abs(off - slope * t - center_res) for t, off in pts)[len(pts) // 2]
    out["driftRatio"] = round(slope, 6)

    # FPS drift: steady slope and residuals fit the line tightly.
    if abs(slope) >= 0.0008 and abs(slope) <= 0.08 and mad <= max(0.6, abs(slope) * duration * 0.08):
        out["issue"] = "linear_drift"
        return out

    # Cut mismatch: large persistent jump between head and tail segments not explained by a straight ramp.
    if abs(late_med - early_med) > 5.0 and mad > max(1.5, abs(slope) * duration * 0.12):
        out["issue"] = "version_mismatch"
        return out

    # Constant offset or zero offset with prompt-cue outliers.
    sorted_offs = sorted(off for _t, off, _s in samples)
    mid_band = sorted_offs[len(sorted_offs) // 4: max(len(sorted_offs) // 4 + 1, len(sorted_offs) * 3 // 4)]
    median_off = mid_band[len(mid_band) // 2]
    seg_vals = list(out["summaryOffsets"].values())
    if len(seg_vals) == 3 and max(seg_vals) - min(seg_vals) > 8.0:
        # Only reject if three segments truly disagree (not just one outlier segment).
        if mad > 3.0:
            out["issue"] = "version_mismatch"
            return out
    if abs(median_off) > 0.5:
        out["appliedOffset"] = round(-median_off, 3) or 0.0
    return out


def subs_check_timeline(candidate_cues: list[dict], reference_cues: list[dict] | None, duration: float, settings: dict) -> dict:
    candidate_intervals = subs_dialogue_intervals(candidate_cues, chinese_only=True)
    reference_intervals = subs_dialogue_intervals(reference_cues or [], chinese_only=False)
    result = {
        "offsetsSeconds": {}, "appliedOffsetSeconds": 0.0, "timelineIssue": None,
        "referenceBasis": "english_text" if reference_intervals else "duration_only",
        "correlations": {},
    }
    if reference_intervals and duration > 60 and len(reference_intervals) >= 12:
        probe = subs_segmented_offsets(candidate_intervals, reference_intervals, duration)
        result["offsetsSeconds"] = probe["summaryOffsets"]
        result["correlations"] = probe["supports"]
        result["driftRatio"] = probe.get("driftRatio", 0.0)
        if probe["issue"]:
            result["timelineIssue"] = probe["issue"]
        elif probe["appliedOffset"] and abs(probe["appliedOffset"]) > 0.5:
            result["appliedOffsetSeconds"] = probe["appliedOffset"]
        return result
    return result


def subs_quality_report(candidate_cues: list[dict], reference_cues: list[dict] | None, duration: float, settings: dict, is_mt: bool = False) -> dict:
    cjk_ratio, chinese_lines = subs_cjk_ratio(candidate_cues)
    candidate_intervals = subs_dialogue_intervals(candidate_cues, chinese_only=True)
    reference_intervals = subs_dialogue_intervals(reference_cues or [], chinese_only=False)
    dialogue_seconds = subs_total_duration(candidate_intervals)
    reference_seconds = subs_total_duration(reference_intervals)
    coverage_basis = "reference_dialogue"
    coverage = None
    if reference_seconds > 0:
        coverage = subs_interval_intersection(candidate_intervals, reference_intervals) / reference_seconds
    else:
        coverage_basis = "duration_span"
        span_seconds = (candidate_intervals[-1][1] - candidate_intervals[0][0]) if candidate_intervals else 0.0
        coverage = (span_seconds / duration) if duration > 0 else 0.0
    last_end = max((cue["end"] for cue in candidate_cues), default=0.0)
    first_start = min((cue["start"] for cue in candidate_cues), default=duration)
    end_delta = abs(duration - last_end) if duration > 0 else 0.0
    issues: list[str] = []
    if cjk_ratio < float(settings.get("cjkRatioMin", 0.6)) or chinese_lines < 3:
        issues.append(f"cjk_ratio_low:{cjk_ratio:.3f}")
    min_coverage = float(settings.get("coverageMin", 0.8))
    if not is_mt and reference_seconds > 0 and coverage < min_coverage:
        issues.append(f"coverage_low:{coverage:.3f}")
    elif not is_mt and reference_seconds <= 0 and duration > 0 and coverage < 0.35:
        issues.append(f"dialogue_span_too_short:{coverage:.3f}")
    elif is_mt and reference_seconds <= 0 and duration > 0 and dialogue_seconds / duration < 0.12:
        issues.append("mt_dialogue_span_too_short")
    max_end_delta = max(float(settings.get("maxEndDeltaSeconds", 90.0)), 90.0, duration * float(settings.get("maxEndDeltaRatio", 0.04)))
    high_conf_complete = coverage >= 0.95 and cjk_ratio >= 0.9 and duration > 0 and end_delta <= duration * 0.05
    if not high_conf_complete and (end_delta > max_end_delta or (duration > 300 and first_start > duration * 0.5)):
        issues.append(f"end_delta_exceeded:{end_delta:.1f}")
    result = {
        "cjkRatio": round(cjk_ratio, 4),
        "chineseLineCount": chinese_lines,
        "coverageRatio": round(coverage, 4) if coverage is not None else 0.0,
        "coverageBasis": coverage_basis,
        "endDeltaSeconds": round(end_delta, 2),
        "endDeltaToleranceSeconds": round(max_end_delta, 2),
        "passed": not issues,
        "issues": issues,
    }
    if not issues and end_delta > float(settings.get("maxEndDeltaSeconds", 90.0)):
        result["endDeltaWarning"] = f"片尾字幕提前结束 {end_delta:.1f}s（片尾无对白/滚动片尾容差内，判完整）"
    return result


def subs_default_ass_header(settings: dict, title: str, play_res: tuple[int, int] | None = None) -> str:
    width, height = play_res or (1920, 1080)
    font_name = settings.get("fontName", "PingFang SC")
    font_size = int(settings.get("fontSize", 52))
    margin_v = int(settings.get("marginV", 36))
    return (
        "[Script Info]\n"
        f"Title: {title}\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\n"
        "ScaledBorderAndShadow: yes\nWrapStyle: 0\n"
        "\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,40,40,{margin_v},1\n"
        "\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def subs_render_ass(cues: list[dict], settings: dict, title: str, play_res: tuple[int, int] | None = None) -> str:
    lines = [subs_default_ass_header(settings, title, play_res)]
    for cue in cues:
        text = str(cue["text"]).replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\N")
        lines.append(f"Dialogue: 0,{subs_format_timestamp(cue['start'], '.')},{subs_format_timestamp(cue['end'], '.')},Default,,0,0,0,,{text}\n")
    return "".join(lines)


def subs_render_srt(cues: list[dict]) -> str:
    chunks = []
    for index, cue in enumerate(cues, start=1):
        text = str(cue["text"]).replace("\r\n", "\n").replace("\r", "\n").strip()
        chunks.append(f"{index}\n{subs_format_timestamp(cue['start'])} --> {subs_format_timestamp(cue['end'])}\n{text}\n")
    return "\n".join(chunks)


def subs_build_bilingual_cues(zh_cues: list[dict], en_cues: list[dict] | None) -> list[dict]:
    if not en_cues:
        return [{"start": c["start"], "end": c["end"], "text": subs_sanitize_cue_text(c["text"]).replace("\n", "\\N")} for c in zh_cues]
    merged: list[dict] = []
    used_en: set[int] = set()
    for zi, zc in enumerate(zh_cues):
        zh_text = subs_sanitize_cue_text(zc["text"]).replace("\n", "\\N")
        best_pair: tuple[float, int, dict] | None = None
        for idx, ec in enumerate(en_cues):
            if idx in used_en:
                continue
            overlap_start = max(zc["start"], ec["start"])
            overlap_end = min(zc["end"], ec["end"])
            overlap_dur = max(0.0, overlap_end - overlap_start)
            start_diff = abs(ec["start"] - zc["start"])
            # Accept a match only if time overlaps meaningfully, or same-index cue starts within 0.5s.
            if overlap_dur <= 0.05 and not (idx == zi and start_diff <= 0.5 and abs(ec["start"] - zc["end"]) < 4.0):
                continue
            # Prefer same-index cues (avoid pairing cue 1 with a neighboring next cue), then largest overlap, then nearest start.
            index_penalty = 0.0 if idx == zi else min(0.6, abs(idx - zi) * 0.3)
            score = (1.0 - index_penalty) + overlap_dur - start_diff * 0.1
            if best_pair is None or score > best_pair[0]:
                best_pair = (score, idx, ec)
        if best_pair is not None:
            _score, idx, ec = best_pair
            used_en.add(idx)
            en_text = subs_sanitize_cue_text(ec["text"]).replace("\n", " ")
            text = f"{zh_text}\\N{en_text}" if en_text else zh_text
        else:
            text = zh_text
        # Keep the Chinese cue's own time window so merged events never spill into neighboring episodes/dialogue.
        merged.append({"start": zc["start"], "end": zc["end"], "text": text})
    merged.sort(key=lambda item: (item["start"], item["end"]))
    return merged


class SubsChallengeError(RuntimeError):
    pass


class SubsCircuitOpenError(RuntimeError):
    pass


def subs_redact_secrets(text: str, secrets: list[str] | None = None) -> str:
    cleaned = str(text)
    for secret in secrets or []:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "<redacted>")
    cleaned = re.sub(r"(?i)(api[-_]?key|token|cookie|authorization)([=:\s]+)[^\s,;&]+", r"\1\2<redacted>", cleaned)
    return cleaned[:600]


def subs_provider_headers(provider: dict) -> tuple[dict, list[str]]:
    headers = {"User-Agent": USER_AGENT}
    if provider.get("userAgent"):
        headers["User-Agent"] = str(provider["userAgent"])
    secrets: list[str] = []
    auth = provider.get("auth") or {}
    kind = auth.get("type", "none")
    if kind == "cookie_file":
        cookie_path = Path(str(auth["cookieFile"])).expanduser()
        descriptor = open_private_input(cookie_path, f"provider {provider.get('name', '')} Cookie 文件", 10 * 1024 * 1024)
        with os.fdopen(descriptor, encoding="utf-8", errors="replace") as handle:
            raw_cookie = handle.read()
        cookie_pairs = []
        for line in raw_cookie.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            fields = line.split("\t")
            if len(fields) >= 7:
                cookie_pairs.append(f"{fields[5]}={fields[6]}")
            elif "=" in line and "\t" not in line:
                cookie_pairs.append(line)
        cookie_header = "; ".join(cookie_pairs)
        headers["Cookie"] = cookie_header
        secrets.append(cookie_header)
        for pair in cookie_pairs:
            secrets.append(pair.split("=", 1)[1])
    elif kind in {"api_key_header", "bearer_token", "token_param"}:
        env_name = str(auth.get("apiKeyEnv") or auth.get("tokenEnv") or "")
        value = ""
        file_value = str(auth.get("apiKeyFile") or auth.get("filePath") or "").strip()
        if file_value:
            key_path = Path(file_value).expanduser()
            descriptor = open_private_input(key_path, f"provider {provider.get('name', '')} 密钥文件", 64 * 1024)
            with os.fdopen(descriptor, encoding="utf-8") as handle:
                value = handle.read().strip()
        if not value and env_name:
            value = os.environ.get(env_name, "").strip()
        if not value and env_name:
            value = subs_read_env_from_private_files(env_name)
        if not value:
            raise RuntimeError(f"缺少密钥（环境变量 {env_name or '<unset>'} 或 auth.apiKeyFile 0600 文件）")
        secrets.append(value)
        if kind == "api_key_header":
            headers[str(auth.get("authHeader") or "Api-Key")] = value
        elif kind == "bearer_token":
            headers["Authorization"] = f"Bearer {value}"
    return headers, secrets


def subs_read_private_secret_value(env_name: str, file_value: str, label: str) -> str:
    value = ""
    if file_value:
        key_path = Path(file_value).expanduser()
        descriptor = open_private_input(key_path, label, 64 * 1024)
        with os.fdopen(descriptor, encoding="utf-8") as handle:
            value = handle.read().strip()
        if value:
            return value
    value = os.environ.get(env_name, "").strip() if env_name else ""
    if not value and env_name:
        value = subs_read_env_from_private_files(env_name)
    return value


def subs_read_env_from_private_files(env_name: str) -> str:
    """Read a single variable from private 0600 .env files for cron/daemon runs without shell env."""
    if not env_name:
        return ""
    candidates: list[Path] = []
    explicit = os.environ.get("MEDIA_DOWNLOADER_ENV_FILE", "").strip()
    if explicit:
        candidates.append(Path(explicit).expanduser())
    home = Path.home()
    candidates.extend([
        home / ".openclaw" / ".env",
        home / "clawd" / ".env",
        home / ".config" / "agent-media-pipeline" / ".env",
    ])
    for candidate in candidates:
        try:
            st = candidate.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or stat.S_IMODE(st.st_mode) & 0o077:
            continue
        try:
            with open(candidate, encoding="utf-8", errors="ignore") as handle:
                for raw_line in handle:
                    line = raw_line.strip()
                    if line.startswith("export "):
                        line = line[7:].strip()
                    if not line.startswith(f"{env_name}="):
                        continue
                    value = line.split("=", 1)[1].strip()
                    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
                        value = value[1:-1]
                    if value:
                        return value
        except OSError:
            continue
    return ""


def subs_opensubtitles_jwt(config: dict, provider_name: str, provider: dict, *, force_refresh: bool = False, persist: bool = True) -> tuple[str | None, list[str]]:
    auth = provider.get("auth") or {}
    username = subs_read_private_secret_value(str(auth.get("usernameEnv") or "OPENSUBTITLES_USERNAME"), str(auth.get("usernameFile") or ""), "OpenSubtitles 用户名")
    password = subs_read_private_secret_value(str(auth.get("passwordEnv") or "OPENSUBTITLES_PASSWORD"), str(auth.get("passwordFile") or ""), "OpenSubtitles 密码")
    if not username or not password:
        return None, []
    token_path = subs_state_dir(config) / "auth-tokens.json"
    cache_key = hashlib.sha256(f"{provider_name}|{username}".encode()).hexdigest()[:16]
    if not force_refresh:
        try:
            cached = read_json(token_path, {}).get(cache_key, {})
            saved_at = float(cached.get("savedAtEpoch", 0) or 0)
            jwt_token = cached.get("token")
            if jwt_token and time.time() - saved_at < 20 * 3600 and cached.get("baseUrl") == provider.get("baseUrl"):
                return jwt_token, [jwt_token, password]
        except Exception:
            pass
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    if not base_url:
        return None, []
    # Login endpoint goes through subs_http_request (allowPrivate respected, challenge circuit breaking respected).
    allow_private = bool(provider.get("allowPrivate", False)) or os.environ.get("MEDIA_DOWNLOADER_SUBS_ALLOW_PRIVATE") == "1"
    headers, _secrets = subs_provider_headers(provider)
    headers["Content-Type"] = "application/json"
    request_url = f"{base_url}/login"
    subs_provider_precheck(config, provider_name, provider, persist=persist)
    req = urllib.request.Request(request_url, data=json.dumps({"username": username, "password": password}).encode("utf-8"), headers=headers, method="POST")
    try:
        with http_open(req, timeout=20, allow_private=allow_private) as response:
            body = read_response(response, 2 * 1024 * 1024, provider_name)
            ctype = response.headers.get("Content-Type", "")
            if subs_detect_challenge(200, ctype, body) or "json" not in ctype.casefold():
                raise SubsChallengeError("opensubtitles_login_non_json")
            payload = json.loads(body.decode("utf-8"))
            token = payload.get("token") if isinstance(payload, dict) else None
    except urllib.error.HTTPError as exc:
        raw_err = exc.read(32768)
        if subs_detect_challenge(exc.code, exc.headers.get("Content-Type", "") if exc.headers else "", raw_err):
            raise SubsChallengeError(f"opensubtitles_login_http_{exc.code}") from exc
        raise RuntimeError(f"OpenSubtitles 登录失败 HTTP {exc.code}") from exc
    if not token or not isinstance(token, str):
        raise RuntimeError("OpenSubtitles 登录响应未包含 token")
    if persist:
        try:
            with json_lock(token_path):
                all_tokens = read_json(token_path, {})
                all_tokens[cache_key] = {"token": token, "savedAtEpoch": time.time(), "baseUrl": provider.get("baseUrl")}
                atomic_json(token_path, all_tokens, private=True)
        except OSError:
            pass
    return token, [token, password]


def subs_detect_challenge(status_code: int, content_type: str, body: bytes) -> str | None:
    if status_code in SUBS_CHALLENGE_CODES:
        return f"http_{status_code}"
    ctype = (content_type or "").casefold()
    sample = body[:8192].decode("utf-8", errors="ignore").casefold()
    looks_html = "text/html" in ctype or "<!doctype html" in sample or "<html" in sample
    for marker in SUBS_CHALLENGE_MARKERS:
        if marker.casefold() in sample:
            return f"challenge_marker:{marker}"
    if looks_html and ("window.location" in sample or "captcha" in sample or "challenge" in sample):
        return "js_challenge_page"
    if looks_html and content_type and "text/html" in ctype and status_code >= 400:
        return f"html_error_{status_code}"
    return None


_SUBS_RUNTIME_STATE: dict[str, dict] = {}


def subs_provider_effective_state(config: dict, name: str) -> dict:
    disk_state = read_json(subs_provider_state_path(config), {}).get(name, {})
    runtime_state = _SUBS_RUNTIME_STATE.get(str(subs_provider_state_path(config)), {}).get(name, {})
    merged = dict(disk_state)
    merged.update(runtime_state)
    return merged


def subs_update_provider_state(config: dict, name: str, mutate, *, persist: bool = True) -> dict:
    state_path = subs_provider_state_path(config)
    runtime_root = _SUBS_RUNTIME_STATE.setdefault(str(state_path), {})
    if not persist:
        record = dict(subs_provider_effective_state(config, name))
        mutate(record)
        runtime_root[name] = record
        return record
    runtime_root.pop(name, None)
    with json_lock(state_path):
        state = read_json(state_path, {})
        record = dict(state.get(name) or {})
        today = time.strftime("%Y-%m-%d")
        if record.get("budgetDate") != today:
            record["budgetDate"] = today
            record["dailyCount"] = 0
        mutate(record)
        state[name] = record
        atomic_json(state_path, state, private=True)
        return record


def subs_provider_precheck(config: dict, name: str, provider: dict, *, persist: bool = True, is_download: bool = False) -> None:
    state = subs_provider_effective_state(config, name)
    now_ts = time.time()
    if float(state.get("disabledUntilEpoch", 0) or 0) > now_ts:
        raise SubsCircuitOpenError(f"provider {name} 熔断冷却中（剩余 {int(state['disabledUntilEpoch'] - now_ts)}s）")
    daily_budget = int(provider.get("dailyBudget", 0) or 0)
    if daily_budget > 0 and is_download and int(state.get("dailyDownloadCount", 0)) >= daily_budget:
        raise SubsCircuitOpenError(f"provider {name} 已达到本日配额 {daily_budget}")
    rate_limit = float(provider.get("rateLimitSeconds", 2.0) or 0)
    elapsed = now_ts - float(state.get("lastRequestEpoch", 0) or 0)
    if rate_limit > 0 and elapsed < rate_limit:
        time.sleep(min(rate_limit - elapsed, 30.0))


def subs_http_request(config: dict, name: str, provider: dict, url: str, *, method: str = "GET", body: bytes | None = None, extra_headers: dict | None = None, expected_json: bool = False, timeout: int = 20, persist: bool = True, is_download: bool = False) -> tuple[bytes, dict, int]:
    settings = subs_settings(config)
    allow_private = bool(provider.get("allowPrivate", False)) or os.environ.get("MEDIA_DOWNLOADER_SUBS_ALLOW_PRIVATE") == "1"
    headers, secrets = subs_provider_headers(provider)
    headers.update(extra_headers or {})
    auth = provider.get("auth") or {}
    final_url = url
    if auth.get("type") == "token_param":
        env_name = str(auth.get("apiKeyEnv") or auth.get("tokenEnv") or "")
        token = subs_read_private_secret_value(env_name, str(auth.get("apiKeyFile") or auth.get("filePath") or ""), f"provider {name} token")
        param_name = str(auth.get("tokenParam") or "token")
        separator = "&" if "?" in final_url else "?"
        final_url = f"{final_url}{separator}{urllib.parse.urlencode({param_name: token})}"
        if token and token not in secrets:
            secrets.append(token)
    if provider.get("apiFlavor") == "opensubtitles":
        try:
            jwt_token, jwt_secrets = subs_opensubtitles_jwt(config, name, provider, persist=persist)
            if jwt_token and "Authorization" not in headers:
                headers["Authorization"] = f"Bearer {jwt_token}"
            for s in jwt_secrets:
                if s not in secrets:
                    secrets.append(s)
        except SubsChallengeError:
            raise
        except RuntimeError:
            # Fall back to unauthenticated (API-Key only) request if optional account login fails transiently.
            pass
    subs_provider_precheck(config, name, provider, persist=persist, is_download=is_download)

    def mark_request(record: dict) -> None:
        record["lastRequestEpoch"] = time.time()
        record["dailyCount"] = int(record.get("dailyCount", 0)) + 1

    subs_update_provider_state(config, name, mark_request, persist=persist)
    request = urllib.request.Request(final_url, data=body, headers=headers, method=method)
    retries = int(provider.get("retries", settings.get("retries", 2)))
    for attempt in range(max(1, retries + 1)):
        try:
            with http_open(request, timeout=timeout, allow_private=allow_private) as response:
                status = int(getattr(response, "status", 200) or 200)
                content_type = response.headers.get("Content-Type", "")
                payload = read_response(response, 64 * 1024 * 1024, name)
                challenge = subs_detect_challenge(status, content_type, payload)
                if challenge:
                    raise SubsChallengeError(challenge)
                if expected_json and "json" not in content_type.casefold():
                    if subs_detect_challenge(status, "text/html", payload):
                        raise SubsChallengeError("expected_json_got_html")
                    raise RuntimeError(f"{name} 返回非 JSON 内容")
                remaining = (response.headers.get("X-RateLimit-Remaining") or response.headers.get("X-Quota-Remaining")) if is_download else None
                if remaining is not None and str(remaining).isdigit() and provider.get("dailyBudget"):
                    daily_budget = int(provider["dailyBudget"])
                    used_from_header = max(0, daily_budget - int(remaining))
                    def sync_count(record: dict, used: int = used_from_header, header_rem: int = int(remaining)) -> None:
                        record["dailyDownloadCount"] = max(int(record.get("dailyDownloadCount", 0)), used)
                        record["lastServerRemaining"] = header_rem
                    subs_update_provider_state(config, name, sync_count, persist=persist)
                return payload, dict(response.headers.items()), status
        except urllib.error.HTTPError as exc:
            if is_download:
                def mark_fail(record: dict) -> None:
                    record["attemptFailures"] = int(record.get("attemptFailures", 0)) + 1
                subs_update_provider_state(config, name, mark_fail, persist=persist)
            payload = exc.read(65536)
            ctype_h = exc.headers.get("Content-Type", "") if exc.headers else ""
            sample_low = payload[:8192].decode("utf-8", errors="ignore").casefold()
            has_captcha_marker = any(m.casefold() in sample_low for m in SUBS_CHALLENGE_MARKERS)
            # HTTP 503: transient overload/maintenance unless CAPTCHA/challenge markers present; backoff + short cooldown.
            if exc.code == 503 and not has_captcha_marker:
                detail_hint = ""
                try:
                    parsed_err = json.loads(payload.decode("utf-8", errors="ignore"))
                    if isinstance(parsed_err, dict):
                        detail_hint = str(parsed_err.get("message") or parsed_err.get("errors") or parsed_err.get("error") or "")[:200]
                except (json.JSONDecodeError, ValueError):
                    detail_hint = ""
                detail_hint = subs_redact_secrets(detail_hint, secrets)
                vip_only = any(token in detail_hint.casefold() for token in ("vip", "premium", "subscription"))
                if not vip_only and attempt < retries:
                    time.sleep(min(5 * (3 ** attempt), 15))
                    continue
                cooldown_short = int(provider.get("transientCooldownSeconds", 1800 if vip_only else 600))
                def mark_short_cooldown(record: dict, seconds: int = cooldown_short) -> None:
                    record["disabledUntilEpoch"] = time.time() + max(60, seconds)
                    record["lastTransientError"] = "http_503"
                subs_update_provider_state(config, name, mark_short_cooldown, persist=persist)
                msg_extra = f"；{detail_hint}" if detail_hint else ""
                raise RuntimeError(f"{name} 下载/请求接口返回 HTTP 503（冷却 {cooldown_short}s{msg_extra}）") from exc
            challenge = subs_detect_challenge(exc.code, ctype_h, payload)
            if challenge:
                raise SubsChallengeError(challenge) from exc
            if 500 <= exc.code < 600 and attempt < retries:
                time.sleep(min(2 ** attempt, 5))
                continue
            raise RuntimeError(f"{name} HTTP {exc.code}") from exc
        except SubsChallengeError:
            raise
        except (urllib.error.URLError, TimeoutError, socket.timeout) as exc:
            if is_download:
                def mark_fail_net(record: dict) -> None:
                    record["attemptFailures"] = int(record.get("attemptFailures", 0)) + 1
                subs_update_provider_state(config, name, mark_fail_net, persist=persist)
            if attempt < retries:
                time.sleep(min(2 ** attempt, 5))
                continue
            raise RuntimeError(subs_redact_secrets(f"{name} 请求失败: {exc}", secrets)) from exc
    raise RuntimeError(f"{name} 请求失败")


def subs_trip_circuit(config: dict, name: str, provider: dict, reason: str, *, persist: bool = True) -> None:
    cooldown = int(provider.get("cooldownSeconds", subs_settings(config).get("cooldownSeconds", 3600)))

    def trip(record: dict) -> None:
        record["circuitReason"] = subs_redact_secrets(reason)[:200]
        record["disabledUntilEpoch"] = time.time() + max(60, cooldown)
        record["trippedAt"] = now()

    subs_update_provider_state(config, name, trip, persist=persist)


def subs_safe_zip_extract(archive: Path, destination: Path, max_total_bytes: int = 200 * 1024 * 1024, max_files: int = 2000) -> list[Path]:
    import zipfile

    extracted: list[Path] = []
    destination_resolved = destination.resolve()
    total_size = 0
    with zipfile.ZipFile(archive) as handle:
        members = handle.infolist()
        if len(members) > max_files:
            raise RuntimeError("压缩包文件数超过上限")
        for member in members:
            member_path = PurePosixPath(member.filename)
            mode = (member.external_attr >> 16) & 0xFFFF
            if member_path.is_absolute() or ".." in member_path.parts or member_path.parts[:1] == ("",):
                raise RuntimeError(f"压缩包含不安全路径: {member.filename[:80]}")
            if member.filename.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", member.filename):
                raise RuntimeError(f"压缩包含绝对路径: {member.filename[:80]}")
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (file_type not in {0, stat.S_IFREG, stat.S_IFDIR}):
                raise RuntimeError(f"压缩包含链接或特殊文件: {member.filename[:80]}")
            total_size += int(member.file_size)
            if total_size > max_total_bytes:
                raise RuntimeError("压缩包解压后体积超过上限")
            target = (destination / Path(*member_path.parts)).resolve()
            if not contains_path(destination_resolved, target):
                raise RuntimeError("压缩包路径逃逸")
            if member.is_dir() or member.filename.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with handle.open(member, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 256)
            extracted.append(target)
    return extracted


def subs_safe_external_extract(archive: Path, destination: Path, max_total_bytes: int = 200 * 1024 * 1024, max_files: int = 2000) -> list[Path]:
    binary = shutil.which("7z") or shutil.which("7zz") or shutil.which("unar") or shutil.which("bsdtar")
    if not binary:
        raise RuntimeError("缺少可选解压工具（7z / unar / bsdtar），无法解包 .rar/.7z 字幕包")
    name = Path(binary).name.casefold()
    if name.startswith("7z"):
        command = [binary, "x", "-y", "-snl-", f"-o{destination}", str(archive)]
    elif name == "unar":
        command = [binary, "-f", "-o", str(destination), str(archive)]
    else:
        command = [binary, "-xf", str(archive), "-C", str(destination)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    if result.returncode != 0:
        raise RuntimeError("字幕压缩包解压失败或已加密损坏")
    extracted: list[Path] = []
    total_size = 0
    destination_resolved = destination.resolve()
    for root, dirs, files in os.walk(destination):
        for dirname in list(dirs):
            candidate = Path(root) / dirname
            if candidate.is_symlink():
                raise RuntimeError("解压结果包含符号链接，已拒绝")
        for filename in files:
            candidate = Path(root) / filename
            info = candidate.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RuntimeError("解压结果包含不安全文件，已拒绝")
            if not contains_path(destination_resolved, candidate.resolve()):
                raise RuntimeError("解压路径逃逸")
            total_size += info.st_size
            extracted.append(candidate)
            if total_size > max_total_bytes or len(extracted) > max_files:
                raise RuntimeError("解压结果超过安全体积或数量限制")
    return extracted


def subs_extract_payload(raw: bytes, suffix: str, staging: Path) -> list[tuple[str, bytes]]:
    ext = suffix.casefold().lstrip(".")
    text_exts = {"srt", "ass", "ssa", "vtt"}
    if ext in text_exts:
        return [(f"payload.{ext}", raw)]
    extract_dir = Path(tempfile.mkdtemp(prefix="subs-unpack-", dir=staging))
    os.chmod(extract_dir, 0o700)
    archive_path = extract_dir / f"archive.{ext if ext in {'zip', 'rar', '7z'} else 'zip'}"
    archive_path.write_bytes(raw)
    if ext in {"zip", ""} or raw.startswith(b"PK\x03\x04"):
        files = subs_safe_zip_extract(archive_path, extract_dir)
    else:
        files = subs_safe_external_extract(archive_path, extract_dir)
    results = []
    for file_path in files:
        if file_path.suffix.lower().lstrip(".") in text_exts and not file_path.name.startswith("._"):
            results.append((file_path.name, file_path.read_bytes()))
    if not results:
        raise RuntimeError("压缩包内没有可用的字幕文本文件（忽略 .txt/说明文件）")
    return results


_OPENCC_BACKEND_CACHE: tuple[list[str], str] | None = None
_OPENCC_PYTHON_SNIPPET = (
    "import sys\n"
    "try:\n"
    "    import opencc\n"
    "except Exception:\n"
    "    sys.exit(3)\n"
    "c = opencc.OpenCC('tw2sp')\n"
    "sys.stdout.write(c.convert(sys.stdin.read()))\n"
)


def subs_opencc_backend(settings: dict | None = None) -> tuple[list[str], str] | None:
    global _OPENCC_BACKEND_CACHE
    if _OPENCC_BACKEND_CACHE is not None:
        return _OPENCC_BACKEND_CACHE
    settings = settings or {}
    explicit = str(settings.get("openccPath") or os.environ.get("MEDIA_DOWNLOADER_OPENCC") or "").strip()
    cli_candidates = []
    py_candidates = []
    if explicit:
        base_name = Path(explicit).name.casefold()
        if base_name in {"python", "python3"} or base_name.startswith("python3."):
            py_candidates.append(explicit)
        else:
            cli_candidates.append(explicit)
    cli_in_path = shutil.which("opencc")
    if cli_in_path:
        cli_candidates.append(cli_in_path)
    py_candidates.append(sys.executable)
    # Probe common virtualenvs (e.g. OpenClaw workspace venv, user-level .venv).
    home = Path.home()
    for candidate_py in (
        home / ".venv" / "bin" / "python",
        home / ".venv" / "bin" / "python3",
        home / "clawd" / ".venv" / "bin" / "python",
        home / "clawd" / ".venv" / "bin" / "python3",
        home / ".openclaw" / ".venv" / "bin" / "python",
        home / ".local" / "bin" / "python3",
    ):
        if candidate_py.is_file() and os.access(candidate_py, os.X_OK):
            py_candidates.append(str(candidate_py))
    for cli in cli_candidates:
        if Path(cli).is_file() and os.access(cli, os.X_OK):
            probe = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=10, check=False)
            if probe.returncode == 0:
                _OPENCC_BACKEND_CACHE = ([cli, "-c", "tw2sp"], "cli")
                return _OPENCC_BACKEND_CACHE
    for py_bin in py_candidates:
        if not py_bin or not Path(py_bin).is_file() or not os.access(py_bin, os.X_OK):
            continue
        probe = subprocess.run([py_bin, "-c", _OPENCC_PYTHON_SNIPPET], input="繁體測試", capture_output=True, text=True, timeout=15, check=False)
        if probe.returncode == 0 and probe.stdout:
            _OPENCC_BACKEND_CACHE = ([py_bin, "-c", _OPENCC_PYTHON_SNIPPET], f"python:{Path(py_bin).parent.parent.name}")
            return _OPENCC_BACKEND_CACHE
    return None


def subs_convert_opencc(text: str, settings: dict | None = None) -> tuple[str, str | None]:
    backend = subs_opencc_backend(settings)
    if not backend:
        return text, "opencc_missing"
    command, _kind = backend
    result = subprocess.run(command, input=text, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        return text, "opencc_failed"
    return result.stdout, None


def subs_opencc_available(settings: dict | None = None) -> bool:
    return subs_opencc_backend(settings) is not None


def subs_moviehash(path: Path) -> tuple[str, int]:
    chunk = 65536
    file_size = path.stat().st_size
    hash_value = file_size
    with open(path, "rb") as handle:
        for offset in (0, max(0, file_size - chunk)):
            handle.seek(offset)
            block = handle.read(chunk)
            padded = block + b"\x00" * max(0, chunk - len(block))
            for index in range(0, chunk, 8):
                hash_value = (hash_value + int.from_bytes(padded[index:index + 8], "little")) & 0xFFFFFFFFFFFFFFFF
    return f"{hash_value:016x}", file_size


def subs_release_features(name: str) -> dict:
    lowered = name.casefold()
    resolution = next((res for res in ("2160p", "1080p", "720p", "480p") if res in lowered), None)
    source = next((src for src in ("web-dl", "webdl", "blu-ray", "bluray", "bdrip", "hdtv", "webrip", "dvdrip", "remux") if src in lowered), None)
    if source in {"webdl", "web-dl"}:
        source = "web"
    if source in {"blu-ray", "bluray", "bdrip"}:
        source = "bluray"
    editions = set()
    for phrase, tag in SUBS_VARIANT_TOKENS.items():
        if phrase in lowered:
            editions.add(tag)
    return {"resolution": resolution, "source": source, "editions": editions, "fps": next((fps for fps in ("60fps", "50fps", "30fps", "25fps", "24fps", "23.976", "23p976") if fps in lowered), None)}


def subs_release_match_score(video_features: dict, candidate_name: str, moviehash: str | None = None, candidate_hash: str | None = None, candidate_size: int | None = None) -> tuple[int, list[str]]:
    reasons: list[str] = []
    if video_features["editions"] and candidate_name:
        cand_features = subs_release_features(candidate_name)
        if cand_features["editions"] and cand_features["editions"].isdisjoint(video_features["editions"]):
            return -1000, ["edition_mismatch"]
    score = 0
    cand_features = subs_release_features(candidate_name or "")
    if moviehash and candidate_hash and moviehash == candidate_hash:
        score += 500
        reasons.append("moviehash_match")
    elif candidate_size is not None:
        reasons.append(f"candidate_size:{candidate_size}")
    overlap_editions = video_features["editions"] & cand_features["editions"]
    if overlap_editions:
        score += 120
        reasons.append("edition_match")
    elif video_features["editions"] and not cand_features["editions"]:
        score -= 30
    if video_features["resolution"] and cand_features["resolution"]:
        if video_features["resolution"] == cand_features["resolution"]:
            score += 40
        else:
            score -= 15
    if video_features["source"] and cand_features["source"]:
        if video_features["source"] == cand_features["source"]:
            score += 40
        else:
            score -= 10
    return score, reasons


def subs_release_episode_tokens(name: str) -> set[tuple[int, int]]:
    tokens = set()
    for match in re.finditer(r"(?i)S(\d{1,2})E(\d{1,3})(?:E(\d{1,3}))?", name):
        season, first = int(match.group(1)), int(match.group(2))
        if match.group(3):
            last = int(match.group(3))
            for episode in range(min(first, last), min(max(first, last), first + 30) + 1):
                tokens.add((season, episode))
        else:
            tokens.add((season, first))
    return tokens


def subs_local_candidates(directory: Path, target: dict, *, drop_in: bool = False) -> list[dict]:
    if not directory.is_dir() or directory.is_symlink():
        return []
    results = []
    video_stem = target["videoPath"].stem
    release_stem = Path(target["releaseTag"]).stem
    season, episode = target.get("season"), target.get("episode")
    files = sorted(directory.rglob("*"))[:4000]
    archives = []
    for path in files:
        if not path.is_file() or path.is_symlink() or path.stat().st_nlink != 1:
            continue
        rel_parts = path.relative_to(directory).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        suffix = path.suffix.lower()
        if suffix in {".zip", ".rar", ".7z"}:
            archives.append(path)
            continue
        if suffix not in {".srt", ".ass", ".ssa", ".vtt"}:
            continue
        stem = path.stem
        tokens = subs_release_episode_tokens(path.name)
        matched_episode = True
        if target["mediaType"] == "tv":
            if tokens and (season, episode) not in tokens:
                matched_episode = False
            elif episode is not None:
                bare = re.match(r"^(\d{1,3})[.\s_-]", stem)
                if bare and not tokens and int(bare.group(1)) != episode:
                    # Allow bare numbers only when the directory already belongs to the matching season.
                    if not any(f"season {season}" in part.casefold() or f"s{season:02d}" in part.casefold() for part in rel_parts[:-1]):
                        matched_episode = False
        stem_match = (
            stem.startswith(video_stem + ".") or stem == video_stem
            or stem.startswith(release_stem + ".")
            or (release_stem and release_stem in stem and len(stem) <= len(release_stem) + 28)
        )
        if target["mediaType"] == "tv" and (season, episode) in tokens:
            stem_match = True
        if matched_episode and stem_match:
            results.append({"providerKind": "local", "name": path.name, "kind": "file", "path": path, "releaseName": path.name, "isMt": False})
    # Whole-season packs: only consider archives that do not clearly belong to another show/season, or when explicitly dropped in.
    for archive in archives[:80]:
        rel_text = archive.relative_to(directory).as_posix()
        season_match = re.search(r"(?i)S(\d{1,2})(?!\d)|Season[ ._-]?(\d{1,2})", archive.stem)
        archive_season = int(next((g for g in (season_match.groups() if season_match else []) if g), -1))
        if target["mediaType"] == "tv" and season is not None and 0 <= archive_season != season:
            continue
        if not drop_in and len(archives) > 0:
            # Only unpack bounded number of matching archives; cache by archive digest.
            pass
        results.append({
            "providerKind": "local_archive", "name": rel_text, "kind": "archive", "path": archive,
            "releaseName": archive.name, "isMt": False, "relText": rel_text,
        })
        if len(results) >= 60:
            break
    return results


def subs_cache_subtitle_files(cache_dir: Path, target: dict) -> list[dict]:
    if not cache_dir.is_dir():
        return []
    results = []
    season = target.get("season")
    episode = target.get("episode")
    for path in sorted(cache_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".srt", ".ass", ".ssa", ".vtt"}:
            continue
        if season is not None and episode is not None:
            tokens = subs_release_episode_tokens(path.name)
            if tokens and (season, episode) not in tokens:
                continue
            if not tokens and not re.search(rf"(?i)(?:^|[\s._-])0?{episode}(?:[\s._-]|$)", path.stem):
                # Allow cached packs already filed under Sxx that store filenames without episode tokens only if exact stem present.
                if target["videoPath"].stem not in path.name:
                    continue
        results.append({"providerKind": "local_cache_file", "name": str(path.relative_to(cache_dir)), "kind": "file", "path": path, "releaseName": path.name, "isMt": False})
        if len(results) >= 40:
            break
    return results


def subs_store_pack_in_cache(config: dict, cache_dir: Path, target: dict, staging: Path, files: list[tuple[str, bytes]]) -> list[Path]:
    show_key = hashlib.sha256(f"{target.get('tmdbId') or target['title']}|S{target.get('season') or 0}".encode()).hexdigest()[:16]
    season = int(target.get("season") or 0)
    season_dir = cache_dir / show_key / f"S{season:02d}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached: list[Path] = []
    with json_lock(season_dir / ".cache"):
        season_dir.mkdir(parents=True, exist_ok=True)
        for filename, raw in files:
            clean_name = sanitize_component(Path(filename).name)
            # Keep only episode-identifying portion so cache files match by SxxEyy.
            tokens = subs_release_episode_tokens(filename)
            target_tokens = {(int(target["season"]), int(ep)) for ep in range(1, 200) if (int(target["season"]), int(ep)) in tokens}
            if target.get("mediaType") == "tv" and tokens and not target_tokens:
                continue
            target_path = season_dir / clean_name
            if target_path.exists() and file_digest(target_path) == hashlib.sha256(raw).hexdigest():
                cached.append(target_path)
                continue
            temp = unique_partial_path(target_path)
            temp.write_bytes(raw)
            os.chmod(temp, 0o600)
            if target_path.exists():
                target_path.unlink()
            os.replace(temp, target_path)
            cached.append(target_path)
    return cached


def subs_search_opensubtitles(config: dict, provider_name: str, provider: dict, target: dict, staging: Path, *, persist: bool = True) -> list[dict]:
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    if not base_url:
        raise RuntimeError("opensubtitles provider 缺少 baseUrl")
    headers, _secrets = subs_provider_headers(provider)
    query_params: dict[str, str] = {"languages": str(provider.get("languages", "zh-CN,zh-TW,zh"))}
    language_ids = [part.strip() for part in query_params["languages"].split(",") if part.strip()]
    query_params["languages"] = ",".join(language_ids)
    moviehash = target.get("moviehash")
    file_size = target.get("videoSize")
    if provider.get("preferHash", True) and moviehash and file_size:
        query_params["moviehash"] = moviehash
        query_params["moviehash_match"] = "include"
    if target.get("imdbId"):
        query_params["imdb_id"] = str(target["imdbId"]).lstrip("tt")
    elif target.get("tmdbId"):
        query_params["tmdb_id"] = str(target["tmdbId"])
    else:
        query_params["query"] = target["title"]
    if target.get("year"):
        query_params["year"] = str(target["year"])
    if target["mediaType"] == "tv":
        query_params["type"] = "episode"
        if target.get("season") is not None:
            query_params["season_number"] = str(target["season"])
        if target.get("episode") is not None:
            query_params["episode_number"] = str(target["episode"])
    else:
        query_params["type"] = "movie"
    extra_headers = {k: v for k, v in headers.items() if k in {"Api-Key", "Authorization"}}

    def do_search(params_dict: dict) -> list:
        url = f"{base_url}/subtitles?{urllib.parse.urlencode(params_dict)}"
        raw, _rh, _status = subs_http_request(config, provider_name, provider, url, extra_headers=extra_headers, expected_json=True, persist=persist)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("OpenSubtitles 搜索响应 JSON 无效") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        return data if isinstance(data, list) else []

    data = do_search(query_params)
    if not data and "moviehash" in query_params:
        fallback_params = {k: v for k, v in query_params.items() if k not in {"moviehash", "moviehash_match"}}
        data = do_search(fallback_params)
    results = []
    for item in data[:30]:
        attrs = item.get("attributes") if isinstance(item, dict) else None
        if not isinstance(attrs, dict):
            continue
        files = attrs.get("files") or []
        file_id = next((entry.get("file_id") for entry in files if isinstance(entry, dict) and entry.get("file_id")), None)
        if not file_id:
            continue
        release_name = str(attrs.get("release") or (files[0] or {}).get("file_name", "") or "")
        language = str(attrs.get("language", "zh"))
        hearing_impaired = bool(attrs.get("hearing_impaired", False))
        f_details = attrs.get("feature_details") if isinstance(attrs.get("feature_details"), dict) else {}
        cand_tmdb = f_details.get("tmdb_id")
        cand_imdb = f_details.get("imdb_id")
        is_mt_flag = bool(attrs.get("machine_translated") or attrs.get("ai_translated"))
        results.append({
            "providerKind": "opensubtitles", "name": release_name or f"os-{file_id}", "releaseName": release_name,
            "kind": "opensubtitles", "fileId": int(file_id), "language": language, "isMt": is_mt_flag,
            "hearingImpaired": hearing_impaired, "downloadCount": attrs.get("download_count") or 0,
            "tmdbId": int(cand_tmdb) if str(cand_tmdb or "").isdigit() else None,
            "imdbId": str(cand_imdb) if cand_imdb else None,
            "featureTitle": str(f_details.get("title") or f_details.get("original_title") or ""),
            "featureYear": int(f_details["year"]) if str(f_details.get("year") or "").isdigit() else None,
        })
    return results


def subs_download_opensubtitles(config: dict, provider_name: str, provider: dict, candidate: dict, staging: Path, *, persist: bool = True) -> tuple[str, bytes, str]:
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    body = json.dumps({"file_id": candidate["fileId"]}).encode("utf-8")
    payload, _headers, _status = subs_http_request(
        config, provider_name, provider, f"{base_url}/download", method="POST", body=body,
        extra_headers={"Content-Type": "application/json"}, expected_json=True, persist=persist, is_download=True,
    )
    try:
        data = json.loads(payload.decode("utf-8"))
        link = data.get("link")
        file_name = str(data.get("file_name") or candidate.get("releaseName") or "subtitle.srt")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("OpenSubtitles 下载响应无效") from exc
    if not link or not isinstance(link, str):
        raise RuntimeError("OpenSubtitles 未返回下载链接")
    server_remaining = data.get("remaining") if isinstance(data, dict) else None

    def record_success_download(record: dict) -> None:
        record["dailyDownloadCount"] = int(record.get("dailyDownloadCount", 0)) + 1
        if str(server_remaining or "").isdigit():
            record["lastServerRemaining"] = int(server_remaining)
            if provider.get("dailyBudget"):
                budget = int(provider["dailyBudget"])
                record["dailyDownloadCount"] = max(record["dailyDownloadCount"], max(0, budget - int(server_remaining)))

    subs_update_provider_state(config, provider_name, record_success_download, persist=persist)
    raw, _headers, _status = subs_http_request(config, provider_name, provider, link, persist=persist)
    ext = Path(file_name).suffix.lower().lstrip(".") or "srt"
    if server_remaining is None:
        # Server omitted remaining in JSON: query the free /infos/user endpoint once (does not consume download quota).
        subs_refresh_opensubtitles_remaining(config, provider_name, provider, persist=persist)
    return Path(file_name).name, raw, ext


def subs_refresh_opensubtitles_remaining(config: dict, provider_name: str, provider: dict, *, persist: bool = True) -> int | None:
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    if not base_url:
        return None
    try:
        payload, headers, _st = subs_http_request(config, provider_name, provider, f"{base_url}/infos/user", expected_json=True, persist=persist, is_download=False)
        obj = json.loads(payload.decode("utf-8"))
        data = obj.get("data") if isinstance(obj, dict) else None
        rem = (data or {}).get("remaining") if isinstance(data, dict) else None
        hdr_rem = headers.get("X-RateLimit-Remaining") or headers.get("X-Quota-Remaining")
        chosen_rem = int(rem) if str(rem or "").isdigit() else (int(hdr_rem) if str(hdr_rem or "").isdigit() else None)
        if chosen_rem is not None:
            def apply_rem(record: dict) -> None:
                record["lastServerRemaining"] = chosen_rem
                if provider.get("dailyBudget"):
                    budget = int(provider["dailyBudget"])
                    record["dailyDownloadCount"] = max(0, budget - chosen_rem)
            subs_update_provider_state(config, provider_name, apply_rem, persist=persist)
        return chosen_rem
    except (RuntimeError, ValueError, OSError):
        return None


def subs_render_template_value(template, target: dict, extra: dict | None = None):
    extra = extra or {}
    season = target.get("season")
    episode = target.get("episode")
    context = {
        "title": target.get("title", ""), "originalTitle": target.get("title", ""), "query": target.get("title", ""),
        "year": str(target.get("year") or ""), "season": str(season if season is not None else ""),
        "episode": str(episode if episode is not None else ""),
        "sxx": f"S{int(season):02d}" if season is not None else "",
        "exx": f"E{int(episode):02d}" if episode is not None else "",
        "sxxexx": f"S{int(season):02d}E{int(episode):02d}" if season is not None and episode is not None else "",
        "imdbId": target.get("imdbId") or "", "tmdbId": str(target.get("tmdbId") or ""),
        "moviehash": target.get("moviehash") or "", "release": target.get("releaseTag", ""),
    }
    context.update(extra)
    if isinstance(template, str):
        return re.sub(r"\{([a-zA-Z]+)\}", lambda m: str(context.get(m.group(1), "")), template)
    if isinstance(template, dict):
        return {k: subs_render_template_value(v, target, extra) for k, v in template.items()}
    if isinstance(template, list):
        return [subs_render_template_value(v, target, extra) for v in template]
    return template


def subs_json_path_extract(payload, expr: str) -> list:
    """Minimal JSONPath subset supporting $.a.b[].c or $.items[*].fields."""
    expr = str(expr or "").strip()
    if not expr.startswith("$"):
        return []
    tokens = re.findall(r"\[\*?\]|\.|[^.\[]+", expr[1:])
    current = [payload]
    for tok in tokens:
        next_cur = []
        if tok in {"[", "[]", "[*]"}:
            for item in current:
                if isinstance(item, list):
                    next_cur.extend(item)
            current = next_cur
        elif tok == ".":
            continue
        else:
            for item in current:
                if isinstance(item, dict) and tok in item:
                    next_cur.append(item[tok])
            current = next_cur
    return current


def subs_search_declarative_api(config: dict, provider_name: str, provider: dict, target: dict, staging: Path, *, persist: bool = True) -> list[dict]:
    search_cfg = provider.get("search") or {}
    url_template = str(search_cfg.get("url") or f"{str(provider.get('baseUrl') or '').rstrip('/')}/search")
    params = subs_render_template_value(search_cfg.get("params") or {}, target)
    if "?" not in url_template and params:
        clean_params = {k: v for k, v in params.items() if v not in (None, "")}
        url = f"{url_template}?{urllib.parse.urlencode(clean_params)}"
    else:
        url = subs_render_template_value(url_template, target)
    method = str(search_cfg.get("method", "GET")).upper()
    body = None
    extra_headers = {}
    if method == "POST":
        body = json.dumps(subs_render_template_value(search_cfg.get("body") or search_cfg.get("params") or {}, target)).encode("utf-8")
        extra_headers["Content-Type"] = "application/json"
    raw, _headers, _status = subs_http_request(config, provider_name, provider, url, method=method, body=body, extra_headers=extra_headers, expected_json=True, persist=persist)
    data = json.loads(raw.decode("utf-8"))
    mapping = search_cfg.get("map") or {}
    items = subs_json_path_extract(data, str(mapping.get("items") or search_cfg.get("itemsPath") or "$.results[*]"))
    if not items and isinstance(data, list):
        items = data
    results = []
    for entry in items[:30]:
        if isinstance(entry, str):
            entry = {"id": entry, "url": entry, "title": entry}
        if not isinstance(entry, dict):
            continue
        row = {}
        for field, path_expr in mapping.items():
            if field == "items":
                continue
            if isinstance(path_expr, str) and path_expr.startswith("$"):
                vals = subs_json_path_extract(entry, path_expr)
                row[field] = vals[0] if vals else None
            else:
                row[field] = path_expr
        cand_id = row.get("id") or row.get("fileId")
        dl_url = row.get("url") or row.get("downloadUrl")
        title = str(row.get("releaseName") or row.get("title") or row.get("name") or "")
        is_mt = bool(row.get("isMt") or row.get("machineTranslated")) or provider.get("type") == "web_mt"
        if dl_url and str(dl_url).startswith("http"):
            results.append({
                "providerKind": "declarative", "kind": "download_url", "downloadUrl": str(dl_url),
                "name": title or str(cand_id or ""), "releaseName": title, "isMt": is_mt,
                "language": row.get("lang") or row.get("language"),
                "imdbId": str(row["imdbId"]) if row.get("imdbId") else None,
                "tmdbId": int(row["tmdbId"]) if str(row.get("tmdbId") or "").isdigit() else None,
                "featureYear": int(row["year"]) if str(row.get("year") or "").isdigit() else None,
            })
        elif cand_id is not None and isinstance(provider.get("download"), dict):
            results.append({
                "providerKind": "declarative", "kind": "declarative_id", "providerId": cand_id,
                "name": title or str(cand_id), "releaseName": title, "isMt": is_mt,
                "language": row.get("lang") or row.get("language"),
            })
    return results


def subs_download_declarative_id(config: dict, provider_name: str, provider: dict, candidate: dict, staging: Path, *, persist: bool = True) -> list[tuple[str, bytes, str, str | None]]:
    dl_cfg = provider.get("download") or {}
    extra = {"id": candidate.get("providerId"), "fileId": candidate.get("providerId")}
    url = subs_render_template_value(str(dl_cfg.get("url") or ""), {}, extra)
    method = str(dl_cfg.get("method", "GET")).upper()
    body = None
    headers = {}
    if method == "POST":
        payload_obj = subs_render_template_value(dl_cfg.get("body") or {"id": "{id}"}, {}, extra)
        body = json.dumps(payload_obj).encode("utf-8")
        headers["Content-Type"] = "application/json"
    raw, resp_headers, _st = subs_http_request(config, provider_name, provider, url, method=method, body=body, extra_headers=headers, persist=persist, is_download=True)
    ctype = str(resp_headers.get("Content-Type", "")).casefold()
    if "json" in ctype:
        obj = json.loads(raw.decode("utf-8"))
        link_path = str(dl_cfg.get("urlField") or "link")
        vals = subs_json_path_extract(obj, link_path if link_path.startswith("$") else f"$.{link_path}")
        dl_link = vals[0] if vals else None
        if not dl_link or not str(dl_link).startswith("http"):
            raise RuntimeError("声明式 download 未返回有效链接")
        raw, resp_headers, _st = subs_http_request(config, provider_name, provider, str(dl_link), persist=persist, is_download=False)
        ctype = str(resp_headers.get("Content-Type", "")).casefold()
        fname = str(candidate.get("releaseName") or "sub.zip")
    else:
        fname = str(candidate.get("releaseName") or "sub.srt")
    suffix = Path(fname).suffix.lower().lstrip(".")
    head_text = raw[:4096].decode("utf-8", errors="ignore")
    if raw.startswith(b"PK\x03\x04"):
        suffix = "zip"
    elif raw.startswith(b"Rar!"):
        suffix = "rar"
    elif raw.startswith(b"7z\xbc\xaf"):
        suffix = "7z"
    elif "-->" in head_text:
        suffix = "srt"
    elif "[Script Info]" in head_text or "Dialogue:" in head_text:
        suffix = "ass"
    elif suffix not in {"srt", "ass", "ssa", "vtt"}:
        suffix = "zip"
    extracted = subs_extract_payload(raw, suffix, staging)
    return [(fn, blob, Path(fn).suffix.lower().lstrip(".") or "srt", "true" if candidate.get("isMt") else None) for fn, blob in extracted]


def subs_search_generic_api(config: dict, provider_name: str, provider: dict, target: dict, staging: Path, *, persist: bool = True) -> list[dict]:
    if isinstance(provider.get("search"), dict):
        return subs_search_declarative_api(config, provider_name, provider, target, staging, persist=persist)
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    template = provider.get("searchUrlTemplate")
    params: dict[str, str] = {"q": target["title"], "query": target["title"]}
    if target.get("season") is not None:
        params["season"] = str(target["season"])
    if target.get("episode") is not None:
        params["episode"] = str(target["episode"])
    if target.get("tmdbId"):
        params["tmdbId"] = str(target["tmdbId"])
    url = str(template).replace("{query}", urllib.parse.quote_plus(target["title"])) if template else f"{base_url}/search"
    if not template:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    raw, _headers, _status = subs_http_request(config, provider_name, provider, url, expected_json=True, persist=persist)
    data = json.loads(raw.decode("utf-8"))
    items = data.get("results") or data.get("data") or [] if isinstance(data, dict) else []
    if not isinstance(items, list):
        return []
    results = []
    for item in items[:30]:
        if not isinstance(item, dict):
            continue
        download_url = item.get("downloadUrl") or item.get("url") or item.get("download_url")
        title = str(item.get("title") or item.get("name") or "")
        if download_url and isinstance(download_url, str):
            results.append({
                "providerKind": "api", "name": title or provider_name, "releaseName": title,
                "kind": "download_url", "downloadUrl": download_url,
                "isMt": bool(provider.get("type") == "web_mt" or item.get("machineTranslated") or item.get("machine_translated")),
            })
    return results


def subs_search_subdl(config: dict, provider_name: str, provider: dict, target: dict, staging: Path, *, persist: bool = True) -> list[dict]:
    base_url = str(provider.get("baseUrl") or "https://api.subdl.com").rstrip("/")
    params: dict[str, str] = {
        "languages": str(provider.get("languages", "ZH,CN,CHS")),
        "subs_per_page": str(min(30, max(1, int(provider.get("subsPerPage", 20))))),
        "type": "episode" if target["mediaType"] == "tv" else "movie",
        "unpack": "1",
    }
    if target.get("imdbId"):
        params["imdb_id"] = str(target["imdbId"])
    elif target.get("tmdbId"):
        params["tmdb_id"] = str(target["tmdbId"])
    else:
        params["film_name"] = str(target.get("title") or "")
    if target.get("year") and "imdb_id" not in params and "tmdb_id" not in params:
        params["year"] = str(target["year"])
    if target["mediaType"] == "tv":
        if target.get("season") is not None:
            params["season_number"] = str(int(target["season"]))
        if target.get("episode") is not None:
            params["episode_number"] = str(int(target["episode"]))

    url = f"{base_url}/api/v1/subtitles?{urllib.parse.urlencode(params)}"
    raw, _headers, _status = subs_http_request(config, provider_name, provider, url, expected_json=True, persist=persist)
    data = json.loads(raw.decode("utf-8"))
    items = data.get("subtitles") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []

    download_prefix = str(provider.get("downloadBaseUrl") or "https://dl.subdl.com").rstrip("/")
    results = []
    for item in items[:30]:
        if not isinstance(item, dict):
            continue
        rel_url = str(item.get("url") or "")
        if not rel_url:
            continue
        full_url = rel_url if rel_url.startswith("http") else f"{download_prefix}{rel_url if rel_url.startswith('/') else '/' + rel_url}"
        # If unpack=1 returned unpacked files list, prefer exact episode unpacked file links when present.
        unpack_list = item.get("unpack_files") or []
        candidate_urls: list[tuple[str, str]] = [(str(item.get("release_name") or item.get("subtitle_name") or "sub"), full_url)]
        if isinstance(unpack_list, list) and unpack_list and target["mediaType"] == "tv":
            ep = target.get("episode")
            for uf in unpack_list:
                if not isinstance(uf, dict):
                    continue
                uf_name = str(uf.get("name") or uf.get("filename") or "")
                uf_url = str(uf.get("url") or "")
                ep_match = re.search(r"(?i)E(\d{1,3})\b", uf_name)
                if ep is not None and ep_match and int(ep_match.group(1)) == int(ep) and uf_url:
                    candidate_urls = [(uf_name, uf_url if uf_url.startswith("http") else f"{download_prefix}{uf_url if uf_url.startswith('/') else '/' + uf_url}")]
                    break

        release_name = str(item.get("release_name") or item.get("subtitle_name") or item.get("name") or "")
        raw_lang_code = str(item.get("language") or "").upper()
        lang_code = {"CN": "zh-CN", "CHS": "zh-CN", "ZH-CN": "zh-CN", "ZH": "zh-TW", "CHT": "zh-TW", "ZH-TW": "zh-TW"}.get(raw_lang_code, raw_lang_code.lower() or "zh-CN")
        is_ai = bool(item.get("ai") or item.get("is_ai") or item.get("ai_translated") or str(item.get("type", "")).casefold() == "ai")
        for cand_label, cand_url in candidate_urls:
            cand_imdb = item.get("imdb_id")
            results.append({
                "providerKind": "subdl", "kind": "download_url", "downloadUrl": cand_url,
                "name": cand_label, "releaseName": release_name or cand_label,
                "language": lang_code, "isMt": is_ai,
                "hearingImpaired": bool(item.get("hi") or item.get("hearing_impaired")),
                "imdbId": str(cand_imdb) if cand_imdb else None,
            })
            break
    return results


def subs_search_assrt(config: dict, provider_name: str, provider: dict, target: dict, staging: Path, *, persist: bool = True) -> list[dict]:
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    params: dict[str, str] = {"q": target["title"], "count": "20", "pos": "0", "is_file": "1"}
    if target["mediaType"] == "tv" and target.get("season") is not None and target.get("episode") is not None:
        params["q"] = f"{target['title']} S{int(target['season']):02d}E{int(target['episode']):02d}"
    search_url = f"{base_url}/sub/search?{urllib.parse.urlencode(params)}"
    raw, _headers, _status = subs_http_request(config, provider_name, provider, search_url, expected_json=True, persist=persist)
    data = json.loads(raw.decode("utf-8"))
    subs = (data.get("sub") or {}).get("subs") if isinstance(data, dict) else None
    if not isinstance(subs, list):
        return []
    results = []
    for item in subs[:20]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        results.append({
            "providerKind": "assrt", "kind": "assrt_detail", "id": item["id"],
            "name": str(item.get("native_name") or item.get("title") or item.get("release") or item["id"]),
            "releaseName": str(item.get("release") or item.get("native_name") or ""),
            "isMt": bool(item.get("mt")) or False,
        })
    return results


def subs_download_assrt(config: dict, provider_name: str, provider: dict, candidate: dict, staging: Path, *, persist: bool = True) -> list[tuple[str, bytes, str, str | None]]:
    base_url = str(provider.get("baseUrl") or "").rstrip("/")
    detail_url = f"{base_url}/sub/detail?id={int(candidate['id'])}"
    raw, _headers, _status = subs_http_request(config, provider_name, provider, detail_url, expected_json=True, persist=persist)
    data = json.loads(raw.decode("utf-8"))
    entries = (data.get("sub") or {}).get("subs") if isinstance(data, dict) else None
    file_entries = []
    if isinstance(entries, list) and entries:
        first = entries[0]
        if isinstance(first, dict) and isinstance(first.get("filelist"), list):
            file_entries = first["filelist"]
    files = []
    for f_entry in file_entries[:12]:
        if not isinstance(f_entry, dict) or not f_entry.get("url"):
            continue
        f_url = str(f_entry["url"])
        fname = str(f_entry.get("f") or f_entry.get("title") or f"sub-{candidate['id']}.srt")
        if f_url.startswith("/"):
            parsed_base = urllib.parse.urlsplit(str(provider.get("baseUrl") or ""))
            # Allow download host override via provider downloadBaseUrl (handles mirrored download domains).
            dl_base = str(provider.get("downloadBaseUrl") or f"{parsed_base.scheme}://{parsed_base.netloc}").rstrip("/")
            f_url = f"{dl_base}{f_url}"
        f_raw, _fh, _fs = subs_http_request(config, provider_name, provider, f_url, persist=persist)
        suffix = Path(fname).suffix.lower().lstrip(".")
        if suffix not in {"srt", "ass", "ssa", "vtt", "zip", "rar", "7z"}:
            suffix = "zip" if f_raw.startswith(b"PK\x03\x04") else "rar" if f_raw.startswith(b"Rar!") else "srt"
        extracted = subs_extract_payload(f_raw, suffix, staging)
        for ex_name, blob in extracted:
            files.append((ex_name, blob, Path(ex_name).suffix.lower().lstrip(".") or "srt", None))
    return files


def subs_fetch_candidate_material(config: dict, provider_name: str, provider: dict, candidate: dict, staging: Path, target: dict, *, persist: bool = True) -> list[tuple[str, bytes, str, str | None]]:
    """Return list of (member_name, raw_bytes, source_extension, is_mt_override)."""
    kind = candidate["kind"]
    if kind == "file":
        return [(candidate["path"].name, candidate["path"].read_bytes(), candidate["path"].suffix.lower().lstrip("."), False)]
    if kind == "archive":
        raw = candidate["path"].read_bytes()
        extracted = subs_extract_payload(raw, candidate["path"].suffix.lower().lstrip("."), staging)
        # Cache extracted season packs outside staging so later episodes can reuse without re-downloading.
        try:
            subs_store_pack_in_cache(config, subs_cache_dir(config, subs_settings(config)), target, staging, extracted)
        except (OSError, RuntimeError):
            pass
        out = []
        for filename, blob in extracted:
            out.append((filename, blob, Path(filename).suffix.lower().lstrip(".") or "srt", False))
        return out
    if kind == "opensubtitles":
        filename, raw, ext = subs_download_opensubtitles(config, provider_name, provider, candidate, staging, persist=persist)
        extracted = subs_extract_payload(raw, ext, staging)
        return [(fn, blob, Path(fn).suffix.lower().lstrip(".") or ext, None) for fn, blob in extracted]
    if kind == "assrt_detail":
        return subs_download_assrt(config, provider_name, provider, candidate, staging, persist=persist)
    if kind == "declarative_id":
        return subs_download_declarative_id(config, provider_name, provider, candidate, staging, persist=persist)
    if kind == "download_url":
        raw, headers, _status = subs_http_request(config, provider_name, provider, candidate["downloadUrl"], persist=persist, is_download=True)
        ctype = str(headers.get("Content-Type", "")).casefold()
        ext_match = re.search(r'filename\*?=(?:UTF-8\'\'|")?([^";]+)', str(headers.get("Content-Disposition", "")), re.I)
        filename = ext_match.group(1).strip() if ext_match else Path(urllib.parse.urlsplit(candidate["downloadUrl"]).path).name or f"{provider_name}.zip"
        suffix = Path(filename).suffix.lower().lstrip(".")
        if raw.startswith(b"PK\x03\x04") or "zip" in ctype:
            suffix = "zip"
        elif raw.startswith(b"Rar!") or "rar" in ctype:
            suffix = "rar"
        elif raw.startswith(b"7z\xbc\xaf") or "7z" in ctype:
            suffix = "7z"
        elif suffix not in {"srt", "ass", "ssa", "vtt"}:
            suffix = "srt" if "\n" in raw[:4096].decode("utf-8", errors="ignore") and "-->" in raw[:8192].decode("utf-8", errors="ignore") else "ass"
        is_mt = bool(candidate.get("isMt"))
        extracted = subs_extract_payload(raw, suffix, staging)
        return [(fn, blob, Path(fn).suffix.lower().lstrip(".") or "srt", "true" if is_mt else None) for fn, blob in extracted]
    return []


def subs_language_tag(settings: dict, *, secondary: bool = False, is_tw: bool = False) -> str:
    if secondary:
        return str(settings.get("secondaryLanguageTag") or "zh-Hans")
    style = str(settings.get("languageTagStyle") or "zh")
    if is_tw and style == "zh":
        return "zh"
    # Normalize supported aliases to canonical player language codes; never emit nonstandard tags.
    canonical_map = {"zh": "zh", "zho": "zh", "chi": "zh", "zh-cn": "zh-CN", "zh-tw": "zh-TW"}
    return canonical_map.get(style.casefold(), "zh")


def subs_existing_decision(config: dict, video_path: Path, inventory: dict, settings: dict, work_dir: Path, *, output_video: Path | None = None) -> dict:
    classified = subs_classify_inventory(inventory)
    duration = float(inventory.get("durationSeconds") or 0.0)
    reference_cache: dict[str, list[dict]] = {"cues": []}
    reference_loaded = False

    def get_reference_cues() -> list[dict]:
        nonlocal reference_loaded
        if reference_loaded:
            return reference_cache["cues"]
        reference_loaded = True
        # Prefer external English sidecars (microseconds) over scanning multi-GB MKVs.
        ext_refs = [r for r in classified["englishRefs"] if r["source"] == "sidecar"]
        emb_refs = [r for r in classified["englishRefs"] if r["source"] == "embedded" and not r["track"].get("forced")]
        for ref in ext_refs[:1]:
            cues = subs_sidecar_cues(ref["sidecar"])
            if len(cues) >= 3:
                reference_cache["cues"] = cues
                return cues
        # Pick ONLY the best single embedded English track (non-SDH, non-forced) to avoid multi-track 14s/GB scans.
        best_emb = sorted(emb_refs, key=lambda r: (
            0 if str(r["track"].get("language", "")).casefold() in {"eng", "en"} else 1,
            1 if re.search(r"(?i)sdh|hearing|hi\b|forced|cc", f"{r['track'].get('title') or ''}") else 0,
            1 if r["track"].get("default") is False else 0,
        ))[:1]
        for ref in best_emb:
            cues = subs_extract_embedded_cues(video_path, ref["track"], work_dir)
            if len(cues) >= 3:
                reference_cache["cues"] = cues
                return cues
        return []

    def evaluate_existing(entry: dict) -> tuple[bool, dict | None]:
        if entry["source"] == "sidecar":
            cues = subs_sidecar_cues(entry["sidecar"])
        else:
            cues = subs_extract_embedded_cues(video_path, entry["track"], work_dir)
        cues, _removed = subs_filter_ad_cues(cues)
        # Fast gate on CJK ratio alone before touching any embedded reference track (saved on NAS).
        cjk_ratio, chinese_lines = subs_cjk_ratio(cues)
        if cjk_ratio < float(settings.get("cjkRatioMin", 0.6)) or chinese_lines < 3:
            return False, None
        last_end = max((c["end"] for c in cues), default=0.0)
        end_tolerance = max(float(settings.get("maxEndDeltaSeconds", 90.0)), duration * float(settings.get("maxEndDeltaRatio", 0.05)))
        if duration > 0 and abs(duration - last_end) > end_tolerance:
            return False, None
        ref_cues = get_reference_cues()
        report = subs_quality_report(cues, ref_cues, duration, settings, is_mt=False)
        return report["passed"], {"report": report, "cues": cues}

    complete_simplified = []
    # Evaluate EXTERNAL simplified subtitles BEFORE embedded ones; stop on first complete match.
    ordered_simplified = [e for e in classified["simplified"] if e["source"] == "sidecar"] + [e for e in classified["simplified"] if e["source"] == "embedded"]
    for entry in ordered_simplified:
        ok, detail = evaluate_existing(entry)
        if ok:
            complete_simplified.append((entry, detail))
            break
    complete_tw = []
    if not complete_simplified:
        ordered_tw = [e for e in classified["traditional"] if e["source"] == "sidecar"] + [e for e in classified["traditional"] if e["source"] == "embedded"]
        for entry in ordered_tw:
            ok, detail = evaluate_existing(entry)
            if ok:
                complete_tw.append((entry, detail))
                break
    # Also check existing simplified ASS sidecars that match the primary output tag (for MT upgrade and idempotency).
    target_video = output_video or video_path
    primary_tag = subs_language_tag(settings)
    primary_sidecar = target_video.with_name(f"{target_video.stem}.{primary_tag}.ass")
    secondary_tag = str(settings.get("secondaryLanguageTag") or "zh-Hans")
    secondary_sidecar = target_video.with_name(f"{target_video.stem}.{secondary_tag}.srt")
    return {
        "classified": classified, "duration": duration, "referenceCues": reference_cache["cues"],
        "getReferenceCues": get_reference_cues,
        "completeSimplified": complete_simplified, "completeTw": complete_tw,
        "primarySidecar": primary_sidecar, "secondarySidecar": secondary_sidecar,
    }


def subs_needs_download(decision: dict, settings: dict, allow_upgrade: bool, target_sidecar_exists: bool) -> bool:
    if allow_upgrade and settings.get("allowUpgradeFromMt", False):
        return True
    if target_sidecar_exists and settings.get("noClobber", True):
        return False
    if decision["completeSimplified"]:
        return False
    if decision["completeTw"] and settings.get("acceptZhTw", True) and subs_opencc_available(settings):
        return False
    return True


def subs_manifest_read(config: dict) -> dict:
    return read_json(subs_manifest_path(config), {})


def subs_manifest_upsert(config: dict, video_path: Path, record: dict) -> None:
    path = subs_manifest_path(config)
    key = str(video_path.resolve())
    with json_lock(path):
        data = read_json(path, {})
        record["updatedAt"] = now()
        data[key] = record
        atomic_json(path, data, private=True)


def subs_manual_upsert(config: dict, video_path: Path, entry: dict | None) -> None:
    path = subs_manual_path(config)
    key = str(video_path.resolve())
    with json_lock(path):
        data = read_json(path, {})
        if entry is None:
            data.pop(key, None)
        else:
            entry["updatedAt"] = now()
            data[key] = entry
        atomic_json(path, data, private=True)


def subs_hard_sub_check(config: dict, video_path: Path, duration: float, settings: dict, staging: Path, should_try: bool) -> dict:
    mode = str(settings.get("ocrMode", "auto"))
    if mode == "off" or not should_try:
        return {"hardSubCheck": "skipped", "hardSubDetected": False}
    binary = shutil.which("tesseract")
    if not binary:
        return {
            "hardSubCheck": "ocr_unavailable",
            "hardSubDetected": False,
            "assumeHardSub": bool(settings.get("assumeHardSubWhenOcrUnavailable", False)),
        }
    sample_dir = Path(tempfile.mkdtemp(prefix="subs-ocr-", dir=staging))
    frame_count = int(settings.get("ocrFrames", 12))
    frame_count = max(10, min(15, frame_count))
    frame_count = max(4, min(12, int(settings.get("ocrSampleTiles", 6))))
    interval = max(2, int(duration / (frame_count + 1)))
    # One ffmpeg pass tiling bottom-20% crops into a single sheet, then ONE tesseract call (avoids N subprocess startups).
    sheet_path = sample_dir / "sheet.png"
    vf = f"fps=1/{interval},crop=iw:ih*0.2:0:ih*0.8,scale=640:-1,tile=1x{frame_count}"
    cmd = [
        ffmpeg_binary(), "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", str(video_path), "-vf", vf, "-frames:v", "1", "-y", str(sheet_path),
    ]
    cjk_chars = 0
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=45, check=False)
        if result.returncode == 0 and sheet_path.is_file():
            ocr = subprocess.run([binary, str(sheet_path), "stdout", "-l", "chi_sim+eng", "--psm", "6"], capture_output=True, text=True, timeout=45, check=False)
            if ocr.returncode == 0:
                cjk_chars = len(SUBS_CJK_RE.findall(ocr.stdout or ""))
    except subprocess.TimeoutExpired:
        cjk_chars = 0
    shutil.rmtree(sample_dir, ignore_errors=True)
    detected = cjk_chars >= 8
    return {"hardSubCheck": "ok", "hardSubDetected": detected, "hardSubCjkChars": cjk_chars}


def subs_prepare_cue_set(
    filename: str, raw: bytes, extension: str, is_mt: bool, provider_name: str,
    target: dict, decision: dict, settings: dict, staging: Path, *, offset_override: float | None = None,
    source_kind: str | None = None, also_cues: list[dict] | None = None,
) -> dict:
    try:
        decoded, encoding = subs_decode_bytes(raw)
    except RuntimeError as exc:
        return {"ok": False, "reason": str(exc), "name": filename}
    info, cues = subs_parse_text(decoded, "." + extension.lower().lstrip("."))
    if len(cues) < 3:
        return {"ok": False, "reason": "too_few_cues", "name": filename}
    cues = [{"start": c["start"], "end": c["end"], "text": subs_sanitize_cue_text(c["text"])} for c in cues]
    cues = [c for c in cues if c["text"]]
    if len(cues) < 3:
        return {"ok": False, "reason": "too_few_cues_after_clean", "name": filename}
    variant = subs_detect_zh_variant(filename + "\n" + str(info.get("title", "")))
    if variant is None and cues:
        sample = " ".join(str(c["text"]) for c in cues[:40])
        hk_hits = sum(1 for token in ("唔", "係", "嘅", "咗", "喺", "啲", "咁") if token in sample)
        if hk_hits >= 4:
            variant = "zh-HK"
    if variant == "zh-HK" and not target.get("acceptVariant"):
        return {"ok": False, "reason": "variant_zh_hk_not_simplified", "name": filename}
    cues, ad_removed = subs_filter_ad_cues(cues)
    reference_cues = also_cues if also_cues else (decision["getReferenceCues"]() if callable(decision.get("getReferenceCues")) else decision.get("referenceCues", []))
    effective_mt = bool(is_mt)
    if source_kind == "mt":
        effective_mt = True
    elif source_kind in {"official", "human"}:
        effective_mt = False
    quality = subs_quality_report(cues, reference_cues, decision["duration"], settings, is_mt=effective_mt)
    if not quality["passed"]:
        return {"ok": False, "reason": "quality_gate:" + ",".join(quality["issues"]), "name": filename, "quality": quality}
    timeline = subs_check_timeline(cues, reference_cues, decision["duration"], settings)
    if timeline["timelineIssue"]:
        aligned_cues, align_tool = subs_try_external_aligner(raw, extension, settings, staging, decision["duration"])
        if align_tool and aligned_cues:
            aligned_cues = [{**c, "text": subs_sanitize_cue_text(c["text"])} for c in aligned_cues]
            recheck = subs_quality_report(aligned_cues, reference_cues, decision["duration"], settings, is_mt=effective_mt)
            if recheck["passed"]:
                cues = aligned_cues
                final_quality = recheck
                applied_offset = 0.0
                converted_from = None
                # Skip normal conversion/timeline rejection below by running post-align branch.
                return subs_finish_prepared_cues(cues, reference_cues, final_quality, effective_mt, source_kind, provider_name, encoding, ad_removed, timeline, applied_offset, is_tw=False, converted_from=converted_from, conversion_warning="external_align:" + align_tool, filename=filename, target=target, rel_score=0, rel_reasons=["external_align"])
        return {"ok": False, "reason": f"timeline:{timeline['timelineIssue']}", "name": filename, "timeline": timeline}
    applied_offset = offset_override if offset_override is not None else timeline["appliedOffsetSeconds"]
    if applied_offset:
        cues = subs_shift_cues(cues, applied_offset)
    converted_from = None
    conversion_warning = None
    chinese_lines = subs_chinese_visual_lines(cues)
    # Detect traditional-only content conservatively if no variant token.
    if variant is None and chinese_lines:
        joined = "".join(chinese_lines[:60])
        tw_chars = len(re.findall(r"[們這來說話時選擇關於會對學國語體開發現點還過進樣種動電麼麼麼]", joined))
        simplified_hits = len(re.findall(r"[们这来说话时选择关于会对学国语体开发现点还过进样种动电么]", joined))
        if tw_chars >= 6 and tw_chars > simplified_hits * 2:
            variant = "zh-TW"
    is_tw = variant == "zh-TW"
    if is_tw:
        if settings.get("acceptZhTw", True) and subs_opencc_available(settings):
            new_cues = []
            for cue in cues:
                converted, warning = subs_convert_opencc(str(cue["text"]), settings)
                if warning:
                    conversion_warning = warning
                new_cues.append({**cue, "text": converted})
            cues = new_cues
            converted_from = "zh-TW"
            is_tw = False
        else:
            # Never silently keep traditional script under a Simplified label.
            return {"ok": False, "reason": "opencc_missing_for_zh_tw", "name": filename, "conversionWarning": "opencc_missing"}
    final_quality = subs_quality_report(cues, reference_cues, decision["duration"], settings, is_mt=effective_mt)
    if not final_quality["passed"]:
        return {"ok": False, "reason": "quality_gate_after_adjust:" + ",".join(final_quality["issues"]), "name": filename}
    member_key = str(Path(filename).name)
    rel_score, rel_reasons = subs_release_match_score(target["features"], target["releaseTag"])
    return subs_finish_prepared_cues(cues, reference_cues, final_quality, effective_mt, source_kind, provider_name, encoding, ad_removed, timeline, applied_offset, is_tw, converted_from, conversion_warning, member_key, target, rel_score, rel_reasons, variant=variant if is_tw else None)


def subs_finish_prepared_cues(cues, reference_cues, final_quality, effective_mt, source_kind, provider_name, encoding, ad_removed, timeline, applied_offset, is_tw, converted_from, conversion_warning, member_key, target, rel_score, rel_reasons, variant=None) -> dict:
    score_bonus = 0
    episode_tokens = subs_release_episode_tokens(member_key)
    if target["mediaType"] == "tv" and target.get("season") is not None and (int(target["season"]), int(target.get("episode") or 1)) in episode_tokens:
        score_bonus += 200
    if target["videoPath"].stem in member_key or Path(target["releaseTag"]).stem in member_key:
        score_bonus += 80
    return {
        "ok": True,
        "name": Path(member_key).name,
        "cues": cues,
        "referenceCues": reference_cues,
        "isMt": effective_mt,
        "sourceKind": source_kind or ("mt" if effective_mt else "official"),
        "machineTranslated": effective_mt,
        "provider": provider_name,
        "encoding": encoding,
        "filteredAdCues": ad_removed,
        "quality": final_quality,
        "timeline": timeline,
        "appliedOffsetSeconds": applied_offset,
        "convertedFrom": converted_from,
        "conversionWarning": conversion_warning,
        "variant": variant,
        "releaseScore": rel_score + score_bonus + (100 if not effective_mt else 0),
        "matchReasons": rel_reasons,
    }


def subs_try_external_aligner(raw: bytes, extension: str, settings: dict, staging: Path, duration: float) -> tuple[list[dict] | None, str | None]:
    if not settings.get("allowExternalAligner", False):
        return None, None
    # ffsubsync needs a media file (video) reference — pass it via settings context only when enabled; alass works with reference subtitles.
    alass = shutil.which("alass")
    ffsubsync = shutil.which("ffsubsync")
    in_file = staging / f"align-in{extension if extension.startswith('.') else '.' + extension}"
    in_file.write_bytes(raw)
    out_file = staging / f"align-out{in_file.suffix}"
    if ffsubsync and settings.get("alignMediaPath"):
        res = subprocess.run([ffsubsync, str(settings["alignMediaPath"]), "-i", str(in_file), "-o", str(out_file)], capture_output=True, text=True, timeout=180, check=False)
        if res.returncode == 0 and out_file.is_file():
            decoded, _ = subs_decode_bytes(out_file.read_bytes())
            _i, cues = subs_parse_text(decoded, out_file.suffix)
            if cues:
                return cues, "ffsubsync"
    if alass and settings.get("alignReferenceSrt"):
        res = subprocess.run([alass, str(settings["alignReferenceSrt"]), str(in_file), str(out_file)], capture_output=True, text=True, timeout=120, check=False)
        if res.returncode == 0 and out_file.is_file():
            decoded, _ = subs_decode_bytes(out_file.read_bytes())
            _i, cues = subs_parse_text(decoded, out_file.suffix)
            if cues:
                return cues, "alass"
    _ = duration
    return None, None


def subs_select_provider_order(config: dict, media_type: str, providers_filter: list[str] | None, exclude: set[str], allow_mt: bool) -> list[tuple[str, dict]]:
    settings = subs_settings(config)
    providers = settings.get("providers") or {}
    ordered = []
    for name, provider in providers.items():
        if not isinstance(provider, dict) or not provider.get("enabled", False):
            continue
        if media_type not in (provider.get("media") or ["movie", "tv"]):
            continue
        if providers_filter and name not in providers_filter:
            continue
        if name in exclude:
            continue
        ptype = provider.get("type")
        auth_cfg = provider.get("auth") or {}
        if auth_cfg.get("type") == "cookie_file" and not str(auth_cfg.get("cookieFile") or "").strip():
            continue
        is_mt_provider = ptype == "web_mt" or name == "subtitlecat"
        if is_mt_provider and not allow_mt:
            continue
        ordered.append((int(provider.get("priority", 100)), str(name), provider))
    ordered.sort(key=lambda item: (item[0], item[1]))
    return [(name, provider) for _prio, name, provider in ordered]


def subs_normalize_imdb(value) -> str:
    s = str(value or "").strip().lower()
    if not s:
        return ""
    return s if s.startswith("tt") else f"tt{s.zfill(7)}"


def subs_candidate_identity_ok(item: dict, target: dict) -> tuple[bool, str]:
    """Triple identity gate: TMDB/IMDb feature_details ID > release/year consistency."""
    if item.get("kind") in {"file", "archive"} or not item.get("providerKind"):
        return True, "local"
    rel_name = item.get("releaseName") or item.get("name", "")
    if re.search(r"(?i)(?:\.|\s|_|-)CAM(?:\.|-|\s|_|$)|CAMRip|HD-?CAM|\bTS\b|HDTS|TeleSync|TELESYNC|预售版枪版", rel_name) and not target.get("allowCamSubs"):
        return False, "cam_or_telesync_release"
    target_tmdb = target.get("tmdbId")
    target_imdb = subs_normalize_imdb(target.get("imdbId"))
    cand_tmdb = item.get("tmdbId")
    cand_imdb = subs_normalize_imdb(item.get("imdbId"))

    # 1. Hard ID mismatch rules (when candidate supplies an ID and it contradicts target -> reject).
    if target_tmdb and cand_tmdb and int(target_tmdb) != int(cand_tmdb):
        return False, f"tmdb_id_mismatch:{cand_tmdb}!= {target_tmdb}".replace(" ", "")
    if target_imdb and cand_imdb and target_imdb != cand_imdb:
        return False, f"imdb_id_mismatch:{cand_imdb}!={target_imdb}"
    # If candidate explicitly supplies an ID for a different feature and target has none, check year/title.
    year_target = target.get("year")
    cand_year = item.get("featureYear")
    if cand_year and year_target and abs(int(cand_year) - int(year_target)) > 1:
        return False, f"feature_year_mismatch:{cand_year}!={year_target}"

    # 2. If IDs match (TMDB or IMDb), trust the provider's feature binding.
    if (target_tmdb and cand_tmdb and int(target_tmdb) == int(cand_tmdb)) or (target_imdb and cand_imdb and target_imdb == cand_imdb):
        return True, "id_match"

    # 3. Missing IDs on candidate: strict title/release check to avoid wrong-film subtitle (e.g. spoof film).
    rel_name = item.get("releaseName") or item.get("name", "")
    feat_title = item.get("featureTitle") or ""
    probe_name = f"{feat_title} {rel_name}"
    t_q = str(target.get("title") or "")
    # Reject known spoof keywords unless explicitly targeted.
    if re.search(r"asylums?", rel_name, re.I) and "asylum" not in t_q.casefold():
        return False, "spoof_studio_keyword"
    ratio = subs_title_match_ratio(t_q, probe_name)
    if ratio == 0.0:
        # Latin target title with zero overlap on non-ID-matched candidate -> do not spend quota.
        if re.search(r"[A-Za-z]{3,}", t_q):
            return False, "title_mismatch_no_id"
    # Also require year alignment when we have target year and release contains a year.
    if year_target:
        rel_years = [int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", rel_name)]
        if rel_years and all(abs(y - int(year_target)) > 1 for y in rel_years):
            return False, "release_year_mismatch"
    return True, "title_year_fallback"


def subs_collect_candidates(
    config: dict, target: dict, staging: Path, *, providers_filter: list[str] | None, exclude: set[str],
    allow_mt: bool, offline: bool, max_candidates: int = 12, persist: bool = True,
    prefer_release: str | None = None, reject_release: str | None = None,
    download_budget: dict | None = None,
) -> tuple[list[dict], list[dict]]:
    decision: dict = target["decision"]
    settings = subs_settings(config)
    attempts: list[dict] = []
    accepted: list[dict] = []
    provider_order = subs_select_provider_order(config, target["mediaType"], providers_filter, exclude, allow_mt)
    cache_dir = subs_cache_dir(config, settings)
    drop_dir = subs_drop_in_dir(config, settings)

    # Tier 0: local cache and dropInDir manual drops are always checked first and cost zero network quota.
    local_sources = [
        ("local_cache", {"type": "local_cache", "priority": -10}, subs_cache_subtitle_files(cache_dir, target)),
        ("drop_in", {"type": "local_dir", "priority": -9}, subs_local_candidates(drop_dir, target, drop_in=True)),
    ]
    for label, pseudo_provider, raw_candidates in local_sources:
        if label in exclude or (providers_filter and label not in providers_filter):
            continue
        for item in raw_candidates:
            try:
                blobs = subs_fetch_candidate_material(config, label, pseudo_provider, item, staging, target)
            except (OSError, RuntimeError) as exc:
                attempts.append({"provider": label, "source": item["name"], "status": "error", "reason": str(exc)[:160]})
                continue
            for filename, blob, ext, mt_flag in blobs:
                prepared = subs_prepare_cue_set(filename, blob, ext, bool(mt_flag), label, target, decision, settings, staging)
                if prepared["ok"]:
                    prepared["isLocal"] = True
                    accepted.append(prepared)
                    attempts.append({"provider": label, "source": filename, "status": "candidate_ok", "isMt": bool(mt_flag)})
                else:
                    attempts.append({"provider": label, "source": filename, "status": "rejected", "reason": prepared["reason"]})

    # If local sources already produced a non-MT hit, we can skip network for non-strict runs when local_only_preferred.
    non_mt_local = [item for item in accepted if not item["isMt"]]
    if non_mt_local and settings.get("preferLocalOverRemote", True):
        return accepted, attempts

    for provider_name, provider in provider_order:
        ptype = provider["type"]
        if ptype in {"local_dir", "local_cache"}:
            local_dir = resolve_path(provider.get("path") or provider.get("localDir") or ".") if provider.get("path") or provider.get("localDir") else (drop_dir if ptype == "local_dir" else cache_dir)
            raw_candidates = subs_local_candidates(local_dir, target) if ptype == "local_dir" else subs_cache_subtitle_files(local_dir, target)
        else:
            if offline:
                attempts.append({"provider": provider_name, "status": "skipped", "reason": "offline"})
                continue
            state = subs_provider_effective_state(config, provider_name)
            if float(state.get("disabledUntilEpoch", 0) or 0) > time.time():
                attempts.append({"provider": provider_name, "status": "skipped", "reason": "circuit_open"})
                continue
            try:
                if provider.get("apiFlavor") == "subdl":
                    raw_candidates = subs_search_subdl(config, provider_name, provider, target, staging, persist=persist)
                elif provider.get("apiFlavor") == "assrt":
                    raw_candidates = subs_search_assrt(config, provider_name, provider, target, staging, persist=persist)
                elif "searchUrlTemplate" in provider or ptype == "web_mt":
                    raw_candidates = subs_search_generic_api(config, provider_name, provider, target, staging, persist=persist)
                elif provider.get("apiFlavor") == "opensubtitles" or str(provider.get("providerKind", "")).casefold() == "opensubtitles":
                    raw_candidates = subs_search_opensubtitles(config, provider_name, provider, target, staging, persist=persist)
                else:
                    raw_candidates = subs_search_generic_api(config, provider_name, provider, target, staging, persist=persist)
            except SubsChallengeError as exc:
                subs_trip_circuit(config, provider_name, provider, str(exc), persist=persist)
                attempts.append({"provider": provider_name, "status": "circuit_break", "reason": subs_redact_secrets(str(exc))})
                continue
            except SubsCircuitOpenError as exc:
                attempts.append({"provider": provider_name, "status": "skipped", "reason": subs_redact_secrets(str(exc))})
                continue
            except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as exc:
                attempts.append({"provider": provider_name, "status": "error", "reason": subs_redact_secrets(str(exc))[:200]})
                continue

        if not raw_candidates:
            attempts.append({
                "provider": provider_name, "status": "no_candidates",
                "reason": "no_matching_candidate_from_source",
                "query": str(target.get("title") or ""),
            })
            continue

        # Sort local archives by match score; fetch at most max_candidates per provider to bound cost.
        raw_candidates.sort(key=lambda item: -subs_release_match_score(target["features"], item.get("releaseName", ""))[0])
        if provider.get("apiFlavor") == "opensubtitles" or provider.get("type") == "api":
            # OpenSubtitles API already ranks by moviehash / relevance; only gently boost zh-CN non-SDH candidates
            # while keeping the API's relevance order among equal language classes.
            def candidate_rank(indexed: tuple[int, dict]) -> tuple:
                idx, item = indexed
                lang = str(item.get("language") or "").casefold()
                lang_rank = 0 if lang in {"zh-cn", "zh-hans"} and not item.get("hearingImpaired") else (1 if lang in {"zh", "zh-cn"} else 2)
                return (lang_rank, idx)
            raw_candidates = [item for _idx, item in sorted(enumerate(raw_candidates), key=candidate_rank)]

        if reject_release:
            reject_tokens = [t.strip().casefold() for t in reject_release.split(",") if t.strip()]
            filtered = []
            for item in raw_candidates:
                rel_lower = (item.get("releaseName") or item.get("name", "")).casefold()
                if any(tok in rel_lower for tok in reject_tokens):
                    attempts.append({"provider": provider_name, "source": item.get("releaseName") or item.get("name"), "status": "skipped_reject_keyword", "keyword": reject_release})
                else:
                    filtered.append(item)
            raw_candidates = filtered
        if prefer_release:
            prefer_tokens = [t.strip().casefold() for t in prefer_release.split(",") if t.strip()]

            def prefer_score(item: dict) -> int:
                rel_lower = (item.get("releaseName") or item.get("name", "")).casefold()
                id_ok, _ = subs_candidate_identity_ok(item, target)
                id_penalty = 0 if id_ok else 50
                mt_penalty = 20 if item.get("isMt") else 0
                return id_penalty + mt_penalty - sum(1 for tok in prefer_tokens if tok in rel_lower)

            raw_candidates.sort(key=prefer_score)

        if not persist:
            # DRY-RUN: NEVER call download endpoints (they consume quota). Report free search hits only.
            for item in raw_candidates[:max_candidates]:
                id_ok, id_reason = subs_candidate_identity_ok(item, target)
                ratio = subs_title_match_ratio(target["title"], item.get("releaseName") or item.get("name", "")) if ptype != "local_dir" and ptype != "local_cache" else 1.0
                attempts.append({
                    "provider": provider_name, "source": item.get("releaseName") or item.get("name"),
                    "status": "search_hit_dry_run", "language": item.get("language"),
                    "hearingImpaired": item.get("hearingImpaired", False), "isMt": bool(item.get("isMt")),
                    "titleMatchRatio": round(ratio, 2), "titleMismatch": ratio < 0.5,
                    "identityOk": id_ok, "identityReason": id_reason,
                })
            continue

        daily_budget = int(provider.get("dailyBudget", 0) or 0)
        max_downloads_this_run = int(provider.get("maxDownloadsPerRun", 1 if daily_budget > 0 else 3))
        max_downloads_this_run = max(1, min(10, max_downloads_this_run))
        provider_found = 0
        challenge_hit = False
        downloads_this_provider = 0
        for item in raw_candidates[:max_candidates]:
            id_ok, id_reason = subs_candidate_identity_ok(item, target)
            if not id_ok:
                attempts.append({"provider": provider_name, "source": item.get("releaseName") or item.get("name"), "status": "skipped_identity_mismatch", "reason": id_reason})
                continue
            if item.get("kind") not in {"file", "archive"} and downloads_this_provider >= max_downloads_this_run:
                attempts.append({"provider": provider_name, "status": "budget_guard_stop", "reason": f"max_downloads_per_run={max_downloads_this_run}"})
                break
            if item.get("kind") not in {"file", "archive"}:
                if download_budget is not None and download_budget.get("remaining") is not None:
                    lock_obj = download_budget.get("lock")
                    if lock_obj is not None:
                        with lock_obj:
                            if download_budget["remaining"] <= 0:
                                attempts.append({"provider": provider_name, "status": "global_budget_stop", "reason": "max_api_downloads reached"})
                                break
                            download_budget["remaining"] -= 1
                    elif download_budget["remaining"] <= 0:
                        attempts.append({"provider": provider_name, "status": "global_budget_stop", "reason": "max_api_downloads reached"})
                        break
                    else:
                        download_budget["remaining"] -= 1
                downloads_this_provider += 1
            try:
                blobs = subs_fetch_candidate_material(config, provider_name, provider, item, staging, target, persist=persist)
            except SubsChallengeError as exc:
                subs_trip_circuit(config, provider_name, provider, str(exc), persist=persist)
                attempts.append({"provider": provider_name, "source": item["name"], "status": "circuit_break", "reason": subs_redact_secrets(str(exc))})
                challenge_hit = True
                break
            except SubsCircuitOpenError as exc:
                attempts.append({"provider": provider_name, "source": item["name"], "status": "skipped", "reason": subs_redact_secrets(str(exc))})
                break
            except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                attempts.append({"provider": provider_name, "source": item["name"], "status": "error", "reason": str(exc)[:160]})
                continue
            for filename, blob, ext, mt_flag in blobs:
                is_mt = bool(item.get("isMt")) or mt_flag == "true"
                if is_mt and not allow_mt:
                    attempts.append({"provider": provider_name, "source": filename, "status": "skipped", "reason": "mt_disabled"})
                    continue
                prepared = subs_prepare_cue_set(filename, blob, ext, is_mt, provider_name, target, decision, settings, staging)
                if prepared["ok"]:
                    accepted.append(prepared)
                    provider_found += 1
                    attempts.append({"provider": provider_name, "source": filename, "status": "candidate_ok", "isMt": is_mt})
                else:
                    attempts.append({"provider": provider_name, "source": filename, "status": "rejected", "reason": prepared["reason"]})
            if len(accepted) >= max_candidates * 2:
                break
        if challenge_hit:
            continue
    accepted.sort(key=lambda item: (-(item["releaseScore"] - (500 if item["isMt"] else 0)), item["provider"]))
    return accepted, attempts


def subs_render_formats(best: dict, settings: dict) -> list[tuple[str, str, str]]:
    """Return list of (format_kind, language_tag, text)."""
    formats = list(settings.get("outputFormats") or ["bilingual_ass"])
    rendered: list[tuple[str, str, str]] = []
    primary_tag = subs_language_tag(settings, is_tw=bool(best.get("variant") == "zh-TW"))
    title = f"{best['name']} [MT]" if best["isMt"] else best["name"]
    play_res = (int(settings.get("playResX", 1920)), int(settings.get("playResY", 1080)))
    # Final sanitation right before rendering/writing so EVERY install path (download, cache, import) is clean.
    sanitized_cues = [
        {"start": c["start"], "end": c["end"], "text": subs_sanitize_cue_text(c["text"])}
        for c in best["cues"]
        if subs_sanitize_cue_text(c["text"])
    ]
    best_clean = dict(best, cues=sanitized_cues)
    for fmt in formats:
        if fmt == "bilingual_ass":
            cues = subs_build_bilingual_cues(best_clean["cues"], best.get("referenceCues"))
            text = subs_render_ass(cues, settings, title, play_res)
            rendered.append(("ass", primary_tag, text))
        elif fmt == "zh_srt":
            zh_only = []
            for cue in best_clean["cues"]:
                lines = [subs_strip_ass_tags(line) for line in str(cue["text"]).replace("\\N", "\n").splitlines() if subs_is_cjk_visual_line(line)]
                if lines:
                    zh_only.append({"start": cue["start"], "end": cue["end"], "text": "\n".join(lines)})
            secondary_tag = subs_language_tag(settings, secondary=True) if "bilingual_ass" in formats else primary_tag
            rendered.append(("srt", secondary_tag, subs_render_srt(zh_only)))
    # De-duplicate target language tags to avoid two files sharing the exact same filename.
    seen_targets = set()
    unique_rendered = []
    for ext, tag, text in rendered:
        if tag in seen_targets:
            continue
        seen_targets.add(tag)
        unique_rendered.append((ext, tag, text))
    return unique_rendered


def subs_install_outputs(
    config: dict, video_path: Path, target_video: Path, best: dict, settings: dict,
    *, dry_run: bool = False,
) -> tuple[list[Path], str, dict]:
    rendered = subs_render_formats(best, settings)
    primary_ext, primary_tag, _primary_text = rendered[0]
    primary_target = target_video.with_name(f"{target_video.stem}.{primary_tag}.{primary_ext}")
    manifest = subs_manifest_read(config)
    existing_manifest = manifest.get(str(video_path.resolve())) or {}
    allow_upgrade = bool(settings.get("allowUpgradeFromMt") and best and not best["isMt"])

    plans: list[tuple[Path, bytes, str]] = []
    mode = "installed"
    backup_paths: list[str] = []
    for ext, tag, text in rendered:
        dest = target_video.with_name(f"{target_video.stem}.{tag}.{ext}")
        data = text.encode("utf-8")
        if os.path.lexists(dest):
            if dest.is_symlink() or not dest.is_file():
                raise RuntimeError(f"目标字幕不是安全普通文件: {dest.name}")
            existing_digest = file_digest(dest)
            new_digest = hashlib.sha256(data).hexdigest()
            if existing_digest == new_digest:
                plans.append((dest, data, "keep"))
                continue
            can_replace = (
                dest == primary_target
                and allow_upgrade
                and existing_manifest.get("machineTranslated") is True
                and existing_manifest.get("sha256") == existing_digest
                and not best["isMt"]
            )
            if not can_replace:
                if settings.get("noClobber", True):
                    raise RuntimeError(f"目标字幕已存在且内容不同，noClobber 拒绝覆盖: {dest.name}")
                raise RuntimeError(f"目标字幕已存在，禁止覆盖非本技能机翻记录的文件: {dest.name}")
            plans.append((dest, data, "upgrade"))
            mode = "upgraded_from_mt"
        else:
            plans.append((dest, data, "create"))

    if dry_run:
        for dest, data, action in plans:
            if action == "upgrade":
                backup_paths.append(f"<dry-run-backup:{dest.name}>")
        return [dest for dest, _data, _action in plans], mode, {"rendered": len(plans)}

    target_video.parent.mkdir(parents=True, exist_ok=True)
    # Stage all files in target directory first so partial failures never leave half a multi-format set.
    staged: list[tuple[Path, Path, str, str]] = []
    try:
        for dest, data, action in plans:
            if action == "keep":
                continue
            temp = unique_partial_path(dest)
            temp.write_bytes(data)
            os.chmod(temp, 0o644)
            if file_digest(temp) != hashlib.sha256(data).hexdigest():
                raise RuntimeError("字幕临时文件校验失败")
            staged.append((temp, dest, action, hashlib.sha256(data).hexdigest()))
        for temp, dest, action, _digest in staged:
            if action == "upgrade":
                backup_dir = subs_backup_dir(config, settings)
                backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                backup = backup_dir / f"{stamp}-{dest.name}"
                shutil.copy2(dest, backup)
                if file_digest(backup) != file_digest(dest):
                    raise RuntimeError("MT 旧字幕备份校验失败，拒绝替换")
                backup_paths.append(str(backup))
                current_digest = file_digest(dest)
                if current_digest != (existing_manifest.get("sha256") or current_digest):
                    raise RuntimeError("MT 目标字幕在备份期间发生变化，拒绝替换")
                os.replace(temp, dest)
            elif action == "create":
                install_no_clobber(temp, dest)
        for temp, _dest, _action, _digest in staged:
            temp.unlink(missing_ok=True)
    finally:
        for temp, _dest, _action, _digest in staged:
            temp.unlink(missing_ok=True)

    primary_digest = hashlib.sha256(dict((d.name, data) for d, data, _a in plans)[primary_target.name]).hexdigest()
    record = {
        "videoPath": str(video_path.resolve()),
        "targetVideoPath": str(target_video.resolve()),
        "releaseTag": best.get("releaseTag") or video_path.name,
        "action": mode,
        "provider": best["provider"],
        "machineTranslated": bool(best["isMt"]),
        "sourceKind": best.get("sourceKind") or ("mt" if best["isMt"] else "official"),
        "language": "zh",
        "variant": best.get("variant"),
        "convertedFrom": best.get("convertedFrom"),
        "format": primary_ext,
        "languageTag": primary_tag,
        "sidecarName": primary_target.name,
        "cjkRatio": best["quality"]["cjkRatio"],
        "coverageRatio": best["quality"]["coverageRatio"],
        "coverageBasis": best["quality"]["coverageBasis"],
        "endDeltaSeconds": best["quality"]["endDeltaSeconds"],
        "offsetsSeconds": best["timeline"]["offsetsSeconds"],
        "appliedOffsetSeconds": best["appliedOffsetSeconds"],
        "timelineIssue": best["timeline"]["timelineIssue"],
        "referenceBasis": best["timeline"]["referenceBasis"],
        "filteredAdCues": best["filteredAdCues"],
        "sha256": primary_digest,
        "backupPaths": backup_paths,
    }
    return [dest for dest, _data, _action in plans], mode, record


def subs_read_adjacent_nfo(video_path: Path) -> dict:
    candidates = [video_path.with_suffix(".nfo"), video_path.parent / "movie.nfo"]
    for nfo_path in candidates:
        try:
            if not nfo_path.is_file() or nfo_path.is_symlink() or not contains_path(video_path.parent.resolve(), nfo_path.resolve()):
                continue
            root = ET.parse(nfo_path).getroot()
        except (OSError, ET.ParseError):
            continue
        result: dict = {}
        title = root.findtext("title")
        original = root.findtext("originaltitle")
        year_text = root.findtext("year")
        if title:
            result["title"] = title.strip()
        if original:
            result["originalTitle"] = original.strip()
        if year_text and str(year_text).strip()[:4].isdigit():
            result["year"] = int(str(year_text).strip()[:4])
        for u in root.findall("uniqueid"):
            utype = str(u.attrib.get("type", "")).casefold()
            uval = (u.text or "").strip()
            if utype == "tmdb" and uval.isdigit():
                result["tmdbId"] = int(uval)
            elif utype == "imdb" and uval.startswith("tt"):
                result["imdbId"] = uval
        legacy_id = (root.findtext("id") or "").strip()
        if legacy_id and "imdbId" not in result and legacy_id.startswith("tt"):
            result["imdbId"] = legacy_id
        if result:
            return result
    return {}


def subs_process_video(
    config: dict, video_path: Path, *, target_video: Path | None = None, media_type: str | None = None,
    season: int | None = None, episode: int | None = None, default_season: int = 1, episode_offset: int = 0,
    metadata: dict | None = None, providers_filter: list[str] | None = None, exclude: set[str] | None = None,
    allow_mt_override: bool | None = None, allow_upgrade_override: bool | None = None,
    force_subs: bool = False, dry_run: bool = False, offline: bool = False,
    prefer_release: str | None = None, reject_release: str | None = None,
    import_files: list[str] | None = None, import_urls: list[str] | None = None,
    also_files: list[str] | None = None, source_kind: str | None = None, allowed_domains: list[str] | None = None,
    download_budget: dict | None = None,
) -> dict:
    settings = subs_settings(config)
    if not dry_run:
        require_mounted_volume(video_path, "字幕处理媒体目录")
    resolved_video = video_path.resolve()
    media_type = media_type or "tv"
    episode_offset = int(episode_offset)
    season_value = season
    episode_value = episode
    if media_type == "tv":
        parsed = episode_from_name(resolved_video, default_season, episode_offset)
        if parsed:
            season_value, episode_value = parsed
        elif season_value is None or episode_value is None:
            raise RuntimeError(f"无法识别集号: {resolved_video.name}；请传 --season/--episode")
    else:
        season_value = episode_value = None

    prev_state_dir = getattr(_SUBS_TLS, "state_dir", None)
    prev_readonly = getattr(_SUBS_TLS, "readonly", False)
    prev_timeout = getattr(_SUBS_TLS, "extract_timeout", None)
    _SUBS_TLS.state_dir = str(subs_state_dir(config))
    # Subtitle probe caches are private performance caches under stateDir/subs/, never user media or task state.
    # Allowing dry-run to populate them avoids re-scanning 10 GB NAS files 3 times while keeping media/manifest/quota writes at zero.
    _SUBS_TLS.readonly = False
    _SUBS_TLS.extract_timeout = float(settings.get("probeTimeoutSeconds", 45.0))

    target_video = target_video or resolved_video
    staging = Path(tempfile.mkdtemp(prefix="media-downloader-subs-"))
    os.chmod(staging, 0o700)
    try:
        work_for_cues = Path(tempfile.mkdtemp(prefix="cues-", dir=staging))
        prior_manifest = subs_manifest_read(config).get(str(resolved_video.resolve())) or {}
        prior_is_mt = prior_manifest.get("machineTranslated") is True
        inventory = subs_inventory_cached(config, resolved_video)
        # Also fold in sidecars already sitting beside the final delivered video (if different directory from source).
        if Path(target_video).resolve().parent != resolved_video.parent and Path(target_video).is_file():
            target_inv = subs_inventory_cached(config, Path(target_video))
            known_sidecars = {item["path"] for item in inventory.get("externalSubtitleFiles", [])}
            for item in target_inv.get("externalSubtitleFiles", []):
                if item["path"] not in known_sidecars:
                    inventory["externalSubtitleFiles"].append(item)
        decision = subs_existing_decision(config, resolved_video, inventory, settings, work_for_cues, output_video=target_video)
        meta_dict = metadata or {}
        # Also read adjacent movie.nfo / episode .nfo when metadata lacks originalTitle or IDs (helpful for post-archive hooks).
        nfo_meta = subs_read_adjacent_nfo(Path(target_video)) if Path(target_video).is_file() else {}
        title_display = meta_dict.get("title") or nfo_meta.get("title") or resolved_video.stem
        title_query = meta_dict.get("originalTitle") or nfo_meta.get("originalTitle") or title_display
        year_value = meta_dict.get("year") or nfo_meta.get("year")
        ids = meta_dict.get("ids") or {}
        tmdb_id = ids.get("tmdb")
        imdb_id = ids.get("imdb")
        if not tmdb_id:
            tmdb_id = meta_dict.get("tmdbId") or nfo_meta.get("tmdbId")
        if not imdb_id:
            imdb_id = meta_dict.get("imdbId") or nfo_meta.get("imdbId")
        target = {
            "videoPath": resolved_video, "releaseTag": resolved_video.name, "title": str(title_query),
            "displayTitle": str(title_display), "year": int(year_value) if str(year_value or "").isdigit() else year_value,
            "mediaType": media_type, "season": season_value, "episode": episode_value,
            "tmdbId": tmdb_id, "imdbId": imdb_id, "features": subs_release_features(resolved_video.name),
            "decision": decision,
        }
        try:
            moviehash, video_size = subs_moviehash(resolved_video)
            target["moviehash"] = moviehash
            target["videoSize"] = video_size
        except OSError:
            target["videoSize"] = inventory.get("durationSeconds") or 0

        allow_mt = settings.get("allowMt", False) if allow_mt_override is None else bool(allow_mt_override)
        allow_upgrade = settings.get("allowUpgradeFromMt", False) if allow_upgrade_override is None else bool(allow_upgrade_override)
        eff_settings = dict(settings, allowUpgradeFromMt=allow_upgrade, allowMt=allow_mt)
        base_record = {
            "videoPath": str(resolved_video),
            "targetVideoPath": str(target_video.resolve()),
            "mediaType": media_type, "season": season_value, "episode": episode_value,
            "releaseTag": resolved_video.name,
            "ids": {k: v for k, v in (("tmdb", tmdb_id), ("imdb", imdb_id)) if v},
            "undReview": bool(decision["classified"]["und"]),
            "zhHkReview": bool(decision["classified"]["hk"]),
            "bitmapsIgnored": len(decision["classified"]["bitmaps"]),
        }

        formats_preview = list(settings.get("outputFormats") or ["bilingual_ass"])
        primary_ext_preview = "ass" if formats_preview[0] == "bilingual_ass" else "srt"
        existing_primary = Path(target_video).with_name(f"{target_video.stem}.{subs_language_tag(settings)}.{primary_ext_preview}")
        need_remote = force_subs or (allow_upgrade and prior_is_mt) or subs_needs_download(decision, settings, allow_upgrade, existing_primary.exists())
        hard_info = {"hardSubCheck": "skipped", "hardSubDetected": False}
        attempts: list[dict] = []
        candidates: list[dict] = []
        # Pre-download hard-sub OCR check (when soft subs absent and we are about to spend online quota):
        # avoids downloading redundant soft subs for videos that already have burned-in subtitles.
        if (need_remote and not (import_files or import_urls)
            and not decision["completeSimplified"] and not decision["completeTw"]
            and settings.get("ocrOnMissingSoftSubs", True)
            and settings.get("ocrMode", "auto") != "off"
            and not offline):
            hard_info = subs_hard_sub_check(config, resolved_video, decision["duration"], settings, staging, should_try=True)
            if hard_info["hardSubDetected"] and not force_subs:
                base_record.update({"action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing", "skipReason": "hard_subtitle_detected", **hard_info})
                if not dry_run:
                    subs_manifest_upsert(config, resolved_video, base_record)
                    subs_manual_upsert(config, resolved_video, None)
                return base_record
            if hard_info.get("assumeHardSub") and not force_subs:
                base_record.update({"action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing", "skipReason": "assumed_hard_sub_per_config", **hard_info})
                if not dry_run:
                    subs_manifest_upsert(config, resolved_video, base_record)
                return base_record
        also_cues: list[dict] = []
        if also_files:
            for af_path_str in also_files:
                af_path = Path(af_path_str).expanduser().resolve()
                if not af_path.is_file() or af_path.is_symlink():
                    raise RuntimeError(f"--also-file 英文参考文件不存在: {af_path_str}")
                decoded_af, _enc_af = subs_decode_bytes(af_path.read_bytes())
                _info_af, cues_af = subs_parse_text(decoded_af, af_path.suffix)
                also_cues.extend(cues_af)
            also_cues.sort(key=lambda item: item["start"])

        def allow_url(u: str) -> bool:
            if not allowed_domains:
                return True
            host = (urllib.parse.urlsplit(u).hostname or "").casefold()
            return any(host == d.casefold() or host.endswith("." + d.casefold()) for d in allowed_domains)

        has_import = bool(import_files or import_urls)
        if has_import:
            for raw_f in import_files or []:
                fpath = Path(raw_f).expanduser().resolve()
                try:
                    if fpath.is_dir() and not fpath.is_symlink():
                        for child in sorted(fpath.iterdir()):
                            if child.is_file() and child.suffix.lower() in {".srt", ".ass", ".ssa", ".vtt", ".zip", ".rar", ".7z"}:
                                blobs = subs_extract_payload(child.read_bytes(), child.suffix.lower().lstrip("."), staging)
                                for fn, blob in blobs:
                                    prep = subs_prepare_cue_set(fn, blob, Path(fn).suffix.lower().lstrip(".") or "srt", False, "import_file", target, decision, settings, staging, source_kind=source_kind, also_cues=also_cues or None)
                                    if prep["ok"]:
                                        candidates.append(prep)
                                        attempts.append({"provider": "import_file", "source": fn, "status": "candidate_ok"})
                                    else:
                                        attempts.append({"provider": "import_file", "source": fn, "status": "rejected", "reason": prep["reason"]})
                        continue
                    if not fpath.is_file() or fpath.is_symlink():
                        raise RuntimeError(f"导入字幕文件不存在或不是普通文件: {fpath.name}")
                    if fpath.stat().st_size > 200 * 1024 * 1024:
                        raise RuntimeError(f"导入文件体积超过 200MB 上限: {fpath.name}")
                    raw_bytes = fpath.read_bytes()
                    blobs = subs_extract_payload(raw_bytes, fpath.suffix.lower().lstrip("."), staging)
                    for fn, blob in blobs:
                        prep = subs_prepare_cue_set(fn, blob, Path(fn).suffix.lower().lstrip(".") or "srt", False, "import_file", target, decision, settings, staging, source_kind=source_kind, also_cues=also_cues or None)
                        if prep["ok"]:
                            candidates.append(prep)
                            attempts.append({"provider": "import_file", "source": fn, "status": "candidate_ok"})
                        else:
                            attempts.append({"provider": "import_file", "source": fn, "status": "rejected", "reason": prep["reason"]})
                except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
                    attempts.append({"provider": "import_file", "source": str(raw_f)[:120], "status": "error", "reason": str(exc)[:200]})
            for raw_u in import_urls or []:
                try:
                    validate_source(str(raw_u), allow_local=False)
                    if not allow_url(str(raw_u)):
                        attempts.append({"provider": "import_url", "source": redacted_source(str(raw_u)), "status": "rejected", "reason": "domain_not_allowed"})
                        continue
                    pseudo = {"kind": "download_url", "downloadUrl": str(raw_u), "name": "import_url", "isMt": False}
                    blobs = subs_fetch_candidate_material(config, "import_url", {"name": "import_url", "allowPrivate": False, "rateLimitSeconds": 0, "retries": 1, "auth": {"type": "none"}}, pseudo, staging, target, persist=not dry_run)
                    for fn, blob, ext, _m in blobs:
                        prep = subs_prepare_cue_set(fn, blob, ext, False, "import_url", target, decision, settings, staging)
                        if prep["ok"]:
                            candidates.append(prep)
                            attempts.append({"provider": "import_url", "source": redacted_source(str(raw_u)), "status": "candidate_ok"})
                        else:
                            attempts.append({"provider": "import_url", "source": redacted_source(str(raw_u)), "status": "rejected", "reason": prep["reason"]})
                except (RuntimeError, OSError) as exc:
                    attempts.append({"provider": "import_url", "source": redacted_source(str(raw_u)), "status": "error", "reason": str(exc)[:200]})
        elif need_remote:
            candidates, attempts = subs_collect_candidates(
                config, target, staging, providers_filter=providers_filter, exclude=exclude or set(),
                allow_mt=allow_mt, offline=offline, persist=not dry_run,
                prefer_release=prefer_release, reject_release=reject_release,
                download_budget=download_budget,
            )
            best_non_mt = next((item for item in candidates if not item["isMt"]), None)
            if best_non_mt is None and allow_mt and settings.get("ocrMode", "auto") != "off":
                hard_info = subs_hard_sub_check(config, resolved_video, decision["duration"], settings, staging, should_try=True)
                if hard_info["hardSubDetected"] and not force_subs:
                    base_record.update({"action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing", "skipReason": "hard_subtitle_detected", "hardSubCheck": hard_info["hardSubCheck"], "hardSubDetected": True})
                    if not dry_run:
                        subs_manifest_upsert(config, resolved_video, base_record)
                        subs_manual_upsert(config, resolved_video, None)
                    return base_record
                if hard_info.get("assumeHardSub") and not force_subs:
                    base_record.update({"action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing", "skipReason": "assumed_hard_sub_per_config", "hardSubCheck": hard_info["hardSubCheck"], "hardSubDetected": False})
                    if not dry_run:
                        subs_manifest_upsert(config, resolved_video, base_record)
                    return base_record

        # Prefer non-MT over MT regardless of score; only when upgrading from MT can we replace an MT record.
        chosen = None
        non_mt_candidates = [item for item in candidates if not item["isMt"]]
        if decision["completeSimplified"] and not force_subs and not (allow_upgrade and prior_is_mt):
            base_record.update({
                "action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing",
                "provider": "existing", "skipReason": "existing_complete_simplified_text_subtitle",
                "machineTranslated": False, "reason": "existing_complete_simplified_text_subtitle",
            })
            if hard_info:
                base_record.update(hard_info)
            if not dry_run:
                subs_manifest_upsert(config, resolved_video, base_record)
                subs_manual_upsert(config, resolved_video, None)
            return base_record
        if decision["completeTw"] and settings.get("acceptZhTw", True) and subs_opencc_available(settings) and not non_mt_candidates and not force_subs and not (allow_upgrade and prior_is_mt):
            base_record.update({
                "action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing",
                "provider": "existing", "skipReason": "existing_complete_zh_tw_text_subtitle",
                "machineTranslated": False, "variant": "zh-TW", "reason": "existing_complete_zh_tw_text_subtitle",
            })
            if not dry_run:
                subs_manifest_upsert(config, resolved_video, base_record)
                subs_manual_upsert(config, resolved_video, None)
            return base_record

        if has_import and candidates:
            chosen = candidates[0]
        elif non_mt_candidates:
            chosen = non_mt_candidates[0]
        elif candidates and allow_mt:
            # Avoid replacing nothing with MT if a primary file already exists and no-clobber is active.
            if existing_primary.exists() and not force_subs and not dry_run:
                chosen = None
            else:
                chosen = candidates[0]

        if chosen is not None:
            chosen["releaseTag"] = resolved_video.name
            try:
                installed, action, install_info = subs_install_outputs(
                    config, resolved_video, target_video, chosen, eff_settings, dry_run=dry_run,
                )
            except RuntimeError as exc:
                if settings.get("strict"):
                    raise
                message = subs_redact_secrets(str(exc))[:240]
                base_record.update({
                    "action": "dry_run" if dry_run else "skipped_existing", "plannedAction": "skipped_existing",
                    "conflict": message,
                    "reason": "no_clobber_conflict",
                    "skipReason": "no_clobber_conflict",
                    "attempts": attempts[:30],
                })
                if not dry_run:
                    subs_manifest_upsert(config, resolved_video, base_record)
                    subs_manual_upsert(config, resolved_video, None)
                return base_record
            else:
                base_record.update(install_info)
                base_record["action"] = "dry_run" if dry_run else action
                base_record["plannedFiles"] = [str(p) for p in installed]
                base_record["attempts"] = attempts[:30]
                if hard_info:
                    base_record.update(hard_info)
                if not dry_run:
                    subs_manifest_upsert(config, resolved_video, base_record)
                    subs_manual_upsert(config, resolved_video, None)
                return base_record

        # No accepted candidate (or skipped due to noClobber on existing non-MT).
        manual_entry = {
            "title": title_display, "season": season_value, "episode": episode_value,
            "releaseTag": resolved_video.name, "tmdbId": tmdb_id, "imdbId": imdb_id,
            "reasons": [a for a in attempts if a.get("status") in {"rejected", "circuit_break", "error", "skipped"}][-20:],
            "searchQuery": " ".join(part for part in (title_query, f"S{season_value:02d}E{episode_value:02d}" if media_type == "tv" else str(target.get("year") or ""), "字幕") if part),
            "dropInDir": str(subs_drop_in_dir(config, settings)),
        }
        reason_codes = ",".join(sorted({str(item.get("status")) for item in attempts if item.get("status") != "candidate_ok"})) or "no_provider_result"
        needs_manual = not existing_primary.exists()
        has_dry_hits = dry_run and any(item.get("status") == "search_hit_dry_run" and not item.get("titleMismatch") and item.get("identityOk", True) and not item.get("isMt") for item in attempts)
        if has_dry_hits:
            base_record["action"] = "dry_run"
            base_record["plannedAction"] = "download_candidate"
            base_record["attempts"] = attempts[:30]
            base_record.pop("manualRequiredReason", None)
            base_record.pop("manualRequired", None)
            if hard_info:
                base_record.update(hard_info)
            return base_record
        base_record["action"] = "dry_run" if dry_run else ("manual_required" if needs_manual else "skipped_existing")
        base_record["plannedAction"] = "manual_required" if needs_manual else "skipped_existing"
        base_record["attempts"] = attempts[:30]
        if needs_manual:
            base_record["manualRequiredReason"] = reason_codes
            base_record["manualRequired"] = manual_entry
            base_record["agentFallback"] = {
                "instruction": "Providers failed or returned no candidate. Agent may search the public web for matching subtitles using originalTitle + Release Tag, download a .srt/.ass/.zip to a temp folder, and import via: ./run.sh subs '<Title>' '<VideoPath>' --import-file <downloaded-file>. Import runs the same quality, encoding, and timeline checks and uses zero OpenSubtitles API quota.",
                "queryTitle": title_query,
                "displayTitle": title_display,
                "year": target.get("year"),
                "releaseTag": resolved_video.name,
                "tmdbId": tmdb_id,
                "imdbId": imdb_id,
                "keywords": [
                    f"{title_query} {target.get('year') or ''} {resolved_video.stem} 字幕".strip(),
                    f"{title_query} subtitles srt ass {Path(resolved_video.name).suffix.lstrip('.')}",
                    f"{title_query} 中文字幕 {'2160p' if '2160' in resolved_video.name else ('1080p' if '1080' in resolved_video.name else '')}".strip(),
                ],
                "preferredFormats": ["ass", "srt"],
                "avoidKeywords": ["CAM", "TS", "The.Asylum", "Asylum"],
            }
        else:
            base_record["skipReason"] = "existing_sidecar_present" if attempts else "already_satisfied"
            base_record.pop("manualRequiredReason", None)
            base_record.pop("manualRequired", None)
        if hard_info:
            base_record.update(hard_info)
        if not dry_run:
            subs_manifest_upsert(config, resolved_video, base_record)
            if base_record["action"] == "manual_required":
                subs_manual_upsert(config, resolved_video, manual_entry)
            else:
                subs_manual_upsert(config, resolved_video, None)
        return base_record
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        _SUBS_TLS.state_dir = prev_state_dir
        _SUBS_TLS.readonly = prev_readonly
        _SUBS_TLS.extract_timeout = prev_timeout


def settings_and_config(config: dict) -> dict:
    return config


def subs_selected_videos(path: Path, args) -> list[Path]:
    target = Path(path).expanduser()
    try:
        info = target.lstat()
    except FileNotFoundError as exc:
        raise RuntimeError(f"字幕目标路径不存在: {target}") from exc
    if stat.S_ISLNK(info.st_mode):
        raise RuntimeError("字幕目标不接受符号链接")
    if stat.S_ISREG(info.st_mode):
        if target.suffix.lower() not in VIDEO_EXTS:
            raise RuntimeError("字幕目标文件必须是视频文件")
        return [target]
    if stat.S_ISDIR(info.st_mode):
        return media_files(target)
    raise RuntimeError("字幕目标必须是普通视频文件或目录")


def command_subs(args) -> int:
    config = load_config()
    # Support both `subs sweep --root DIR` and `subs --sweep DIR` forms.
    if args.title == "sweep" and not args.sweep:
        args.sweep = getattr(args, "root", None) or args.source or ""
        args.title = None
    if (args.sweep == "" or args.sweep is None) and getattr(args, "root", None):
        args.sweep = args.root
    providers_filter = [part.strip() for part in args.sub_providers.split(",") if part.strip()] if args.sub_providers else None
    exclude = {part.strip() for part in args.sub_exclude.split(",") if part.strip()} if args.sub_exclude else set()
    dry_run = bool(args.dry_run)
    offline = bool(args.offline or os.environ.get("MEDIA_DOWNLOADER_OFFLINE") == "1")
    metadata = metadata_from_file(args.metadata) if getattr(args, "metadata", None) else {}
    if getattr(args, "year", None) is not None:
        metadata["year"] = args.year
    if args.sweep:
        root_value = args.sweep
        if not root_value and args.target:
            raw_target = config.get("targets", {}).get(args.target)
            configured_target = raw_target.get("path") if isinstance(raw_target, dict) else raw_target
            if not configured_target:
                raise RuntimeError(f"target 预设 {args.target} 不存在或未配置路径")
            root_value = configured_target
        elif not root_value:
            raise RuntimeError("--sweep 需要目录路径，或搭配 --target 指定预设")
        root = Path(str(root_value)).expanduser()
        require_mounted_volume(root, "字幕巡检目录")
        videos = subs_selected_videos(root, args)
        title = args.title or root.stem
    else:
        if not args.source:
            raise RuntimeError("subs 需要媒体路径，或使用 --sweep <目录>")
        source_path = Path(args.source).expanduser()
        if args.target and not source_path.exists():
            raw_target = config.get("targets", {}).get(args.target)
            configured_target = raw_target.get("path") if isinstance(raw_target, dict) else raw_target
            if configured_target:
                show_dir = resolve_path(configured_target) / sanitize_component(metadata.get("title") or args.title)
                season_dir = show_dir / f"Season {args.season:02d}" if args.season is not None else show_dir
                if season_dir.is_dir():
                    source_path = season_dir
        root = source_path
        if root.is_dir():
            require_mounted_volume(root, "字幕目录")
        videos = subs_selected_videos(root, args)
        title = args.title

    concurrency = max(1, min(4, int(getattr(args, "concurrency", 1) or 1)))
    max_api_downloads = getattr(args, "max_api_downloads", None)
    budget_lock = threading.Lock()
    shared_download_budget = ({"remaining": int(max_api_downloads), "lock": budget_lock} if max_api_downloads is not None and int(max_api_downloads) > 0 else None)

    # Reuse one downloaded season pack from cache: prefetch episodes in parallel only after cache pass if needed.
    def process_one(video: Path) -> dict:
        return subs_process_video(
            config, video, media_type=args.media_type, default_season=args.season if args.season is not None else 1,
            episode_offset=args.episode_offset, metadata=metadata,
            providers_filter=providers_filter, exclude=exclude,
            allow_mt_override=True if args.allow_mt else None,
            allow_upgrade_override=True if args.allow_upgrade_from_mt else None,
            force_subs=bool(args.force_subs), dry_run=dry_run, offline=offline,
            prefer_release=getattr(args, "prefer_release", None), reject_release=getattr(args, "reject_release", None),
            import_files=getattr(args, "import_files", None), import_urls=getattr(args, "import_urls", None),
            also_files=getattr(args, "also_files", None), source_kind=getattr(args, "source_kind", None),
            allowed_domains=[d.strip() for d in (getattr(args, "allow_domain", None) or "").split(",") if d.strip()] or None,
            download_budget=shared_download_budget,
        )

    if concurrency > 1 and len(videos) > 1 and not dry_run:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
            results = list(executor.map(process_one, videos))
    else:
        results = [process_one(video) for video in videos]
    payload = {
        "version": VERSION,
        "dryRun": dry_run,
        "mode": "sweep" if args.sweep else "subs",
        "title": title,
        "count": len(results),
        "manualRequired": sum(1 for item in results if item.get("action") == "manual_required"),
        "results": results,
    }
    if getattr(args, "report", False):
        by_action: dict[str, int] = {}
        by_provider: dict[str, int] = {}
        mt_installed = 0
        missing_list = []
        for item in results:
            act = str(item.get("action") or "unknown")
            by_action[act] = by_action.get(act, 0) + 1
            prov = str(item.get("provider") or "none")
            by_provider[prov] = by_provider.get(prov, 0) + 1
            if item.get("action") == "installed" and item.get("machineTranslated"):
                mt_installed += 1
            if item.get("action") == "manual_required":
                missing_list.append({
                    "path": item.get("videoPath"), "releaseTag": item.get("releaseTag"),
                    "reason": item.get("manualRequiredReason"),
                })
        installed_total = sum(1 for item in results if item.get("action") in {"installed", "upgraded_from_mt"})
        payload["report"] = {
            "scanned": len(results), "byAction": by_action, "byProvider": by_provider,
            "mtShareOfInstalled": round(mt_installed / installed_total, 4) if installed_total else 0.0,
            "sourceHitRate": {prov: round(cnt / len(results), 4) for prov, cnt in by_provider.items() if prov not in {"none", "existing"}} if results else {},
            "missingCount": len(missing_list), "missingList": missing_list,
            "summaryText": (
                f"字幕巡检 {len(results)} 部：跳过已有 {by_action.get('skipped_existing', 0)}，"
                f"新装/升级 {by_action.get('installed', 0) + by_action.get('upgraded_from_mt', 0)}，"
                f"待补 {len(missing_list)} 部（机翻占比 {round(mt_installed / installed_total * 100, 1) if installed_total else 0}%）"
            ),
        }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def subs_pipeline_hook(ctx: dict, plans: list[dict], args, *, delivered: bool = False, archived_list: list[str] | None = None) -> None:
    settings = subs_settings(ctx["config"])
    explicit_flag = bool(getattr(args, "sub_auto", False))
    auto_enabled = bool(settings.get("autoAfterProcess", False) and settings.get("enabled", False))
    requested = explicit_flag or auto_enabled
    if not requested:
        return
    providers_filter = [part.strip() for part in (getattr(args, "subs_providers", None) or "").split(",") if part.strip()] or None
    exclude = {part.strip() for part in (getattr(args, "subs_exclude", None) or "").split(",") if part.strip()}
    summary = []
    strict = bool(settings.get("strict", False))
    # Strategy: movies auto-search online by default; TV only uses local sources automatically
    # unless --sub-auto was explicitly requested for this run (on-demand) or autoTvOnline is enabled.
    online_allowed = explicit_flag or (
        bool(settings.get("autoMovieOnline", True)) if ctx["mediaType"] == "movie" else bool(settings.get("autoTvOnline", False))
    )
    for plan in plans:
        output = plan.get("output")
        if not output:
            continue
        target_video_path = Path(output)
        if delivered and archived_list is not None:
            rel_out = Path(plan["relative"])
            for archived_item in archived_list:
                candidate_p = Path(archived_item)
                if candidate_p.suffix.lower() in VIDEO_EXTS and (candidate_p.name == rel_out.name or str(candidate_p).endswith(str(rel_out))):
                    target_video_path = candidate_p
                    break
        if not online_allowed and not providers_filter:
            pass
        try:
            result = subs_process_video(
                ctx["config"], Path(plan["source"]), target_video=target_video_path,
                media_type=ctx["mediaType"], season=plan.get("season"), episode=plan.get("episode"),
                metadata=ctx.get("metadata") or {},
                providers_filter=providers_filter, exclude=exclude,
                allow_mt_override=True if getattr(args, "subs_allow_mt", False) else None,
                allow_upgrade_override=True if getattr(args, "subs_allow_upgrade_from_mt", False) else None,
                dry_run=bool(getattr(args, "subs_dry_run", False)),
                offline=bool(args.offline or os.environ.get("MEDIA_DOWNLOADER_OFFLINE") == "1") or not online_allowed,
            )
            summary.append({
                "source": Path(plan["source"]).name,
                "action": result.get("action"),
                "provider": result.get("provider"),
                "reason": result.get("reason") or result.get("skipReason") or result.get("manualRequiredReason") or result.get("conflict") or "completed",
                "targetVideo": str(target_video_path),
                "mode": "online" if online_allowed else "local_only",
            })
            detail_reason = result.get("reason") or result.get("skipReason") or result.get("manualRequiredReason") or result.get("conflict") or ""
            provider_label = result.get("provider") or ""
            log_tail = f"{provider_label} {detail_reason}".strip() or str(result.get("action") or "done")
            log(ctx, f"字幕处理[{'联网' if online_allowed else '仅本地缓存'}]: {target_video_path.name} -> {result.get('action')} ({log_tail})")
        except Exception as exc:
            if strict:
                raise
            message = subs_redact_secrets(str(exc))[:200]
            summary.append({"source": Path(plan["source"]).name, "action": "manual_required", "error": message})
            log(ctx, f"字幕补全未完成（不阻塞视频交付）: {Path(plan['source']).name} - {message}")
    ctx["subsStatus"] = summary
    status_update(ctx["id"], subsStatus=summary)


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            if STOP_REQUESTED:
                raise InterruptedError("任务已停止")
            digest.update(chunk)
    return digest.hexdigest()


def existing_matches(source: Path, target: Path, minimum_duration: float) -> bool:
    if target.is_symlink() or not target.is_file() or source.stat().st_size != target.stat().st_size:
        return False
    if source.suffix.lower() in VIDEO_EXTS:
        try:
            validate_video(target, minimum_duration)
        except RuntimeError:
            return False
    return file_digest(source) == file_digest(target)


def atomic_copy(source: Path, target: Path, minimum_duration: float) -> None:
    if target.parent.is_symlink() or not target.parent.is_dir():
        raise RuntimeError(f"归档目录不可用: {target.parent}")
    descriptor, temp_name = tempfile.mkstemp(prefix=".media-copy-", suffix=".partial", dir=target.parent)
    temp = Path(temp_name)
    try:
        with open(source, "rb") as src, os.fdopen(descriptor, "wb") as dst:
            while True:
                if STOP_REQUESTED:
                    raise InterruptedError("任务已停止")
                chunk = src.read(8 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(source, temp)
        if source.stat().st_size != temp.stat().st_size:
            raise RuntimeError(f"复制大小不一致: {source.name}")
        if source.suffix.lower() in VIDEO_EXTS:
            validate_video(temp, minimum_duration)
        if file_digest(source) != file_digest(temp):
            raise RuntimeError(f"复制哈希不一致: {source.name}")
        try:
            os.link(temp, target)
        except FileExistsError:
            if not existing_matches(temp, target, minimum_duration):
                raise RuntimeError(f"目标已被其他任务写入且内容不同，拒绝覆盖: {target}")
        except OSError as exc:
            if exc.errno not in {errno.EPERM, errno.EOPNOTSUPP, errno.ENOTSUP}:
                raise
            # ponytail: some NAS filesystems lack hard links; exclusive creation keeps no-clobber safety.
            created_identity = None
            try:
                with open(temp, "rb") as src, open(target, "xb") as dst:
                    created = os.fstat(dst.fileno())
                    created_identity = (created.st_dev, created.st_ino)
                    while chunk := src.read(8 * 1024 * 1024):
                        if STOP_REQUESTED:
                            raise InterruptedError("任务已停止")
                        dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
                if temp.stat().st_size != target.stat().st_size or file_digest(temp) != file_digest(target):
                    raise RuntimeError(f"复制哈希不一致: {source.name}")
                shutil.copystat(temp, target)
            except FileExistsError:
                if not existing_matches(temp, target, minimum_duration):
                    raise RuntimeError(f"目标已被其他任务写入且内容不同，拒绝覆盖: {target}")
            except Exception:
                with contextlib.suppress(FileNotFoundError):
                    current = target.lstat()
                    if created_identity == (current.st_dev, current.st_ino):
                        target.unlink()
                raise
    finally:
        temp.unlink(missing_ok=True)


def atomic_replace_nfo(source: Path, target: Path) -> None:
    if target.is_symlink() or not target.is_file():
        raise RuntimeError(f"NFO 目标不安全: {target}")
    identity = directory_identity(target)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".partial", dir=target.parent)
    temp = Path(temp_name)
    try:
        with open(source, "rb") as src, os.fdopen(descriptor, "wb") as dst:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        shutil.copystat(source, temp)
        if file_digest(source) != file_digest(temp):
            raise RuntimeError(f"NFO 复制哈希不一致: {target}")
        if directory_identity(target) != identity:
            raise RuntimeError(f"NFO 在更新期间发生变化: {target}")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def archive_existing_action(ctx: dict, source: Path, target: Path, relative: Path, minimum: float) -> str:
    if target.is_symlink():
        raise RuntimeError(f"目标是符号链接，拒绝归档: {target}")
    if not target.exists():
        return "copy"
    if existing_matches(source, target, minimum):
        return "keep"
    if source.suffix.lower() == ".nfo" and ctx["args"].update_nfo:
        return "replace"
    # --merge 的 TV 增量归档保留已有图片边车（单集剧照、季海报等）和剧根级 tvshow.nfo；
    # 媒体、字幕、单集 NFO 的拒绝覆盖保护不变。
    if ctx["args"].merge and ctx["mediaType"] == "tv" and (
        relative.suffix.lower() in IMAGE_EXTS
        or (len(relative.parts) == 1 and relative.name.casefold() == "tvshow.nfo")
    ):
        return "skip"
    raise RuntimeError(f"目标已存在且内容不同，拒绝覆盖: {target}")


def reject_existing_episode_alias(ctx: dict, target: Path, relative: Path) -> None:
    if ctx["mediaType"] != "tv" or relative.suffix.lower() not in VIDEO_EXTS or not target.parent.is_dir():
        return
    marker = re.search(r"(?i)S\d{2}E\d{2,3}", relative.name)
    if not marker:
        return
    for existing in target.parent.iterdir():
        existing_marker = re.search(r"(?i)S\d{2}E\d{2,3}", existing.name)
        if (
            existing != target
            and existing.is_file()
            and not existing.is_symlink()
            and existing.suffix.lower() in VIDEO_EXTS
            and existing_marker
            and existing_marker.group().casefold() == marker.group().casefold()
        ):
            raise RuntimeError(f"同一季集已存在，拒绝创建重复文件: {existing}")


def archive(ctx: dict, phase: str = "archiving", action: str = "归档") -> list[str]:
    minimum = float(ctx["config"].get("minMediaDurationSeconds", 120))
    output_root = ctx["outputRoot"].resolve()
    files = sorted(
        path for path in output_root.rglob("*")
        if is_safe_file(output_root, path)
        and path.suffix.lower() in ARCHIVE_EXTS
        and not any(part.startswith(".") for part in path.relative_to(output_root).parts)
    )
    if not files:
        raise RuntimeError("没有可归档文件")
    if not any(path.suffix.lower() in VIDEO_EXTS for path in files):
        raise RuntimeError("没有可归档的视频文件，拒绝仅归档边车文件")
    prepared = []
    for source in files:
        relative = source.relative_to(output_root)
        target = ctx["targetShow"] / relative
        if not target.resolve(strict=False).is_relative_to(ctx["targetRoot"]):
            raise RuntimeError("归档目标逃逸")
        reject_existing_episode_alias(ctx, target, relative)
        prepared.append((source, relative, target, archive_existing_action(ctx, source, target, relative, minimum)))
    archived = []
    for source, relative, target, prepared_action in prepared:
        if STOP_REQUESTED:
            raise InterruptedError("任务已停止")
        ensure_target_parent(ctx, target.parent)
        current_action = archive_existing_action(ctx, source, target, relative, minimum)
        if current_action == "replace":
            log(ctx, f"更新 NFO: {relative}")
            atomic_replace_nfo(source, target)
        elif current_action == "skip":
            log(ctx, f"合并跳过已有共享文件: {relative}")
        elif current_action == "copy":
            log(ctx, f"{action}: {relative}")
            copied = True
            try:
                atomic_copy(source, target, minimum)
            except RuntimeError:
                race_action = archive_existing_action(ctx, source, target, relative, minimum)
                if race_action not in {"keep", "skip"}:
                    raise
                copied = False
                log(ctx, f"并发合并保留已有共享文件: {relative}" if race_action == "skip" else f"其他任务已写入相同文件: {relative}")
            if copied and (not target.is_file() or source.stat().st_size != target.stat().st_size):
                raise RuntimeError(f"{action}校验失败: {target}")
        elif prepared_action == "copy" and current_action == "keep":
            log(ctx, f"其他任务已写入相同文件: {relative}")
        else:
            assert current_action == "keep"
        archived.append(str(target))
        status_update(ctx["id"], phase=phase, currentFile=str(relative), archivedFiles=archived)
    require_target_root(ctx["targetRoot"])
    if directory_identity(ctx["targetRoot"]) != ctx["targetIdentity"]:
        raise RuntimeError(f"目标目录在任务期间发生变化: {ctx['targetRoot']}")
    return archived


def pipeline(args) -> int:
    config = load_config()
    if args.sub_langs is not None and not args.write_subs:
        raise RuntimeError("--sub-langs 必须与 --write-subs 一起使用")
    if args.no_deliver:
        args.no_archive = True
    if args.copy_original is None:
        args.copy_original = config.get("defaultModes", {}).get(args.media_type, "transcode") == "organize"
    if not 0 <= args.track_review_seconds <= 300:
        raise RuntimeError("--track-review-seconds 必须在 0-300 秒之间")
    if args.audio_tracks is not None:
        parse_track_indices(args.audio_tracks, "--audio-tracks")
    if args.burn_subtitle is not None and args.burn_subtitle < 0:
        raise RuntimeError("--burn-subtitle 必须是非负零基序号")
    if args.burn_subtitle_lang is not None:
        subtitle_language_selector_identity(args.burn_subtitle_lang)
    if args.burn_sidecar is not None:
        validate_sidecar_suffix(args.burn_sidecar)
    if sum(value is not None for value in (args.burn_subtitle, args.burn_subtitle_lang, args.burn_sidecar)) > 1:
        raise RuntimeError("--burn-subtitle/--burn-subtitle-lang/--burn-sidecar 互斥")
    validate_subtitle_style(args)
    style_requested = any(getattr(args, name, None) is not None for name in ("sub_font", "sub_size", "sub_margin_v"))
    if style_requested and not (args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None or args.track_review_seconds):
        raise RuntimeError("--sub-font/--sub-size/--sub-margin-v 需要本次任务选择硬烧字幕")
    if args.copy_original and (args.audio_tracks is not None or args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None or args.track_review_seconds):
        raise RuntimeError("--audio-tracks/--burn-subtitle/--burn-subtitle-lang/--burn-sidecar/--track-review-seconds 只适用于转码模式")
    source, requested_downloader = resolve_source(args)
    ctx = build_context(config, args, source)
    burn_requested = args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None
    if burn_requested:
        selected_ffmpeg = ffmpeg_binary(require_subtitles=True)
    elif args.track_review_seconds:
        try:
            selected_ffmpeg = ffmpeg_binary(require_subtitles=True)
        except RuntimeError:
            # A review window must not make an ordinary transcode fail when the user may choose no burn.
            selected_ffmpeg = ffmpeg_binary()
    else:
        selected_ffmpeg = ffmpeg_binary()
    ctx["ffmpegPath"] = selected_ffmpeg
    if args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None:
        if str(ctx["profile"].get("videoCodec", "libx264")) == "copy":
            raise RuntimeError("硬烧字幕不能与 videoCodec=copy 一起使用")
    downloader = classify_downloader(source, requested_downloader)
    if args.playlist and args.media_type != "tv":
        raise RuntimeError("--playlist 必须使用 --type tv，才能按播放顺序映射季集")
    if (args.format or args.cookies or args.write_subs or args.sub_langs is not None) and downloader != "yt-dlp":
        raise RuntimeError("--format/--cookies/--write-subs/--sub-langs 只适用于 yt-dlp 网页来源")
    selected_subtitles = None
    if downloader == "yt-dlp":
        validate_ytdlp_format(args.format)
        ytdlp_auth_args(args.cookies)
        selected_subtitles = subtitle_languages(config, args)
    plan = {
        "version": VERSION, "configSchemaVersion": CONFIG_SCHEMA_VERSION,
        "taskId": ctx["id"], "title": ctx["canonical"], "mediaType": ctx["mediaType"],
        "requestedTitle": args.title,
        "profile": ctx["profileName"], "target": ctx["targetName"],
        "naming": ctx["namingName"],
        "mode": "organize" if args.copy_original else "transcode",
        "archive": not args.no_archive,
        "merge": args.merge,
        "playlist": args.playlist,
        "format": args.format or "best available",
        "subs": bool(args.write_subs),
        "subtitleLanguages": selected_subtitles,
        "burnSubtitleOrdinal": args.burn_subtitle,
        "burnSubtitleLanguage": args.burn_subtitle_lang,
        "burnSidecarSuffix": args.burn_sidecar,
        "subtitleFont": args.sub_font,
        "subtitleFontSize": args.sub_size,
        "subtitleMarginV": args.sub_margin_v,
        "allowMissingArtwork": bool(args.allow_missing_artwork),
        "audioTrackOrdinals": parse_track_indices(args.audio_tracks, "--audio-tracks") if args.audio_tracks is not None else None,
        "trackReviewSeconds": args.track_review_seconds,
        "authenticated": bool(args.cookies),
        "downloadRetries": int(config.get("downloadRetries", 3)),
        "downloader": downloader,
        "targetPath": str(ctx["targetShow"]), "source": redacted_source(source),
    }
    if args.dry_run:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    source_fingerprint_value = source_fingerprint(ctx, source)
    with task_lock(ctx):
        ensure_work(ctx, source)
        previous_state = status_read().get(ctx["id"], {})
        previous_decision = resumable_track_decision(
            previous_state, source_fingerprint_value,
            reset_work=args.reset_work, audio_tracks=args.audio_tracks,
            burn_subtitle=args.burn_subtitle, burn_subtitle_lang=args.burn_subtitle_lang,
            burn_sidecar=args.burn_sidecar,
            review_seconds=args.track_review_seconds,
        )
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)
        status_update(
            ctx["id"], **plan, phase="starting", pid=os.getpid(), childPid=None, childExecutable=None,
            currentOperation="starting", currentFile="", startedAt=now(), finishedAt=None,
            lastError="", archivedFiles=[], logPath=str(ctx["logPath"]), workPath=str(ctx["workRoot"]),
            sourceFingerprint=source_fingerprint_value,
            trackDecision=previous_decision,
            trackDecisionConsumed=bool(previous_decision and previous_state.get("trackDecisionConsumed")),
            subtitleSidecars=[], audioTrackMode="all",
            trackInventories=[], trackReviewDeadlineEpoch=None, trackReviewDeadlineAt=None,
            trackReviewCompletedAt=None, ffmpegPath=selected_ffmpeg,
            profileVideoCodec=str(ctx["profile"].get("videoCodec", "libx264")),
        )
        try:
            sources = acquire(ctx, source, requested_downloader)
            ensure_required_artwork(ctx, source)
            plans = planned_outputs(ctx, sources)
            inventories = track_inventories_for_plans(plans)
            status_update(ctx["id"], phase="track-inventory", currentOperation="track-inventory", trackInventories=inventories)
            log_track_inventories(ctx, inventories)

            prior_state = status_read().get(ctx["id"], {})
            saved_decision = prior_state.get("trackDecision") or {}
            if saved_decision and saved_decision.get("fingerprint") == source_fingerprint_value:
                if saved_decision.get("audioOrdinals") is not None:
                    args.audio_tracks = ",".join(str(value) for value in saved_decision["audioOrdinals"])
                if saved_decision.get("burnSubtitleOrdinal") is not None:
                    args.burn_subtitle = int(saved_decision["burnSubtitleOrdinal"])
                if saved_decision.get("burnSubtitleLanguage") is not None:
                    args.burn_subtitle_lang = str(saved_decision["burnSubtitleLanguage"])
                if saved_decision.get("burnSidecarSuffix") is not None:
                    args.burn_sidecar = str(saved_decision["burnSidecarSuffix"])
                for argument, key in (("sub_font", "subFont"), ("sub_size", "subSize"), ("sub_margin_v", "subMarginV")):
                    if saved_decision.get(key) is not None:
                        setattr(args, argument, saved_decision[key])
                log(ctx, "恢复已提交的轨道选择")
            elif args.track_review_seconds and args.audio_tracks is None and args.burn_subtitle is None and args.burn_subtitle_lang is None and args.burn_sidecar is None:
                if has_actionable_track_choices(inventories):
                    decision = wait_for_track_review(ctx, inventories, args.track_review_seconds)
                    if decision:
                        if decision.get("audioOrdinals") is not None:
                            args.audio_tracks = ",".join(str(value) for value in decision["audioOrdinals"])
                        if decision.get("burnSubtitleOrdinal") is not None:
                            args.burn_subtitle = int(decision["burnSubtitleOrdinal"])
                        if decision.get("burnSubtitleLanguage") is not None:
                            args.burn_subtitle_lang = str(decision["burnSubtitleLanguage"])
                        if decision.get("burnSidecarSuffix") is not None:
                            args.burn_sidecar = str(decision["burnSidecarSuffix"])
                        for argument, key in (("sub_font", "subFont"), ("sub_size", "subSize"), ("sub_margin_v", "subMarginV")):
                            if decision.get(key) is not None:
                                setattr(args, argument, decision[key])
                        log(ctx, "已接受轨道 review 选择")
                    else:
                        log(ctx, "轨道 review 超时；按默认全音轨、保留全部外挂字幕继续")
                else:
                    log(ctx, "没有需要选择的多音轨或字幕轨，跳过轨道 review")
            if style_requested and not (args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None):
                log(ctx, "本次没有选择硬烧字幕；--sub-font/--sub-size/--sub-margin-v 样式选项未应用")
            selected_ffmpeg = ffmpeg_for_track_selection(ctx)
            ctx["ffmpegPath"] = selected_ffmpeg
            status_update(ctx["id"], ffmpegPath=selected_ffmpeg)
            if args.burn_subtitle is not None or args.burn_subtitle_lang is not None or args.burn_sidecar is not None:
                default_ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
                if os.environ.get("MEDIA_DOWNLOADER_FFMPEG"):
                    log(ctx, f"硬烧字幕使用显式指定的 FFmpeg: {selected_ffmpeg}")
                elif selected_ffmpeg != default_ffmpeg:
                    log(ctx, f"硬烧字幕自动选择带 subtitles/libass 的 FFmpeg: {selected_ffmpeg}（默认 FFmpeg 不含该滤镜）")
            validate_track_options(ctx, plans)
            selected_audio = ctx.get("audioTrackSelection")
            status_update(
                ctx["id"], burnSubtitleOrdinal=args.burn_subtitle, burnSubtitleLanguage=args.burn_subtitle_lang,
                burnSubtitleOrdinals={key: value["ordinal"] for key, value in ctx.get("embeddedSubtitleSelections", {}).items()},
                burnSidecarSuffix=args.burn_sidecar,
                audioTrackOrdinals=selected_audio,
                audioTrackMode="unchanged" if args.copy_original else ("selected" if selected_audio is not None else "all"),
            )
            (organize if args.copy_original else transcode)(ctx, plans)
            status_update(ctx["id"], phase="metadata", currentOperation="metadata", currentFile="")
            write_nfo(ctx, plans)
            write_artwork(ctx, plans)
            missing = missing_episode_report(ctx, plans)
            if missing:
                gaps = ", ".join(f"{season} 缺 {','.join(f'E{episode:02d}' for episode in episodes)}" for season, episodes in missing.items())
                log(ctx, f"缺集提醒: {gaps}")
                print(f"缺集提醒: {gaps}", file=sys.stderr)
            if args.no_archive:
                if ctx["downloadRoot"] is not None:
                    status_update(ctx["id"], phase="delivering", currentOperation="delivering")
                    archived = archive(ctx, phase="delivering", action="转移到下载目录")
                else:
                    archived = [str(path) for path in sorted(ctx["outputRoot"].rglob("*")) if path.is_file()]
            else:
                status_update(ctx["id"], phase="archiving", currentOperation="archiving")
                archived = archive(ctx)
            # Subtitle hook runs AFTER video archive/delivery so media lands first; subtitles are placed beside the final delivered video.
            if bool(getattr(args, "sub_auto", False)) or subs_settings(config).get("autoAfterProcess", False):
                subs_pipeline_hook(ctx, plans, args, delivered=True, archived_list=archived)
            status_update(
                ctx["id"],
                subtitleSidecars=[path for path in archived if Path(path).suffix.lower() in SUBTITLE_EXTS],
            )
            # no-archive 配了 downloadDir 时成品已移走，工作区（含下载缓存）也可安全清理
            if not args.keep_work and (not args.no_archive or ctx["downloadRoot"] is not None):
                remove_owned_work(ctx)
            status_update(ctx["id"], phase="done", currentOperation="done", currentFile="", pid=None, childPid=None, archivedFiles=archived, finishedAt=now())
            log(ctx, f"完成: {ctx['canonical']}")
            return 0
        except InterruptedError as exc:
            status_update(ctx["id"], phase="stopped", currentOperation="stopped", lastError=str(exc), pid=None, childPid=None, childExecutable=None, finishedAt=now())
            log(ctx, str(exc))
            return 130
        except Exception as exc:
            status_update(ctx["id"], phase="failed", currentOperation="failed", lastError=str(exc), pid=None, childPid=None, childExecutable=None, finishedAt=now())
            log(ctx, f"失败: {exc}")
            raise


def command_profiles(_args) -> int:
    config = load_config()
    print(json.dumps({"defaultModes": config.get("defaultModes", {"tv": "transcode", "movie": "transcode"}), "defaultProfiles": config.get("defaultProfiles", {}), "defaultNaming": config.get("defaultNaming", "plex"), "downloadDir": str(configured_download_root(config) or ""), "profiles": config.get("profiles", {}), "targets": config.get("targets", {}), "namingPresets": config.get("namingPresets", {})}, ensure_ascii=False, indent=2))
    return 0


def command_check(args) -> int:
    states = status_read()
    if args.title:
        title = args.title.casefold()
        states = {
            key: value for key, value in states.items()
            if any(title in str(value.get(name, "")).casefold() for name in ("title", "requestedTitle"))
        }
    for state in states.values():
        if state.get("phase") in {"done", "failed", "stopped"}:
            continue
        # 非终结 phase 却没有任何存活进程：任务是被 kill/崩溃留下的，标记 stale 让调用方停止等待。
        process_title = str(state.get("requestedTitle") or state.get("title", ""))
        pid, child_pid = state.get("pid"), state.get("childPid")
        parent_running = isinstance(pid, int) and process_matches(pid, process_title)
        child_running = isinstance(child_pid, int) and bool(state.get("workPath")) and owned_child_matches(
            child_pid, str(state["workPath"]), state.get("childExecutable")
        )
        if not parent_running and not child_running:
            state["stale"] = True
        elif not parent_running:
            state["orphaned"] = True
    print(json.dumps(states, ensure_ascii=False, indent=2))
    return 0 if states else 1


def process_matches(pid: int, title: str) -> bool:
    result = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True)
    return result.returncode == 0 and "media-downloader.py" in result.stdout and title in result.stdout


def owned_child_matches(pid: int, work_path: str, expected_executable: str | None = None) -> bool:
    if not work_path:
        return False
    result = subprocess.run(["ps", "-p", str(pid), "-o", "pgid=,command="], capture_output=True, text=True)
    if result.returncode != 0 or not result.stdout.strip():
        return False
    fields = result.stdout.strip().split(maxsplit=1)
    if len(fields) != 2 or not fields[0].isdigit():
        return False
    command = fields[1]
    def token_position(value: str, *, allow_descendant: bool = False) -> int | None:
        for candidate in (value, f"'{value}'", f'"{value}"'):
            start = command.find(candidate)
            while start >= 0:
                end = start + len(candidate)
                before_ok = start == 0 or command[start - 1].isspace() or command[start - 1] in "'\""
                after_ok = end == len(command) or command[end].isspace() or command[end] in "'\""
                if allow_descendant and end < len(command) and command[end] == os.sep:
                    after_ok = True
                if before_ok and after_ok:
                    return start
                start = command.find(candidate, end)
        return None

    path = os.path.normpath(work_path)
    work_position = token_position(path, allow_descendant=True)
    if work_position is None:
        return False
    if expected_executable and os.path.isabs(expected_executable):
        executable = os.path.normpath(expected_executable)
        executable_position = token_position(executable)
        if executable_position is None or executable_position > work_position:
            return False
    else:
        executables = {os.path.basename(token) for token in command.split()[:3]}
        if not executables & {"aria2c", "ffmpeg", "yt-dlp"}:
            return False
    return int(fields[0]) == pid


def signal_owned_child(pid: int, work_path: str, sig: signal.Signals, *, verified: bool = False) -> bool:
    if not (verified or owned_child_matches(pid, work_path)) or not process_group_running(pid):
        return False
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        return False
    except PermissionError:
        if process_group_running(pid):
            raise
        return False
    return True


def command_stop(args) -> int:
    config = load_config()
    base_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_BASE_DIR") or config.get("baseDir") or (SKILL_DIR / "work"))
    matches = []
    for identifier, state in status_read().items():
        names = {str(state.get("title", "")).casefold(), str(state.get("requestedTitle", "")).casefold()}
        if args.title.casefold() in names and state.get("phase") not in {"done", "failed", "stopped"}:
            matches.append((identifier, state))
    if not matches:
        print("未找到运行中的任务")
        return 1
    for identifier, state in matches:
        pid = state.get("pid")
        child_pid = state.get("childPid")
        process_title = str(state.get("requestedTitle") or state.get("title", ""))
        work_path = str(state.get("workPath") or (base_root / ".media-downloader-work" / identifier))
        child_group = child_pid if isinstance(child_pid, int) and owned_child_matches(
            child_pid, work_path, state.get("childExecutable")
        ) else None
        if isinstance(pid, int) and process_matches(pid, process_title):
            try:
                os.kill(pid, signal.SIGTERM)
                print(f"已发送停止信号: {state.get('title')} pid={pid}")
            except ProcessLookupError:
                pass
            grace = time.monotonic() + 2
            while time.monotonic() < grace and process_matches(pid, process_title):
                time.sleep(0.1)
        if child_group is not None:
            signal_owned_child(child_group, work_path, signal.SIGTERM, verified=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            parent_running = isinstance(pid, int) and process_matches(pid, process_title)
            child_running = child_group is not None and process_group_running(child_group)
            if not parent_running and not child_running:
                break
            time.sleep(0.1)
        if child_group is not None:
            signal_owned_child(child_group, work_path, signal.SIGKILL, verified=True)
        if isinstance(pid, int) and process_matches(pid, process_title):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        final_deadline = time.monotonic() + 2
        while time.monotonic() < final_deadline:
            parent_running = isinstance(pid, int) and process_matches(pid, process_title)
            child_running = child_group is not None and process_group_running(child_group)
            if not parent_running and not child_running:
                break
            time.sleep(0.1)
        if (isinstance(pid, int) and process_matches(pid, process_title)) or (child_group is not None and process_group_running(child_group)):
            raise RuntimeError(f"停止任务失败，进程仍在运行: {state.get('title')}")
        status_update(identifier, phase="stopped", currentOperation="stopped", lastError="任务已停止", pid=None, childPid=None, childExecutable=None, finishedAt=now())
    return 0


def _probe_version(command: list[str]) -> tuple[str | None, str | None]:
    """Return successful version output; do not echo failure diagnostics."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, "probe-timeout"
    if result.returncode != 0:
        return None, f"exit-{result.returncode}"
    output = (result.stdout or "").strip()
    first = output.splitlines()[0][:200] if output else ""
    return (first or None), (None if first else "empty-output")


def _doctor_torznab_caps(name: str, source: dict) -> None:
    key_env = str(source.get("apiKeyEnv", "JACKETT_API_KEY"))
    api_key = os.environ.get(key_env)
    if not api_key:
        raise RuntimeError(f"缺少环境变量 {key_env}")
    base = torznab_endpoint(source)
    request = urllib.request.Request(
        f"{base}?{urllib.parse.urlencode({'apikey': api_key, 't': 'caps'})}",
        headers={"User-Agent": USER_AGENT},
    )
    try:
        with http_open(request, timeout=10, allow_private=True) as response:
            root = ET.fromstring(read_response(response, 1024 * 1024, f"Torznab {name}"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"连接失败: {exc.reason}") from exc
    if root.tag.rsplit("}", 1)[-1].casefold() != "caps":
        raise ValueError("响应不是 Torznab caps")


def _doctor_error(exc: Exception) -> str:
    cause = exc.__cause__ or exc
    if isinstance(cause, urllib.error.URLError) and isinstance(cause.reason, Exception):
        cause = cause.reason
    if isinstance(cause, urllib.error.HTTPError):
        return f"HTTP {cause.code}"
    if isinstance(cause, (TimeoutError, socket.timeout, subprocess.TimeoutExpired)):
        return "timeout"
    if isinstance(cause, (ValueError, ET.ParseError)):
        return "invalid-response"
    return "connection-failed"


def command_doctor(args) -> int:
    config = load_diagnostic_config()
    checks = []
    selected_ffmpeg = None
    for tool, required in (("ffmpeg", True), ("ffprobe", True), ("aria2c", False), ("yt-dlp", False), ("deno", False)):
        if tool == "ffmpeg":
            try:
                location = ffmpeg_binary()
            except RuntimeError:
                location = None
                checks.append({"name": "ffmpeg", "status": "error", "path": redacted_path(os.environ.get("MEDIA_DOWNLOADER_FFMPEG")), "detail": "FFmpeg unavailable; check its local configuration"})
            selected_ffmpeg = location
        else:
            location = shutil.which(tool)
        if tool == "ffmpeg" and checks and checks[-1].get("name") == "ffmpeg":
            continue
        item = {"name": tool, "status": "ok" if location else ("error" if required else "optional-missing"), "path": redacted_path(location)}
        if location:
            version_command = [tool, "--version"] if tool != "ffmpeg" and tool != "ffprobe" else [tool, "-version"]
            version_command[0] = location
            version, probe_error = _probe_version(version_command)
            item["version"] = version or "unverified"
            if probe_error:
                item["versionStatus"] = "unverified"
                item["status"] = "error" if required else "unverified"
                item["detail"] = "Tool could not report its version; check its installation"
        checks.append(item)
    subtitle_filter_status = "unverified"
    subtitle_filter_detail = "FFmpeg binary unavailable"
    burn_ffmpeg = None
    if selected_ffmpeg:
        try:
            burn_ffmpeg = ffmpeg_binary(require_subtitles=True)
            subtitle_filter_status = "ok"
            if burn_ffmpeg == selected_ffmpeg:
                subtitle_filter_detail = "subtitles/libass filter available in the default FFmpeg"
            else:
                subtitle_filter_detail = "subtitles/libass filter available in an alternate FFmpeg (default FFmpeg lacks it)"
        except RuntimeError:
            subtitle_filter_status = "optional-missing"
            subtitle_filter_detail = "subtitles/libass filter unavailable; check local FFmpeg configuration"
    checks.append({"name": "ffmpeg:subtitles", "status": subtitle_filter_status, "path": redacted_path(burn_ffmpeg or selected_ffmpeg), "detail": subtitle_filter_detail})
    if shutil.which("yt-dlp"):
        # No URL is supplied: this stays offline while allowing yt-dlp to report its own EJS/runtime inventory.
        try:
            result = subprocess.run(
                [*ytdlp_base_command(), "--verbose", "--simulate", "--no-playlist"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            diagnostic = f"{result.stdout}\n{result.stderr}"
        except (OSError, subprocess.TimeoutExpired):
            diagnostic = ""
        deno_match = re.search(r"(?im)^\s*(?:\[debug\]\s*)?JS runtimes:\s*(.+)$", diagnostic)
        deno_version = re.search(r"deno[- :](\d+)\.(\d+)", deno_match.group(1), re.I) if deno_match else None
        deno_ok = bool(deno_version and tuple(map(int, deno_version.groups())) >= (2, 3))
        ejs_match = re.search(r"(?im)^\s*(?:\[debug\]\s*)?Optional libraries:.*\b(yt_dlp_ejs[-\w.]*)\b", diagnostic)
        deno_item = {"name": "runtime:deno", "status": "ok" if deno_ok else "unverified", "detail": "Deno runtime meets YouTube EJS requirement" if deno_ok else "YouTube EJS requires Deno >= 2.3.0; install/upgrade Deno if unavailable"}
        if deno_version:
            deno_item["version"] = ".".join(deno_version.groups())
        checks.append(deno_item)
        ejs_item = {"name": "yt-dlp:ejs", "status": "ok" if ejs_match else "unverified", "detail": "EJS component reported by yt-dlp" if ejs_match else "Install yt-dlp EJS components if YouTube challenges require them"}
        if ejs_match:
            ejs_item["version"] = ejs_match.group(1)
        checks.append(ejs_item)
    if getattr(args, "cookies", None):
        try:
            ytdlp_auth_args(args.cookies)
        except RuntimeError as exc:
            if "无法安全读取" in str(exc):
                raise RuntimeError("--cookies 文件无法安全读取") from exc
            raise
        browser = re.split(r"[+:]", args.cookies, maxsplit=1)[0].casefold()
        checks.append({"name": "cookies", "status": "unverified" if browser in YTDLP_BROWSERS else "ok", "detail": "browser login is unverified" if browser in YTDLP_BROWSERS else "private cookies file validated"})
    base_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_BASE_DIR") or config.get("baseDir") or (SKILL_DIR / "work"))
    state_root = resolve_path(os.environ.get("MEDIA_DOWNLOADER_STATE_DIR") or config.get("stateDir") or (base_root / ".state"))
    for name, path, label in (("work:base", base_root, "工作目录"), ("work:state", state_root, "状态目录")):
        try:
            require_work_root(path, label)
            status = "ok"
        except RuntimeError:
            status = "error"
        checks.append({"name": name, "status": status, "path": redacted_path(path)})
    download_root = configured_download_root(config)
    if download_root is not None:
        try:
            validate_download_root(base_root, download_root)
            status = "ok"
        except RuntimeError:
            status = "unavailable"
        checks.append({"name": "download:output", "status": status, "path": redacted_path(download_root)})
    subs_cfg = subs_settings(config)
    enabled_subs_providers = [name for name, item in (subs_cfg.get("providers") or {}).items() if isinstance(item, dict) and item.get("enabled")]
    subs_missing_optional = []
    for tool_name in ("opencc", "tesseract", "alass", "ffsubsync"):
        if tool_name == "opencc":
            opencc_backend = subs_opencc_backend(subs_cfg)
            location = opencc_backend[0][0] if opencc_backend else None
        else:
            location = shutil.which(tool_name)
        if not location:
            subs_missing_optional.append(tool_name)
        detail = f"opencc backend ({opencc_backend[1]})" if tool_name == "opencc" and opencc_backend else None
        item = {"name": f"subs:tool:{tool_name}", "status": "ok" if location else "optional-missing", "path": redacted_path(location)}
        if detail:
            item["detail"] = detail
        checks.append(item)
    providers_state_all = read_json(subs_provider_state_path(config), {})
    providers_state_summary = {}
    for pname, pcfg in (subs_cfg.get("providers") or {}).items():
        if not isinstance(pcfg, dict):
            continue
        st = providers_state_all.get(pname) or {}
        providers_state_summary[pname] = {
            "enabled": bool(pcfg.get("enabled")),
            "dailyDownloadCount": int(st.get("dailyDownloadCount", 0)),
            "attemptFailures": int(st.get("attemptFailures", 0)),
            "lastServerRemaining": st.get("lastServerRemaining"),
            "coolingDown": float(st.get("disabledUntilEpoch", 0) or 0) > time.time(),
        }
    subs_doctor_item = {
        "name": "subs",
        "status": "ok" if subs_cfg.get("enabled") and enabled_subs_providers else ("optional-missing" if subs_cfg.get("enabled") else "disabled"),
        "detail": f"enabled={bool(subs_cfg.get('enabled'))}; activeProviders={len(enabled_subs_providers)}; optionalMissing={','.join(subs_missing_optional) or 'none'}",
        "providersState": providers_state_summary,
    }
    checks.append(subs_doctor_item)
    bt_stop_timeout = int(config.get("btStopTimeoutSeconds", 600))
    if bt_stop_timeout > 3600:
        checks.append({"name": "download:bt-stop-timeout", "status": "warning", "detail": f"btStopTimeoutSeconds={bt_stop_timeout} 过长，建议 900-1800；超时前 aria2 不会放弃没有流量的 BT/磁力任务"})
    for name, raw in (config.get("targets", {}) or {}).items():
        value = raw.get("path") if isinstance(raw, dict) else raw
        path = resolve_path(value)
        try:
            require_target_root(path)
            status = "ok"
        except RuntimeError:
            status = "unavailable"
        checks.append({"name": f"target:{name}", "status": status, "path": redacted_path(path)})
    if os.environ.get("MEDIA_DOWNLOADER_TARGET_DIR"):
        path = resolve_path(os.environ["MEDIA_DOWNLOADER_TARGET_DIR"])
        try:
            require_target_root(path)
            status = "ok"
        except RuntimeError:
            status = "unavailable"
        checks.append({"name": "target:environment", "status": status, "path": redacted_path(path)})
    for name, source in (config.get("searchSources", {}) or {}).items():
        if isinstance(source, dict) and source.get("type") in {"jackett", "torznab"} and source.get("enabled", True):
            env_name = str(source.get("apiKeyEnv", "JACKETT_API_KEY"))
            configured = bool(os.environ.get(env_name))
            checks.append({"name": f"search:{name}", "status": "ok" if configured else "optional-missing", "detail": "configured; authentication unverified" if configured else "credential not configured"})
    metadata = config.get("metadata", {})
    if metadata.get("provider") == "tmdb":
        env_name = str(metadata.get("apiKeyEnv", "TMDB_API_KEY"))
        configured = bool(os.environ.get(env_name))
        checks.append({"name": "metadata:tmdb", "status": "ok" if configured else "optional-missing", "detail": "configured; authentication unverified" if configured else "credential not configured"})
    if getattr(args, "online", False) and os.environ.get("MEDIA_DOWNLOADER_OFFLINE") == "1":
        checks.append({"name": "online", "status": "skipped", "detail": "offline mode enabled"})
    elif getattr(args, "online", False):
        metadata = config.get("metadata", {})
        if metadata.get("provider") == "tmdb":
            env_name = str(metadata.get("apiKeyEnv", "TMDB_API_KEY"))
            auth_info = tmdb_auth(config)
            if auth_info:
                try:
                    headers, params = auth_info
                    payload = http_json("https://api.themoviedb.org/3/configuration", params, headers, timeout=10)
                    images = payload.get("images") if isinstance(payload, dict) else None
                    if not isinstance(images, dict) or not images.get("secure_base_url") or not images.get("poster_sizes"):
                        raise ValueError("响应格式无效")
                    checks.append({"name": "online:tmdb", "status": "ok", "detail": "configuration validated"})
                except Exception as exc:
                    checks.append({"name": "online:tmdb", "status": "error", "detail": _doctor_error(exc)})
            else:
                checks.append({"name": "online:tmdb", "status": "optional-missing", "detail": "credential not configured"})
        for name, source in (config.get("searchSources", {}) or {}).items():
            if not isinstance(source, dict) or source.get("type") not in {"jackett", "torznab"} or not source.get("enabled", True):
                continue
            env_name = str(source.get("apiKeyEnv", "JACKETT_API_KEY"))
            if not os.environ.get(env_name):
                checks.append({"name": f"online:search:{name}", "status": "optional-missing", "detail": "credential not configured"})
                continue
            try:
                _doctor_torznab_caps(name, source)
                checks.append({"name": f"online:search:{name}", "status": "ok", "detail": "caps validated"})
            except Exception as exc:
                checks.append({"name": f"online:search:{name}", "status": "error", "detail": _doctor_error(exc)})
    print(json.dumps({"version": VERSION, "configSchemaVersion": CONFIG_SCHEMA_VERSION, "config": redacted_path(config_file()), "ffmpeg": redacted_path(selected_ffmpeg), "checks": checks}, ensure_ascii=False, indent=2))
    return 1 if any(item["status"] == "error" for item in checks) else 0


def add_pipeline_arguments(parser: argparse.ArgumentParser, source_required: bool = True, mode_override: bool = True) -> None:
    parser.add_argument("title")
    parser.add_argument("source", nargs=None if source_required else "?")
    parser.add_argument("--candidate")
    parser.add_argument("--source-file", help="A plain file owned by the current user with no group/other access, holding exactly one source")
    parser.add_argument("--type", dest="media_type", choices=("tv", "movie"), default="tv")
    parser.add_argument("--year", type=int)
    parser.add_argument("--profile")
    parser.add_argument("--target")
    parser.add_argument("--naming")
    parser.add_argument("--metadata", help="Path to a metadata JSON file")
    parser.add_argument("--downloader", choices=("auto", "aria2", "yt-dlp", "local"), default="auto")
    parser.add_argument("--season", type=int, default=1)
    parser.add_argument("--episode", type=int)
    parser.add_argument("--playlist", action="store_true", help="Explicitly download a whole YouTube/Bilibili playlist; TV maps episodes in playlist order")
    parser.add_argument("--format", help="yt-dlp format selector (e.g. bv*[height<=720]+ba/b[height<=720])")
    parser.add_argument("--cookies", help="Browser name for --cookies-from-browser (e.g. chrome) or path to a cookies.txt for --cookies")
    parser.add_argument("--write-subs", action="store_true", help="Download external subtitles when the yt-dlp source provides them; unavailable subtitles are skipped")
    parser.add_argument("--sub-langs", help="Comma-separated subtitle language codes (e.g. zh-CN,en); defaults to the metadata language or zh-CN")
    burns = parser.add_mutually_exclusive_group()
    burns.add_argument("--burn-subtitle", type=int, help="Hard-burn one embedded text subtitle by its zero-based subtitle ordinal")
    burns.add_argument("--burn-subtitle-lang", help="Hard-burn one embedded text subtitle by language tag (e.g. zh-CN, chi); ambiguous matches fail")
    burns.add_argument("--burn-sidecar", help="Hard-burn one neighboring external subtitle using its exact tracks suffix (e.g. zh.srt)")
    parser.add_argument("--sub-font", help="Optional font family for a burned subtitle (no platform-specific default)")
    parser.add_argument("--sub-size", type=int, help="Optional burned subtitle font size (1-200)")
    parser.add_argument("--sub-margin-v", type=int, help="Optional burned subtitle vertical margin (0-1000)")
    parser.add_argument("--sub-auto", action="store_true", help="Also search and install missing Chinese subtitles after organizing/transcoding")
    parser.add_argument("--subs-providers", help="Comma-separated subs provider names for this task")
    parser.add_argument("--subs-exclude", help="Comma-separated subs provider names to exclude")
    parser.add_argument("--subs-allow-mt", action="store_true", help="Allow machine-translated subtitles for this task")
    parser.add_argument("--subs-allow-upgrade-from-mt", action="store_true", help="Allow replacing a previously recorded MT subtitle with official subtitle (with backup)")
    parser.add_argument("--subs-dry-run", action="store_true", help="Plan subtitle additions without downloading or writing subtitle files")
    parser.add_argument("--allow-missing-artwork", action="store_true", help="For this task only, continue when required poster artwork is unavailable")
    parser.add_argument("--audio-tracks", help="Keep only these zero-based audio ordinals (comma-separated); default keeps all")
    parser.add_argument("--track-review-seconds", type=int, default=0, help="Wait this many seconds after acquisition for choose-tracks (0 disables review; maximum 300)")
    parser.add_argument("--no-archive", action="store_true", help="Skip archive transfer; deliver to downloadDir if configured, else keep output in the workspace")
    parser.add_argument("--no-deliver", action="store_true", help="Do not archive or deliver; keep Plex-ready output in the owned workspace")
    parser.add_argument("--keep-work", action="store_true", help="Keep the download cache/workspace after completion (cleaned by default after delivery/archive)")
    parser.add_argument("--reset-work", action="store_true", help="Rebuild a verified failed-task workspace after confirming the source changed")
    parser.add_argument("--update-nfo", action="store_true", help="Atomically update existing NFO only; never overwrites media, subtitles, or artwork")
    parser.add_argument("--merge", action="store_true", help="For incremental TV archives, keep existing different artwork (show/season/episode) and tvshow.nfo; media, subtitle, and episode-NFO conflicts still fail")
    if mode_override:
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--transcode", dest="copy_original", action="store_false", help="Override the default mode and transcode")
        mode.add_argument("--no-transcode", dest="copy_original", action="store_true", help="Override the default mode, keep the original container, and organize only")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--offline", action="store_true")
    parser.set_defaults(handler=pipeline, copy_original=None)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Agent media ingest pipeline")
    root.add_argument("--version", action="version", version=f"Agent Media Pipeline {VERSION} (config schema {CONFIG_SCHEMA_VERSION})")
    commands = root.add_subparsers(dest="command", required=True)
    search = commands.add_parser("search", help="Search configured structured sources and cache candidates")
    search.add_argument("query")
    search.add_argument("--source", action="append")
    search.add_argument("--type", dest="media_type", choices=("tv", "movie"), default="tv")
    search.add_argument("--limit", type=int, default=20)
    search.add_argument("--timeout", type=int, help="Override this search request timeout in seconds (1-300)")
    search.set_defaults(handler=command_search)
    sources = commands.add_parser("sources", help="List search sources in the private config")
    sources.set_defaults(handler=command_sources)
    probe = commands.add_parser("probe", help="Inspect a YouTube/Bilibili video or playlist and list available quality formats")
    probe.add_argument("source", nargs="?")
    probe.add_argument("--source-file", help="Private 0600 file holding exactly one URL")
    probe.add_argument("--playlist", action="store_true", help="Inspect playlist structure and ordering instead of one video")
    probe.add_argument("--cookies", help="Browser name or private cookies.txt path")
    probe.add_argument("--timeout", type=int, default=120)
    probe.set_defaults(handler=command_probe)
    tracks = commands.add_parser("tracks", help="Read detailed audio/subtitle tracks from a local media file or directory")
    tracks.add_argument("path")
    tracks.set_defaults(handler=command_tracks)
    choose_tracks = commands.add_parser("choose-tracks", help="Submit track choices while a task is in track-review")
    choose_tracks.add_argument("task_id")
    review_burns = choose_tracks.add_mutually_exclusive_group()
    review_burns.add_argument("--burn-subtitle", type=int, help="Hard-burn one embedded text subtitle by its zero-based subtitle ordinal")
    review_burns.add_argument("--burn-subtitle-lang", help="Hard-burn one embedded text subtitle by language tag; ambiguous matches fail")
    review_burns.add_argument("--burn-sidecar", help="Hard-burn one external subtitle using its exact tracks suffix (e.g. zh.srt)")
    choose_tracks.add_argument("--sub-font", help="Optional font family for a burned subtitle")
    choose_tracks.add_argument("--sub-size", type=int, help="Optional burned subtitle font size (1-200)")
    choose_tracks.add_argument("--sub-margin-v", type=int, help="Optional burned subtitle vertical margin (0-1000)")
    choose_tracks.add_argument("--audio-tracks", help="Keep only these zero-based audio ordinals (comma-separated); unspecified keeps all")
    choose_tracks.set_defaults(handler=command_choose_tracks)
    add_source = commands.add_parser("add-source", help="Add a user-confirmed search source to private config.json")
    add_source.add_argument("name")
    add_source.add_argument("url")
    add_source.add_argument("--type", dest="kind", choices=("web", "torznab"), required=True)
    add_source.add_argument("--api-key-env", default="TORZNAB_API_KEY")
    add_source.add_argument("--category", action="append")
    add_source.add_argument("--timeout", type=int, default=30)
    add_source.add_argument("--replace", action="store_true")
    add_source.set_defaults(handler=command_add_source)
    repair = commands.add_parser("repair", help="Preview or apply safe in-place TV episode naming/NFO repair")
    repair.add_argument("title")
    repair.add_argument("root", help="Exact existing TV show folder; never pass a whole library root")
    repair.add_argument("--year", type=int)
    repair.add_argument("--season", type=int, default=1, help="Season to query from the metadata provider; Season 0 is supported")
    repair.add_argument("--profile")
    repair.add_argument("--naming")
    repair.add_argument("--metadata", help="Path to a metadata JSON file")
    repair.add_argument("--offline", action="store_true")
    repair.add_argument("--update-nfo", action="store_true", help="Update per-episode NFO only when reliable episode metadata is available")
    repair.add_argument("--apply", action="store_true", help="Apply the displayed repair plan; preview is the default")
    repair.set_defaults(handler=command_repair, media_type="tv")
    subs_parser = commands.add_parser("subs", help="Search, validate, and install missing Chinese subtitles")
    subs_parser.add_argument("title", nargs="?", help="Show or movie title")
    subs_parser.add_argument("source", nargs="?", help="Video file or folder to process")
    subs_parser.add_argument("--type", dest="media_type", choices=("tv", "movie"), default="tv")
    subs_parser.add_argument("--year", type=int)
    subs_parser.add_argument("--season", type=int)
    subs_parser.add_argument("--episode", type=int)
    subs_parser.add_argument("--episode-offset", type=int, default=0)
    subs_parser.add_argument("--providers", dest="sub_providers", help="Comma-separated provider names to use")
    subs_parser.add_argument("--exclude", dest="sub_exclude", help="Comma-separated provider names to exclude")
    subs_parser.add_argument("--allow-mt", action="store_true", help="Allow machine-translated subtitle fallback")
    subs_parser.add_argument("--allow-upgrade-from-mt", action="store_true", help="Upgrade subtitles previously recorded as MT")
    subs_parser.add_argument("--force-subs", action="store_true", help="Search even when a complete Chinese subtitle already exists (noClobber still applies)")
    subs_parser.add_argument("--prefer-release", help="Prioritize candidates containing these comma-separated release keywords (e.g. 2160p.UHD,Remux)")
    subs_parser.add_argument("--reject-release", help="Skip candidates containing these comma-separated release keywords (e.g. Asylum,CAM)")
    subs_parser.add_argument("--import-file", dest="import_files", action="append", help="Import a downloaded local subtitle file/archive (.srt/.ass/.zip/.rar/.7z) instead of querying online providers; repeatable")
    subs_parser.add_argument("--import-url", dest="import_urls", action="append", help="Download and import a public subtitle URL directly instead of querying online providers; repeatable")
    subs_parser.add_argument("--also-file", dest="also_files", action="append", help="Optional English subtitle file (.srt/.ass) to merge below Chinese in bilingual ASS output when importing; repeatable")
    subs_parser.add_argument("--source-kind", choices=("official", "human", "mt"), help="Declare source kind for imported files (controls manifest machineTranslated flag; default official)")
    subs_parser.add_argument("--allow-domain", help="Comma-separated allowed domains for --import-url downloads (e.g. opensubtitles.com,example.org)")
    subs_parser.add_argument("--target", help="Archive target preset (used with --sweep or show-folder resolution)")
    subs_parser.add_argument("--sweep", nargs="?", const="", help="Inspect an existing library root (or configured target preset) for missing subtitles")
    subs_parser.add_argument("--root", help="Library root directory when using 'subs sweep --root <dir>'")
    subs_parser.add_argument("--report", action="store_true", help="Include summary report (missing list, per-provider hit rates, MT share)")
    subs_parser.add_argument("--metadata", help="Metadata JSON path supplying title/ids")
    subs_parser.add_argument("--dry-run", action="store_true", help="Return planned actions without writing subtitle files or state")
    subs_parser.add_argument("--offline", action="store_true")
    subs_parser.add_argument("--concurrency", type=int, default=1, help="Parallel workers for folder/sweep runs (1-4; rate limits still apply per provider)")
    subs_parser.add_argument("--max-api-downloads", type=int, help="Hard cap on total online subtitle downloads across all API providers in this run (protects daily quotas)")
    subs_parser.set_defaults(handler=command_subs, media_type="tv")
    for name in ("ingest", "resume", "download"):
        add_pipeline_arguments(commands.add_parser(name, help="Acquire, transcode, organize, and archive/deliver"), source_required=False)
    for name in ("adopt", "process"):
        add_pipeline_arguments(commands.add_parser(name, help="Process local media and archive/deliver"), source_required=True)
    organize_parser = commands.add_parser("organize", help="Organize local media without transcoding (keep container) and archive/deliver")
    add_pipeline_arguments(organize_parser, source_required=True, mode_override=False)
    organize_parser.set_defaults(copy_original=True)
    profiles = commands.add_parser("profiles", aliases=["profile"], help="List configured defaults, profiles, targets, and naming presets")
    profiles.set_defaults(handler=command_profiles)
    check = commands.add_parser("check", aliases=["status"], help="Show all tasks or filter status by title")
    check.add_argument("title", nargs="?")
    check.set_defaults(handler=command_check)
    stop = commands.add_parser("stop", aliases=["cancel"], help="Stop matching owned pipeline and child processes")
    stop.add_argument("title")
    stop.set_defaults(handler=command_stop)
    doctor = commands.add_parser("doctor", help="Check tools, work paths, optional targets, and configured integrations")
    doctor.add_argument("--cookies", help="Validate browser name or private cookies.txt path (browser login remains unverified)")
    doctor.add_argument("--online", action="store_true", help="Explicitly probe configured TMDB/Torznab endpoints (10s each)")
    doctor.set_defaults(handler=command_doctor)
    return root


def main() -> int:
    args = parser().parse_args()
    try:
        return int(args.handler(args) or 0)
    except (ValueError, RuntimeError, TimeoutError, OSError, urllib.error.URLError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
