#!/usr/bin/env python3
"""
EndlessInvok 全平台验收静态 Dashboard 生成器 (Zero-Leak)
`scripts/build_acceptance_dashboard.py`

功能:
  1. 兼容读取 Track A 的 `acceptance-manifest.json`（全 App pocket_probe 遍历产物）
     及现有 `ui-visual-audit` / `ui-perf-audit` / `ci-e2e-status` / `ci-synthesis-qa`
     / `ci-vfx-audit` / `ci-release-ota` 状态产物；
  2. 严格脱敏（剥离 PNG 文本元数据块、剔除私有源码路径与敏感 Token 扫描）；
  3. 生成自包含、移动端友好的中文单页验收看板：
     - `index.html`
     - `data/acceptance-summary.json`
     - `data/history.json`
     - `screenshots/<platform>/*.png`
     - `.nojekyll`

用法:
  python3 scripts/build_acceptance_dashboard.py \\
    --inputs-dir <platforms-dir> \\
    --ci-statuses-dir <ci-statuses-dir> \\
    --out-dir <gh-pages-out> \\
    [--history-file <prev-history.json>] \\
    [--source-sha <sha>] [--source-ref <ref>] [--ota-version <tag>] \\
    [--run-id <id>] [--run-url <url>]

  python3 scripts/build_acceptance_dashboard.py --verify-zero-leak <dir>
  python3 scripts/build_acceptance_dashboard.py --self-test
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import re
import shutil
import struct
import sys
import tempfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLATFORMS_ORDER = ("linux-x64", "android", "macos-arm64", "ios-sim", "windows-x64")

PLATFORM_META: dict[str, dict[str, str]] = {
    "linux-x64": {
        "label": "Linux x64",
        "shortLabel": "Linux",
        "defaultMode": "headless-ffi-software-raster",
        "defaultModeLabel": "Ubuntu 无头 Flutter FFI + Pocket QuickJS（软件光栅）",
    },
    "android": {
        "label": "Android",
        "shortLabel": "Android",
        "defaultMode": "apk-build-and-host-verify",
        "defaultModeLabel": "Android APK 构建 + Pocket 原生库校验 / 无头模拟器",
    },
    "macos-arm64": {
        "label": "macOS arm64",
        "shortLabel": "macOS",
        "defaultMode": "macos-arm64-ffi-desktop",
        "defaultModeLabel": "macOS Apple Silicon 原生/FFI 桌面 + pocket_probe",
    },
    "ios-sim": {
        "label": "iOS Simulator",
        "shortLabel": "iOS Sim",
        "defaultMode": "ios-simulator-software-metal",
        "defaultModeLabel": "Xcode iOS Simulator 构建与启动截屏（非真机 GPU）",
    },
    "windows-x64": {
        "label": "Windows x64",
        "shortLabel": "Windows",
        "defaultMode": "pocket-probe-win32-x64",
        "defaultModeLabel": "Windows x64 Pocket Standalone SDK + pocket_probe",
    },
}

CI_GATE_LABELS: dict[str, str] = {
    "ci-ui-audit-status": "36 屏视觉可读性审计",
    "ci-perf-audit-status": "36 屏切页/滚动/图片性能审计",
    "ci-e2e-status": "Pocket E2E & 180 帧模拟器",
    "ci-synthesis-qa": "百兽融合 QA",
    "ci-vfx-audit": "TsubuNova VFX 烘焙门禁",
    "ci-release-ota": "OTA 签名发布状态",
}

DEFAULT_SCREEN_CATALOG: list[tuple[str, str, str]] = [
    ("s01", "首页主舞台", "首页与养成"),
    ("s02", "首页推图车轮战弹窗", "首页与养成"),
    ("s03", "灵台天枢设置抽屉", "图鉴与设置"),
    ("s04", "培养 · 灵兽培养中枢", "首页与养成"),
    ("s05", "培养 · 宠物仓库子页", "首页与养成"),
    ("s06", "山海百兽一览画廊", "首页与养成"),
    ("s07", "远行 · 山海远行舆图", "首页与养成"),
    ("s08", "行囊 · 部位吞噬", "首页与养成"),
    ("s09", "行囊 · 特殊道具子页", "首页与养成"),
    ("s10", "进化 · 进化匹配", "首页与养成"),
    ("s11", "进化 · 隐藏极变子页", "首页与养成"),
    ("s12", "进化 · 血契融合子页", "首页与养成"),
    ("s13", "造物工坊主舞台", "工坊与化形"),
    ("s14", "舞台调校与双生对比石碑", "工坊与化形"),
    ("s15", "左上「印」六维灵脉碑刻面板", "工坊与化形"),
    ("s16", "化生匣 ·「旧兽」万界真形直召", "工坊与化形"),
    ("s17", "化生匣 ·「智荐」灵契互补散件智荐", "工坊与化形"),
    ("s18", "化生匣 ·「色脉」1D LUT 色脉同化", "工坊与化形"),
    ("s19", "化生匣 · 万灵部件速选多宝龛", "工坊与化形"),
    ("s20", "工坊 ·「境」山海舆图 45 秘境抽屉", "工坊与化形"),
    ("s21", "吞噬养成 · 山海部位囊", "工坊与化形"),
    ("s22", "化形进化多分支抽屉", "工坊与化形"),
    ("s23", "山海幻化衣橱", "工坊与化形"),
    ("s24", "万灵血契祭坛首屏", "祭坛与演武"),
    ("s25", "祭坛 ·「灵契匣」玄铜机关匣", "祭坛与演武"),
    ("s26", "演武 · 镇魔塔主战场", "祭坛与演武"),
    ("s27", "演武 · 无尽劫阶纪年碑林", "祭坛与演武"),
    ("s28", "演武 ·「天道✦」周常天道试炼", "祭坛与演武"),
    ("s29", "演武 ·「悬赏✦」日晷每日悬赏", "祭坛与演武"),
    ("s30", "演武 ·「真形▾」择阵真形抽屉", "祭坛与演武"),
    ("s31", "演武 ·「修仙✦」修仙极简战阵", "祭坛与演武"),
    ("s32", "图鉴 ·「总谱」", "图鉴与设置"),
    ("s33", "图鉴 ·「圣物」", "图鉴与设置"),
    ("s34", "图鉴 ·「法相」", "图鉴与设置"),
    ("s35", "图鉴 ·「奇鸣」", "图鉴与设置"),
    ("s36", "图鉴 ·「真形」", "图鉴与设置"),
]

SCREEN_META_BY_ID: dict[str, dict[str, str]] = {
    sid: {"title": title, "group": group} for sid, title, group in DEFAULT_SCREEN_CATALOG
}

CORE_FLOW_SPECS: list[dict[str, Any]] = [
    {
        "id": "home_cold_boot",
        "name": "首页冷启与灵兽首帧",
        "screenIds": ["s01"],
        "keywords": ["s01", "cold", "boot", "home", "首页", "冷启", "灵兽首帧"],
        "description": "应用冷启动至首页主舞台首帧与灵兽首图就绪",
    },
    {
        "id": "auto_kill_loop",
        "name": "自动杀敌循环",
        "screenIds": ["s01", "s02"],
        "keywords": ["auto_kill", "autokill", "combat", "kill", "自动杀敌", "挂机", "循环"],
        "description": "首页/推图自动战斗循环、伤害结算与帧预算稳定性",
    },
    {
        "id": "fusion_altar",
        "name": "融合祭坛",
        "screenIds": ["s12", "s24", "s25"],
        "keywords": ["fusion", "altar", "splicer", "融合", "祭坛", "血契"],
        "description": "万灵血契祭坛选兽、融合合成链路与动效帧率",
    },
    {
        "id": "campaign_push",
        "name": "推图",
        "screenIds": ["s02", "s07", "s20"],
        "keywords": ["campaign", "expedition", "stage", "推图", "车轮战", "远行"],
        "description": "推图车轮战弹窗、关卡推进与秘境舆图切换",
    },
    {
        "id": "battle_arena",
        "name": "演武场",
        "screenIds": ["s26", "s27", "s28", "s29", "s30", "s31"],
        "keywords": ["arena", "tower", "battle", "演武", "镇魔塔", "修仙"],
        "description": "镇魔塔主战场、天道试炼、悬赏与修仙战阵",
    },
]

# Zero-leak security patterns (forbidden file extensions & content patterns)
FORBIDDEN_EXTENSIONS = {
    ".ts", ".tsx", ".dart", ".mjs", ".cjs", ".qjbc", ".pak", ".pem", ".key",
    ".p12", ".jks", ".keystore", ".mobileprovision", ".env", ".enc", ".apk", ".ipa",
}

FORBIDDEN_CONTENT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private_key_header", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{16,}\b")),
    ("aws_secret", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("local_mac_user_path", re.compile(r"/Users/[A-Za-z0-9._-]+/")),
    ("runner_temp_path", re.compile(r"/home/runner/work/|[A-Za-z]:\\a\\")),
    ("private_src_ts_path", re.compile(r"\bsrc/(?:ui|engine|core|game|data)/[A-Za-z0-9_./-]+\.(?:tsx?|dart)\b")),
]

PATH_SCRUB_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"/Users/[A-Za-z0-9._-]+/[^\s\"'<>|]+"),
    re.compile(r"/home/runner/[^\s\"'<>|]+"),
    re.compile(r"[A-Za-z]:\\(?:Users|a)\\[^\s\"'<>|]+"),
    re.compile(r"\bsrc/(?:ui|engine|core|game|data)/[A-Za-z0-9_./-]+\.(?:tsx?|dart)\b"),
]

SENSITIVE_KEYS_DROP = {"sourceHint", "sourceFile", "stackTrace", "rawLog", "privateKey", "token", "secret"}


def _num(val: Any, default: float | None = None) -> float | None:
    if val is None or isinstance(val, bool):
        return default
    try:
        f = float(val)
        return round(f, 2) if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _inum(val: Any, default: int | None = None) -> int | None:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _percentile(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    arr = sorted(vals)
    pos = (len(arr) - 1) * p
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(arr[lo], 2)
    frac = pos - lo
    return round(arr[lo] * (1.0 - frac) + arr[hi] * frac, 2)


def scrub_text(text: str) -> str:
    out = str(text)
    for pat in PATH_SCRUB_PATTERNS:
        out = pat.sub("[redacted-path]", out)
    out = re.sub(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{16,}\b", "[redacted-token]", out)
    out = re.sub(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----", "[redacted-key]", out)
    return out


def scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, list):
        return [scrub_obj(x) for x in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if k in SENSITIVE_KEYS_DROP:
                continue
            cleaned[str(k)] = scrub_obj(v)
        return cleaned
    return obj


def _read_json_safe(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def strip_png_metadata(src: Path, dst: Path) -> bool:
    """Copy a PNG while stripping all text/EXIF metadata chunks (tEXt/zTXt/iTXt/eXIf)."""
    raw = src.read_bytes()
    sig = b"\x89PNG\r\n\x1a\n"
    if len(raw) < 24 or not raw.startswith(sig):
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    out = bytearray(sig)
    pos = 8
    drop_chunks = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}
    while pos + 8 <= len(raw):
        length = struct.unpack(">I", raw[pos : pos + 4])[0]
        ctype = raw[pos + 4 : pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > len(raw):
            break
        if ctype not in drop_chunks:
            out.extend(raw[pos:chunk_end])
        pos = chunk_end
        if ctype == b"IEND":
            break
    dst.write_bytes(bytes(out))
    return True


def make_minimal_png(width: int = 180, height: int = 320, rgb: tuple[int, int, int] = (28, 56, 50)) -> bytes:
    """Create a valid minimal solid PNG without external dependencies (used in --self-test)."""
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    r, g, b = rgb
    row = b"\x00" + bytes([r, g, b]) * width
    raw_img = row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw_img, level=6))
        + chunk(b"IEND", b"")
    )


def _normalize_status(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in ("pass", "passed", "success", "ok", "green"):
        return "pass"
    if s in ("warn", "warning", "partial", "degraded", "yellow"):
        return "warn"
    if s in ("fail", "failed", "failure", "error", "red"):
        return "fail"
    if s in ("na", "n/a", "unsupported", "skipped", "pending", "unknown", ""):
        return "na"
    return "warn"


def _extract_screen_id(name_or_id: str) -> str | None:
    m = re.search(r"\b(s\d{2,3})\b", str(name_or_id).lower())
    if m:
        return m.group(1)
    m2 = re.match(r"^(s\d{2,3})[_\-.]", str(name_or_id).lower())
    if m2:
        return m2.group(1)
    return None


def _discover_screenshots(platform_dir: Path) -> dict[str, Path]:
    """Find PNG screenshots in platform_dir and map by screenId (or stem)."""
    found: dict[str, Path] = {}
    search_dirs = [
        platform_dir / "screenshots",
        platform_dir / "all-screens-shots",
        platform_dir / "pocket-e2e-shots",
        platform_dir / "flutter-host-shots",
        platform_dir / "artifacts" / "all-screens-shots",
        platform_dir / "artifacts" / "pocket-e2e-shots",
        platform_dir / "artifacts" / "flutter-host-shots",
        platform_dir,
    ]
    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        for png in sorted(sdir.glob("*.png")):
            if "contact_sheet" in png.name.lower() or "dashboard" in png.name.lower():
                continue
            sid = _extract_screen_id(png.stem) or png.stem.lower()
            if sid not in found:
                found[sid] = png
    return found


def _find_first_json(platform_dir: Path, candidates: tuple[str, ...]) -> Any:
    for rel in candidates:
        p = platform_dir / rel
        data = _read_json_safe(p)
        if data is not None:
            return data
    return None


def _ingest_platform(
    platform: str,
    platform_dir: Path | None,
    out_screenshots_root: Path,
    fallback_ci_artifacts: dict[str, Path] | None = None,
) -> dict[str, Any]:
    meta = PLATFORM_META.get(platform, {
        "label": platform,
        "shortLabel": platform,
        "defaultMode": "unknown",
        "defaultModeLabel": platform,
    })

    if platform_dir is None or not platform_dir.is_dir():
        return {
            "platform": platform,
            "label": meta["label"],
            "shortLabel": meta["shortLabel"],
            "status": "na",
            "executionMode": meta["defaultMode"],
            "executionModeLabel": meta["defaultModeLabel"],
            "isRealGpu": False,
            "gpuNotice": "本次验收未产出该平台数据",
            "reason": "未提供平台验收目录或任务未运行",
            "durationSec": None,
            "runUrl": "",
            "hasAcceptanceManifest": False,
            "summary": {
                "totalScreens": 0,
                "passedScreens": 0,
                "warnScreens": 0,
                "failedScreens": 0,
                "screenshotCount": 0,
                "functionalAssertionsPassed": 0,
                "functionalAssertionsTotal": 0,
                "functionalPassRate": None,
                "perfPassRate": None,
                "visualPassRate": None,
                "coldSwitchP95Ms": None,
                "s01ColdBootMs": None,
            },
            "coreFlows": [],
            "screens": [],
        }

    result_meta = _find_first_json(platform_dir, ("platform-result.json", "status.json")) or {}
    acc_manifest = _find_first_json(
        platform_dir,
        (
            "acceptance-manifest.json",
            "artifacts/acceptance-manifest.json",
            "artifacts/pocket-acceptance/acceptance-manifest.json",
        ),
    )
    perf_report = _find_first_json(
        platform_dir,
        (
            "full_app_perf_report.json",
            "artifacts/perf-audit/full_app_perf_report.json",
            "raw_36_screens_perf.json",
            "artifacts/perf-audit/raw_36_screens_perf.json",
        ),
    )
    visual_report = _find_first_json(
        platform_dir,
        (
            "ui_readability_audit_report.json",
            "artifacts/visual-gate/ui_readability_audit_report.json",
        ),
    )
    bench_summary = _find_first_json(
        platform_dir,
        ("benchmark_summary.json", "artifacts/flutter-host-shots/benchmark_summary.json"),
    )

    if platform == "linux-x64" and fallback_ci_artifacts:
        if perf_report is None and "perf" in fallback_ci_artifacts:
            perf_report = _find_first_json(
                fallback_ci_artifacts["perf"],
                ("artifacts/perf-audit/full_app_perf_report.json", "artifacts/perf-audit/raw_36_screens_perf.json"),
            )
        if visual_report is None and "visual" in fallback_ci_artifacts:
            visual_report = _find_first_json(
                fallback_ci_artifacts["visual"],
                ("artifacts/visual-gate/ui_readability_audit_report.json",),
            )

    raw_shots = _discover_screenshots(platform_dir)
    if platform == "linux-x64" and not raw_shots and fallback_ci_artifacts and "visual" in fallback_ci_artifacts:
        raw_shots = _discover_screenshots(fallback_ci_artifacts["visual"])

    rel_shots: dict[str, str] = {}
    plat_shot_dir = out_screenshots_root / platform
    for sid, src_png in raw_shots.items():
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", src_png.name)
        dst_png = plat_shot_dir / safe_name
        if strip_png_metadata(src_png, dst_png):
            rel_shots[sid] = f"screenshots/{platform}/{safe_name}"

    screens_by_id: dict[str, dict[str, Any]] = {}

    def ensure_screen(sid: str, title: str | None = None, group: str | None = None) -> dict[str, Any]:
        sid_norm = sid.lower()
        if sid_norm not in screens_by_id:
            default_info = SCREEN_META_BY_ID.get(sid_norm, {})
            screens_by_id[sid_norm] = {
                "id": sid_norm,
                "title": title or default_info.get("title") or sid_norm.upper(),
                "group": group or default_info.get("group") or "其他界面",
                "status": "pass",
                "screenshot": rel_shots.get(sid_norm),
                "assertionsPassed": None,
                "assertionsTotal": None,
                "coldSwitchMs": None,
                "warmSwitchMs": None,
                "firstImageReadyMs": None,
                "allImagesReadyMs": None,
                "p95FrameMs": None,
                "maxFrameMs": None,
                "scrollP95Ms": None,
                "scrollMaxMs": None,
                "jankOver16Ms": None,
                "jankOver32Ms": None,
                "midScrollImageHandleChanges": None,
                "visualPass": None,
                "perfPass": None,
                "functionalPass": None,
                "rootCauseTags": [],
                "notes": [],
            }
        else:
            if title and screens_by_id[sid_norm]["title"] == sid_norm.upper():
                screens_by_id[sid_norm]["title"] = title
            if group and screens_by_id[sid_norm]["group"] == "其他界面":
                screens_by_id[sid_norm]["group"] = group
        return screens_by_id[sid_norm]

    manifest_flows: list[dict[str, Any]] = []
    if isinstance(acc_manifest, dict):
        m_screens = acc_manifest.get("screens") or acc_manifest.get("pages") or []
        if isinstance(m_screens, list):
            for idx, item in enumerate(m_screens):
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("id") or item.get("screenId") or f"s{idx + 1:02d}").lower()
                sc = ensure_screen(sid, item.get("title") or item.get("name"), item.get("group"))
                ap = _inum(item.get("assertionsPassed") or item.get("passedAssertions"))
                at = _inum(item.get("assertionsTotal") or item.get("totalAssertions"))
                if ap is None and isinstance(item.get("assertions"), list):
                    at = len(item["assertions"])
                    ap = sum(1 for a in item["assertions"] if isinstance(a, dict) and a.get("passed") is True)
                if ap is not None:
                    sc["assertionsPassed"] = ap
                if at is not None:
                    sc["assertionsTotal"] = at
                if at is not None and at > 0 and ap is not None:
                    sc["functionalPass"] = (ap >= at)
                elif "passed" in item:
                    sc["functionalPass"] = bool(item.get("passed"))
                elif "status" in item:
                    sc["functionalPass"] = _normalize_status(item.get("status")) == "pass"

                metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else item
                for dst_k, src_keys in (
                    ("coldSwitchMs", ("coldSwitchMs", "switchFirstFrameMs", "coldFirstFrameMs", "firstFrameMs")),
                    ("warmSwitchMs", ("warmSwitchMs", "warmSwitchFirstFrameMs")),
                    ("firstImageReadyMs", ("firstImageReadyMs",)),
                    ("allImagesReadyMs", ("allImagesReadyMs",)),
                    ("p95FrameMs", ("p95FrameMs", "switchP95FrameMs", "frameP95Ms")),
                    ("maxFrameMs", ("maxFrameMs", "switchMaxFrameMs", "frameMaxMs")),
                    ("scrollP95Ms", ("scrollP95Ms",)),
                    ("scrollMaxMs", ("scrollMaxMs",)),
                ):
                    for sk in src_keys:
                        val = _num(metrics.get(sk))
                        if val is not None:
                            sc[dst_k] = val
                            break
                for dst_k, src_keys in (
                    ("jankOver16Ms", ("jankOver16Ms", "switchJankOver16Ms")),
                    ("jankOver32Ms", ("jankOver32Ms", "switchJankOver32Ms")),
                    ("midScrollImageHandleChanges", ("midScrollImageHandleChanges",)),
                ):
                    for sk in src_keys:
                        val = _inum(metrics.get(sk))
                        if val is not None:
                            sc[dst_k] = val
                            break

                tags = item.get("rootCauseTags") or item.get("tags") or []
                if isinstance(tags, list):
                    for t in tags:
                        ts = str(t).strip()
                        if ts and ts not in sc["rootCauseTags"]:
                            sc["rootCauseTags"].append(ts)

                shot_ref = item.get("screenshot") or item.get("screenshotFile")
                if isinstance(shot_ref, str) and not sc["screenshot"]:
                    cand_sid = _extract_screen_id(shot_ref) or Path(shot_ref).stem.lower()
                    if cand_sid in rel_shots:
                        sc["screenshot"] = rel_shots[cand_sid]

        raw_flows = acc_manifest.get("coreFlows") or acc_manifest.get("flows") or []
        if isinstance(raw_flows, list):
            for fl in raw_flows:
                if isinstance(fl, dict):
                    manifest_flows.append(scrub_obj(fl))

    if isinstance(perf_report, dict) and isinstance(perf_report.get("screens"), list):
        for item in perf_report["screens"]:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "").lower()
            if not sid:
                continue
            sc = ensure_screen(sid, item.get("title"), item.get("group"))
            if item.get("profiled") is False:
                sc["perfPass"] = False
                if "UNPROFILED" not in sc["rootCauseTags"]:
                    sc["rootCauseTags"].append("UNPROFILED")
                continue
            sc["coldSwitchMs"] = sc["coldSwitchMs"] if sc["coldSwitchMs"] is not None else _num(item.get("switchFirstFrameMs"))
            sc["warmSwitchMs"] = sc["warmSwitchMs"] if sc["warmSwitchMs"] is not None else _num(item.get("warmSwitchFirstFrameMs"))
            sc["firstImageReadyMs"] = sc["firstImageReadyMs"] if sc["firstImageReadyMs"] is not None else _num(item.get("firstImageReadyMs"))
            sc["allImagesReadyMs"] = sc["allImagesReadyMs"] if sc["allImagesReadyMs"] is not None else _num(item.get("allImagesReadyMs"))
            sc["p95FrameMs"] = sc["p95FrameMs"] if sc["p95FrameMs"] is not None else _num(item.get("switchP95FrameMs"))
            sc["maxFrameMs"] = sc["maxFrameMs"] if sc["maxFrameMs"] is not None else _num(item.get("switchMaxFrameMs"))
            sc["scrollP95Ms"] = sc["scrollP95Ms"] if sc["scrollP95Ms"] is not None else _num(item.get("scrollP95Ms"))
            sc["scrollMaxMs"] = sc["scrollMaxMs"] if sc["scrollMaxMs"] is not None else _num(item.get("scrollMaxMs"))
            sc["jankOver16Ms"] = sc["jankOver16Ms"] if sc["jankOver16Ms"] is not None else _inum(item.get("switchJankOver16Ms"))
            sc["jankOver32Ms"] = sc["jankOver32Ms"] if sc["jankOver32Ms"] is not None else _inum(item.get("switchJankOver32Ms"))
            sc["midScrollImageHandleChanges"] = (
                sc["midScrollImageHandleChanges"]
                if sc["midScrollImageHandleChanges"] is not None
                else _inum(item.get("midScrollImageHandleChanges"))
            )
            sla = item.get("slaStatus")
            if isinstance(sla, dict) and "allPass" in sla:
                sc["perfPass"] = bool(sla["allPass"])
            tags = item.get("rootCauseTags") or []
            if isinstance(tags, list):
                for t in tags:
                    ts = str(t).strip()
                    if ts and ts not in sc["rootCauseTags"]:
                        sc["rootCauseTags"].append(ts)

    if isinstance(visual_report, dict):
        v_screens = visual_report.get("screens") or visual_report.get("results") or []
        if isinstance(v_screens, list):
            for item in v_screens:
                if not isinstance(item, dict):
                    continue
                sid = _extract_screen_id(str(item.get("id") or item.get("screenId") or item.get("file") or ""))
                if not sid:
                    continue
                sc = ensure_screen(sid, item.get("title"))
                v_ok = item.get("passed")
                if v_ok is None and "status" in item:
                    v_ok = _normalize_status(item.get("status")) == "pass"
                if v_ok is None and "violations" in item and isinstance(item["violations"], list):
                    v_ok = len(item["violations"]) == 0
                if v_ok is not None:
                    sc["visualPass"] = bool(v_ok)
                if not v_ok and "VISUAL_READABILITY_ISSUE" not in sc["rootCauseTags"]:
                    sc["rootCauseTags"].append("VISUAL_READABILITY_ISSUE")

    for sid, rel_path in rel_shots.items():
        sc = ensure_screen(sid)
        if not sc["screenshot"]:
            sc["screenshot"] = rel_path

    ordered_ids = sorted(
        screens_by_id.keys(),
        key=lambda x: (0, int(x[1:])) if re.fullmatch(r"s\d+", x) else (1, x),
    )
    screens_list: list[dict[str, Any]] = []
    for sid in ordered_ids:
        sc = screens_by_id[sid]
        func_p = sc["functionalPass"]
        perf_p = sc["perfPass"]
        vis_p = sc["visualPass"]
        if func_p is False or vis_p is False:
            sc["status"] = "fail"
        elif perf_p is False or (sc["jankOver32Ms"] is not None and sc["jankOver32Ms"] > 0) or len(sc["rootCauseTags"]) > 0:
            sc["status"] = "warn"
        else:
            sc["status"] = "pass"
        screens_list.append(scrub_obj(sc))

    core_flows: list[dict[str, Any]] = []
    for spec in CORE_FLOW_SPECS:
        matched_flow = None
        for mf in manifest_flows:
            text_blob = f"{mf.get('id', '')} {mf.get('name', '')} {mf.get('title', '')}".lower()
            if any(kw.lower() in text_blob for kw in spec["keywords"]):
                matched_flow = mf
                break
        if matched_flow is not None:
            st = _normalize_status(matched_flow.get("status") or ("pass" if matched_flow.get("passed") else "fail"))
            core_flows.append({
                "id": spec["id"],
                "name": spec["name"],
                "description": spec["description"],
                "status": st,
                "assertionsPassed": _inum(matched_flow.get("assertionsPassed")),
                "assertionsTotal": _inum(matched_flow.get("assertionsTotal")),
                "latencyMs": _num(matched_flow.get("latencyMs") or matched_flow.get("firstFrameMs") or matched_flow.get("durationMs")),
                "note": scrub_text(str(matched_flow.get("note") or matched_flow.get("summary") or "来自 pocket_probe 全链路实测")),
            })
        else:
            rel_screens = [s for s in screens_list if s["id"] in spec["screenIds"]]
            if rel_screens:
                has_fail = any(s["status"] == "fail" for s in rel_screens)
                has_warn = any(s["status"] == "warn" for s in rel_screens)
                st = "fail" if has_fail else ("warn" if has_warn else "pass")
                lat_vals = [s["coldSwitchMs"] for s in rel_screens if s["coldSwitchMs"] is not None]
                ap = sum(s["assertionsPassed"] for s in rel_screens if s["assertionsPassed"] is not None)
                at = sum(s["assertionsTotal"] for s in rel_screens if s["assertionsTotal"] is not None)
                core_flows.append({
                    "id": spec["id"],
                    "name": spec["name"],
                    "description": spec["description"],
                    "status": st,
                    "assertionsPassed": ap if at > 0 else None,
                    "assertionsTotal": at if at > 0 else None,
                    "latencyMs": round(max(lat_vals), 2) if lat_vals else None,
                    "note": f"关联屏幕 {', '.join(s['id'] for s in rel_screens)} 实测聚合",
                })
            else:
                core_flows.append({
                    "id": spec["id"],
                    "name": spec["name"],
                    "description": spec["description"],
                    "status": "na",
                    "assertionsPassed": None,
                    "assertionsTotal": None,
                    "latencyMs": None,
                    "note": "该平台未产出此动线实测样本",
                })

    passed_screens = sum(1 for s in screens_list if s["status"] == "pass")
    warn_screens = sum(1 for s in screens_list if s["status"] == "warn")
    failed_screens = sum(1 for s in screens_list if s["status"] == "fail")

    func_eval = [s for s in screens_list if s["functionalPass"] is not None]
    perf_eval = [s for s in screens_list if s["perfPass"] is not None]
    vis_eval = [s for s in screens_list if s["visualPass"] is not None]

    ap_sum = sum(s["assertionsPassed"] or 0 for s in screens_list if s["assertionsTotal"])
    at_sum = sum(s["assertionsTotal"] or 0 for s in screens_list if s["assertionsTotal"])
    if at_sum > 0:
        func_rate = round(100.0 * ap_sum / at_sum, 1)
    elif func_eval:
        func_rate = round(100.0 * sum(1 for s in func_eval if s["functionalPass"]) / len(func_eval), 1)
    else:
        func_rate = None

    perf_rate = (
        round(100.0 * sum(1 for s in perf_eval if s["perfPass"]) / len(perf_eval), 1)
        if perf_eval
        else None
    )
    vis_rate = (
        round(100.0 * sum(1 for s in vis_eval if s["visualPass"]) / len(vis_eval), 1)
        if vis_eval
        else None
    )

    cold_vals = [s["coldSwitchMs"] for s in screens_list if s["coldSwitchMs"] is not None]
    cold_p95 = _percentile(cold_vals, 0.95)
    if cold_p95 is None and isinstance(perf_report, dict):
        cold_p95 = _num((perf_report.get("summary") or {}).get("coldSwitchFirstFrameP95Ms"))
    if cold_p95 is None and isinstance(bench_summary, dict):
        cold_p95 = _num(bench_summary.get("p95FrameMs") or bench_summary.get("p95Ms"))

    s01_cold = None
    for s in screens_list:
        if s["id"] == "s01" and s["coldSwitchMs"] is not None:
            s01_cold = s["coldSwitchMs"]
            break

    plat_status = _normalize_status(result_meta.get("status"))
    if plat_status == "na" and screens_list:
        plat_status = "fail" if failed_screens > 0 else ("warn" if warn_screens > 0 else "pass")
    elif plat_status == "pass" and failed_screens > 0:
        plat_status = "fail"

    return {
        "platform": platform,
        "label": meta["label"],
        "shortLabel": meta["shortLabel"],
        "status": plat_status,
        "executionMode": scrub_text(str(result_meta.get("executionMode") or meta["defaultMode"])),
        "executionModeLabel": scrub_text(str(result_meta.get("executionModeLabel") or meta["defaultModeLabel"])),
        "isRealGpu": bool(result_meta.get("isRealGpu", False)),
        "gpuNotice": scrub_text(str(result_meta.get("gpuNotice") or "云端 CI 模拟器/无头 FFI 模式（非真机 GPU）")),
        "reason": scrub_text(str(result_meta.get("reason") or "")),
        "durationSec": _num(result_meta.get("durationSec")),
        "runUrl": scrub_text(str(result_meta.get("runUrl") or "")),
        "hasAcceptanceManifest": isinstance(acc_manifest, dict),
        "summary": {
            "totalScreens": len(screens_list),
            "passedScreens": passed_screens,
            "warnScreens": warn_screens,
            "failedScreens": failed_screens,
            "screenshotCount": len(rel_shots),
            "functionalAssertionsPassed": ap_sum,
            "functionalAssertionsTotal": at_sum,
            "functionalPassRate": func_rate,
            "perfPassRate": perf_rate,
            "visualPassRate": vis_rate,
            "coldSwitchP95Ms": cold_p95,
            "s01ColdBootMs": s01_cold,
        },
        "coreFlows": core_flows,
        "screens": screens_list,
    }


def _ingest_ci_gates(ci_statuses_dir: Path | None) -> tuple[list[dict[str, Any]], dict[str, Path], str]:
    gates: list[dict[str, Any]] = []
    fallback_dirs: dict[str, Path] = {}
    discovered_ota = ""

    for branch, label in CI_GATE_LABELS.items():
        bdir = (ci_statuses_dir / branch) if ci_statuses_dir else None
        if bdir and bdir.is_dir():
            if branch == "ci-perf-audit-status":
                fallback_dirs["perf"] = bdir
            elif branch == "ci-ui-audit-status":
                fallback_dirs["visual"] = bdir

            st_json = _read_json_safe(bdir / "status.json")
            latest_json = _read_json_safe(bdir / "latest.json")
            tag_txt = (bdir / "release-tag.txt").read_text(encoding="utf-8").strip() if (bdir / "release-tag.txt").is_file() else ""
            if tag_txt and not discovered_ota:
                discovered_ota = tag_txt
            elif isinstance(latest_json, dict) and not discovered_ota:
                ver = latest_json.get("version") or ""
                bld = latest_json.get("build") or ""
                if ver and bld:
                    discovered_ota = f"v{ver}-b{bld}"

            if isinstance(st_json, dict):
                status = _normalize_status(st_json.get("status"))
                sha = str(st_json.get("sha") or st_json.get("sourceSha") or "")[:7]
                updated = str(st_json.get("updatedAt") or "")
                run_url = str(st_json.get("runUrl") or "")
                extra = ""
                if "screenshotCount" in st_json:
                    extra = f"{st_json['screenshotCount']} 屏截图"
                elif "profiledScreens" in st_json:
                    extra = f"{st_json['profiledScreens']} 屏性能剖析"
                gates.append({
                    "id": branch,
                    "label": label,
                    "status": status,
                    "sha": sha,
                    "updatedAt": updated,
                    "runUrl": scrub_text(run_url),
                    "detail": scrub_text(extra or status),
                })
            elif isinstance(latest_json, dict) or tag_txt:
                gates.append({
                    "id": branch,
                    "label": label,
                    "status": "pass",
                    "sha": ((bdir / "source-sha.txt").read_text(encoding="utf-8").strip()[:7] if (bdir / "source-sha.txt").is_file() else ""),
                    "updatedAt": str((latest_json or {}).get("publishedAt") or ""),
                    "runUrl": "",
                    "detail": scrub_text(tag_txt or "OTA 元数据已签名"),
                })
            else:
                gates.append({
                    "id": branch,
                    "label": label,
                    "status": "na",
                    "sha": "",
                    "updatedAt": "",
                    "runUrl": "",
                    "detail": "状态分支无 status.json",
                })
        else:
            gates.append({
                "id": branch,
                "label": label,
                "status": "na",
                "sha": "",
                "updatedAt": "",
                "runUrl": "",
                "detail": "未同步该门禁分支",
            })

    return gates, fallback_dirs, discovered_ota


def _update_history(
    history_file: Path | None,
    summary_payload: dict[str, Any],
    max_entries: int = 30,
) -> list[dict[str, Any]]:
    history: list[dict[str, Any]] = []
    if history_file and history_file.is_file():
        loaded = _read_json_safe(history_file)
        if isinstance(loaded, list):
            history = [scrub_obj(x) for x in loaded if isinstance(x, dict)]
        elif isinstance(loaded, dict) and isinstance(loaded.get("runs"), list):
            history = [scrub_obj(x) for x in loaded["runs"] if isinstance(x, dict)]

    ov = summary_payload["overview"]
    entry = {
        "timestamp": summary_payload["generatedAt"],
        "otaVersion": ov["otaVersion"],
        "sha": ov["shortSha"],
        "runId": ov["runId"],
        "s01ColdBootMs": ov["s01ColdBootMs"],
        "coldSwitchP95Ms": ov["coldSwitchP95Ms"],
        "overallPassRate": ov["overallPassRate"],
        "functionalPassRate": ov["functionalPassRate"],
        "perfPassRate": ov["perfPassRate"],
        "visualPassRate": ov["visualPassRate"],
        "platformsPassed": ov["platformsPassed"],
        "platformsTotal": ov["platformsTotal"],
    }

    if entry["runId"]:
        history = [h for h in history if str(h.get("runId") or "") != str(entry["runId"])]
    history.append(entry)
    return history[-max_entries:]


def verify_zero_leak_dir(out_dir: Path) -> list[str]:
    """Scan output directory for forbidden file types, private keys, tokens, or internal paths."""
    violations: list[str] = []
    if not out_dir.is_dir():
        return [f"Output directory does not exist: {out_dir}"]

    for path in sorted(out_dir.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(out_dir).as_posix()
        ext = path.suffix.lower()
        if ext in FORBIDDEN_EXTENSIONS:
            violations.append(f"Forbidden file extension in public output: {rel}")
            continue
        if ext in {".html", ".json", ".txt", ".css", ".js", ".svg", ".md"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pname, pat in FORBIDDEN_CONTENT_PATTERNS:
                m = pat.search(text)
                if m:
                    violations.append(f"Zero-leak pattern '{pname}' matched in {rel}")
        elif ext == ".png":
            raw = path.read_bytes()
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                violations.append(f"Invalid PNG header: {rel}")
            for bad_chunk in (b"tEXt", b"zTXt", b"iTXt", b"eXIf"):
                if bad_chunk in raw:
                    pos = 8
                    while pos + 8 <= len(raw):
                        clen = struct.unpack(">I", raw[pos : pos + 4])[0]
                        ctype = raw[pos + 4 : pos + 8]
                        if ctype == bad_chunk:
                            violations.append(f"Unstripped PNG metadata chunk {bad_chunk.decode()} in {rel}")
                            break
                        pos += 12 + clen
                        if ctype == b"IEND":
                            break
    return violations


def render_dashboard_html(summary: dict[str, Any], history: list[dict[str, Any]]) -> str:
    """Render a self-contained, responsive, zero-CDN Chinese Acceptance Dashboard HTML page."""
    summary_json = json.dumps(summary, ensure_ascii=False).replace("</", "<\\/")
    history_json = json.dumps(history, ensure_ascii=False).replace("</", "<\\/")
    ov = summary["overview"]
    title_ver = html.escape(str(ov.get("otaVersion") or "dev"))
    title_sha = html.escape(str(ov.get("shortSha") or "unknown"))

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>《山海无尽进化》全平台验收看板 · {title_ver} ({title_sha})</title>
  <style>
    :root {{
      --bg: #0c1413;
      --bg-elev: #131f1d;
      --bg-card: #182724;
      --bg-card-hover: #1e312d;
      --border: #273e39;
      --text: #eef3ef;
      --text-muted: #98aea6;
      --gold: #d9ae5b;
      --jade: #2ec28b;
      --jade-soft: rgba(46, 194, 139, 0.14);
      --amber: #f0ad4e;
      --amber-soft: rgba(240, 173, 78, 0.15);
      --red: #e55b50;
      --red-soft: rgba(229, 91, 80, 0.16);
      --na: #7d8f8a;
      --na-soft: rgba(125, 143, 138, 0.16);
      --radius: 12px;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.32);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #18302b 0%, var(--bg) 52%);
      color: var(--text);
      line-height: 1.5;
      min-height: 100vh;
    }}
    a {{ color: var(--gold); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .wrap {{ max-width: 1440px; margin: 0 auto; padding: 20px 18px 64px; }}
    .hero {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 16px;
      padding: 22px 24px; border-radius: 16px;
      background: linear-gradient(135deg, #162b26 0%, #101d1b 70%, #1d261c 100%);
      border: 1px solid var(--border); box-shadow: var(--shadow); margin-bottom: 18px;
    }}
    .hero h1 {{ margin: 0 0 6px; font-size: clamp(20px, 2.6vw, 28px); letter-spacing: 0.5px; color: #f6efe0; }}
    .hero-sub {{ color: var(--text-muted); font-size: 13px; display: flex; flex-wrap: wrap; gap: 12px; }}
    .pill {{
      display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px;
      border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid transparent;
    }}
    .pill-pass {{ background: var(--jade-soft); color: var(--jade); border-color: rgba(46,194,139,0.35); }}
    .pill-warn {{ background: var(--amber-soft); color: var(--amber); border-color: rgba(240,173,78,0.35); }}
    .pill-fail {{ background: var(--red-soft); color: var(--red); border-color: rgba(229,91,80,0.4); }}
    .pill-na {{ background: var(--na-soft); color: var(--na); border-color: rgba(125,143,138,0.35); }}
    .kpi-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px; margin-bottom: 18px;
    }}
    .kpi-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 16px 18px;
    }}
    .kpi-label {{ font-size: 12px; color: var(--text-muted); margin-bottom: 6px; }}
    .kpi-val {{ font-size: 26px; font-weight: 700; color: #f7f1e3; }}
    .kpi-sub {{ font-size: 12px; color: var(--text-muted); margin-top: 4px; }}
    .bar-track {{ height: 6px; border-radius: 999px; background: #0d1615; overflow: hidden; margin-top: 8px; }}
    .bar-fill {{ height: 100%; border-radius: 999px; background: var(--jade); transition: width 0.3s ease; }}
    .section-title {{
      font-size: 16px; font-weight: 700; color: #f3ead5; margin: 22px 0 10px;
      display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    }}
    .matrix-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 12px;
    }}
    .plat-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 14px 16px; cursor: pointer; transition: transform 0.15s ease, border-color 0.15s ease;
    }}
    .plat-card:hover {{ transform: translateY(-2px); border-color: var(--gold); }}
    .plat-card.active {{ border-color: var(--gold); box-shadow: 0 0 0 1px rgba(217,174,91,0.4); }}
    .plat-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }}
    .plat-mode {{ font-size: 12px; color: var(--text-muted); margin-bottom: 6px; }}
    .plat-notice {{
      font-size: 11px; color: #c7b48a; background: rgba(217,174,91,0.09);
      padding: 4px 8px; border-radius: 6px; margin-bottom: 8px;
    }}
    .plat-stats {{ display: flex; gap: 10px; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); }}
    .gate-strip {{
      display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px;
    }}
    .gate-chip {{
      background: var(--bg-elev); border: 1px solid var(--border); border-radius: 10px;
      padding: 8px 12px; font-size: 12px; display: flex; align-items: center; gap: 8px;
    }}
    .flows-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px;
    }}
    .flow-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius); padding: 14px 16px;
    }}
    .flow-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; }}
    .flow-desc {{ font-size: 12px; color: var(--text-muted); margin-bottom: 8px; }}
    .flow-meta {{ font-size: 12px; color: #d5e2dc; display: flex; gap: 10px; flex-wrap: wrap; }}
    .chart-box {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 16px; overflow-x: auto;
    }}
    .chart-legend {{ display: flex; gap: 16px; flex-wrap: wrap; font-size: 12px; color: var(--text-muted); margin-bottom: 10px; }}
    .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 5px; }}
    .toolbar {{
      display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between;
      background: var(--bg-elev); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 12px 14px; margin: 14px 0;
    }}
    .tabs, .filters {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
    .btn {{
      background: var(--bg-card); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 12px; font-size: 12px; cursor: pointer;
    }}
    .btn:hover {{ border-color: var(--gold); }}
    .btn.active {{ background: var(--gold); color: #121a18; border-color: var(--gold); font-weight: 700; }}
    .search-input {{
      background: #0d1615; color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 10px; font-size: 12px; min-width: 180px;
    }}
    .screen-grid {{
      display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 14px;
    }}
    .screen-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      overflow: hidden; display: flex; flex-direction: column; transition: border-color 0.15s ease;
    }}
    .screen-card.status-fail {{ border-color: rgba(229,91,80,0.65); }}
    .screen-card.status-warn {{ border-color: rgba(240,173,78,0.55); }}
    .shot-wrap {{
      position: relative; background: #0a1010; height: 220px; display: flex; align-items: center; justify-content: center;
      cursor: zoom-in; overflow: hidden; border-bottom: 1px solid var(--border);
    }}
    .shot-wrap img {{ max-width: 100%; max-height: 100%; object-fit: contain; display: block; }}
    .shot-empty {{ color: var(--text-muted); font-size: 12px; text-align: center; padding: 16px; }}
    .shot-badge {{ position: absolute; top: 8px; right: 8px; }}
    .shot-plat {{ position: absolute; top: 8px; left: 8px; background: rgba(12,20,19,0.82); color: #e2ebe6; padding: 2px 8px; border-radius: 6px; font-size: 11px; }}
    .screen-body {{ padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; flex: 1; }}
    .screen-head {{ display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }}
    .screen-id {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--gold); font-weight: 700; }}
    .screen-title {{ font-size: 14px; font-weight: 600; color: #f4efe2; }}
    .metrics-grid {{
      display: grid; grid-template-columns: repeat(2, 1fr); gap: 6px; font-size: 11px;
    }}
    .metric-cell {{
      background: #101b19; border: 1px solid #203430; border-radius: 6px; padding: 5px 8px;
      display: flex; justify-content: space-between; gap: 4px;
    }}
    .metric-cell span:first-child {{ color: var(--text-muted); }}
    .metric-cell strong {{ color: #eef3ef; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
    .tag-row {{ display: flex; flex-wrap: wrap; gap: 4px; }}
    .tag {{
      font-size: 10px; padding: 2px 6px; border-radius: 4px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      background: rgba(229,91,80,0.16); color: #ff9c94; border: 1px solid rgba(229,91,80,0.3);
    }}
    .tag.clean {{ background: rgba(46,194,139,0.12); color: var(--jade); border-color: rgba(46,194,139,0.28); }}
    .lightbox {{
      position: fixed; inset: 0; background: rgba(6, 10, 10, 0.9); z-index: 999;
      display: none; align-items: center; justify-content: center; padding: 18px;
    }}
    .lightbox.open {{ display: flex; }}
    .lb-panel {{
      background: var(--bg-elev); border: 1px solid var(--border); border-radius: 14px;
      max-width: 1180px; width: 100%; max-height: 92vh; overflow: auto; padding: 18px;
    }}
    .lb-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }}
    .lb-compare {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; }}
    .lb-shot-card {{ background: #0b1211; border: 1px solid var(--border); border-radius: 10px; padding: 10px; text-align: center; }}
    .lb-shot-card img {{ max-width: 100%; max-height: 62vh; object-fit: contain; border-radius: 6px; }}
    .footer {{
      margin-top: 32px; padding-top: 16px; border-top: 1px solid var(--border);
      font-size: 12px; color: var(--text-muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
    }}
    @media (max-width: 640px) {{
      .wrap {{ padding: 12px 10px 48px; }}
      .hero {{ padding: 16px; }}
      .shot-wrap {{ height: 190px; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="hero">
      <div>
        <h1>《山海无尽进化》全平台验收看板</h1>
        <div class="hero-sub">
          <span>OTA 版本：<strong id="h-ota"></strong></span>
          <span>构建 SHA：<strong id="h-sha"></strong></span>
          <span>分支：<strong id="h-ref"></strong></span>
          <span>更新时间：<strong id="h-time"></strong></span>
        </div>
      </div>
      <div id="h-badge"></div>
    </header>

    <section class="kpi-grid" id="kpi-grid"></section>

    <div class="section-title">
      <span>全平台验收矩阵（点击卡片切换平台详情）</span>
      <span style="font-size:12px;color:var(--text-muted)">所有云端非真机 GPU 平台均已如实标注运行模式</span>
    </div>
    <section class="matrix-grid" id="matrix-grid"></section>

    <div class="section-title"><span>现有 CI 门禁联动状态</span></div>
    <section class="gate-strip" id="gate-strip"></section>

    <div class="section-title">
      <span>五大核心动线验收面板</span>
      <span id="flows-plat-label" style="font-size:12px;color:var(--text-muted)"></span>
    </div>
    <section class="flows-grid" id="flows-grid"></section>

    <div class="section-title"><span>历史版本趋势（s01 冷启耗时 / 全站切页 P95 / 综合通过率）</span></div>
    <section class="chart-box" id="chart-box"></section>

    <div class="section-title">
      <span>全 App 屏幕验收卡片墙（支持点击大图灯箱与跨平台对比）</span>
      <span id="screen-count-label" style="font-size:12px;color:var(--text-muted)"></span>
    </div>
    <div class="toolbar">
      <div class="tabs" id="plat-tabs"></div>
      <div class="filters" id="group-filters"></div>
      <div class="filters">
        <button class="btn" id="btn-only-issues" type="button">仅看失败/告警</button>
        <input class="search-input" id="search-box" type="search" placeholder="搜索屏号 / 名称 / 根因标签…" />
      </div>
    </div>
    <section class="screen-grid" id="screen-grid"></section>

    <footer class="footer">
      <span>Zero-Leak 静态验收看板 · 仅含脱敏截图与聚合指标，不含任何私有源码或密钥</span>
      <span><a href="data/acceptance-summary.json" target="_blank" rel="noopener">JSON 汇总</a> · <a href="data/history.json" target="_blank" rel="noopener">历史趋势 JSON</a></span>
    </footer>
  </div>

  <div class="lightbox" id="lightbox" role="dialog" aria-modal="true">
    <div class="lb-panel">
      <div class="lb-head">
        <div>
          <strong id="lb-title" style="font-size:16px;color:#f7f1e3"></strong>
          <div id="lb-sub" style="font-size:12px;color:var(--text-muted)"></div>
        </div>
        <div style="display:flex;gap:8px">
          <button class="btn" id="lb-prev" type="button">← 上一屏</button>
          <button class="btn" id="lb-next" type="button">下一屏 →</button>
          <button class="btn" id="lb-close" type="button">关闭 (Esc)</button>
        </div>
      </div>
      <div class="lb-compare" id="lb-compare"></div>
    </div>
  </div>

  <script>
    const SUMMARY = {summary_json};
    const HISTORY = {history_json};

    const STATUS_LABELS = {{ pass: "通过", warn: "告警", fail: "失败", na: "N/A" }};
    const state = {{
      platform: SUMMARY.overview.defaultPlatform || "linux-x64",
      group: "ALL",
      onlyIssues: false,
      query: "",
      visibleScreens: [],
      lbIndex: -1,
    }};

    function esc(s) {{
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }}
    function pill(st, text) {{
      const k = ["pass", "warn", "fail", "na"].includes(st) ? st : "na";
      return `<span class="pill pill-${{k}}">${{esc(text || STATUS_LABELS[k])}}</span>`;
    }}
    function fmtMs(v) {{ return v == null ? "—" : `${{v}}ms`; }}
    function fmtPct(v) {{ return v == null ? "—" : `${{v}}%`; }}

    function renderHeaderAndKpis() {{
      const ov = SUMMARY.overview;
      document.getElementById("h-ota").textContent = ov.otaVersion || "未发布";
      document.getElementById("h-sha").textContent = ov.shortSha || "—";
      document.getElementById("h-ref").textContent = ov.sourceRef || "main";
      document.getElementById("h-time").textContent = (SUMMARY.generatedAt || "").replace("T", " ").replace("Z", " UTC");
      document.getElementById("h-badge").innerHTML = pill(ov.overallStatus, `总验收: ${{STATUS_LABELS[ov.overallStatus] || ov.overallStatus}}`);

      const kpis = [
        {{
          label: "综合通过率",
          val: fmtPct(ov.overallPassRate),
          sub: `功能 ${{fmtPct(ov.functionalPassRate)}} · 性能 ${{fmtPct(ov.perfPassRate)}} · 视觉 ${{fmtPct(ov.visualPassRate)}}`,
          pct: ov.overallPassRate || 0,
          color: (ov.overallPassRate || 0) >= 90 ? "var(--jade)" : ((ov.overallPassRate || 0) >= 70 ? "var(--amber)" : "var(--red)"),
        }},
        {{
          label: "平台矩阵覆盖",
          val: `${{ov.platformsPassed}} / ${{ov.platformsTotal}}`,
          sub: `告警 ${{ov.platformsWarn}} · 失败 ${{ov.platformsFailed}} · N/A ${{ov.platformsNa}}`,
          pct: ov.platformsTotal ? Math.round((ov.platformsPassed / ov.platformsTotal) * 100) : 0,
          color: "var(--gold)",
        }},
        {{
          label: "s01 冷启首帧 / 全站 P95",
          val: `${{fmtMs(ov.s01ColdBootMs)}}`,
          sub: `全站冷切 P95: ${{fmtMs(ov.coldSwitchP95Ms)}}（初始门禁 <= 45ms）`,
          pct: ov.coldSwitchP95Ms != null ? Math.min(100, Math.round((45 / Math.max(ov.coldSwitchP95Ms, 1)) * 100)) : 0,
          color: (ov.coldSwitchP95Ms != null && ov.coldSwitchP95Ms <= 45) ? "var(--jade)" : "var(--amber)",
        }},
        {{
          label: "脱敏截图与屏幕覆盖",
          val: `${{ov.totalScreenshots}} 张`,
          sub: `最高单平台覆盖 ${{ov.maxScreensCovered}} 屏 · 零源码泄露`,
          pct: Math.min(100, Math.round((ov.maxScreensCovered / 36) * 100)),
          color: "var(--jade)",
        }},
      ];
      document.getElementById("kpi-grid").innerHTML = kpis.map(k => `
        <div class="kpi-card">
          <div class="kpi-label">${{esc(k.label)}}</div>
          <div class="kpi-val">${{esc(k.val)}}</div>
          <div class="kpi-sub">${{esc(k.sub)}}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${{k.pct}}%;background:${{k.color}}"></div></div>
        </div>
      `).join("");
    }}

    function renderMatrix() {{
      const grid = document.getElementById("matrix-grid");
      grid.innerHTML = SUMMARY.platforms.map(p => {{
        const active = state.platform === p.platform ? "active" : "";
        const s = p.summary;
        return `
          <div class="plat-card ${{active}}" data-plat="${{esc(p.platform)}}">
            <div class="plat-head">
              <strong>${{esc(p.label)}}</strong>
              ${{pill(p.status)}}
            </div>
            <div class="plat-mode">${{esc(p.executionModeLabel)}}</div>
            <div class="plat-notice">${{esc(p.gpuNotice)}}</div>
            <div class="plat-stats">
              <span>屏幕: <strong>${{s.totalScreens}}</strong></span>
              <span>截图: <strong>${{s.screenshotCount}}</strong></span>
              <span>P95: <strong>${{fmtMs(s.coldSwitchP95Ms)}}</strong></span>
              <span>Manifest: <strong>${{p.hasAcceptanceManifest ? "已接入" : "兼容模式"}}</strong></span>
            </div>
            ${{p.reason ? `<div style="font-size:11px;color:var(--text-muted);margin-top:6px">说明：${{esc(p.reason)}}</div>` : ""}}
          </div>
        `;
      }}).join("");

      grid.querySelectorAll(".plat-card").forEach(el => {{
        el.addEventListener("click", () => {{
          state.platform = el.getAttribute("data-plat");
          state.group = "ALL";
          renderAllInteractive();
        }});
      }});
    }}

    function renderCiGates() {{
      const strip = document.getElementById("gate-strip");
      strip.innerHTML = (SUMMARY.ciGates || []).map(g => `
        <div class="gate-chip">
          ${{pill(g.status)}}
          <div>
            <div style="font-weight:600;color:#eef3ef">${{esc(g.label)}}</div>
            <div style="font-size:11px;color:var(--text-muted)">${{esc(g.id)}} · ${{esc(g.sha || "—")}} · ${{esc(g.detail || "")}}</div>
          </div>
        </div>
      `).join("");
    }}

    function getActivePlatform() {{
      return SUMMARY.platforms.find(p => p.platform === state.platform) || SUMMARY.platforms[0];
    }}

    function renderCoreFlows() {{
      const plat = getActivePlatform();
      document.getElementById("flows-plat-label").textContent = `当前平台：${{plat.label}}`;
      document.getElementById("flows-grid").innerHTML = (plat.coreFlows || []).map(f => `
        <div class="flow-card">
          <div class="flow-head">
            <strong>${{esc(f.name)}}</strong>
            ${{pill(f.status)}}
          </div>
          <div class="flow-desc">${{esc(f.description)}}</div>
          <div class="flow-meta">
            <span>断言：<strong>${{f.assertionsTotal ? `${{f.assertionsPassed}}/${{f.assertionsTotal}}` : "—"}}</strong></span>
            <span>首帧/耗时：<strong>${{fmtMs(f.latencyMs)}}</strong></span>
          </div>
          <div style="font-size:11px;color:var(--text-muted);margin-top:6px">${{esc(f.note || "")}}</div>
        </div>
      `).join("");
    }}

    function renderHistoryChart() {{
      const box = document.getElementById("chart-box");
      if (!HISTORY || HISTORY.length === 0) {{
        box.innerHTML = `<div style="color:var(--text-muted);font-size:13px">暂无历史构建趋势数据</div>`;
        return;
      }}
      const W = 960, H = 220, padL = 48, padR = 48, padT = 20, padB = 34;
      const plotW = W - padL - padR, plotH = H - padT - padB;
      const n = HISTORY.length;
      const maxMs = Math.max(60, ...HISTORY.map(h => Math.max(h.s01ColdBootMs || 0, h.coldSwitchP95Ms || 0)) ) * 1.15;
      const xAt = i => padL + (n === 1 ? plotW / 2 : (i / (n - 1)) * plotW);
      const yMs = v => padT + plotH - (Math.min(v, maxMs) / maxMs) * plotH;
      const yPct = v => padT + plotH - (Math.min(100, Math.max(0, v)) / 100) * plotH;

      function pathFor(extractor, yFn) {{
        let d = "";
        HISTORY.forEach((h, i) => {{
          const v = extractor(h);
          if (v == null) return;
          d += (d ? " L " : "M ") + `${{xAt(i).toFixed(1)}} ${{yFn(v).toFixed(1)}}`;
        }});
        return d;
      }}

      const pS01 = pathFor(h => h.s01ColdBootMs, yMs);
      const pP95 = pathFor(h => h.coldSwitchP95Ms, yMs);
      const pRate = pathFor(h => h.overallPassRate, yPct);

      const gridLines = [0, 0.25, 0.5, 0.75, 1].map(f => {{
        const y = padT + plotH * (1 - f);
        const msLbl = Math.round(maxMs * f);
        const pctLbl = Math.round(100 * f);
        return `
          <line x1="${{padL}}" y1="${{y}}" x2="${{W - padR}}" y2="${{y}}" stroke="#233733" stroke-dasharray="3 3" />
          <text x="${{padL - 8}}" y="${{y + 4}}" fill="#8aa198" font-size="10" text-anchor="end">${{msLbl}}ms</text>
          <text x="${{W - padR + 8}}" y="${{y + 4}}" fill="#8aa198" font-size="10" text-anchor="start">${{pctLbl}}%</text>
        `;
      }}).join("");

      const xLabels = HISTORY.map((h, i) => {{
        if (n > 10 && i % Math.ceil(n / 8) !== 0 && i !== n - 1) return "";
        const lbl = h.otaVersion || h.sha || `#${{i + 1}}`;
        return `<text x="${{xAt(i)}}" y="${{H - 10}}" fill="#98aea6" font-size="10" text-anchor="middle">${{esc(lbl)}}</text>`;
      }}).join("");

      const dots = HISTORY.map((h, i) => {{
        const x = xAt(i);
        let out = "";
        if (h.s01ColdBootMs != null) out += `<circle cx="${{x}}" cy="${{yMs(h.s01ColdBootMs)}}" r="3.5" fill="#d9ae5b"><title>${{esc(h.otaVersion)}} s01冷启: ${{h.s01ColdBootMs}}ms</title></circle>`;
        if (h.coldSwitchP95Ms != null) out += `<circle cx="${{x}}" cy="${{yMs(h.coldSwitchP95Ms)}}" r="3.5" fill="#5bc0de"><title>${{esc(h.otaVersion)}} 切页P95: ${{h.coldSwitchP95Ms}}ms</title></circle>`;
        if (h.overallPassRate != null) out += `<circle cx="${{x}}" cy="${{yPct(h.overallPassRate)}}" r="3.5" fill="#2ec28b"><title>${{esc(h.otaVersion)}} 通过率: ${{h.overallPassRate}}%</title></circle>`;
        return out;
      }}).join("");

      box.innerHTML = `
        <div class="chart-legend">
          <span><i class="dot" style="background:#d9ae5b"></i>s01 冷启耗时 (ms)</span>
          <span><i class="dot" style="background:#5bc0de"></i>全站切页 P95 (ms)</span>
          <span><i class="dot" style="background:#2ec28b"></i>综合通过率 (%)</span>
        </div>
        <svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%;min-width:560px;height:auto;display:block">
          ${{gridLines}}
          ${{pS01 ? `<path d="${{pS01}}" fill="none" stroke="#d9ae5b" stroke-width="2.2" />` : ""}}
          ${{pP95 ? `<path d="${{pP95}}" fill="none" stroke="#5bc0de" stroke-width="2.2" />` : ""}}
          ${{pRate ? `<path d="${{pRate}}" fill="none" stroke="#2ec28b" stroke-width="2.2" stroke-dasharray="5 3" />` : ""}}
          ${{dots}}
          ${{xLabels}}
        </svg>
      `;
    }}

    function renderToolbarAndScreens() {{
      const plat = getActivePlatform();
      const tabsEl = document.getElementById("plat-tabs");
      tabsEl.innerHTML = SUMMARY.platforms.map(p => `
        <button class="btn ${{p.platform === state.platform ? "active" : ""}}" data-plat="${{esc(p.platform)}}" type="button">
          ${{esc(p.shortLabel)}} (${{p.summary.totalScreens}})
        </button>
      `).join("");
      tabsEl.querySelectorAll("button").forEach(btn => {{
        btn.addEventListener("click", () => {{
          state.platform = btn.getAttribute("data-plat");
          state.group = "ALL";
          renderAllInteractive();
        }});
      }});

      const groups = ["ALL", ...Array.from(new Set((plat.screens || []).map(s => s.group || "其他界面")))];
      const grpEl = document.getElementById("group-filters");
      grpEl.innerHTML = groups.map(g => `
        <button class="btn ${{g === state.group ? "active" : ""}}" data-grp="${{esc(g)}}" type="button">
          ${{g === "ALL" ? "全部分组" : esc(g)}}
        </button>
      `).join("");
      grpEl.querySelectorAll("button").forEach(btn => {{
        btn.addEventListener("click", () => {{
          state.group = btn.getAttribute("data-grp");
          renderToolbarAndScreens();
        }});
      }});

      const issueBtn = document.getElementById("btn-only-issues");
      issueBtn.classList.toggle("active", state.onlyIssues);

      const q = state.query.trim().toLowerCase();
      const filtered = (plat.screens || []).filter(s => {{
        if (state.group !== "ALL" && s.group !== state.group) return false;
        if (state.onlyIssues && s.status === "pass") return false;
        if (q) {{
          const hay = `${{s.id}} ${{s.title}} ${{s.group}} ${{(s.rootCauseTags || []).join(" ")}}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }}
        return true;
      }});
      state.visibleScreens = filtered;
      document.getElementById("screen-count-label").textContent = `显示 ${{filtered.length}} / ${{(plat.screens || []).length}} 屏`;

      const grid = document.getElementById("screen-grid");
      if (filtered.length === 0) {{
        grid.innerHTML = `<div class="kpi-card" style="grid-column:1/-1;text-align:center;color:var(--text-muted)">
          当前平台或筛选条件下暂无屏幕验收卡片（${{esc(plat.reason || plat.gpuNotice)}}）
        </div>`;
        return;
      }}

      grid.innerHTML = filtered.map((s, idx) => {{
        const assertTxt = s.assertionsTotal ? `${{s.assertionsPassed}}/${{s.assertionsTotal}}` : (s.functionalPass === true ? "通过" : (s.functionalPass === false ? "失败" : "—"));
        const tagsHtml = (s.rootCauseTags && s.rootCauseTags.length)
          ? s.rootCauseTags.map(t => `<span class="tag">${{esc(t)}}</span>`).join("")
          : `<span class="tag clean">CLEAN_60FPS</span>`;
        return `
          <article class="screen-card status-${{esc(s.status)}}">
            <div class="shot-wrap" data-idx="${{idx}}">
              <span class="shot-plat">${{esc(plat.shortLabel)}}</span>
              <span class="shot-badge">${{pill(s.status)}}</span>
              ${{s.screenshot
                ? `<img src="${{esc(s.screenshot)}}" alt="${{esc(s.id)}} ${{esc(s.title)}}" loading="lazy" />`
                : `<div class="shot-empty">无该屏截图<br/>(${{esc(plat.executionMode)}})</div>`
              }}
            </div>
            <div class="screen-body">
              <div class="screen-head">
                <span class="screen-id">${{esc(s.id.toUpperCase())}}</span>
                <span class="screen-title">${{esc(s.title)}}</span>
              </div>
              <div class="metrics-grid">
                <div class="metric-cell"><span>功能断言</span><strong>${{esc(assertTxt)}}</strong></div>
                <div class="metric-cell"><span>冷切 / 热切</span><strong>${{fmtMs(s.coldSwitchMs)}} / ${{fmtMs(s.warmSwitchMs)}}</strong></div>
                <div class="metric-cell"><span>首图 / 全图</span><strong>${{fmtMs(s.firstImageReadyMs)}} / ${{fmtMs(s.allImagesReadyMs)}}</strong></div>
                <div class="metric-cell"><span>P95 / Max</span><strong>${{fmtMs(s.p95FrameMs)}} / ${{fmtMs(s.maxFrameMs)}}</strong></div>
                <div class="metric-cell"><span>滚动 P95</span><strong>${{fmtMs(s.scrollP95Ms)}}</strong></div>
                <div class="metric-cell"><span>掉帧(&gt;32ms)</span><strong>${{s.jankOver32Ms == null ? "—" : s.jankOver32Ms}}</strong></div>
              </div>
              <div class="tag-row">${{tagsHtml}}</div>
            </div>
          </article>
        `;
      }}).join("");

      grid.querySelectorAll(".shot-wrap").forEach(el => {{
        el.addEventListener("click", () => openLightbox(Number(el.getAttribute("data-idx"))));
      }});
    }}

    function openLightbox(idx) {{
      if (idx < 0 || idx >= state.visibleScreens.length) return;
      state.lbIndex = idx;
      const sc = state.visibleScreens[idx];
      document.getElementById("lb-title").textContent = `${{sc.id.toUpperCase()}} · ${{sc.title}}`;
      document.getElementById("lb-sub").textContent = `分组: ${{sc.group}} · 冷切 ${{fmtMs(sc.coldSwitchMs)}} · 热切 ${{fmtMs(sc.warmSwitchMs)}} · P95 ${{fmtMs(sc.p95FrameMs)}} · 首图/全图 ${{fmtMs(sc.firstImageReadyMs)}}/${{fmtMs(sc.allImagesReadyMs)}}`;

      const compareCards = [];
      SUMMARY.platforms.forEach(p => {{
        const match = (p.screens || []).find(item => item.id === sc.id);
        if (match && match.screenshot) {{
          compareCards.push(`
            <div class="lb-shot-card">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
                <strong>${{esc(p.label)}}</strong>
                ${{pill(match.status)}}
              </div>
              <img src="${{esc(match.screenshot)}}" alt="${{esc(p.label)}} ${{esc(sc.id)}}" />
              <div style="font-size:11px;color:var(--text-muted);margin-top:8px">
                ${{esc(p.executionModeLabel)}} · 冷切 ${{fmtMs(match.coldSwitchMs)}} · P95 ${{fmtMs(match.p95FrameMs)}}
              </div>
            </div>
          `);
        }}
      }});
      document.getElementById("lb-compare").innerHTML = compareCards.length
        ? compareCards.join("")
        : `<div class="shot-empty">当前屏幕暂无可对比的截图文件</div>`;
      document.getElementById("lightbox").classList.add("open");
    }}

    function closeLightbox() {{
      document.getElementById("lightbox").classList.remove("open");
    }}

    function renderAllInteractive() {{
      renderMatrix();
      renderCoreFlows();
      renderToolbarAndScreens();
    }}

    document.getElementById("btn-only-issues").addEventListener("click", () => {{
      state.onlyIssues = !state.onlyIssues;
      renderToolbarAndScreens();
    }});
    document.getElementById("search-box").addEventListener("input", e => {{
      state.query = e.target.value || "";
      renderToolbarAndScreens();
    }});
    document.getElementById("lb-close").addEventListener("click", closeLightbox);
    document.getElementById("lb-prev").addEventListener("click", () => openLightbox((state.lbIndex - 1 + state.visibleScreens.length) % state.visibleScreens.length));
    document.getElementById("lb-next").addEventListener("click", () => openLightbox((state.lbIndex + 1) % state.visibleScreens.length));
    document.getElementById("lightbox").addEventListener("click", e => {{
      if (e.target.id === "lightbox") closeLightbox();
    }});
    document.addEventListener("keydown", e => {{
      if (!document.getElementById("lightbox").classList.contains("open")) return;
      if (e.key === "Escape") closeLightbox();
      if (e.key === "ArrowLeft") openLightbox((state.lbIndex - 1 + state.visibleScreens.length) % state.visibleScreens.length);
      if (e.key === "ArrowRight") openLightbox((state.lbIndex + 1) % state.visibleScreens.length);
    }});

    renderHeaderAndKpis();
    renderCiGates();
    renderHistoryChart();
    renderAllInteractive();
  </script>
</body>
</html>
"""


def build_dashboard(
    inputs_dir: Path,
    out_dir: Path,
    ci_statuses_dir: Path | None = None,
    history_file: Path | None = None,
    source_sha: str = "",
    source_ref: str = "main",
    ota_version: str = "",
    run_id: str = "",
    run_url: str = "",
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    screenshots_root = out_dir / "screenshots"
    data_dir = out_dir / "data"
    screenshots_root.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    ci_gates, fallback_dirs, discovered_ota = _ingest_ci_gates(ci_statuses_dir)
    resolved_ota = ota_version or discovered_ota or "未发布"

    platforms_payload: list[dict[str, Any]] = []
    for plat in PLATFORMS_ORDER:
        pdir = inputs_dir / plat
        platforms_payload.append(
            _ingest_platform(
                plat,
                pdir if pdir.is_dir() else None,
                screenshots_root,
                fallback_ci_artifacts=fallback_dirs,
            )
        )

    plat_passed = sum(1 for p in platforms_payload if p["status"] == "pass")
    plat_warn = sum(1 for p in platforms_payload if p["status"] == "warn")
    plat_failed = sum(1 for p in platforms_payload if p["status"] == "fail")
    plat_na = sum(1 for p in platforms_payload if p["status"] == "na")

    if plat_failed > 0:
        overall_status = "fail"
    elif plat_warn > 0:
        overall_status = "warn"
    elif plat_passed > 0:
        overall_status = "pass"
    else:
        overall_status = "na"

    default_plat = max(platforms_payload, key=lambda p: (p["summary"]["totalScreens"], p["summary"]["screenshotCount"]))["platform"]
    primary = next(p for p in platforms_payload if p["platform"] == default_plat)

    func_rates = [p["summary"]["functionalPassRate"] for p in platforms_payload if p["summary"]["functionalPassRate"] is not None]
    perf_rates = [p["summary"]["perfPassRate"] for p in platforms_payload if p["summary"]["perfPassRate"] is not None]
    vis_rates = [p["summary"]["visualPassRate"] for p in platforms_payload if p["summary"]["visualPassRate"] is not None]

    avg_func = round(sum(func_rates) / len(func_rates), 1) if func_rates else None
    avg_perf = round(sum(perf_rates) / len(perf_rates), 1) if perf_rates else None
    avg_vis = round(sum(vis_rates) / len(vis_rates), 1) if vis_rates else None
    avail_rates = [r for r in (avg_func, avg_perf, avg_vis) if r is not None]
    overall_pass_rate = round(sum(avail_rates) / len(avail_rates), 1) if avail_rates else None

    total_screenshots = sum(p["summary"]["screenshotCount"] for p in platforms_payload)
    max_screens = max((p["summary"]["totalScreens"] for p in platforms_payload), default=0)

    summary_payload: dict[str, Any] = {
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overview": {
            "otaVersion": scrub_text(resolved_ota),
            "sourceSha": scrub_text(source_sha),
            "shortSha": scrub_text(source_sha[:7] if source_sha else "unknown"),
            "sourceRef": scrub_text(source_ref or "main"),
            "runId": scrub_text(run_id),
            "runUrl": scrub_text(run_url),
            "overallStatus": overall_status,
            "overallPassRate": overall_pass_rate,
            "functionalPassRate": avg_func,
            "perfPassRate": avg_perf,
            "visualPassRate": avg_vis,
            "platformsTotal": len(platforms_payload),
            "platformsPassed": plat_passed,
            "platformsWarn": plat_warn,
            "platformsFailed": plat_failed,
            "platformsNa": plat_na,
            "totalScreenshots": total_screenshots,
            "maxScreensCovered": max_screens,
            "s01ColdBootMs": primary["summary"]["s01ColdBootMs"],
            "coldSwitchP95Ms": primary["summary"]["coldSwitchP95Ms"],
            "defaultPlatform": default_plat,
        },
        "ciGates": ci_gates,
        "platforms": platforms_payload,
    }

    history = _update_history(history_file, summary_payload)

    (data_dir / "acceptance-summary.json").write_text(
        json.dumps(summary_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (data_dir / "history.json").write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(
        render_dashboard_html(summary_payload, history),
        encoding="utf-8",
    )
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    violations = verify_zero_leak_dir(out_dir)
    if violations:
        raise RuntimeError("Zero-leak verification failed:\n  - " + "\n  - ".join(violations))

    return summary_payload


def run_self_test() -> None:
    """Simulate a 5-platform acceptance run, verify HTML/JSON/screenshots, links, and zero-leak guard."""
    with tempfile.TemporaryDirectory(prefix="endlessinvok_acceptance_selftest_") as tmp:
        root = Path(tmp)
        inputs_dir = root / "inputs"
        ci_dir = root / "ci-statuses"
        out_dir = root / "gh-pages"

        # 1) Linux x64: full 36 screens + Track A acceptance-manifest.json + perf + visual + PNGs
        linux_dir = inputs_dir / "linux-x64"
        (linux_dir / "screenshots").mkdir(parents=True)
        manifest_screens = []
        perf_screens = []
        visual_screens = []
        for idx, (sid, title, group) in enumerate(DEFAULT_SCREEN_CATALOG):
            png_bytes = make_minimal_png(120, 220, ((28 + idx * 5) % 255, (72 + idx * 3) % 255, 64))
            (linux_dir / "screenshots" / f"{sid}_{group}.png").write_bytes(png_bytes)
            cold_ms = 18.4 if sid == "s01" else round(14.0 + (idx % 9) * 2.1, 2)
            warm_ms = 6.8 if sid in ("s04", "s07", "s08", "s10", "s13", "s24", "s26", "s32") else None
            jank32 = 1 if sid == "s26" else 0
            tags = ["JS_SYNC_MOUNT_SPIKE"] if sid == "s26" else []
            manifest_screens.append({
                "id": sid,
                "title": title,
                "group": group,
                "assertionsPassed": 6 if sid != "s26" else 5,
                "assertionsTotal": 6,
                "screenshot": f"screenshots/{sid}_{group}.png",
                "metrics": {
                    "coldSwitchMs": cold_ms,
                    "warmSwitchMs": warm_ms,
                    "firstImageReadyMs": round(24.0 + (idx % 6) * 5.5, 2),
                    "allImagesReadyMs": round(98.0 + (idx % 7) * 18.0, 2),
                    "p95FrameMs": round(11.2 + (idx % 5) * 1.3, 2),
                    "maxFrameMs": round(cold_ms + 3.2, 2),
                    "scrollP95Ms": round(10.4 + (idx % 4) * 1.5, 2),
                    "jankOver32Ms": jank32,
                },
                "rootCauseTags": tags,
            })
            perf_screens.append({
                "id": sid,
                "title": title,
                "group": group,
                "profiled": True,
                "switchFirstFrameMs": cold_ms,
                "warmSwitchFirstFrameMs": warm_ms,
                "switchP95FrameMs": round(11.2 + (idx % 5) * 1.3, 2),
                "switchMaxFrameMs": round(cold_ms + 3.2, 2),
                "switchJankOver32Ms": jank32,
                "firstImageReadyMs": round(24.0 + (idx % 6) * 5.5, 2),
                "allImagesReadyMs": round(98.0 + (idx % 7) * 18.0, 2),
                "slaStatus": {"allPass": sid != "s26"},
                "rootCauseTags": tags,
                "sourceHint": "src/ui/battle-arena.tsx",
            })
            visual_screens.append({"id": sid, "passed": True})

        (linux_dir / "platform-result.json").write_text(json.dumps({
            "platform": "linux-x64",
            "status": "warn",
            "executionMode": "headless-ffi-software-raster",
            "executionModeLabel": "Ubuntu 无头 Flutter FFI + Pocket QuickJS（软件光栅）",
            "isRealGpu": False,
            "gpuNotice": "Ubuntu 云端无真机 GPU，采用软件光栅与无头 FFI",
            "reason": "s26 存在 1 条断言告警（模拟数据）",
            "durationSec": 245.3,
        }), encoding="utf-8")
        (linux_dir / "acceptance-manifest.json").write_text(json.dumps({
            "schemaVersion": 1,
            "platform": "linux-x64",
            "screens": manifest_screens,
            "coreFlows": [
                {"id": "home_cold_boot", "name": "首页冷启与灵兽首帧", "status": "pass", "assertionsPassed": 8, "assertionsTotal": 8, "latencyMs": 18.4},
                {"id": "auto_kill_loop", "name": "自动杀敌循环", "status": "pass", "assertionsPassed": 10, "assertionsTotal": 10, "latencyMs": 14.2},
                {"id": "fusion_altar", "name": "融合祭坛", "status": "pass", "assertionsPassed": 9, "assertionsTotal": 9, "latencyMs": 22.1},
                {"id": "campaign_push", "name": "推图", "status": "pass", "assertionsPassed": 7, "assertionsTotal": 7, "latencyMs": 19.6},
                {"id": "battle_arena", "name": "演武场", "status": "warn", "assertionsPassed": 11, "assertionsTotal": 12, "latencyMs": 31.8},
            ],
        }), encoding="utf-8")
        (linux_dir / "full_app_perf_report.json").write_text(json.dumps({"screens": perf_screens}), encoding="utf-8")
        (linux_dir / "ui_readability_audit_report.json").write_text(json.dumps({"screens": visual_screens}), encoding="utf-8")

        # 2) Android: APK build + host verify
        android_dir = inputs_dir / "android"
        android_dir.mkdir(parents=True)
        (android_dir / "platform-result.json").write_text(json.dumps({
            "platform": "android",
            "status": "pass",
            "executionMode": "apk-build-and-host-verify",
            "executionModeLabel": "Android APK 构建 + Pocket 原生 .so 校验",
            "isRealGpu": False,
            "gpuNotice": "云端构建 APK 并校验 libpocket_flutter.so 与宿主单测（无真机 GPU）",
            "reason": "APK 构建与宿主测试通过",
        }), encoding="utf-8")

        # 3) macOS arm64: desktop FFI + 3 screenshots
        mac_dir = inputs_dir / "macos-arm64"
        (mac_dir / "screenshots").mkdir(parents=True)
        for sid in ("s01", "s13", "s24"):
            (mac_dir / "screenshots" / f"{sid}_mac.png").write_bytes(make_minimal_png(120, 220, (44, 92, 84)))
        (mac_dir / "platform-result.json").write_text(json.dumps({
            "platform": "macos-arm64",
            "status": "pass",
            "executionMode": "macos-arm64-ffi-desktop",
            "executionModeLabel": "macOS Apple Silicon 原生/FFI 桌面",
            "isRealGpu": False,
            "gpuNotice": "macOS 云端虚拟化 Runner（非真机移动 GPU）",
            "reason": "3 屏冒烟与 pocket_probe 通过",
        }), encoding="utf-8")

        # 4) iOS Simulator: simulator boot screenshot
        ios_dir = inputs_dir / "ios-sim"
        (ios_dir / "screenshots").mkdir(parents=True)
        (ios_dir / "screenshots" / "s01_ios_sim.png").write_bytes(make_minimal_png(120, 220, (36, 68, 96)))
        (ios_dir / "platform-result.json").write_text(json.dumps({
            "platform": "ios-sim",
            "status": "pass",
            "executionMode": "ios-simulator-software-metal",
            "executionModeLabel": "Xcode iOS Simulator 构建与启动截屏",
            "isRealGpu": False,
            "gpuNotice": "iOS Simulator 渲染（非 iPhone 真机 GPU）",
            "reason": "Runner.app C-ABI 符号与 Simulator 首屏启动校验通过",
        }), encoding="utf-8")

        # 5) Windows x64: pocket_probe real run + honest Flutter FFI N/A note
        win_dir = inputs_dir / "windows-x64"
        (win_dir / "screenshots").mkdir(parents=True)
        (win_dir / "screenshots" / "s01_win_probe.png").write_bytes(make_minimal_png(120, 220, (66, 54, 42)))
        (win_dir / "platform-result.json").write_text(json.dumps({
            "platform": "windows-x64",
            "status": "warn",
            "executionMode": "pocket-probe-win32-x64",
            "executionModeLabel": "Windows x64 Pocket Probe（Flutter FFI DLL 未内置）",
            "isRealGpu": False,
            "gpuNotice": "Windows 云端运行 pocket_probe 全链路；Flutter 桌面 FFI 库未随 open-sdk 提供，已如实标注",
            "reason": "pocket_probe 通过；Windows Flutter FFI 暂不支持，未假绿",
        }), encoding="utf-8")

        for branch in CI_GATE_LABELS:
            bdir = ci_dir / branch
            bdir.mkdir(parents=True)
            (bdir / "status.json").write_text(json.dumps({
                "status": "success",
                "sha": "f49b9ecab6d820cd99e30f37bc6e29837ebb6f3c",
                "updatedAt": "2026-12-27T13:00:00Z",
                "screenshotCount": 36 if branch == "ci-ui-audit-status" else 0,
            }), encoding="utf-8")
        (ci_dir / "ci-release-ota" / "release-tag.txt").write_text("v1.2.0-b204\n", encoding="utf-8")

        hist_file = root / "prev_history.json"
        hist_file.write_text(json.dumps([
            {"timestamp": "2026-12-24T12:00:00Z", "otaVersion": "v1.2.0-b201", "sha": "aaa1111", "runId": "101", "s01ColdBootMs": 28.5, "coldSwitchP95Ms": 41.2, "overallPassRate": 91.5},
            {"timestamp": "2026-12-25T12:00:00Z", "otaVersion": "v1.2.0-b202", "sha": "bbb2222", "runId": "102", "s01ColdBootMs": 24.1, "coldSwitchP95Ms": 36.8, "overallPassRate": 94.0},
            {"timestamp": "2026-12-26T12:00:00Z", "otaVersion": "v1.2.0-b203", "sha": "ccc3333", "runId": "103", "s01ColdBootMs": 21.0, "coldSwitchP95Ms": 33.4, "overallPassRate": 96.2},
        ]), encoding="utf-8")

        summary = build_dashboard(
            inputs_dir=inputs_dir,
            out_dir=out_dir,
            ci_statuses_dir=ci_dir,
            history_file=hist_file,
            source_sha="f49b9ecab6d820cd99e30f37bc6e29837ebb6f3c",
            source_ref="main",
            ota_version="v1.2.0-b204",
            run_id="104",
            run_url="",
        )

        assert (out_dir / "index.html").is_file()
        assert (out_dir / "data" / "acceptance-summary.json").is_file()
        assert (out_dir / "data" / "history.json").is_file()
        assert (out_dir / ".nojekyll").is_file()

        html_text = (out_dir / "index.html").read_text(encoding="utf-8")
        for needle in (
            "《山海无尽进化》全平台验收看板",
            "v1.2.0-b204",
            "f49b9ec",
            "五大核心动线验收面板",
            "历史版本趋势",
            "仅看失败/告警",
            "Zero-Leak",
        ):
            assert needle in html_text, f"Missing '{needle}' in generated index.html"
        assert "src/ui/battle-arena.tsx" not in html_text, "Private sourceHint leaked into HTML!"

        shot_links = 0
        for p in summary["platforms"]:
            for sc in p["screens"]:
                if sc.get("screenshot"):
                    shot_path = out_dir / sc["screenshot"]
                    assert shot_path.is_file(), f"Broken screenshot link: {sc['screenshot']}"
                    shot_links += 1
        assert shot_links >= 41, f"Expected >= 41 verified screenshot links, got {shot_links}"

        hist_loaded = json.loads((out_dir / "data" / "history.json").read_text(encoding="utf-8"))
        assert len(hist_loaded) == 4, f"Expected 4 history points, got {len(hist_loaded)}"

        leak_file = out_dir / "data" / "leak_test.json"
        leak_file.write_text('{"bad":"ghp_1234567890abcdefghijklmnop"}', encoding="utf-8")
        neg_violations = verify_zero_leak_dir(out_dir)
        assert any("github_token" in v for v in neg_violations), f"Zero-leak scanner missed token: {neg_violations}"
        leak_file.unlink()

        assert verify_zero_leak_dir(out_dir) == []

    print(
        f"[build_acceptance_dashboard] SELF-TEST PASS "
        f"(5 platforms, {summary['overview']['maxScreensCovered']} screens, {shot_links} screenshots, 4 history points, zero-leak verified)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build zero-leak EndlessInvok Acceptance Dashboard")
    parser.add_argument("--inputs-dir", type=Path, help="Directory with per-platform acceptance artifacts")
    parser.add_argument("--ci-statuses-dir", type=Path, help="Optional directory with synced CI status branches")
    parser.add_argument("--history-file", type=Path, help="Optional previous data/history.json")
    parser.add_argument("--out-dir", type=Path, help="Output directory for static gh-pages site")
    parser.add_argument("--source-sha", default="", help="Source commit SHA")
    parser.add_argument("--source-ref", default="main", help="Source git ref")
    parser.add_argument("--ota-version", default="", help="Current OTA version tag")
    parser.add_argument("--run-id", default="", help="GitHub Actions run ID")
    parser.add_argument("--run-url", default="", help="GitHub Actions run URL")
    parser.add_argument("--verify-zero-leak", type=Path, help="Run zero-leak scan on a directory and exit")
    parser.add_argument("--self-test", action="store_true", help="Run built-in multi-platform self-test")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0

    if args.verify_zero_leak:
        violations = verify_zero_leak_dir(args.verify_zero_leak)
        if violations:
            print("[zero-leak] FAILED:\n  - " + "\n  - ".join(violations), file=sys.stderr)
            return 1
        print(f"[zero-leak] PASS: {args.verify_zero_leak}")
        return 0

    if not args.inputs_dir or not args.out_dir:
        parser.error("--inputs-dir and --out-dir are required unless --self-test or --verify-zero-leak is passed")

    summary = build_dashboard(
        inputs_dir=args.inputs_dir,
        out_dir=args.out_dir,
        ci_statuses_dir=args.ci_statuses_dir,
        history_file=args.history_file,
        source_sha=args.source_sha,
        source_ref=args.source_ref,
        ota_version=args.ota_version,
        run_id=args.run_id,
        run_url=args.run_url,
    )
    ov = summary["overview"]
    print(
        f"[build_acceptance_dashboard] Built static dashboard in {args.out_dir} | "
        f"OTA={ov['otaVersion']} SHA={ov['shortSha']} status={ov['overallStatus']} "
        f"passRate={ov['overallPassRate']}% screenshots={ov['totalScreenshots']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
