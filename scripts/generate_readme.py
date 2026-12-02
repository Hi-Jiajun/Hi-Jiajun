from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape, unescape
from pathlib import Path
from typing import Any
from urllib import parse, request
from urllib.error import HTTPError, URLError

import yaml


PLACEHOLDER_PATTERN = re.compile(r"{{\s*([A-Z0-9_]+)\s*}}")
HTML_TAG_PATTERN = re.compile(r"<[^>]+>")
AUTO_GENERATED_NOTICE = (
    "<!-- AUTO-GENERATED FROM README.template.md AND profile-data.yml. DO NOT EDIT DIRECTLY. -->\n"
)
SANS_FONT = '-apple-system, BlinkMacSystemFont, "SF Pro Text", "HarmonyOS Sans SC", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", system-ui, sans-serif'
MONO_FONT = '"SF Mono", "JetBrains Mono", ui-monospace, Menlo, Consolas, monospace'
HTTP_TIMEOUT = 15
MAX_RETRY = 3
MAX_PAGES = 20

# Strict Apple HIG / HarmonyOS NEXT Neutral + Single-Accent Tonal System (Zero Rainbow)
APPLE_PALETTE: dict[str, dict[str, str]] = {
    "light": {
        "card_bg": "#F5F5F7",
        "card_border": "#E5E5EA",
        "tile_bg": "#FFFFFF",
        "tile_border": "#E6E6EB",
        "icon_bg": "#FFFFFF",
        "icon_border": "#E5E5EA",
        "icon_fg": "#1D1D1F",
        "accent_soft": "#E8F1FB",
        "accent_border": "#CBE0F8",
        "accent": "#0066CC",
        "text": "#1D1D1F",
        "text_soft": "#48484A",
        "muted": "#86868B",
        "divider": "#E5E5EA",
        "track": "#E5E5EA",
        "arc": "#1D1D1F",
    },
    "dark": {
        "card_bg": "#161618",
        "card_border": "#2A2A2E",
        "tile_bg": "#1F1F23",
        "tile_border": "#2E2E34",
        "icon_bg": "#232328",
        "icon_border": "#323238",
        "icon_fg": "#F5F5F7",
        "accent_soft": "#172638",
        "accent_border": "#233B57",
        "accent": "#4DA3FF",
        "text": "#F5F5F7",
        "text_soft": "#C7C7CC",
        "muted": "#8E8E93",
        "divider": "#27272B",
        "track": "#2A2A2F",
        "arc": "#FFFFFF",
    },
}

# Cohesive single-hue cobalt-to-slate tonal scale for Donut chart (zero clashing rainbow colors)
TONAL_RING: dict[str, list[str]] = {
    "light": ["#0066CC", "#2E8AE6", "#66AFF7", "#8FA2B5", "#B3BFC9", "#CFD7DF"],
    "dark": ["#2997FF", "#5AC8FA", "#7DA8CC", "#687685", "#4B5561", "#353C45"],
}

MIME_BY_EXT = {
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
}

# Precision 24x24 SF-Symbol / HarmonyOS-inspired stroke vector primitives
ICON_PATHS: dict[str, str] = {
    "network": (
        '<rect x="9" y="3" width="6" height="5" rx="1.5"/>'
        '<rect x="3" y="16" width="6" height="5" rx="1.5"/>'
        '<rect x="15" y="16" width="6" height="5" rx="1.5"/>'
        '<path d="M12 8v4m0 0H6v4m6-4h6v4"/>'
    ),
    "sliders": (
        '<path d="M4 6h16M4 12h16M4 18h16"/>'
        '<circle cx="9" cy="6" r="2.1" fill="var(--ib, #fff)"/>'
        '<circle cx="15" cy="12" r="2.1" fill="var(--ib, #fff)"/>'
        '<circle cx="10" cy="18" r="2.1" fill="var(--ib, #fff)"/>'
    ),
    "layers": (
        '<path d="M12 3.2 3.5 7.8 12 12.4l8.5-4.6L12 3.2Z"/>'
        '<path d="m3.5 12.2 8.5 4.6 8.5-4.6"/>'
        '<path d="m3.5 16.6 8.5 4.6 8.5-4.6"/>'
    ),
    "window": (
        '<rect x="3" y="4" width="18" height="16" rx="3"/>'
        '<path d="M3 9h18"/>'
        '<circle cx="6.5" cy="6.5" r="0.8" fill="currentColor" stroke="none"/>'
        '<circle cx="9.5" cy="6.5" r="0.8" fill="currentColor" stroke="none"/>'
    ),
    "wifi": (
        '<path d="M5 12.8a10 10 0 0 1 14 0"/>'
        '<path d="M8.5 16.2a5 5 0 0 1 7 0"/>'
        '<path d="M2.2 9.4a14.8 14.8 0 0 1 19.6 0"/>'
        '<circle cx="12" cy="19.5" r="1.25" fill="currentColor" stroke="none"/>'
    ),
    "antenna": (
        '<path d="M4.9 19.1a10 10 0 0 1 0-14.2M19.1 4.9a10 10 0 0 1 0 14.2"/>'
        '<path d="M7.8 16.2a6 6 0 0 1 0-8.4M16.2 7.8a6 6 0 0 1 0 8.4"/>'
        '<circle cx="12" cy="12" r="1.8"/>'
    ),
    "bolt": '<path d="M13.2 3 5.5 13.6h5.8L10.6 21l7.9-10.6h-5.8L13.2 3Z"/>',
    "cpu": (
        '<rect x="6" y="6" width="12" height="12" rx="2.5"/>'
        '<rect x="9.5" y="9.5" width="5" height="5" rx="1"/>'
        '<path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>'
    ),
    "git_pr": (
        '<circle cx="6" cy="6" r="2.2"/>'
        '<circle cx="6" cy="18" r="2.2"/>'
        '<circle cx="18" cy="18" r="2.2"/>'
        '<path d="M6 8.2v7.6M18 15.8V9a3 3 0 0 0-3-3h-3"/>'
        '<path d="m14 3.5-2.5 2.5L14 8.5"/>'
    ),
    "doc": (
        '<rect x="4.5" y="3" width="15" height="18" rx="2.6"/>'
        '<path d="M8.5 8.2h7M8.5 12h7M8.5 15.8h4.5"/>'
    ),
    "book": (
        '<path d="M4.5 5.5A2.5 2.5 0 0 1 7 3h12.5v16.5H7a2.5 2.5 0 0 0-2.5 2V5.5Z"/>'
        '<path d="M4.5 19.5A2.5 2.5 0 0 1 7 17h12.5"/>'
    ),
    "grid": (
        '<rect x="4" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="4" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="4" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
        '<rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.6"/>'
    ),
    "tv": (
        '<rect x="3" y="6.5" width="18" height="13" rx="3"/>'
        '<path d="m8 3 3.5 3.5M16 3l-3.5 3.5M9.5 11.5v3M14.5 11.5v3"/>'
    ),
    "rss": (
        '<path d="M5 11a8 8 0 0 1 8 8"/>'
        '<path d="M5 5a14 14 0 0 1 14 14"/>'
        '<circle cx="6" cy="18" r="1.4" fill="currentColor" stroke="none"/>'
    ),
    "mail": (
        '<rect x="3" y="5" width="18" height="14" rx="2.6"/>'
        '<path d="m3.6 6.8 8.4 5.8 8.4-5.8"/>'
    ),
    "arrow_ne": '<path d="M8 16 16 8M9.5 8H16v6.5"/>',
    "star": '<path d="m12 3.6 2.5 5.1 5.6.8-4.1 4 1 5.6L12 16.4l-5 2.7 1-5.6-4.1-4 5.6-.8L12 3.6Z"/>',
    "commit": '<circle cx="12" cy="12" r="3.2"/><path d="M3 12h5.8M15.2 12H21"/>',
    "issue": '<circle cx="12" cy="12" r="8.2"/><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/>',
    "clock": '<circle cx="12" cy="12" r="8.2"/><path d="M12 7.5V12l3 1.8"/>',
    "code": '<path d="m8.5 8-4 4 4 4M15.5 8l4 4-4 4"/>',
    "globe": '<circle cx="12" cy="12" r="8.5"/><path d="M3.6 12h16.8M12 3.5c2.5 2.4 3.8 5.4 3.8 8.5s-1.3 6.1-3.8 8.5c-2.5-2.4-3.8-5.4-3.8-8.5s1.3-6.1 3.8-8.5Z"/>',
}


def svg_icon(
    name: str,
    x: float,
    y: float,
    size: float,
    color: str,
    stroke_w: float = 1.75,
    bg_fill: str = "#FFFFFF",
) -> str:
    raw = ICON_PATHS.get(name, ICON_PATHS["grid"]).replace("var(--ib, #fff)", bg_fill).replace("currentColor", color)
    scale = size / 24.0
    return (
        f'<g transform="translate({x:.1f} {y:.1f}) scale({scale:.4f})" '
        f'fill="none" stroke="{color}" stroke-width="{stroke_w:.2f}" '
        f'stroke-linecap="round" stroke-linejoin="round">{raw}</g>'
    )


def svg_squircle_icon(
    name: str,
    x: float,
    y: float,
    box_size: float,
    rx: float,
    bg: str,
    border: str,
    fg: str,
    icon_ratio: float = 0.52,
) -> str:
    icon_sz = box_size * icon_ratio
    pad = (box_size - icon_sz) / 2.0
    return (
        f'  <rect x="{x}" y="{y}" width="{box_size}" height="{box_size}" rx="{rx}" fill="{bg}" stroke="{border}" stroke-width="1" />\n'
        f"  {svg_icon(name, x + pad, y + pad, icon_sz, fg, stroke_w=1.8, bg_fill=bg)}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate GitHub profile README from template and config.")
    parser.add_argument("--config", default="profile-data.yml")
    parser.add_argument("--template", default="README.template.md")
    parser.add_argument("--output", default="README.md")
    parser.add_argument("--banner-dir", default="assets/generated/banner")
    parser.add_argument("--pills-dir", default="assets/generated/pills")
    parser.add_argument("--cards-dir", default="assets/generated/cards")
    parser.add_argument("--upstream-dir", default="assets/generated/upstream")
    parser.add_argument("--posts-dir", default="assets/generated/posts")
    parser.add_argument("--sponsors-dir", default="assets/generated/sponsors")
    parser.add_argument("--stats-dir", default="assets/generated/stats")
    parser.add_argument("--rss-file", default=None, help="Optional local RSS XML file path for offline testing")
    parser.add_argument("--strict", action="store_true", help="Validate public showcase repos and forbid U+00B7")
    return parser.parse_args()


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path}")
    return data


def github_request(
    url: str,
    token: str | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, str]]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Hi-Jiajun-profile-readme-generator",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data_bytes: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload).encode("utf-8")

    req = request.Request(url, data=data_bytes, headers=headers, method="POST" if data_bytes else "GET")
    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRY + 1):
        try:
            with request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
                body = response.read().decode("utf-8")
                header_map = {k: v for k, v in response.headers.items()}
            return json.loads(body), header_map
        except HTTPError as exc:
            exc_headers = exc.headers or {}
            remaining = exc_headers.get("X-RateLimit-Remaining")
            reset = exc_headers.get("X-RateLimit-Reset")
            detail = f" (rate limit remaining={remaining}, reset={reset})" if remaining is not None else ""
            if exc.code < 500 and exc.code != 429:
                raise RuntimeError(f"GitHub API {exc.code} on {url}{detail}: {exc.reason}") from exc
            last_exc = exc
            if attempt < MAX_RETRY:
                time.sleep(2 ** attempt)
        except (URLError, OSError) as exc:
            last_exc = exc
            if attempt < MAX_RETRY:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"GitHub API failed after {MAX_RETRY} attempts on {url}: {last_exc}") from last_exc


def fetch_repositories(username: str, token: str | None = None) -> list[dict[str, Any]]:
    repos: list[dict[str, Any]] = []
    page = 1
    while page <= MAX_PAGES:
        url = f"https://api.github.com/users/{username}/repos?per_page=100&page={page}&sort=updated&type=owner"
        data, _ = github_request(url, token=token)
        if not data:
            break
        if not isinstance(data, list):
            raise RuntimeError(f"Unexpected GitHub API response: {data}")
        repos.extend(data)
        if len(data) < 100:
            break
        page += 1
    return repos


def fetch_single_repo(username: str, repo_name: str, token: str | None = None) -> dict[str, Any] | None:
    url = f"https://api.github.com/repos/{username}/{repo_name}"
    try:
        data, _ = github_request(url, token=token)
        return data if isinstance(data, dict) else None
    except RuntimeError as exc:
        if "404" in str(exc):
            return None
        raise


def format_date(value: str | None) -> str:
    if not value:
        return "-"
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


KIN_NO_START = set("、，。：；！？）》」】%),.:;!?")


def char_visual_width(ch: str) -> float:
    if ord(ch) > 127:
        return 1.0
    if ch in "ilI1.,:;|!'` ":
        return 0.28
    if ch in "mwMW@%":
        return 0.82
    if "A" <= ch <= "Z":
        return 0.65
    return 0.54


def visual_width(text: str) -> float:
    return sum(char_visual_width(ch) for ch in text)


def truncate_visual(text: str, max_units: float) -> str:
    acc = 0.0
    out: list[str] = []
    for ch in text:
        w = char_visual_width(ch)
        if acc + w > max_units:
            return "".join(out).rstrip() + "…"
        out.append(ch)
        acc += w
    return text


def tokenize_cjk_latin(text: str) -> list[str]:
    raw_tokens = re.findall(r"[A-Za-z0-9._+#/-]+|\s+|.", text)
    merged: list[str] = []
    for tok in raw_tokens:
        if merged and tok in KIN_NO_START:
            merged[-1] += tok
        else:
            merged.append(tok)
    return merged


def wrap_visual(text: str, line_units: float, max_lines: int = 2) -> list[str]:
    tokens = tokenize_cjk_latin(text.strip())
    lines: list[str] = []
    cur = ""
    acc = 0.0
    for idx, tok in enumerate(tokens):
        if not cur and tok.isspace():
            continue
        tw = visual_width(tok)
        allow = line_units + (0.75 if tok[-1:] in KIN_NO_START else 0.0)
        if cur and acc + tw > allow:
            if len(lines) + 1 >= max_lines:
                rem = cur + tok + "".join(tokens[idx + 1 :])
                lines.append(truncate_visual(rem.strip(), line_units))
                return lines
            lines.append(cur.rstrip())
            cur = "" if tok.isspace() else tok
            acc = 0.0 if tok.isspace() else tw
        else:
            cur += tok
            acc += tw
    if cur.strip():
        lines.append(cur.rstrip())
    return lines[:max_lines]


def write_if_changed(path: Path, content: str) -> str:
    new_bytes = content.encode("utf-8")
    digest = hashlib.sha256(new_bytes).hexdigest()[:12]
    if path.exists() and path.read_bytes() == new_bytes:
        return digest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new_bytes)
    return digest


def fetch_cached_image(url: str, cache_dir: Path | None = None) -> tuple[bytes, str]:
    if cache_dir:
        url_hash = hashlib.sha256(url.encode()).hexdigest()[:16]
        cache_path = cache_dir / url_hash
        meta_path = cache_dir / f"{url_hash}.meta"
        if cache_path.exists() and meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("url") == url:
                return cache_path.read_bytes(), meta["content_type"]

    req = request.Request(url, headers={"User-Agent": "Hi-Jiajun-profile-readme-generator"})
    with request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
        body = response.read()
        content_type = response.headers.get_content_type() or ""
    if not content_type.startswith("image/"):
        ext = Path(parse.urlparse(url).path).suffix.lower()
        content_type = MIME_BY_EXT.get(ext, "image/png")

    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(body)
        meta_path.write_text(json.dumps({"url": url, "content_type": content_type}), encoding="utf-8")
    return body, content_type


def render_responsive_picture(
    desktop_light: tuple[Path, str],
    desktop_dark: tuple[Path, str],
    mobile_light: tuple[Path, str],
    mobile_dark: tuple[Path, str],
    alt: str,
    width: str,
) -> str:
    dl_p, dl_h = desktop_light
    dd_p, dd_h = desktop_dark
    ml_p, ml_h = mobile_light
    md_p, md_h = mobile_dark
    return (
        f"<picture>"
        f'<source media="(max-width: 640px) and (prefers-color-scheme: dark)" srcset="./{md_p.as_posix()}?v={md_h}" />'
        f'<source media="(max-width: 640px)" srcset="./{ml_p.as_posix()}?v={ml_h}" />'
        f'<source media="(prefers-color-scheme: dark)" srcset="./{dd_p.as_posix()}?v={dd_h}" />'
        f'<img width="{width}" src="./{dl_p.as_posix()}?v={dl_h}" alt="{escape(alt, quote=True)}" />'
        f"</picture>"
    )


def render_pill_svg(slug: str, icon: str, label: str, theme_mode: str) -> tuple[str, int]:
    p = APPLE_PALETTE[theme_mode]
    w = max(98, int(round(visual_width(label) * 12.8 + 62)))
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} 34" width="{w}" height="34" role="img" aria-label="{escape(label, quote=True)}">
  <rect x="0.5" y="0.5" width="{w - 1}" height="33" rx="16.5" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  {svg_icon(icon, 13, 9.5, 15, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="34" y="21.5" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="12.5" font-weight="500">{escape(label)}</text>
  {svg_icon("arrow_ne", w - 23, 11, 12, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
</svg>
'''
    return svg, w


def render_quick_links_section(profile: dict[str, Any], pills_dir: Path) -> str:
    specs: list[tuple[str, str, str, str]] = []
    if profile.get("blog_url"):
        specs.append(("blog", "book", "个人博客", profile["blog_url"]))
    if profile.get("projects_url"):
        specs.append(("projects", "grid", "全部项目", profile["projects_url"]))
    if profile.get("bilibili_url"):
        specs.append(("bilibili", "tv", "Bilibili", profile["bilibili_url"]))
    if profile.get("rss_url"):
        specs.append(("rss", "rss", "RSS 订阅", profile["rss_url"]))
    if profile.get("email"):
        specs.append(("email", "mail", "邮件联系", f"mailto:{profile['email']}"))

    expected: set[str] = set()
    pills_html: list[str] = []
    for slug, icon, label, url in specs:
        l_svg, _ = render_pill_svg(slug, icon, label, "light")
        d_svg, _ = render_pill_svg(slug, icon, label, "dark")
        lp = pills_dir / f"{slug}-light.svg"
        dp = pills_dir / f"{slug}-dark.svg"
        expected.update({lp.stem, dp.stem})
        lh = write_if_changed(lp, l_svg)
        dh = write_if_changed(dp, d_svg)
        pills_html.append(
            f'<a href="{escape(url, quote=True)}"><picture>'
            f'<source media="(prefers-color-scheme: dark)" srcset="./{dp.as_posix()}?v={dh}" />'
            f'<img height="32" src="./{lp.as_posix()}?v={lh}" alt="{escape(label, quote=True)}" />'
            f"</picture></a>"
        )

    if pills_dir.exists():
        for existing in pills_dir.glob("*.svg"):
            if existing.stem not in expected:
                existing.unlink()

    return "<p align=\"center\">\n  " + "&nbsp;&nbsp;".join(pills_html) + "\n</p>"


def render_banner_desktop_svg(banner_cfg: dict[str, Any], avatar_uri: str | None, theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    clip_main = f"hero-clip-{theme_mode}"
    clip_av = f"avatar-clip-{theme_mode}"

    bio_lines = banner_cfg.get("bio_lines", [])[:2]
    bio_svg = "\n".join(
        f'  <text x="36" y="{132 + idx * 23}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="13.8">{escape(line)}</text>'
        for idx, line in enumerate(bio_lines)
    )

    avatar_block = ""
    text_x = 36
    if avatar_uri:
        text_x = 108
        avatar_block = (
            f'  <defs><clipPath id="{clip_av}"><rect x="36" y="34" width="58" height="58" rx="15" /></clipPath></defs>\n'
            f'  <image href="{avatar_uri}" x="36" y="34" width="58" height="58" clip-path="url(#{clip_av})" preserveAspectRatio="xMidYMid slice" />\n'
            f'  <rect x="36" y="34" width="58" height="58" rx="15" fill="none" stroke="{p["card_border"]}" stroke-width="1" />'
        )

    tiles_svg: list[str] = []
    col_x = [492, 674]
    row_y = [22, 110]
    for idx, tile in enumerate(banner_cfg.get("tiles", [])[:4]):
        tx = col_x[idx % 2]
        ty = row_y[idx // 2]
        icon_name = tile.get("icon", "layers")
        tiles_svg.append(
            f'  <rect x="{tx}" y="{ty}" width="174" height="78" rx="15" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <rect x="{tx + 14}" y="{ty + 14}" width="28" height="28" rx="8" fill="{p["accent_soft"]}" />\n'
            f'  {svg_icon(icon_name, tx + 20, ty + 20, 16, p["accent"], stroke_w=1.8, bg_fill=p["accent_soft"])}\n'
            f'  <text x="{tx + 50}" y="{ty + 33}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="13.5" font-weight="600">{escape(tile["title"])}</text>\n'
            f'  <text x="{tx + 14}" y="{ty + 62}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="11.5">{escape(tile["detail"])}</text>'
        )

    title = banner_cfg.get("title", "KiLiminal")
    subtitle = banner_cfg.get("subtitle", "@Hi-Jiajun")
    domain = banner_cfg.get("domain", "")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 210" width="880" height="210" role="img" aria-label="{escape(title, quote=True)}">
  <defs>
    <clipPath id="{clip_main}">
      <rect x="0.5" y="0.5" width="879" height="209" rx="22" />
    </clipPath>
  </defs>
  <rect x="0.5" y="0.5" width="879" height="209" rx="22" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <g clip-path="url(#{clip_main})" stroke="{p["arc"]}" stroke-opacity="0.045" fill="none" stroke-width="1.2">
    <circle cx="480" cy="210" r="140" />
    <circle cx="480" cy="210" r="220" />
    <circle cx="480" cy="210" r="300" />
  </g>
{avatar_block}
  <text x="{text_x}" y="52" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="12" font-weight="500">{escape(banner_cfg.get("kicker", ""))}</text>
  <text x="{text_x}" y="86" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="30" font-weight="700" letter-spacing="-0.5">{escape(title)}<tspan fill="{p["muted"]}" font-size="14.5" font-weight="400">  {escape(subtitle)}</tspan></text>
{bio_svg}
  {svg_icon("globe", 36, 172, 14, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="55" y="183.5" fill="{p["accent"]}" font-family='{MONO_FONT}' font-size="12.2" font-weight="500">{escape(domain)}</text>
{chr(10).join(tiles_svg)}
</svg>
'''


def render_banner_mobile_svg(banner_cfg: dict[str, Any], avatar_uri: str | None, theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    clip_av = f"avatar-m-clip-{theme_mode}"
    bio_lines = banner_cfg.get("mobile_bio_lines") or banner_cfg.get("bio_lines", [])[:2]
    bio_svg = "\n".join(
        f'  <text x="20" y="{98 + idx * 20}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="12.8">{escape(line)}</text>'
        for idx, line in enumerate(bio_lines[:2])
    )

    avatar_block = ""
    tx_id = 20
    if avatar_uri:
        tx_id = 74
        avatar_block = (
            f'  <defs><clipPath id="{clip_av}"><rect x="20" y="24" width="44" height="44" rx="11" /></clipPath></defs>\n'
            f'  <image href="{avatar_uri}" x="20" y="24" width="44" height="44" clip-path="url(#{clip_av})" preserveAspectRatio="xMidYMid slice" />\n'
            f'  <rect x="20" y="24" width="44" height="44" rx="11" fill="none" stroke="{p["card_border"]}" stroke-width="1" />'
        )

    tiles_svg: list[str] = []
    col_x = [18, 199]
    row_y = [134, 196]
    for idx, tile in enumerate(banner_cfg.get("tiles", [])[:4]):
        tx = col_x[idx % 2]
        ty = row_y[idx // 2]
        icon_name = tile.get("icon", "layers")
        tiles_svg.append(
            f'  <rect x="{tx}" y="{ty}" width="173" height="54" rx="13" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <rect x="{tx + 10}" y="{ty + 13}" width="26" height="26" rx="7.5" fill="{p["accent_soft"]}" />\n'
            f'  {svg_icon(icon_name, tx + 15.5, ty + 18.5, 15, p["accent"], stroke_w=1.8, bg_fill=p["accent_soft"])}\n'
            f'  <text x="{tx + 44}" y="{ty + 24}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12.2" font-weight="600">{escape(tile["title"])}</text>\n'
            f'  <text x="{tx + 44}" y="{ty + 41}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="10.2">{escape(tile["detail"])}</text>'
        )

    title = banner_cfg.get("title", "KiLiminal")
    subtitle = banner_cfg.get("subtitle", "@Hi-Jiajun")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 390 266" width="390" height="266" role="img" aria-label="{escape(title, quote=True)}">
  <rect x="0.5" y="0.5" width="389" height="265" rx="20" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{avatar_block}
  <text x="{tx_id}" y="40" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" font-weight="500">{escape(banner_cfg.get("kicker", ""))}</text>
  <text x="{tx_id}" y="64" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="22" font-weight="700" letter-spacing="-0.3">{escape(title)}<tspan fill="{p["muted"]}" font-size="12.5" font-weight="400">  {escape(subtitle)}</tspan></text>
{bio_svg}
{chr(10).join(tiles_svg)}
</svg>
'''


def render_banner_section(banner_cfg: dict[str, Any], avatar_url: str | None, banner_dir: Path, cache_dir: Path) -> str:
    avatar_uri: str | None = None
    if avatar_url:
        try:
            av_bytes, av_mime = fetch_cached_image(avatar_url, cache_dir=cache_dir)
            avatar_uri = f"data:{av_mime};base64,{base64.b64encode(av_bytes).decode('ascii')}"
        except (HTTPError, URLError, OSError) as exc:
            print(f"Warning: could not fetch avatar image ({exc}); rendering without avatar.", file=sys.stderr)

    dl_p = banner_dir / "banner-light.svg"
    dd_p = banner_dir / "banner-dark.svg"
    ml_p = banner_dir / "banner-mobile-light.svg"
    md_p = banner_dir / "banner-mobile-dark.svg"

    dl_h = write_if_changed(dl_p, render_banner_desktop_svg(banner_cfg, avatar_uri, "light"))
    dd_h = write_if_changed(dd_p, render_banner_desktop_svg(banner_cfg, avatar_uri, "dark"))
    ml_h = write_if_changed(ml_p, render_banner_mobile_svg(banner_cfg, avatar_uri, "light"))
    md_h = write_if_changed(md_p, render_banner_mobile_svg(banner_cfg, avatar_uri, "dark"))

    return render_responsive_picture(
        desktop_light=(dl_p, dl_h),
        desktop_dark=(dd_p, dd_h),
        mobile_light=(ml_p, ml_h),
        mobile_dark=(md_p, md_h),
        alt="KiLiminal (Hi-Jiajun)",
        width="100%",
    )


def render_card_desktop_svg(
    repo_name: str,
    icon_name: str,
    category: str,
    summary_lines: list[str],
    language: str,
    stars: int,
    pushed: str,
    theme_mode: str,
) -> str:
    p = APPLE_PALETTE[theme_mode]
    sub_meta = f"{category}  |  {language}"
    lines_svg = "\n".join(
        f'  <text x="20" y="{84 + idx * 20}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="12.8">{escape(line)}</text>'
        for idx, line in enumerate(summary_lines[:2])
    )
    if stars > 0:
        left_footer = (
            f'  {svg_icon("star", 20, 128.5, 13, p["muted"], stroke_w=1.8, bg_fill=p["card_bg"])}\n'
            f'  <text x="37" y="139.5" fill="{p["muted"]}" font-family=\'{MONO_FONT}\' font-size="11">{stars}</text>'
        )
    else:
        left_footer = (
            f'  {svg_icon("code", 20, 128.5, 13, p["muted"], stroke_w=1.8, bg_fill=p["card_bg"])}\n'
            f'  <text x="37" y="139.5" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="11">开源仓库</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 156" width="420" height="156" role="img" aria-label="{escape(repo_name, quote=True)}">
  <rect x="0.5" y="0.5" width="419" height="155" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon(icon_name, 20, 18, 38, 10.5, p["icon_bg"], p["icon_border"], p["accent"], icon_ratio=0.50)}
  <text x="68" y="34" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="16.5" font-weight="600" letter-spacing="-0.2">{escape(repo_name)}</text>
  <text x="68" y="52" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11.5">{escape(sub_meta)}</text>
  {svg_icon("arrow_ne", 386, 20, 15, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
{lines_svg}
  <line x1="20" y1="119" x2="400" y2="119" stroke="{p["divider"]}" stroke-width="1" />
{left_footer}
  {svg_icon("clock", 316, 129, 12.5, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
  <text x="400" y="139.5" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="10.5" text-anchor="end">{escape(pushed)}</text>
</svg>
'''


def render_card_mobile_svg(
    repo_name: str,
    icon_name: str,
    category: str,
    mobile_lines: list[str],
    language: str,
    pushed: str,
    theme_mode: str,
) -> str:
    p = APPLE_PALETTE[theme_mode]
    title_size = "14.5" if len(repo_name) <= 17 else ("13.0" if len(repo_name) <= 21 else "11.8")
    short_lang = language.split("/")[0].strip()
    short_date = pushed[5:] if len(pushed) >= 10 else pushed
    lines_svg = "\n".join(
        f'  <text x="15" y="{88 + idx * 19}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="12.2">{escape(line)}</text>'
        for idx, line in enumerate(mobile_lines[:2])
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 154" width="216" height="154" role="img" aria-label="{escape(repo_name, quote=True)}">
  <rect x="0.5" y="0.5" width="215" height="153" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon(icon_name, 15, 14, 28, 8, p["icon_bg"], p["icon_border"], p["accent"], icon_ratio=0.52)}
  <text x="51" y="32" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" font-weight="500">{escape(category)}</text>
  {svg_icon("arrow_ne", 188, 17, 13, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
  <text x="15" y="63" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="{title_size}" font-weight="600" letter-spacing="-0.2">{escape(repo_name)}</text>
{lines_svg}
  <text x="15" y="137" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="10.8">{escape(short_lang)}</text>
  <text x="201" y="137" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="10.5" text-anchor="end">{escape(short_date)}</text>
</svg>
'''


def render_projects_blocks(
    projects_cfg: dict[str, Any],
    repo_map: dict[str, dict[str, Any]],
    cards_dir: Path,
    username: str,
) -> tuple[str, str]:
    featured = projects_cfg.get("featured", [])
    cards: list[str] = []
    for entry in featured:
        repo_name = entry["repo"]
        repo = repo_map.get(repo_name)
        repo_url = repo["html_url"] if repo else f"https://github.com/{username}/{repo_name}"
        language = entry.get("language") or (repo.get("language") if repo else None) or "-"
        stars = int(repo.get("stargazers_count", 0)) if repo else 0
        pushed = format_date(repo.get("pushed_at") if repo else None)
        cat = entry.get("category", "开源项目")
        icon_name = entry.get("icon", "grid")
        sum_lines = entry.get("summary_lines", [])
        mob_lines = entry.get("mobile_lines") or sum_lines

        dl_p = cards_dir / f"{repo_name}-light.svg"
        dd_p = cards_dir / f"{repo_name}-dark.svg"
        ml_p = cards_dir / f"{repo_name}-mobile-light.svg"
        md_p = cards_dir / f"{repo_name}-mobile-dark.svg"

        dl_h = write_if_changed(dl_p, render_card_desktop_svg(repo_name, icon_name, cat, sum_lines, language, stars, pushed, "light"))
        dd_h = write_if_changed(dd_p, render_card_desktop_svg(repo_name, icon_name, cat, sum_lines, language, stars, pushed, "dark"))
        ml_h = write_if_changed(ml_p, render_card_mobile_svg(repo_name, icon_name, cat, mob_lines, language, pushed, "light"))
        md_h = write_if_changed(md_p, render_card_mobile_svg(repo_name, icon_name, cat, mob_lines, language, pushed, "dark"))

        pic = render_responsive_picture(
            desktop_light=(dl_p, dl_h),
            desktop_dark=(dd_p, dd_h),
            mobile_light=(ml_p, ml_h),
            mobile_dark=(md_p, md_h),
            alt=repo_name,
            width="49%",
        )
        cards.append(f'<a href="{escape(repo_url, quote=True)}">{pic}</a>')

    rows = ["<p align=\"center\">\n  " + "&nbsp;".join(cards[i : i + 2]) + "\n</p>" for i in range(0, len(cards), 2)]
    featured_html = "\n\n".join(rows)

    more_entries = projects_cfg.get("more", [])
    if not more_entries:
        return featured_html, ""

    lines = [
        "<details>",
        f"<summary>展开其余 {len(more_entries)} 个公开仓库</summary>\n",
    ]
    for entry in more_entries:
        repo_name = entry["repo"]
        repo = repo_map.get(repo_name)
        repo_url = repo["html_url"] if repo else f"https://github.com/{username}/{repo_name}"
        lang = entry.get("language") or (repo.get("language") if repo else None)
        meta_suffix = f" `{lang}`" if lang else ""
        lines.append(f"- [{repo_name}]({repo_url}){meta_suffix}：{entry['note_zh']}")
    lines.append("\n</details>")
    return featured_html, "\n".join(lines)


def prune_stale_svgs(directory: Path, expected_stems: set[str]) -> None:
    if not directory.exists():
        return
    for existing in directory.glob("*.svg"):
        if existing.stem not in expected_stems:
            existing.unlink()


def fetch_upstream_prs(
    username: str,
    target_repos: set[str],
    token: str | None = None,
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {r.lower(): {"merged": 0, "open": 0} for r in target_repos}
    if not target_repos:
        return counts

    if token:
        query = """
        query($login: String!, $after: String) {
          user(login: $login) {
            pullRequests(first: 100, after: $after, states: [MERGED, OPEN], orderBy: {field: UPDATED_AT, direction: DESC}) {
              pageInfo { hasNextPage endCursor }
              nodes {
                state
                repository { nameWithOwner isPrivate }
              }
            }
          }
        }
        """
        cursor: str | None = None
        ok = True
        for _ in range(5):
            try:
                res, _ = github_request(
                    "https://api.github.com/graphql",
                    token=token,
                    payload={"query": query, "variables": {"login": username, "after": cursor}},
                )
            except RuntimeError as exc:
                print(f"Warning: GraphQL upstream PR query failed, falling back to REST: {exc}", file=sys.stderr)
                ok = False
                break
            prs_obj = (res or {}).get("data", {}).get("user", {}).get("pullRequests")
            if not prs_obj or (res or {}).get("errors"):
                ok = False
                break
            for node in prs_obj.get("nodes", []):
                repo_info = node.get("repository") or {}
                if repo_info.get("isPrivate"):
                    continue
                nwo = (repo_info.get("nameWithOwner") or "").lower()
                if nwo in counts:
                    if node.get("state") == "MERGED":
                        counts[nwo]["merged"] += 1
                    elif node.get("state") == "OPEN":
                        counts[nwo]["open"] += 1
            page_info = prs_obj.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
        if ok:
            return counts

    for repo_slug in sorted(target_repos):
        key = repo_slug.lower()
        for state_key, gh_qual in (("merged", "is:merged"), ("open", "is:open")):
            q = parse.quote(f"is:pr author:{username} repo:{repo_slug} {gh_qual}")
            try:
                res, _ = github_request(f"https://api.github.com/search/issues?q={q}&per_page=1", token=token)
                if isinstance(res, dict) and "total_count" in res:
                    counts[key][state_key] = int(res["total_count"])
            except RuntimeError as exc:
                print(f"Warning: upstream PR fallback failed for {repo_slug}: {exc}", file=sys.stderr)
    return counts


def render_upstream_desktop_svg(title: str, status_label: str, note_zh: str, theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    pill_w = max(72, int(visual_width(status_label) * 11.5 + 22))
    pill_x = 376 - pill_w
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 106" width="420" height="106" role="img" aria-label="{escape(title, quote=True)}">
  <rect x="0.5" y="0.5" width="419" height="105" rx="17" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon("git_pr", 18, 17, 34, 9.5, p["accent_soft"], p["accent_border"], p["accent"], icon_ratio=0.52)}
  <text x="62" y="39" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14.8" font-weight="600" letter-spacing="-0.15">{escape(title)}</text>
  <rect x="{pill_x}" y="23" width="{pill_w}" height="22" rx="11" fill="{p["accent_soft"]}" />
  <text x="{pill_x + pill_w / 2:.1f}" y="38" fill="{p["accent"]}" font-family='{SANS_FONT}' font-size="11" font-weight="600" text-anchor="middle">{escape(status_label)}</text>
  {svg_icon("arrow_ne", 386, 27, 14, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
  <text x="18" y="82" fill="{p["text_soft"]}" font-family='{SANS_FONT}' font-size="12.5">{escape(truncate_visual(note_zh, 29))}</text>
</svg>
'''


def render_upstream_mobile_svg(title: str, status_label: str, note_zh: str, theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    pill_w = max(62, int(visual_width(status_label) * 10.2 + 16))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 116" width="216" height="116" role="img" aria-label="{escape(title, quote=True)}">
  <rect x="0.5" y="0.5" width="215" height="115" rx="15" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon("git_pr", 14, 14, 26, 7.5, p["accent_soft"], p["accent_border"], p["accent"], icon_ratio=0.54)}
  <rect x="{202 - pill_w}" y="16" width="{pill_w}" height="21" rx="10.5" fill="{p["accent_soft"]}" />
  <text x="{202 - pill_w / 2:.1f}" y="30" fill="{p["accent"]}" font-family='{SANS_FONT}' font-size="10.2" font-weight="600" text-anchor="middle">{escape(status_label)}</text>
  <text x="14" y="64" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="13.5" font-weight="600">{escape(title)}</text>
  <text x="14" y="92" fill="{p["text_soft"]}" font-family='{SANS_FONT}' font-size="11.8">{escape(truncate_visual(note_zh, 14.8))}</text>
</svg>
'''


def render_upstream_section(
    username: str,
    upstream_cfg: dict[str, Any],
    upstream_dir: Path,
    token: str | None = None,
) -> str:
    items = upstream_cfg.get("items", [])
    if not items:
        return ""

    target_repos = {r for item in items for r in item.get("repos", [])}
    counts = fetch_upstream_prs(username, target_repos, token=token)

    cards: list[str] = []
    expected: set[str] = set()
    for idx, item in enumerate(items):
        repos: list[str] = item.get("repos", [])
        if not repos:
            continue
        merged = sum(counts.get(r.lower(), {}).get("merged", 0) for r in repos)
        open_n = sum(counts.get(r.lower(), {}).get("open", 0) for r in repos)

        if len(repos) == 1:
            pr_url = f"https://github.com/{repos[0]}/pulls?q={parse.quote(f'is:pr author:{username}')}"
        else:
            repo_quals = " ".join(f"repo:{r}" for r in repos)
            pr_url = f"https://github.com/pulls?q={parse.quote(f'is:pr author:{username} {repo_quals}')}"

        parts: list[str] = []
        if merged > 0:
            parts.append(f"{merged} 合入")
        if open_n > 0:
            parts.append(f"{open_n} 在审")
        status_label = " / ".join(parts) if parts else "参与贡献"
        mob_status = f"{merged} 合入" if (merged > 0 and open_n == 0) else (f"{merged}+{open_n} PR" if merged and open_n else status_label)

        title = item.get("title") or repos[0]
        mob_title = item.get("mobile_title") or repos[0].split("/")[-1]
        note_zh = item.get("note_zh", "")
        mob_note = item.get("mobile_note") or note_zh

        slug = f"up-{idx + 1}-{re.sub(r'[^a-z0-9]+', '-', repos[0].split('/')[-1].lower()).strip('-')}"
        dl_p = upstream_dir / f"{slug}-light.svg"
        dd_p = upstream_dir / f"{slug}-dark.svg"
        ml_p = upstream_dir / f"{slug}-mobile-light.svg"
        md_p = upstream_dir / f"{slug}-mobile-dark.svg"
        expected.update({dl_p.stem, dd_p.stem, ml_p.stem, md_p.stem})

        dl_h = write_if_changed(dl_p, render_upstream_desktop_svg(title, status_label, note_zh, "light"))
        dd_h = write_if_changed(dd_p, render_upstream_desktop_svg(title, status_label, note_zh, "dark"))
        ml_h = write_if_changed(ml_p, render_upstream_mobile_svg(mob_title, mob_status, mob_note, "light"))
        md_h = write_if_changed(md_p, render_upstream_mobile_svg(mob_title, mob_status, mob_note, "dark"))

        pic = render_responsive_picture(
            desktop_light=(dl_p, dl_h),
            desktop_dark=(dd_p, dd_h),
            mobile_light=(ml_p, ml_h),
            mobile_dark=(md_p, md_h),
            alt=title,
            width="49%",
        )
        cards.append(f'<a href="{escape(pr_url, quote=True)}">{pic}</a>')

    prune_stale_svgs(upstream_dir, expected)
    rows = ["<p align=\"center\">\n  " + "&nbsp;".join(cards[i : i + 2]) + "\n</p>" for i in range(0, len(cards), 2)]
    return "\n\n".join(rows)


def parse_rss_date(raw: str | None) -> str:
    if not raw:
        return "-"
    cleaned = raw.strip()
    cst = timezone(timedelta(hours=8))
    try:
        dt = parsedate_to_datetime(cleaned)
        return dt.astimezone(cst).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt.astimezone(cst).strftime("%Y-%m-%d")
    except ValueError:
        return cleaned[:10] if len(cleaned) >= 10 else cleaned


def clean_rss_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = HTML_TAG_PATTERN.sub(" ", unescape(raw))
    return re.sub(r"\s+", " ", text).strip()


def fetch_blog_posts(rss_url: str | None, rss_file: str | None = None, limit: int = 4) -> list[dict[str, str]]:
    raw_xml = ""
    if rss_file:
        raw_xml = Path(rss_file).read_text(encoding="utf-8")
    elif rss_url:
        req = request.Request(rss_url, headers={"User-Agent": "Hi-Jiajun-profile-readme-generator"})
        try:
            with request.urlopen(req, timeout=HTTP_TIMEOUT) as response:
                raw_xml = response.read().decode("utf-8")
        except (HTTPError, URLError, OSError) as exc:
            print(f"Warning: failed to fetch blog RSS from {rss_url}: {exc}", file=sys.stderr)
            return []
    else:
        return []

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        print(f"Warning: failed to parse RSS XML: {exc}", file=sys.stderr)
        return []

    posts: list[dict[str, str]] = []
    for item in root.findall("./channel/item")[:limit]:
        title = clean_rss_text(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        date_str = parse_rss_date(item.findtext("pubDate"))
        desc = clean_rss_text(item.findtext("description"))
        if title and link:
            posts.append({"title": title, "link": link, "date": date_str, "desc": desc})
    return posts


def render_post_desktop_svg(post: dict[str, str], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    title = truncate_visual(post["title"], 25.5)
    desc = truncate_visual(post["desc"], 29.0)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 116" width="420" height="116" role="img" aria-label="{escape(post["title"], quote=True)}">
  <rect x="0.5" y="0.5" width="419" height="115" rx="17" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon("doc", 18, 16, 30, 8.5, p["icon_bg"], p["icon_border"], p["accent"], icon_ratio=0.53)}
  <text x="58" y="35.5" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="11.5">{escape(post["date"])}</text>
  {svg_icon("arrow_ne", 386, 22, 14, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
  <text x="18" y="69" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14.2" font-weight="600">{escape(title)}</text>
  <text x="18" y="93" fill="{p["text_soft"]}" font-family='{SANS_FONT}' font-size="12.2">{escape(desc)}</text>
</svg>
'''


def render_post_mobile_svg(post: dict[str, str], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    t_lines = wrap_visual(post["title"], 14.2, max_lines=2)
    t_svg = "\n".join(
        f'  <text x="14" y="{66 + idx * 20}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12.6" font-weight="600">{escape(line)}</text>'
        for idx, line in enumerate(t_lines)
    )
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 118" width="216" height="118" role="img" aria-label="{escape(post["title"], quote=True)}">
  <rect x="0.5" y="0.5" width="215" height="117" rx="15" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
{svg_squircle_icon("doc", 14, 14, 24, 7, p["icon_bg"], p["icon_border"], p["accent"], icon_ratio=0.54)}
  <text x="46" y="30" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="10.8">{escape(post["date"])}</text>
  {svg_icon("arrow_ne", 189, 18, 12.5, p["muted"], stroke_w=1.7, bg_fill=p["card_bg"])}
{t_svg}
</svg>
'''


def render_blog_section(posts: list[dict[str, str]], posts_dir: Path) -> str:
    if not posts:
        prune_stale_svgs(posts_dir, set())
        return "暂无文章"

    cards: list[str] = []
    expected: set[str] = set()
    for idx, post in enumerate(posts[:4]):
        slug = f"post-{idx + 1}"
        dl_p = posts_dir / f"{slug}-light.svg"
        dd_p = posts_dir / f"{slug}-dark.svg"
        ml_p = posts_dir / f"{slug}-mobile-light.svg"
        md_p = posts_dir / f"{slug}-mobile-dark.svg"
        expected.update({dl_p.stem, dd_p.stem, ml_p.stem, md_p.stem})

        dl_h = write_if_changed(dl_p, render_post_desktop_svg(post, "light"))
        dd_h = write_if_changed(dd_p, render_post_desktop_svg(post, "dark"))
        ml_h = write_if_changed(ml_p, render_post_mobile_svg(post, "light"))
        md_h = write_if_changed(md_p, render_post_mobile_svg(post, "dark"))

        pic = render_responsive_picture(
            desktop_light=(dl_p, dl_h),
            desktop_dark=(dd_p, dd_h),
            mobile_light=(ml_p, ml_h),
            mobile_dark=(md_p, md_h),
            alt=post["title"],
            width="49%",
        )
        cards.append(f'<a href="{escape(post["link"], quote=True)}">{pic}</a>')

    prune_stale_svgs(posts_dir, expected)
    rows = ["<p align=\"center\">\n  " + "&nbsp;".join(cards[i : i + 2]) + "\n</p>" for i in range(0, len(cards), 2)]
    return "\n\n".join(rows)


def render_sponsor_card_svg(name_zh: str, name_en: str, qr_bytes: bytes, qr_mime: str) -> str:
    b64 = base64.b64encode(qr_bytes).decode("ascii")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 258" width="216" height="258" role="img" aria-label="{escape(name_en, quote=True)} QR code">
  <style>
    .card {{ fill: #F5F5F7; stroke: #E5E5EA; }}
    .qr-box {{ fill: #FFFFFF; }}
    .title {{ fill: #1D1D1F; font-weight: 600; }}
    @media (prefers-color-scheme: dark) {{
      .card {{ fill: #161618; stroke: #2A2A2E; }}
      .title {{ fill: #F5F5F7; }}
    }}
  </style>
  <rect class="card" x="0.5" y="0.5" width="215" height="257" rx="18" stroke-width="1" />
  <rect class="qr-box" x="20" y="20" width="176" height="176" rx="12" />
  <image href="data:{qr_mime};base64,{b64}" x="28" y="28" width="160" height="160" preserveAspectRatio="xMidYMid meet" />
  <text x="108" y="230" class="title" text-anchor="middle" font-family='{SANS_FONT}' font-size="13.5">{escape(name_zh)}</text>
</svg>
'''


def render_sponsor_section(methods: list[dict[str, str]], sponsors_dir: Path, cache_dir: Path) -> str:
    imgs: list[str] = []
    expected: set[str] = set()
    for method in methods:
        slug = method["slug"]
        expected.add(slug)
        qr_bytes, qr_mime = fetch_cached_image(method["qr_url"], cache_dir=cache_dir)
        svg = render_sponsor_card_svg(method["name_zh"], method["name_en"], qr_bytes, qr_mime)
        card_path = sponsors_dir / f"{slug}.svg"
        card_hash = write_if_changed(card_path, svg)
        imgs.append(
            f'<img width="192" src="./{card_path.as_posix()}?v={card_hash}" alt="{escape(method["name_zh"], quote=True)}" />'
        )
    prune_stale_svgs(sponsors_dir, expected)
    return "<p align=\"center\">\n  " + "&nbsp;&nbsp;&nbsp;".join(imgs) + "\n</p>"


def fetch_user_stats(
    username: str,
    exclude_repos: set[str],
    token: str | None = None,
) -> dict[str, Any]:
    if token:
        query = """
        query($login: String!) {
          user(login: $login) {
            pullRequests { totalCount }
            issues { totalCount }
            contributionsCollection {
              totalCommitContributions
              totalRepositoriesWithContributedCommits
            }
            allPublicRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC, first: 100) {
              nodes { stargazerCount }
            }
            originalRepos: repositories(ownerAffiliations: OWNER, isFork: false, isArchived: false, privacy: PUBLIC, first: 100, orderBy: {field: PUSHED_AT, direction: DESC}) {
              totalCount
              nodes {
                name
                languages(first: 8, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name }
                  }
                }
              }
            }
          }
        }
        """
        try:
            data, _ = github_request(
                "https://api.github.com/graphql",
                token=token,
                payload={"query": query, "variables": {"login": username}},
            )
        except RuntimeError as exc:
            print(f"Warning: GraphQL stats query failed, falling back to REST: {exc}", file=sys.stderr)
            data = None

        if isinstance(data, dict) and data.get("data", {}).get("user") and not data.get("errors"):
            user = data["data"]["user"]
            total_stars = sum(int(n["stargazerCount"]) for n in user["allPublicRepos"]["nodes"])
            lang_weights: dict[str, float] = {}
            for node in user["originalRepos"]["nodes"]:
                if node["name"] in exclude_repos:
                    continue
                for edge in node["languages"]["edges"]:
                    lang_name = edge["node"]["name"]
                    size = int(edge["size"])
                    if size > 0:
                        lang_weights[lang_name] = lang_weights.get(lang_name, 0.0) + math.sqrt(size)

            return {
                "commits_1y": int(user["contributionsCollection"]["totalCommitContributions"]),
                "contributed_to": int(user["contributionsCollection"]["totalRepositoriesWithContributedCommits"]),
                "total_prs": int(user["pullRequests"]["totalCount"]),
                "total_issues": int(user["issues"]["totalCount"]),
                "total_stars": total_stars,
                "original_repos": int(user["originalRepos"]["totalCount"]),
                "lang_weights": lang_weights,
            }

    repos = fetch_repositories(username, token=token)
    orig_repos = [r for r in repos if not r.get("fork") and not r.get("archived")]
    lang_weights = {}
    for repo in orig_repos:
        if repo["name"] in exclude_repos:
            continue
        lang = repo.get("language")
        if lang:
            lang_weights[lang] = lang_weights.get(lang, 0.0) + math.sqrt(max(repo.get("size", 1), 1) * 1024)

    return {
        "commits_1y": None,
        "contributed_to": len(orig_repos),
        "total_prs": None,
        "total_issues": None,
        "total_stars": sum(int(r.get("stargazers_count", 0)) for r in repos),
        "original_repos": len(orig_repos),
        "lang_weights": lang_weights,
    }


def compute_top_languages(lang_weights: dict[str, float], theme_mode: str, top_n: int = 6) -> list[dict[str, Any]]:
    sorted_items = sorted(lang_weights.items(), key=lambda kv: -kv[1])[:top_n]
    total = sum(w for _, w in sorted_items)
    if total <= 0:
        return []
    raw_pcts = [round((w / total) * 100.0, 1) for _, w in sorted_items]
    diff = round(100.0 - sum(raw_pcts), 1)
    if raw_pcts and diff != 0:
        raw_pcts[0] = round(raw_pcts[0] + diff, 1)

    ring_colors = TONAL_RING[theme_mode]
    return [
        {"name": name, "pct": pct, "color": ring_colors[min(idx, len(ring_colors) - 1)]}
        for idx, ((name, _), pct) in enumerate(zip(sorted_items, raw_pcts))
    ]


def annular_sector_path(cx: float, cy: float, r_out: float, r_in: float, deg_start: float, deg_end: float) -> str:
    span = deg_end - deg_start
    if span <= 0.2:
        return ""
    if span >= 359.8:
        deg_end = deg_start + 359.6
        span = 359.6
    a0 = math.radians(deg_start - 90.0)
    a1 = math.radians(deg_end - 90.0)
    x1, y1 = cx + r_out * math.cos(a0), cy + r_out * math.sin(a0)
    x2, y2 = cx + r_out * math.cos(a1), cy + r_out * math.sin(a1)
    x3, y3 = cx + r_in * math.cos(a1), cy + r_in * math.sin(a1)
    x4, y4 = cx + r_in * math.cos(a0), cy + r_in * math.sin(a0)
    large = 1 if span > 180.0 else 0
    return (
        f"M {x1:.2f} {y1:.2f} "
        f"A {r_out:.2f} {r_out:.2f} 0 {large} 1 {x2:.2f} {y2:.2f} "
        f"L {x3:.2f} {y3:.2f} "
        f"A {r_in:.2f} {r_in:.2f} 0 {large} 0 {x4:.2f} {y4:.2f} Z"
    )


def render_overview_desktop_svg(stats: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    fmt = lambda v: f"{v:,}" if isinstance(v, int) else "-"
    metrics = [
        ("commit", "近一年提交", fmt(stats.get("commits_1y"))),
        ("git_pr", "Pull Requests", fmt(stats.get("total_prs"))),
        ("grid", "公开原创库", fmt(stats.get("original_repos"))),
        ("layers", "参与仓库", fmt(stats.get("contributed_to"))),
        ("issue", "Issues", fmt(stats.get("total_issues"))),
        ("star", "Star 总数", fmt(stats.get("total_stars"))),
    ]

    cells: list[str] = []
    col_x = [18, 150, 282]
    row_y = [54, 114]
    for idx, (icon_name, label, val) in enumerate(metrics):
        x = col_x[idx % 3]
        y = row_y[idx // 3]
        cells.append(
            f'  <rect x="{x}" y="{y}" width="120" height="50" rx="12" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  {svg_icon(icon_name, x + 10, y + 9, 12, p["accent"], stroke_w=1.8, bg_fill=p["tile_bg"])}\n'
            f'  <text x="{x + 26}" y="{y + 19}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="10.8">{escape(label)}</text>\n'
            f'  <text data-metric="1" x="{x + 11}" y="{y + 40}" fill="{p["text"]}" font-family=\'{MONO_FONT}\' font-size="15.5" font-weight="600">{escape(val)}</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 182" width="420" height="182" role="img" aria-label="代码与协作概览">
  <rect x="0.5" y="0.5" width="419" height="181" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  {svg_icon("commit", 18, 21, 15, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="38" y="34" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14.8" font-weight="600">代码与协作</text>
  <text x="400" y="34" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" text-anchor="end">自动同步</text>
{chr(10).join(cells)}
</svg>
'''


def render_overview_mobile_svg(stats: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    fmt = lambda v: f"{v:,}" if isinstance(v, int) else "-"
    metrics = [
        ("commit", "近一年提交", fmt(stats.get("commits_1y"))),
        ("git_pr", "合并请求", fmt(stats.get("total_prs"))),
        ("grid", "公开原创库", fmt(stats.get("original_repos"))),
        ("layers", "参与仓库", fmt(stats.get("contributed_to"))),
    ]

    cells: list[str] = []
    col_x = [14, 112]
    row_y = [50, 112]
    for idx, (icon_name, label, val) in enumerate(metrics):
        x = col_x[idx % 2]
        y = row_y[idx // 2]
        cells.append(
            f'  <rect x="{x}" y="{y}" width="90" height="52" rx="11" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  {svg_icon(icon_name, x + 8, y + 9, 11, p["accent"], stroke_w=1.8, bg_fill=p["tile_bg"])}\n'
            f'  <text x="{x + 22}" y="{y + 18.5}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="10">{escape(label)}</text>\n'
            f'  <text x="{x + 9}" y="{y + 41}" fill="{p["text"]}" font-family=\'{MONO_FONT}\' font-size="14.8" font-weight="600">{escape(val)}</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 182" width="216" height="182" role="img" aria-label="代码与协作">
  <rect x="0.5" y="0.5" width="215" height="181" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  {svg_icon("commit", 14, 19, 14, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="32" y="31" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="13.8" font-weight="600">代码与协作</text>
{chr(10).join(cells)}
</svg>
'''


def render_languages_desktop_svg(languages: list[dict[str, Any]], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    cx, cy, r_out, r_in = 80.0, 113.0, 46.0, 31.0
    gap_deg = 2.4
    cursor_deg = 0.0
    slices_svg: list[str] = []
    for item in languages:
        sweep = max(0.0, (item["pct"] / 100.0) * 360.0)
        d = annular_sector_path(cx, cy, r_out, r_in, cursor_deg + gap_deg / 2.0, cursor_deg + sweep - gap_deg / 2.0)
        if d:
            slices_svg.append(f'  <path d="{d}" fill="{item["color"]}" />')
        cursor_deg += sweep

    top_name = languages[0]["name"] if languages else "-"
    top_pct = f"{languages[0]['pct']:.0f}%" if languages else ""

    rows_svg: list[str] = []
    max_pct = max((item["pct"] for item in languages), default=100.0)
    for idx, item in enumerate(languages[:5]):
        y = 67 + idx * 24
        bar_w = max(6.0, (item["pct"] / max_pct) * 86.0)
        rows_svg.append(
            f'  <rect x="154" y="{y - 8}" width="8" height="8" rx="2.5" fill="{item["color"]}" />\n'
            f'  <text x="169" y="{y}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12" font-weight="500">{escape(item["name"])}</text>\n'
            f'  <rect x="262" y="{y - 6.5}" width="86" height="5" rx="2.5" fill="{p["track"]}" />\n'
            f'  <rect x="262" y="{y - 6.5}" width="{bar_w:.1f}" height="5" rx="2.5" fill="{item["color"]}" />\n'
            f'  <text x="398" y="{y}" fill="{p["muted"]}" font-family=\'{MONO_FONT}\' font-size="11" text-anchor="end">{item["pct"]:.1f}%</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 182" width="420" height="182" role="img" aria-label="常用语言">
  <rect x="0.5" y="0.5" width="419" height="181" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  {svg_icon("code", 18, 21, 15, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="38" y="34" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14.8" font-weight="600">常用语言</text>
  <text x="400" y="34" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" text-anchor="end">公开原创库</text>
{chr(10).join(slices_svg)}
  <text x="{cx}" y="{cy - 2}" fill="{p["text"]}" font-family='{MONO_FONT}' font-size="13.5" font-weight="700" text-anchor="middle">{escape(top_pct)}</text>
  <text x="{cx}" y="{cy + 13}" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="10.2" text-anchor="middle">{escape(top_name)}</text>
{chr(10).join(rows_svg)}
</svg>
'''


def render_languages_mobile_svg(languages: list[dict[str, Any]], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    cx, cy, r_out, r_in = 50.0, 109.0, 31.0, 20.5
    gap_deg = 2.6
    cursor_deg = 0.0
    slices_svg: list[str] = []
    for item in languages:
        sweep = max(0.0, (item["pct"] / 100.0) * 360.0)
        d = annular_sector_path(cx, cy, r_out, r_in, cursor_deg + gap_deg / 2.0, cursor_deg + sweep - gap_deg / 2.0)
        if d:
            slices_svg.append(f'  <path d="{d}" fill="{item["color"]}" />')
        cursor_deg += sweep

    rows_svg: list[str] = []
    for idx, item in enumerate(languages[:4]):
        y = 77 + idx * 24
        rows_svg.append(
            f'  <rect x="94" y="{y - 7.5}" width="7" height="7" rx="2" fill="{item["color"]}" />\n'
            f'  <text x="106" y="{y}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="11.5" font-weight="500">{escape(item["name"])}</text>\n'
            f'  <text x="202" y="{y}" fill="{p["muted"]}" font-family=\'{MONO_FONT}\' font-size="10.5" text-anchor="end">{item["pct"]:.0f}%</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 182" width="216" height="182" role="img" aria-label="常用语言">
  <rect x="0.5" y="0.5" width="215" height="181" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  {svg_icon("code", 14, 19, 14, p["accent"], stroke_w=1.8, bg_fill=p["card_bg"])}
  <text x="32" y="31" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="13.8" font-weight="600">常用语言</text>
{chr(10).join(slices_svg)}
{chr(10).join(rows_svg)}
</svg>
'''


def render_stats_section(
    username: str,
    stats_config: dict[str, Any],
    stats_dir: Path,
    token: str | None = None,
) -> str:
    exclude_repos = set(stats_config.get("exclude_repos", []))
    user_stats = fetch_user_stats(username, exclude_repos, token=token)
    langs_light = compute_top_languages(user_stats["lang_weights"], "light", top_n=6)
    langs_dark = compute_top_languages(user_stats["lang_weights"], "dark", top_n=6)

    ov_dl = stats_dir / "overview-light.svg"
    ov_dd = stats_dir / "overview-dark.svg"
    ov_ml = stats_dir / "overview-mobile-light.svg"
    ov_md = stats_dir / "overview-mobile-dark.svg"

    lg_dl = stats_dir / "languages-light.svg"
    lg_dd = stats_dir / "languages-dark.svg"
    lg_ml = stats_dir / "languages-mobile-light.svg"
    lg_md = stats_dir / "languages-mobile-dark.svg"

    ov_pic = render_responsive_picture(
        desktop_light=(ov_dl, write_if_changed(ov_dl, render_overview_desktop_svg(user_stats, "light"))),
        desktop_dark=(ov_dd, write_if_changed(ov_dd, render_overview_desktop_svg(user_stats, "dark"))),
        mobile_light=(ov_ml, write_if_changed(ov_ml, render_overview_mobile_svg(user_stats, "light"))),
        mobile_dark=(ov_md, write_if_changed(ov_md, render_overview_mobile_svg(user_stats, "dark"))),
        alt="代码与协作概览",
        width="49%",
    )
    lg_pic = render_responsive_picture(
        desktop_light=(lg_dl, write_if_changed(lg_dl, render_languages_desktop_svg(langs_light, "light"))),
        desktop_dark=(lg_dd, write_if_changed(lg_dd, render_languages_desktop_svg(langs_dark, "dark"))),
        mobile_light=(lg_ml, write_if_changed(lg_ml, render_languages_mobile_svg(langs_light, "light"))),
        mobile_dark=(lg_md, write_if_changed(lg_md, render_languages_mobile_svg(langs_dark, "dark"))),
        alt="常用语言分布",
        width="49%",
    )
    return f"<p align=\"center\">\n  {ov_pic}&nbsp;{lg_pic}\n</p>"


def render_template(template_text: str, values: dict[str, str]) -> str:
    template_keys = set(PLACEHOLDER_PATTERN.findall(template_text))
    unused = set(values.keys()) - template_keys
    if unused:
        print(f"Warning: values provided but not used in template: {', '.join(sorted(unused))}", file=sys.stderr)

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(f"Missing template value for {key}")
        return values[key]

    return PLACEHOLDER_PATTERN.sub(replace, template_text)


def collect_needed_repos(projects_cfg: dict[str, Any]) -> tuple[set[str], set[str]]:
    card_repos = {entry["repo"] for entry in projects_cfg.get("featured", [])}
    all_repos = set(card_repos) | {entry["repo"] for entry in projects_cfg.get("more", [])}
    return card_repos, all_repos


def validate_strict(
    config: dict[str, Any],
    repo_map: dict[str, dict[str, Any]],
    check_paths: list[Path],
) -> None:
    errors: list[str] = []
    projects_cfg = config.get("projects", {})
    entries = list(projects_cfg.get("featured", [])) + list(projects_cfg.get("more", []))

    for entry in entries:
        name = entry["repo"]
        repo = repo_map.get(name)
        if not repo:
            errors.append(f"Showcase repo '{name}' returned 404 or could not be fetched.")
            continue
        if repo.get("private"):
            errors.append(f"Showcase repo '{name}' is private.")
        if repo.get("archived") and not entry.get("allow_archived"):
            errors.append(f"Showcase repo '{name}' is archived (set allow_archived: true if intentional).")

    for p in check_paths:
        files = [p] if p.is_file() else (sorted(p.rglob("*.svg")) if p.is_dir() else [])
        for f in files:
            text = f.read_text(encoding="utf-8")
            if "\u00b7" in text:
                errors.append(f"Forbidden middle-dot character (U+00B7) found in {f}")

    if errors:
        raise RuntimeError("Strict validation failed:\n  - " + "\n  - ".join(errors))


def main() -> int:
    args = parse_args()
    config_path = Path(args.config)
    template_path = Path(args.template)
    output_path = Path(args.output)
    banner_dir = Path(args.banner_dir)
    pills_dir = Path(args.pills_dir)
    cards_dir = Path(args.cards_dir)
    upstream_dir = Path(args.upstream_dir)
    posts_dir = Path(args.posts_dir)
    sponsors_dir = Path(args.sponsors_dir)
    stats_dir = Path(args.stats_dir)
    cache_dir = sponsors_dir / ".qr_cache"

    config = load_yaml(config_path)
    template_text = template_path.read_text(encoding="utf-8")

    profile = config["profile"]
    username = profile["username"]
    token = os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")

    card_repos, all_needed_repos = collect_needed_repos(config["projects"])
    repo_map: dict[str, dict[str, Any]] = {}
    for repo_name in sorted(all_needed_repos):
        repo = fetch_single_repo(username, repo_name, token=token)
        if repo:
            repo_map[repo_name] = repo

    suffixes = ("-light", "-dark", "-mobile-light", "-mobile-dark")
    prune_stale_svgs(cards_dir, {f"{r}{s}" for r in card_repos for s in suffixes})

    featured_html, more_projects_md = render_projects_blocks(
        config["projects"], repo_map, cards_dir, username
    )
    blog_posts = fetch_blog_posts(
        profile.get("rss_url"),
        rss_file=args.rss_file,
        limit=int(profile.get("max_blog_posts", 4)),
    )

    values = {
        "BANNER_SECTION": render_banner_section(config.get("banner", {}), profile.get("avatar_url"), banner_dir, cache_dir),
        "QUICK_LINKS": render_quick_links_section(profile, pills_dir),
        "FEATURED_CARDS": featured_html,
        "MORE_PROJECTS": more_projects_md,
        "UPSTREAM_SECTION": render_upstream_section(username, config.get("upstream", {}), upstream_dir, token=token),
        "BLOG_POSTS": render_blog_section(blog_posts, posts_dir),
        "STATS_SECTION": render_stats_section(username, config["stats"], stats_dir, token=token),
        "SPONSOR_CARDS": render_sponsor_section(config["sponsor"]["methods"], sponsors_dir, cache_dir),
        "FOOTER_ZH": profile["footer_zh"],
    }

    output = AUTO_GENERATED_NOTICE + render_template(template_text, values)
    output_path.write_text(output.rstrip() + "\n", encoding="utf-8", newline="\n")

    if args.strict:
        validate_strict(
            config,
            repo_map,
            [config_path, template_path, output_path, banner_dir, pills_dir, cards_dir, upstream_dir, posts_dir, sponsors_dir, stats_dir],
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
