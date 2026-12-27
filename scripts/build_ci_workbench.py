#!/usr/bin/env python3
"""
《山海异兽传》CI 运维工作台静态站点生成器 (Zero-Leak)
`scripts/build_ci_workbench.py`

目标仓库: CodeEagle/endlessinvok-ci (gh-pages)
设计原则:
  1. 零泄漏（Zero-Leak Public Repo）：严禁包含任何私仓源码、私密路径、令牌、
     内部会话 ID、私钥或未脱敏日志；仅展示公开可发布的汇总指标、OTA 版本、
     公开 GitHub Actions 流水线状态与公开链接。
  2. 视觉统一：沿用暖宣深墨/青绿山海国风高对比度暗色工作台设计（零外部 CDN）。
  3. 子看板兼容：自动检测并兼容 `<out-dir>/acceptance/data/acceptance-summary.json`，
     且前端支持渐进式读取 `./acceptance/data/acceptance-summary.json`。

用法:
  python3 scripts/build_ci_workbench.py \\
    --source-target source-target.json \\
    --out-dir /tmp/ci-workbench-site \\
    [--repo CodeEagle/endlessinvok-ci] \\
    [--releases-repo CodeEagle/endlessinvok-releases] \\
    [--offline]

  python3 scripts/build_ci_workbench.py --verify-zero-leak <dir>
  python3 scripts/build_ci_workbench.py --self-test
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_CI_REPO = "CodeEagle/endlessinvok-ci"
DEFAULT_RELEASES_REPO = "CodeEagle/endlessinvok-releases"
GITHUB_WEB_HOST = "github.com"
GITHUB_API_HOST = "api.github.com"


def _gh_web(path: str) -> str:
    return f"https://{GITHUB_WEB_HOST}/{path.lstrip('/')}"


def _gh_api(path: str) -> str:
    return f"https://{GITHUB_API_HOST}/{path.lstrip('/')}"


# 关键 CI 工作流目录（按展示优先级排序）
WORKFLOW_CATALOG: list[dict[str, str]] = [
    {
        "file": "ci.yml",
        "key": "public-ci",
        "title": "Public CI（全量门禁）",
        "category": "核心门禁",
        "description": "QuickJS / Pocket 构建、合规检查、单元测试与 E2E 冒烟",
    },
    {
        "file": "ui-perf-audit.yml",
        "key": "ui-perf-audit",
        "title": "36 屏性能审计",
        "category": "36 屏审计",
        "description": "全 App 36 屏冷/热切页、滚动帧预算与图片加载性能剖析",
    },
    {
        "file": "ui-visual-audit.yml",
        "key": "ui-visual-audit",
        "title": "36 屏视觉审计",
        "category": "36 屏审计",
        "description": "36 屏 Flutter FFI 渲染截图与可读性/防裁切视觉门禁",
    },
    {
        "file": "vfx-tsubunova-bake.yml",
        "key": "vfx-tsubunova",
        "title": "TsubuNova VFX 审计",
        "category": "特效与资产",
        "description": "云端 TsubuNova Flipbook 特效烘焙与像素质量校验",
    },
    {
        "file": "synthesis-qa.yml",
        "key": "synthesis-qa",
        "title": "100 融合 QA",
        "category": "核心玩法",
        "description": "百兽血契融合视觉 QA 与合成链路稳定性验证",
    },
    {
        "file": "auto-release-main.yml",
        "key": "auto-release",
        "title": "Auto-Release（自动发布）",
        "category": "发布流水线",
        "description": "监听主干合入并自动触发移动端 OTA 签名发布",
    },
    {
        "file": "release-mobile.yml",
        "key": "release-mobile",
        "title": "Mobile Release（双端出包）",
        "category": "发布流水线",
        "description": "iOS / Android 移动端与 OTA 签名包构建发布",
    },
    {
        "file": "acceptance-matrix.yml",
        "key": "acceptance-matrix",
        "title": "全平台验收矩阵",
        "category": "多平台验收",
        "description": "Linux / Android / macOS / iOS Sim / Windows 五平台验收",
    },
    {
        "file": "deploy-ci-workbench.yml",
        "key": "ci-workbench",
        "title": "CI 工作台部署",
        "category": "运维看板",
        "description": "定时与变更触发刷新 gh-pages 静态工作台",
    },
]

# 零泄漏安全扫描规则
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
    ("private_src_path", re.compile(r"\bsrc/(?:ui|engine|core|game|data)/[A-Za-z0-9_./-]+\.(?:tsx?|dart)\b")),
    ("internal_chain_id", re.compile(r"\brc_\d{10,}_[a-f0-9]{4,}\b")),
    ("internal_conv_id", re.compile(r"\bc_[a-f0-9]{16}\b")),
]

PATH_SCRUB_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"/Users/[A-Za-z0-9._-]+/[^\s\"'<>|]+"),
    re.compile(r"/home/runner/[^\s\"'<>|]+"),
    re.compile(r"[A-Za-z]:\\(?:Users|a)\\[^\s\"'<>|]+"),
    re.compile(r"\bsrc/(?:ui|engine|core|game|data)/[A-Za-z0-9_./-]+\.(?:tsx?|dart)\b"),
    re.compile(r"\brc_\d{10,}_[a-f0-9]{4,}\b"),
    re.compile(r"\bc_[a-f0-9]{16}\b"),
]

SENSITIVE_KEYS_DROP = {
    "sourceHint", "sourceFile", "stackTrace", "rawLog",
    "privateKey", "token", "secret", "password", "authorization",
}


def scrub_text(text: Any) -> str:
    out = str(text or "")
    for pat in PATH_SCRUB_PATTERNS:
        out = pat.sub("[redacted]", out)
    out = re.sub(r"\b(?:ghp|gho|ghs|ghu|github_pat)_[A-Za-z0-9_]{16,}\b", "[redacted-token]", out)
    out = re.sub(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
        "[redacted-key]",
        out,
    )
    return out


def scrub_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, list):
        return [scrub_obj(x) for x in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k) in SENSITIVE_KEYS_DROP:
                continue
            cleaned[str(k)] = scrub_obj(v)
        return cleaned
    return obj


def _read_json_safe(path: Path | None) -> Any:
    if path is None or not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _http_get_json(url: str, token: str | None = None, timeout: int = 12) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "EndlessInvok-CI-Workbench/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError):
        return None


def _short_sha(sha: Any) -> str:
    s = re.sub(r"[^0-9a-fA-F]", "", str(sha or ""))
    return s[:7].lower() if s else ""


def _parse_duration_sec(started_at: str | None, updated_at: str | None) -> int | None:
    if not started_at or not updated_at:
        return None
    try:
        t0 = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        sec = int((t1 - t0).total_seconds())
        return sec if sec >= 0 else None
    except Exception:
        return None


def _normalize_run_state(status: str | None, conclusion: str | None) -> str:
    st = str(status or "").lower()
    cc = str(conclusion or "").lower()
    if st in ("in_progress", "queued", "waiting", "pending", "requested"):
        return "running"
    if cc in ("success",):
        return "pass"
    if cc in ("failure", "timed_out", "startup_failure", "action_required"):
        return "fail"
    if cc in ("cancelled", "skipped", "neutral", "stale"):
        return "warn"
    return "na"


def _extract_workflow_filename(path_str: str | None) -> str:
    if not path_str:
        return ""
    return Path(str(path_str)).name


def _fetch_ota_baseline(
    releases_repo: str,
    source_target: dict[str, Any],
    token: str | None,
    offline: bool,
    mock_release: dict[str, Any] | None = None,
    mock_ota_notes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    release_obj = mock_release
    if release_obj is None and not offline:
        release_obj = _http_get_json(_gh_api(f"repos/{releases_repo}/releases/latest"), token=token)

    notes_obj = mock_ota_notes
    notes_url = _gh_web(f"{releases_repo}/releases/latest/download/ota-release-notes.json")
    downloads: list[dict[str, Any]] = []

    if isinstance(release_obj, dict):
        assets = release_obj.get("assets") or []
        if isinstance(assets, list):
            for a in assets:
                if not isinstance(a, dict):
                    continue
                name = str(a.get("name") or "")
                dl_url = str(a.get("browser_download_url") or "")
                size_bytes = a.get("size")
                if name == "ota-release-notes.json" and dl_url:
                    notes_url = dl_url
                if name and dl_url:
                    downloads.append({
                        "name": scrub_text(name),
                        "url": scrub_text(dl_url),
                        "sizeBytes": int(size_bytes) if isinstance(size_bytes, (int, float)) else None,
                    })

    if notes_obj is None and not offline and notes_url:
        notes_obj = _http_get_json(notes_url, token=None)

    tag_name = ""
    published_at = ""
    release_url = _gh_web(f"{releases_repo}/releases")
    release_title = ""
    summary_lines: list[str] = []

    if isinstance(release_obj, dict):
        tag_name = str(release_obj.get("tag_name") or "")
        published_at = str(release_obj.get("published_at") or release_obj.get("created_at") or "")
        if release_obj.get("html_url"):
            release_url = str(release_obj["html_url"])
        release_title = str(release_obj.get("name") or tag_name)
        body = str(release_obj.get("body") or "").strip()
        if body:
            for ln in body.splitlines():
                s = ln.strip().lstrip("-*• ").strip()
                if s and not s.startswith("#") and len(summary_lines) < 5:
                    summary_lines.append(scrub_text(s)[:160])

    if isinstance(notes_obj, dict):
        tag_name = str(notes_obj.get("tag") or notes_obj.get("releaseTag") or notes_obj.get("version") or tag_name)
        published_at = str(notes_obj.get("publishedAt") or notes_obj.get("releasedAt") or notes_obj.get("updatedAt") or published_at)
        raw_notes = notes_obj.get("highlights") or notes_obj.get("notes") or notes_obj.get("changes") or notes_obj.get("summary")
        if isinstance(raw_notes, list) and raw_notes:
            summary_lines = [scrub_text(x)[:160] for x in raw_notes[:6] if str(x).strip()]
        elif isinstance(raw_notes, str) and raw_notes.strip():
            summary_lines = [scrub_text(raw_notes.strip())[:240]]

    if not tag_name:
        tag_name = str(source_target.get("last_release_tag") or "未发布")

    return scrub_obj({
        "repo": releases_repo,
        "tag": tag_name,
        "title": release_title or tag_name,
        "publishedAt": published_at or str(source_target.get("updated_at") or ""),
        "releaseUrl": release_url,
        "otaNotesUrl": notes_url,
        "signed": bool(tag_name and tag_name != "未发布"),
        "shortReleasedSha": _short_sha(source_target.get("last_released_sha")),
        "summaryLines": summary_lines or ["暂未获取到公开 OTA 更新摘要（点击右上角「实时刷新」或查看 Releases 原文）"],
        "downloads": downloads[:8],
        "sourceStatus": "live" if (isinstance(release_obj, dict) or isinstance(notes_obj, dict)) else "fallback-source-target",
    })


def _fetch_ci_pipelines(
    ci_repo: str,
    token: str | None,
    offline: bool,
    mock_runs: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    raw_runs: list[dict[str, Any]] = []
    source_status = "offline"

    if mock_runs is not None:
        raw_runs = [r for r in mock_runs if isinstance(r, dict)]
        source_status = "mock"
    elif not offline:
        resp = _http_get_json(_gh_api(f"repos/{ci_repo}/actions/runs?per_page=100"), token=token)
        if isinstance(resp, dict) and isinstance(resp.get("workflow_runs"), list):
            raw_runs = [r for r in resp["workflow_runs"] if isinstance(r, dict)]
            source_status = "live"
        else:
            source_status = "api-unavailable"

    latest_by_file: dict[str, dict[str, Any]] = {}
    for run in raw_runs:
        wf_file = _extract_workflow_filename(run.get("path"))
        if not wf_file:
            continue
        if wf_file not in latest_by_file:
            latest_by_file[wf_file] = run

    matrix: list[dict[str, Any]] = []
    for wf in WORKFLOW_CATALOG:
        wf_file = wf["file"]
        run = latest_by_file.get(wf_file)
        workflow_history_url = _gh_web(f"{ci_repo}/actions/workflows/{wf_file}")
        if run:
            state = _normalize_run_state(run.get("status"), run.get("conclusion"))
            dur = _parse_duration_sec(run.get("run_started_at") or run.get("created_at"), run.get("updated_at"))
            matrix.append({
                "key": wf["key"],
                "file": wf_file,
                "title": wf["title"],
                "category": wf["category"],
                "description": wf["description"],
                "state": state,
                "status": str(run.get("status") or ""),
                "conclusion": str(run.get("conclusion") or ""),
                "runNumber": run.get("run_number"),
                "event": str(run.get("event") or ""),
                "branch": str(run.get("head_branch") or ""),
                "shortSha": _short_sha(run.get("head_sha")),
                "updatedAt": str(run.get("updated_at") or run.get("created_at") or ""),
                "durationSec": dur,
                "runUrl": str(run.get("html_url") or workflow_history_url),
                "historyUrl": workflow_history_url,
            })
        else:
            matrix.append({
                "key": wf["key"],
                "file": wf_file,
                "title": wf["title"],
                "category": wf["category"],
                "description": wf["description"],
                "state": "na",
                "status": "not_run",
                "conclusion": "",
                "runNumber": None,
                "event": "",
                "branch": "",
                "shortSha": "",
                "updatedAt": "",
                "durationSec": None,
                "runUrl": workflow_history_url,
                "historyUrl": workflow_history_url,
            })

    recent_runs: list[dict[str, Any]] = []
    for run in raw_runs[:14]:
        wf_file = _extract_workflow_filename(run.get("path"))
        catalog_match = next((w for w in WORKFLOW_CATALOG if w["file"] == wf_file), None)
        recent_runs.append({
            "workflowTitle": catalog_match["title"] if catalog_match else scrub_text(run.get("name") or wf_file or "Workflow"),
            "file": wf_file,
            "runNumber": run.get("run_number"),
            "state": _normalize_run_state(run.get("status"), run.get("conclusion")),
            "status": str(run.get("status") or ""),
            "conclusion": str(run.get("conclusion") or ""),
            "event": str(run.get("event") or ""),
            "branch": str(run.get("head_branch") or ""),
            "shortSha": _short_sha(run.get("head_sha")),
            "updatedAt": str(run.get("updated_at") or run.get("created_at") or ""),
            "durationSec": _parse_duration_sec(run.get("run_started_at") or run.get("created_at"), run.get("updated_at")),
            "runUrl": str(run.get("html_url") or _gh_web(f"{ci_repo}/actions")),
        })

    return scrub_obj(matrix), scrub_obj(recent_runs), source_status


def _build_source_target_summary(source_target: dict[str, Any]) -> dict[str, Any]:
    """Extract strictly sanitized public metadata from source-target.json (never leak raw private details)."""
    return scrub_obj({
        "sourceRef": str(source_target.get("source_ref") or "main"),
        "shortSourceSha": _short_sha(source_target.get("source_sha")),
        "shortLastReleasedSha": _short_sha(source_target.get("last_released_sha")),
        "lastReleaseTag": str(source_target.get("last_release_tag") or ""),
        "updatedAt": str(source_target.get("updated_at") or ""),
        "triggeredAt": str(source_target.get("triggered_at") or ""),
        "isSyncWithRelease": (
            bool(_short_sha(source_target.get("source_sha")))
            and _short_sha(source_target.get("source_sha")) == _short_sha(source_target.get("last_released_sha"))
        ),
    })


def _load_acceptance_subpath(out_dir: Path, explicit_summary: Path | None = None) -> dict[str, Any]:
    cand = explicit_summary or (out_dir / "acceptance" / "data" / "acceptance-summary.json")
    data = _read_json_safe(cand)
    if isinstance(data, dict) and isinstance(data.get("overview"), dict):
        ov = data["overview"]
        platforms = data.get("platforms") if isinstance(data.get("platforms"), list) else []
        return scrub_obj({
            "available": True,
            "path": "./acceptance/",
            "summaryJsonPath": "./acceptance/data/acceptance-summary.json",
            "generatedAt": str(data.get("generatedAt") or ""),
            "otaVersion": str(ov.get("otaVersion") or ""),
            "shortSha": _short_sha(ov.get("shortSha") or ov.get("sourceSha")),
            "overallStatus": str(ov.get("overallStatus") or "na"),
            "overallPassRate": ov.get("overallPassRate"),
            "functionalPassRate": ov.get("functionalPassRate"),
            "perfPassRate": ov.get("perfPassRate"),
            "visualPassRate": ov.get("visualPassRate"),
            "platformsPassed": ov.get("platformsPassed", 0),
            "platformsTotal": ov.get("platformsTotal", len(platforms)),
            "coldSwitchP95Ms": ov.get("coldSwitchP95Ms"),
            "s01ColdBootMs": ov.get("s01ColdBootMs"),
            "totalScreenshots": ov.get("totalScreenshots", 0),
            "maxScreensCovered": ov.get("maxScreensCovered", 0),
            "platforms": [
                {
                    "platform": str(p.get("platform") or ""),
                    "label": str(p.get("label") or p.get("platform") or ""),
                    "status": str(p.get("status") or "na"),
                    "totalScreens": (p.get("summary") or {}).get("totalScreens", 0),
                    "screenshotCount": (p.get("summary") or {}).get("screenshotCount", 0),
                    "coldSwitchP95Ms": (p.get("summary") or {}).get("coldSwitchP95Ms"),
                }
                for p in platforms
                if isinstance(p, dict)
            ],
        })

    return {
        "available": False,
        "path": "./acceptance/",
        "summaryJsonPath": "./acceptance/data/acceptance-summary.json",
        "generatedAt": "",
        "otaVersion": "",
        "shortSha": "",
        "overallStatus": "na",
        "overallPassRate": None,
        "functionalPassRate": None,
        "perfPassRate": None,
        "visualPassRate": None,
        "platformsPassed": 0,
        "platformsTotal": 5,
        "coldSwitchP95Ms": None,
        "s01ColdBootMs": None,
        "totalScreenshots": 0,
        "maxScreensCovered": 0,
        "platforms": [],
    }


def verify_zero_leak_dir(out_dir: Path) -> list[str]:
    """Scan generated static site directory for forbidden files, tokens, keys, or local paths."""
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
                if pat.search(text):
                    violations.append(f"Zero-leak pattern '{pname}' matched in {rel}")
    return violations


def render_workbench_html(data: dict[str, Any]) -> str:
    """Render self-contained, zero-CDN, Shanhai dark-theme CI Workbench HTML."""
    embedded_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    ota_tag = html.escape(str(data["ota"]["tag"] or "未发布"))
    src_sha = html.escape(str(data["sourceTarget"]["shortSourceSha"] or "—"))
    ci_repo = html.escape(str(data["repos"]["ci"]))
    rel_repo = html.escape(str(data["repos"]["releases"]))
    ci_actions_url = html.escape(_gh_web(f"{data['repos']['ci']}/actions"))
    ci_repo_url = html.escape(_gh_web(data["repos"]["ci"]))
    rel_repo_url = html.escape(_gh_web(data["repos"]["releases"]))
    rel_releases_url = html.escape(_gh_web(f"{data['repos']['releases']}/releases"))
    ota_notes_url = html.escape(str(data["ota"].get("otaNotesUrl") or _gh_web(f"{data['repos']['releases']}/releases/latest/download/ota-release-notes.json")))

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>《山海异兽传》CI 运维工作台 · {ota_tag} ({src_sha})</title>
  <style>
    :root {{
      --bg: #0c1413;
      --bg-elev: #131f1d;
      --bg-card: #182724;
      --bg-card-hover: #1e322e;
      --border: #273e39;
      --border-gold: rgba(217, 174, 91, 0.45);
      --text: #eef3ef;
      --text-muted: #98aea6;
      --ink-cream: #f6efe0;
      --gold: #d9ae5b;
      --jade: #2ec28b;
      --jade-soft: rgba(46, 194, 139, 0.14);
      --amber: #f0ad4e;
      --amber-soft: rgba(240, 173, 78, 0.16);
      --red: #e55b50;
      --red-soft: rgba(229, 91, 80, 0.16);
      --blue: #5bc0de;
      --blue-soft: rgba(91, 192, 222, 0.16);
      --na: #7d8f8a;
      --na-soft: rgba(125, 143, 138, 0.16);
      --radius: 12px;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.34);
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
      background: radial-gradient(circle at top right, #18302b 0%, var(--bg) 52%);
      color: var(--text);
      line-height: 1.55;
      min-height: 100vh;
    }}
    a {{ color: var(--gold); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .wrap {{ max-width: 1420px; margin: 0 auto; padding: 20px 18px 64px; }}

    /* Top Quick Nav */
    .quick-nav {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
      padding: 10px 14px; border-radius: var(--radius);
      background: rgba(19, 31, 29, 0.92); border: 1px solid var(--border);
      margin-bottom: 16px; position: sticky; top: 8px; z-index: 40; backdrop-filter: blur(8px);
    }}
    .nav-links {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
    .nav-chip {{
      display: inline-flex; align-items: center; gap: 6px; padding: 5px 11px;
      border-radius: 8px; font-size: 12px; font-weight: 600;
      background: var(--bg-card); color: var(--ink-cream); border: 1px solid var(--border);
      transition: border-color 0.15s ease, background 0.15s ease;
    }}
    .nav-chip:hover {{ border-color: var(--gold); background: var(--bg-card-hover); text-decoration: none; }}
    .nav-chip.primary {{ background: rgba(217, 174, 91, 0.14); border-color: var(--border-gold); color: var(--gold); }}
    .btn {{
      background: var(--bg-card); color: var(--text); border: 1px solid var(--border);
      border-radius: 8px; padding: 6px 12px; font-size: 12px; font-weight: 600; cursor: pointer;
    }}
    .btn:hover {{ border-color: var(--gold); }}
    .btn.active {{ background: var(--gold); color: #121a18; border-color: var(--gold); }}
    .btn:disabled {{ opacity: 0.55; cursor: not-allowed; }}

    /* Hero */
    .hero {{
      display: flex; flex-wrap: wrap; justify-content: space-between; align-items: flex-end; gap: 16px;
      padding: 22px 24px; border-radius: 16px;
      background: linear-gradient(135deg, #162b26 0%, #101d1b 70%, #1d261c 100%);
      border: 1px solid var(--border); box-shadow: var(--shadow); margin-bottom: 18px;
    }}
    .hero h1 {{ margin: 0 0 6px; font-size: clamp(20px, 2.5vw, 28px); letter-spacing: 0.5px; color: var(--ink-cream); }}
    .hero-sub {{ color: var(--text-muted); font-size: 13px; display: flex; flex-wrap: wrap; gap: 14px; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace; }}

    .pill {{
      display: inline-flex; align-items: center; gap: 6px; padding: 3px 10px;
      border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid transparent; white-space: nowrap;
    }}
    .pill-pass {{ background: var(--jade-soft); color: var(--jade); border-color: rgba(46,194,139,0.35); }}
    .pill-warn {{ background: var(--amber-soft); color: var(--amber); border-color: rgba(240,173,78,0.35); }}
    .pill-fail {{ background: var(--red-soft); color: var(--red); border-color: rgba(229,91,80,0.4); }}
    .pill-running {{ background: var(--blue-soft); color: var(--blue); border-color: rgba(91,192,222,0.4); }}
    .pill-na {{ background: var(--na-soft); color: var(--na); border-color: rgba(125,143,138,0.35); }}

    /* KPI Row */
    .kpi-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 12px; margin-bottom: 20px;
    }}
    .kpi-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 15px 18px;
    }}
    .kpi-label {{ font-size: 12px; color: var(--text-muted); margin-bottom: 6px; }}
    .kpi-val {{ font-size: 24px; font-weight: 700; color: var(--ink-cream); }}
    .kpi-sub {{ font-size: 12px; color: var(--text-muted); margin-top: 4px; }}

    .section-title {{
      font-size: 16px; font-weight: 700; color: #f3ead5; margin: 24px 0 10px;
      display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
    }}
    .section-hint {{ font-size: 12px; color: var(--text-muted); font-weight: 400; }}

    /* Two-column Overview: OTA + Audit/Acceptance */
    .dual-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 14px;
    }}
    .panel {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 18px 20px; display: flex; flex-direction: column; gap: 12px;
    }}
    .panel-head {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }}
    .panel-head h2 {{ margin: 0; font-size: 16px; color: var(--ink-cream); }}
    .kv-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px;
    }}
    .kv-box {{
      background: #101b19; border: 1px solid #203430; border-radius: 8px; padding: 8px 10px;
    }}
    .kv-k {{ font-size: 11px; color: var(--text-muted); }}
    .kv-v {{ font-size: 14px; font-weight: 700; color: var(--ink-cream); margin-top: 2px; }}
    .notes-list {{ margin: 0; padding-left: 18px; font-size: 13px; color: #d6e2dc; }}
    .notes-list li {{ margin-bottom: 4px; }}
    .link-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: auto; padding-top: 4px; }}

    /* Pipeline Matrix */
    .pipe-grid {{
      display: grid; grid-template-columns: repeat(auto-fill, minmax(295px, 1fr)); gap: 12px;
    }}
    .pipe-card {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      padding: 14px 16px; display: flex; flex-direction: column; gap: 8px;
      transition: transform 0.15s ease, border-color 0.15s ease;
    }}
    .pipe-card:hover {{ transform: translateY(-2px); border-color: var(--gold); }}
    .pipe-card.state-fail {{ border-color: rgba(229, 91, 80, 0.58); }}
    .pipe-card.state-running {{ border-color: rgba(91, 192, 222, 0.55); }}
    .pipe-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
    .pipe-cat {{ font-size: 11px; color: var(--gold); font-weight: 600; }}
    .pipe-title {{ font-size: 15px; font-weight: 700; color: var(--ink-cream); }}
    .pipe-desc {{ font-size: 12px; color: var(--text-muted); }}
    .pipe-meta {{
      display: flex; flex-wrap: wrap; gap: 10px; font-size: 11px; color: #c7d6d0;
      background: #101b19; border: 1px solid #203430; border-radius: 8px; padding: 6px 9px;
    }}
    .pipe-actions {{ display: flex; justify-content: space-between; align-items: center; font-size: 12px; margin-top: auto; }}

    /* Acceptance Mini Platform Chips */
    .plat-mini-grid {{
      display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px;
    }}
    .plat-mini {{
      background: #101b19; border: 1px solid #203430; border-radius: 8px; padding: 8px 10px;
      display: flex; flex-direction: column; gap: 4px; font-size: 12px;
    }}

    /* Recent Runs Table */
    .toolbar {{
      display: flex; flex-wrap: wrap; gap: 8px; align-items: center; justify-content: space-between;
      margin-bottom: 10px;
    }}
    .table-wrap {{
      background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
      overflow-x: auto;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ padding: 10px 12px; text-align: left; border-bottom: 1px solid #223733; white-space: nowrap; }}
    th {{ color: var(--text-muted); font-size: 12px; font-weight: 600; background: var(--bg-elev); }}
    tr:last-child td {{ border-bottom: none; }}
    tr:hover td {{ background: rgba(255,255,255,0.02); }}

    .footer {{
      margin-top: 32px; padding-top: 16px; border-top: 1px solid var(--border);
      font-size: 12px; color: var(--text-muted); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px;
    }}
    @media (max-width: 640px) {{
      .wrap {{ padding: 12px 10px 48px; }}
      .hero {{ padding: 16px; }}
      .dual-grid {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <nav class="quick-nav" aria-label="快捷导航栏">
      <div class="nav-links">
        <a class="nav-chip primary" href="{ci_actions_url}" target="_blank" rel="noopener">CI Actions 总览</a>
        <a class="nav-chip" href="{rel_releases_url}" target="_blank" rel="noopener">OTA Releases</a>
        <a class="nav-chip" id="nav-ota-json" href="{ota_notes_url}" target="_blank" rel="noopener">ota-release-notes.json</a>
        <a class="nav-chip" href="./acceptance/">多平台验收子看板</a>
        <a class="nav-chip" href="./workbench-data.json" target="_blank" rel="noopener">JSON 数据源</a>
      </div>
      <div style="display:flex;align-items:center;gap:8px">
        <span id="live-sync-hint" style="font-size:11px;color:var(--text-muted)"></span>
        <button class="btn" id="btn-live-refresh" type="button">实时刷新公开 API</button>
      </div>
    </nav>

    <header class="hero">
      <div>
        <h1>《山海异兽传》CI 运维工作台</h1>
        <div class="hero-sub">
          <span>仓库：<strong class="mono">{ci_repo}</strong></span>
          <span>当前 OTA：<strong id="h-ota" class="mono"></strong></span>
          <span>目标短 SHA：<strong id="h-sha" class="mono"></strong></span>
          <span>静态构建时间：<strong id="h-time"></strong></span>
        </div>
      </div>
      <div id="h-badge"></div>
    </header>

    <section class="kpi-grid" id="kpi-grid"></section>

    <section class="dual-grid">
      <article class="panel" id="ota-panel"></article>
      <article class="panel" id="audit-panel"></article>
    </section>

    <div class="section-title">
      <span>CI 流水线状态矩阵</span>
      <span class="section-hint" id="pipe-source-hint">读取公开 GitHub Actions API</span>
    </div>
    <section class="pipe-grid" id="pipe-grid"></section>

    <div class="section-title">
      <span>近期流水线执行记录</span>
      <div class="toolbar" style="margin:0">
        <button class="btn active" data-run-filter="all" type="button">全部</button>
        <button class="btn" data-run-filter="pass" type="button">通过</button>
        <button class="btn" data-run-filter="fail" type="button">失败</button>
        <button class="btn" data-run-filter="running" type="button">运行中</button>
      </div>
    </div>
    <section class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>工作流</th>
            <th>状态</th>
            <th>Run</th>
            <th>分支 / SHA</th>
            <th>触发方式</th>
            <th>耗时</th>
            <th>更新时间 (UTC)</th>
            <th>直达</th>
          </tr>
        </thead>
        <tbody id="runs-tbody"></tbody>
      </table>
    </section>

    <footer class="footer">
      <span>Zero-Leak 公开运维工作台 · 仅聚合公开 API 与脱敏短 SHA，严禁包含私仓源码、密钥或本机路径</span>
      <span><a href="{ci_repo_url}" target="_blank" rel="noopener">{ci_repo}</a> · <a href="{rel_repo_url}" target="_blank" rel="noopener">{rel_repo}</a></span>
    </footer>
  </div>

  <script>
    let DATA = {embedded_json};
    let runFilter = "all";
    const GH_API = "https://" + "{GITHUB_API_HOST}";
    const GH_WEB = "https://" + "{GITHUB_WEB_HOST}";

    const STATE_LABELS = {{
      pass: "通过",
      fail: "失败",
      warn: "告警/取消",
      running: "运行中",
      na: "待运行",
    }};

    function esc(s) {{
      return String(s == null ? "" : s)
        .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    }}
    function pill(st, text) {{
      const k = ["pass", "fail", "warn", "running", "na"].includes(st) ? st : "na";
      return `<span class="pill pill-${{k}}">${{esc(text || STATE_LABELS[k])}}</span>`;
    }}
    function fmtTime(iso) {{
      if (!iso) return "—";
      return String(iso).replace("T", " ").replace(/\\.\\d+Z$/, "Z").replace("Z", " UTC");
    }}
    function fmtDur(sec) {{
      if (sec == null || Number.isNaN(sec)) return "—";
      if (sec < 60) return `${{sec}}s`;
      const m = Math.floor(sec / 60);
      const s = sec % 60;
      return `${{m}}m ${{s}}s`;
    }}
    function fmtBytes(b) {{
      if (b == null) return "";
      if (b < 1024) return `${{b}} B`;
      if (b < 1024 * 1024) return `${{(b / 1024).toFixed(1)}} KB`;
      return `${{(b / (1024 * 1024)).toFixed(2)}} MB`;
    }}

    function computeOverallState() {{
      const coreKeys = new Set(["public-ci", "ui-perf-audit", "ui-visual-audit", "vfx-tsubunova", "synthesis-qa", "auto-release"]);
      const core = (DATA.pipelines || []).filter(p => coreKeys.has(p.key));
      if (core.some(p => p.state === "fail")) return "fail";
      if (core.some(p => p.state === "running")) return "running";
      if (core.some(p => p.state === "warn")) return "warn";
      if (core.some(p => p.state === "pass")) return "pass";
      return "na";
    }}

    function renderAll() {{
      const ota = DATA.ota || {{}};
      const st = DATA.sourceTarget || {{}};
      const acc = DATA.acceptance || {{}};
      const pipes = DATA.pipelines || [];

      document.getElementById("h-ota").textContent = ota.tag || "未发布";
      document.getElementById("h-sha").textContent = st.shortSourceSha || "—";
      document.getElementById("h-time").textContent = fmtTime(DATA.generatedAt);
      if (ota.otaNotesUrl) {{
        document.getElementById("nav-ota-json").href = ota.otaNotesUrl;
      }}

      const overall = computeOverallState();
      const overallText = overall === "pass" ? "核心流水线全绿" : (overall === "fail" ? "存在失败门禁" : (overall === "running" ? "流水线运行中" : "待获取实时状态"));
      document.getElementById("h-badge").innerHTML = pill(overall, overallText);

      const activePipes = pipes.filter(p => p.state !== "na");
      const passPipes = activePipes.filter(p => p.state === "pass").length;
      const failPipes = activePipes.filter(p => p.state === "fail").length;
      const runPipes = activePipes.filter(p => p.state === "running").length;

      const kpis = [
        {{
          label: "线上签名 OTA 基线",
          val: ota.tag || "未发布",
          sub: `已发布短 SHA: ${{ota.shortReleasedSha || "—"}} · ${{fmtTime(ota.publishedAt)}}`,
        }},
        {{
          label: "CI 流水线健康度",
          val: activePipes.length ? `${{passPipes}} / ${{activePipes.length}}` : "待同步",
          sub: `失败 ${{failPipes}} · 运行中 ${{runPipes}} · 共追踪 ${{pipes.length}} 条工作流`,
        }},
        {{
          label: "当前追踪目标 (source-target)",
          val: st.shortSourceSha || "—",
          sub: st.isSyncWithRelease ? "与线上 OTA 基线已对齐" : `分支 ${{st.sourceRef || "main"}} · 待合入/发布新变更`,
        }},
        {{
          label: "多平台验收子看板",
          val: acc.available ? (acc.overallPassRate != null ? `${{acc.overallPassRate}}%` : `${{acc.platformsPassed}}/${{acc.platformsTotal}}`) : "已预留入口",
          sub: acc.available ? `冷切 P95: ${{acc.coldSwitchP95Ms != null ? acc.coldSwitchP95Ms + "ms" : "—"}} · 截图 ${{acc.totalScreenshots}} 张` : "兼容 acceptance/ 子路径自动接入",
        }},
      ];
      document.getElementById("kpi-grid").innerHTML = kpis.map(k => `
        <div class="kpi-card">
          <div class="kpi-label">${{esc(k.label)}}</div>
          <div class="kpi-val mono">${{esc(k.val)}}</div>
          <div class="kpi-sub">${{esc(k.sub)}}</div>
        </div>
      `).join("");

      const dlLinks = (ota.downloads || []).slice(0, 4).map(d =>
        `<a class="nav-chip" href="${{esc(d.url)}}" target="_blank" rel="noopener">${{esc(d.name)}}${{d.sizeBytes ? ` (${{fmtBytes(d.sizeBytes)}})` : ""}}</a>`
      ).join("");
      document.getElementById("ota-panel").innerHTML = `
        <div class="panel-head">
          <h2>1. 线上 OTA 基线</h2>
          ${{pill(ota.signed ? "pass" : "na", ota.signed ? "已签名发布" : "待发布")}}
        </div>
        <div class="kv-grid">
          <div class="kv-box"><div class="kv-k">当前版本 Tag</div><div class="kv-v mono">${{esc(ota.tag || "—")}}</div></div>
          <div class="kv-box"><div class="kv-k">发布短 SHA</div><div class="kv-v mono">${{esc(ota.shortReleasedSha || "—")}}</div></div>
          <div class="kv-box"><div class="kv-k">发布时间</div><div class="kv-v" style="font-size:12px">${{esc(fmtTime(ota.publishedAt))}}</div></div>
        </div>
        <div>
          <div style="font-size:12px;color:var(--text-muted);margin-bottom:6px">更新摘要</div>
          <ul class="notes-list">
            ${{(ota.summaryLines || []).map(line => `<li>${{esc(line)}}</li>`).join("")}}
          </ul>
        </div>
        <div class="link-row">
          <a class="nav-chip primary" href="${{esc(ota.releaseUrl)}}" target="_blank" rel="noopener">打开 Release 页面</a>
          <a class="nav-chip" href="${{esc(ota.otaNotesUrl)}}" target="_blank" rel="noopener">查看 ota-release-notes.json</a>
          ${{dlLinks}}
        </div>
      `;

      const perfPipe = pipes.find(p => p.key === "ui-perf-audit");
      const visPipe = pipes.find(p => p.key === "ui-visual-audit");
      const platMiniHtml = (acc.available && acc.platforms && acc.platforms.length)
        ? `<div class="plat-mini-grid">${{acc.platforms.map(pl => `
            <div class="plat-mini">
              <div style="display:flex;justify-content:space-between;align-items:center">
                <strong>${{esc(pl.label)}}</strong>
                ${{pill(pl.status)}}
              </div>
              <span style="color:var(--text-muted);font-size:11px">${{pl.totalScreens}} 屏 · ${{pl.screenshotCount}} 图</span>
            </div>
          `).join("")}}</div>`
        : `<div style="font-size:12px;color:var(--text-muted);background:#101b19;border:1px dashed #2b443e;border-radius:8px;padding:10px 12px">
            已预留 <code class="mono">acceptance/</code> 子路径与 <code class="mono">acceptance/data/acceptance-summary.json</code> 自动挂载位；后续 <code class="mono">acceptance-matrix.yml</code> 写入后本面板将自动展示 5 平台实时通过率、冷切 P95 与脱敏截图入口。
          </div>`;

      document.getElementById("audit-panel").innerHTML = `
        <div class="panel-head">
          <h2>2. 36 屏审计摘要与多平台验收入口</h2>
          ${{pill(acc.available ? acc.overallStatus : (perfPipe ? perfPipe.state : "na"), acc.available ? "多平台看板已就绪" : "兼容挂载就绪")}}
        </div>
        <div class="kv-grid">
          <div class="kv-box"><div class="kv-k">目标短 SHA (脱敏)</div><div class="kv-v mono">${{esc(st.shortSourceSha || "—")}}</div></div>
          <div class="kv-box"><div class="kv-k">36 屏性能审计</div><div class="kv-v">${{perfPipe ? pill(perfPipe.state) : pill("na")}}</div></div>
          <div class="kv-box"><div class="kv-k">36 屏视觉审计</div><div class="kv-v">${{visPipe ? pill(visPipe.state) : pill("na")}}</div></div>
          <div class="kv-box"><div class="kv-k">配置更新时间</div><div class="kv-v" style="font-size:12px">${{esc(fmtTime(st.updatedAt))}}</div></div>
        </div>
        ${{platMiniHtml}}
        <div class="link-row">
          <a class="nav-chip primary" href="./acceptance/">进入多平台验收子看板 (acceptance/)</a>
          ${{perfPipe ? `<a class="nav-chip" href="${{esc(perfPipe.historyUrl)}}" target="_blank" rel="noopener">36 屏性能历史</a>` : ""}}
          ${{visPipe ? `<a class="nav-chip" href="${{esc(visPipe.historyUrl)}}" target="_blank" rel="noopener">36 屏视觉历史</a>` : ""}}
        </div>
      `;

      document.getElementById("pipe-source-hint").textContent =
        DATA.pipelineSourceStatus === "live" ? "数据来源：公开 GitHub Actions API（已同步）" :
        (DATA.pipelineSourceStatus === "browser-live" ? "数据来源：浏览器直连公开 GitHub API（实时）" : "静态初始快照（可点击右上角「实时刷新公开 API」拉取最新状态）");

      document.getElementById("pipe-grid").innerHTML = pipes.map(p => `
        <article class="pipe-card state-${{esc(p.state)}}">
          <div class="pipe-head">
            <div>
              <div class="pipe-cat">${{esc(p.category)}}</div>
              <div class="pipe-title">${{esc(p.title)}}</div>
            </div>
            ${{pill(p.state)}}
          </div>
          <div class="pipe-desc">${{esc(p.description)}}</div>
          <div class="pipe-meta">
            <span>Run: <strong class="mono">${{p.runNumber ? "#" + p.runNumber : "—"}}</strong></span>
            <span>分支: <strong class="mono">${{esc(p.branch || "—")}}</strong></span>
            <span>耗时: <strong class="mono">${{fmtDur(p.durationSec)}}</strong></span>
            <span>更新: <strong>${{fmtTime(p.updatedAt)}}</strong></span>
          </div>
          <div class="pipe-actions">
            <a href="${{esc(p.runUrl)}}" target="_blank" rel="noopener">查看最新 Run →</a>
            <a href="${{esc(p.historyUrl)}}" target="_blank" rel="noopener" style="color:var(--text-muted)">历史记录</a>
          </div>
        </article>
      `).join("");

      renderRunsTable();
    }}

    function renderRunsTable() {{
      const tbody = document.getElementById("runs-tbody");
      const runs = (DATA.recentRuns || []).filter(r => runFilter === "all" || r.state === runFilter);
      if (runs.length === 0) {{
        tbody.innerHTML = `<tr><td colspan="8" style="text-align:center;color:var(--text-muted);padding:20px">暂无匹配的公开流水线运行记录（点击右上角「实时刷新公开 API」获取最新记录）</td></tr>`;
        return;
      }}
      tbody.innerHTML = runs.map(r => `
        <tr>
          <td><strong>${{esc(r.workflowTitle)}}</strong></td>
          <td>${{pill(r.state)}}</td>
          <td class="mono">${{r.runNumber ? "#" + r.runNumber : "—"}}</td>
          <td class="mono">${{esc(r.branch || "—")}} · ${{esc(r.shortSha || "—")}}</td>
          <td class="mono">${{esc(r.event || "—")}}</td>
          <td class="mono">${{fmtDur(r.durationSec)}}</td>
          <td>${{esc(fmtTime(r.updatedAt))}}</td>
          <td><a href="${{esc(r.runUrl)}}" target="_blank" rel="noopener">详情</a></td>
        </tr>
      `).join("");
    }}

    async function tryLoadAcceptanceSubpath() {{
      try {{
        const resp = await fetch("./acceptance/data/acceptance-summary.json", {{ cache: "no-store" }});
        if (!resp.ok) return;
        const d = await resp.json();
        if (d && d.overview) {{
          DATA.acceptance = {{
            available: true,
            path: "./acceptance/",
            summaryJsonPath: "./acceptance/data/acceptance-summary.json",
            generatedAt: d.generatedAt || "",
            otaVersion: d.overview.otaVersion || "",
            shortSha: d.overview.shortSha || "",
            overallStatus: d.overview.overallStatus || "na",
            overallPassRate: d.overview.overallPassRate,
            platformsPassed: d.overview.platformsPassed || 0,
            platformsTotal: d.overview.platformsTotal || (d.platforms ? d.platforms.length : 5),
            coldSwitchP95Ms: d.overview.coldSwitchP95Ms,
            s01ColdBootMs: d.overview.s01ColdBootMs,
            totalScreenshots: d.overview.totalScreenshots || 0,
            platforms: (d.platforms || []).map(pl => ({{
              platform: pl.platform,
              label: pl.label || pl.platform,
              status: pl.status || "na",
              totalScreens: (pl.summary || {{}}).totalScreens || 0,
              screenshotCount: (pl.summary || {{}}).screenshotCount || 0,
              coldSwitchP95Ms: (pl.summary || {{}}).coldSwitchP95Ms,
            }})),
          }};
          renderAll();
        }}
      }} catch (_) {{}}
    }}

    function normalizeRunStateClient(status, conclusion) {{
      const st = String(status || "").toLowerCase();
      const cc = String(conclusion || "").toLowerCase();
      if (["in_progress", "queued", "waiting", "pending", "requested"].includes(st)) return "running";
      if (cc === "success") return "pass";
      if (["failure", "timed_out", "startup_failure", "action_required"].includes(cc)) return "fail";
      if (["cancelled", "skipped", "neutral", "stale"].includes(cc)) return "warn";
      return "na";
    }}

    async function refreshFromPublicApi() {{
      const btn = document.getElementById("btn-live-refresh");
      const hint = document.getElementById("live-sync-hint");
      btn.disabled = true;
      hint.textContent = "正在拉取公开 GitHub API…";
      try {{
        const ciRepo = DATA.repos.ci;
        const relRepo = DATA.repos.releases;
        const [runsResp, relResp] = await Promise.all([
          fetch(`${{GH_API}}/repos/${{ciRepo}}/actions/runs?per_page=50`),
          fetch(`${{GH_API}}/repos/${{relRepo}}/releases/latest`),
        ]);
        if (runsResp.ok) {{
          const runsJson = await runsResp.json();
          const wfRuns = runsJson.workflow_runs || [];
          const byFile = {{}};
          for (const r of wfRuns) {{
            const fname = (r.path || "").split("/").pop();
            if (fname && !byFile[fname]) byFile[fname] = r;
          }}
          DATA.pipelines = (DATA.pipelines || []).map(p => {{
            const r = byFile[p.file];
            if (!r) return p;
            const dur = r.run_started_at && r.updated_at
              ? Math.max(0, Math.round((new Date(r.updated_at) - new Date(r.run_started_at)) / 1000))
              : null;
            return {{
              ...p,
              state: normalizeRunStateClient(r.status, r.conclusion),
              status: r.status || "",
              conclusion: r.conclusion || "",
              runNumber: r.run_number,
              event: r.event || "",
              branch: r.head_branch || "",
              shortSha: (r.head_sha || "").slice(0, 7),
              updatedAt: r.updated_at || r.created_at || "",
              durationSec: dur,
              runUrl: r.html_url || p.historyUrl,
            }};
          }});
          DATA.recentRuns = wfRuns.slice(0, 14).map(r => {{
            const fname = (r.path || "").split("/").pop();
            const match = (DATA.pipelines || []).find(p => p.file === fname);
            const dur = r.run_started_at && r.updated_at
              ? Math.max(0, Math.round((new Date(r.updated_at) - new Date(r.run_started_at)) / 1000))
              : null;
            return {{
              workflowTitle: match ? match.title : (r.name || fname || "Workflow"),
              file: fname,
              runNumber: r.run_number,
              state: normalizeRunStateClient(r.status, r.conclusion),
              status: r.status || "",
              conclusion: r.conclusion || "",
              event: r.event || "",
              branch: r.head_branch || "",
              shortSha: (r.head_sha || "").slice(0, 7),
              updatedAt: r.updated_at || r.created_at || "",
              durationSec: dur,
              runUrl: r.html_url || `${{GH_WEB}}/${{ciRepo}}/actions`,
            }};
          }});
          DATA.pipelineSourceStatus = "browser-live";
        }}
        if (relResp.ok) {{
          const relJson = await relResp.json();
          if (relJson.tag_name) {{
            DATA.ota.tag = relJson.tag_name;
            DATA.ota.publishedAt = relJson.published_at || DATA.ota.publishedAt;
            DATA.ota.releaseUrl = relJson.html_url || DATA.ota.releaseUrl;
            DATA.ota.signed = true;
            if (Array.isArray(relJson.assets)) {{
              DATA.ota.downloads = relJson.assets.slice(0, 8).map(a => ({{
                name: a.name,
                url: a.browser_download_url,
                sizeBytes: a.size,
              }}));
            }}
          }}
        }}
        hint.textContent = "已同步最新公开状态";
        renderAll();
      }} catch (_) {{
        hint.textContent = "公开 API 访问受限，继续展示静态快照";
      }} finally {{
        btn.disabled = false;
      }}
    }}

    document.querySelectorAll("[data-run-filter]").forEach(btn => {{
      btn.addEventListener("click", () => {{
        runFilter = btn.getAttribute("data-run-filter");
        document.querySelectorAll("[data-run-filter]").forEach(b => b.classList.toggle("active", b === btn));
        renderRunsTable();
      }});
    }});
    document.getElementById("btn-live-refresh").addEventListener("click", refreshFromPublicApi);

    renderAll();
    tryLoadAcceptanceSubpath();
  </script>
</body>
</html>
"""


def build_workbench(
    source_target_path: Path | None,
    out_dir: Path,
    ci_repo: str = DEFAULT_CI_REPO,
    releases_repo: str = DEFAULT_RELEASES_REPO,
    token: str | None = None,
    offline: bool = False,
    acceptance_summary_path: Path | None = None,
    mock_runs: list[dict[str, Any]] | None = None,
    mock_release: dict[str, Any] | None = None,
    mock_ota_notes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    source_target = _read_json_safe(source_target_path) or {}
    if not isinstance(source_target, dict):
        source_target = {}

    ota_info = _fetch_ota_baseline(
        releases_repo=releases_repo,
        source_target=source_target,
        token=token,
        offline=offline,
        mock_release=mock_release,
        mock_ota_notes=mock_ota_notes,
    )
    pipelines, recent_runs, pipe_src_status = _fetch_ci_pipelines(
        ci_repo=ci_repo,
        token=token,
        offline=offline,
        mock_runs=mock_runs,
    )
    source_summary = _build_source_target_summary(source_target)
    acceptance_info = _load_acceptance_subpath(out_dir, acceptance_summary_path)

    payload: dict[str, Any] = scrub_obj({
        "schemaVersion": 1,
        "generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repos": {
            "ci": ci_repo,
            "releases": releases_repo,
        },
        "ota": ota_info,
        "sourceTarget": source_summary,
        "acceptance": acceptance_info,
        "pipelineSourceStatus": pipe_src_status,
        "pipelines": pipelines,
        "recentRuns": recent_runs,
    })

    (out_dir / "workbench-data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_dir / "index.html").write_text(
        render_workbench_html(payload),
        encoding="utf-8",
    )
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    violations = verify_zero_leak_dir(out_dir)
    if violations:
        raise RuntimeError("Zero-leak verification failed:\n  - " + "\n  - ".join(violations))

    return payload


def run_self_test() -> None:
    """Self-test offline workbench generation, acceptance subpath compatibility, and zero-leak guard."""
    with tempfile.TemporaryDirectory(prefix="endlessinvok_workbench_selftest_") as tmp:
        root = Path(tmp)
        out_dir = root / "gh-pages"
        st_file = root / "source-target.json"
        st_file.write_text(json.dumps({
            "source_ref": "main",
            "last_released_sha": "62f059d59a508967b3fb4c850fbc67bab202c4a3",
            "last_release_tag": "v1.2.0-b215",
            "updated_at": "2026-12-27T23:16:12.885Z",
            "triggered_at": "2026-12-27T12:30:17Z",
            "source_sha": "7dd9b8f3c169a68e1fe05be1e49831d7b7a8aceb",
            "note": "private path /Users/sampleuser/secret.ts should never leak",
        }), encoding="utf-8")

        acc_dir = out_dir / "acceptance" / "data"
        acc_dir.mkdir(parents=True)
        (acc_dir / "acceptance-summary.json").write_text(json.dumps({
            "generatedAt": "2026-12-27T20:00:00Z",
            "overview": {
                "otaVersion": "v1.2.0-b215",
                "shortSha": "7dd9b8f",
                "overallStatus": "pass",
                "overallPassRate": 97.5,
                "platformsPassed": 5,
                "platformsTotal": 5,
                "coldSwitchP95Ms": 22.92,
                "s01ColdBootMs": 15.7,
                "totalScreenshots": 37,
                "maxScreensCovered": 36,
            },
            "platforms": [
                {"platform": "linux-x64", "label": "Linux x64", "status": "pass", "summary": {"totalScreens": 36, "screenshotCount": 36, "coldSwitchP95Ms": 22.92}},
                {"platform": "android", "label": "Android", "status": "pass", "summary": {"totalScreens": 1, "screenshotCount": 0}},
            ],
        }), encoding="utf-8")

        mock_runs = [
            {
                "name": "EndlessInvok Public CI (Zero-Leak)",
                "path": ".github/workflows/ci.yml",
                "run_number": 412,
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_branch": "main",
                "head_sha": "9d80332abcdef1234567890",
                "run_started_at": "2026-12-27T22:00:00Z",
                "updated_at": "2026-12-27T22:06:15Z",
                "html_url": _gh_web(f"{DEFAULT_CI_REPO}/actions/runs/10001"),
            },
            {
                "name": "EndlessInvok Full-App 36-Screen Performance, Scroll & Image-Load Audit (Zero-Leak)",
                "path": ".github/workflows/ui-perf-audit.yml",
                "run_number": 188,
                "status": "completed",
                "conclusion": "success",
                "event": "push",
                "head_branch": "main",
                "head_sha": "9d80332abcdef1234567890",
                "run_started_at": "2026-12-27T22:10:00Z",
                "updated_at": "2026-12-27T22:18:40Z",
                "html_url": _gh_web(f"{DEFAULT_CI_REPO}/actions/runs/10002"),
            },
            {
                "name": "EndlessInvok Full-App 36-Screen Visual Audit (Zero-Leak)",
                "path": ".github/workflows/ui-visual-audit.yml",
                "run_number": 189,
                "status": "in_progress",
                "conclusion": None,
                "event": "workflow_dispatch",
                "head_branch": "main",
                "head_sha": "9d80332abcdef1234567890",
                "run_started_at": "2026-12-27T22:20:00Z",
                "updated_at": "2026-12-27T22:22:00Z",
                "html_url": _gh_web(f"{DEFAULT_CI_REPO}/actions/runs/10003"),
            },
        ]
        mock_release = {
            "tag_name": "v1.2.0-b215",
            "name": "《山海异兽传》OTA v1.2.0-b215",
            "published_at": "2026-12-27T18:00:00Z",
            "html_url": _gh_web(f"{DEFAULT_RELEASES_REPO}/releases/tag/v1.2.0-b215"),
            "assets": [
                {
                    "name": "ota-release-notes.json",
                    "browser_download_url": _gh_web(f"{DEFAULT_RELEASES_REPO}/releases/download/v1.2.0-b215/ota-release-notes.json"),
                    "size": 2048,
                }
            ],
        }
        mock_ota_notes = {
            "tag": "v1.2.0-b215",
            "publishedAt": "2026-12-27T18:00:00Z",
            "highlights": ["36 屏切换性能 P95 优化至 22.92ms", "修复局部渲染抖动与视觉对齐"],
        }

        payload = build_workbench(
            source_target_path=st_file,
            out_dir=out_dir,
            offline=True,
            mock_runs=mock_runs,
            mock_release=mock_release,
            mock_ota_notes=mock_ota_notes,
        )

        assert (out_dir / "index.html").is_file()
        assert (out_dir / "workbench-data.json").is_file()
        assert (out_dir / ".nojekyll").is_file()

        html_text = (out_dir / "index.html").read_text(encoding="utf-8")
        data_text = (out_dir / "workbench-data.json").read_text(encoding="utf-8")
        for needle in (
            "《山海异兽传》CI 运维工作台",
            "v1.2.0-b215",
            "7dd9b8f",
            "62f059d",
            "CI 流水线状态矩阵",
            "36 屏审计摘要与多平台验收入口",
            "./acceptance/",
            "ota-release-notes.json",
        ):
            assert needle in html_text, f"Missing '{needle}' in generated index.html"

        assert "/Users/sampleuser" not in html_text and "/Users/sampleuser" not in data_text, "Local path leaked!"
        assert payload["acceptance"]["available"] is True
        assert payload["acceptance"]["overallPassRate"] == 97.5
        assert len(payload["pipelines"]) == len(WORKFLOW_CATALOG)

        # Negative zero-leak check
        bad_file = out_dir / "bad_leak.json"
        bad_file.write_text('{"token":"ghp_1234567890abcdefghijklmnop","path":"/Users/alice/repo"}', encoding="utf-8")
        vios = verify_zero_leak_dir(out_dir)
        assert any("github_token" in v for v in vios), f"Scanner missed token: {vios}"
        assert any("local_mac_user_path" in v for v in vios), f"Scanner missed local path: {vios}"
        bad_file.unlink()

        assert verify_zero_leak_dir(out_dir) == []

    print(
        f"[build_ci_workbench] SELF-TEST PASS "
        f"(pipelines={len(payload['pipelines'])}, recentRuns={len(payload['recentRuns'])}, "
        f"ota={payload['ota']['tag']}, acceptance={payload['acceptance']['overallPassRate']}%, zero-leak verified)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build zero-leak EndlessInvok CI Workbench (gh-pages)")
    parser.add_argument("--source-target", type=Path, default=Path("source-target.json"), help="Path to source-target.json")
    parser.add_argument("--out-dir", type=Path, help="Output directory for static gh-pages site")
    parser.add_argument("--repo", default=DEFAULT_CI_REPO, help="Public CI repository (owner/name)")
    parser.add_argument("--releases-repo", default=DEFAULT_RELEASES_REPO, help="Public releases repository (owner/name)")
    parser.add_argument("--acceptance-summary", type=Path, default=None, help="Optional acceptance-summary.json path")
    parser.add_argument("--offline", action="store_true", help="Skip live GitHub API calls and build from local files only")
    parser.add_argument("--verify-zero-leak", type=Path, help="Run zero-leak scan on a directory and exit")
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-test")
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

    if not args.out_dir:
        parser.error("--out-dir is required unless --self-test or --verify-zero-leak is passed")

    token = os.environ.get("GITHUB_TOKEN") or None
    payload = build_workbench(
        source_target_path=args.source_target if args.source_target.is_file() else None,
        out_dir=args.out_dir,
        ci_repo=args.repo,
        releases_repo=args.releases_repo,
        token=token,
        offline=args.offline,
        acceptance_summary_path=args.acceptance_summary,
    )
    print(
        f"[build_ci_workbench] Built static workbench in {args.out_dir} | "
        f"OTA={payload['ota']['tag']} targetSHA={payload['sourceTarget']['shortSourceSha']} "
        f"pipelineSource={payload['pipelineSourceStatus']} acceptanceReady={payload['acceptance']['available']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
