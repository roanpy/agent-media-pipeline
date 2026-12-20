#!/usr/bin/env python3
"""Agent-friendly media ingest pipeline using only the Python standard library."""

from __future__ import annotations

import argparse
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
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parent
RUNTIME_DIR = SKILL_DIR / ".runtime"
DEFAULT_CONFIG_FILE = SKILL_DIR / "config.json"
VERSION = "0.4.14"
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


def track_inventory_from_info(path: Path, info: dict) -> dict:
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
    if external_files is None:
        external_files = external_sidecar_files(path)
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
    display_source = {key: value for key, value in source.items() if key != "apiKeyEnv"}
    for key in ("url", "urlTemplate"):
        if key in display_source:
            display_source[key] = redacted_source(display_source[key])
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
