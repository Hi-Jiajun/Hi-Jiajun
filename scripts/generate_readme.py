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

APPLE_PALETTE: dict[str, dict[str, str]] = {
    "light": {
        "card_bg": "#F5F5F7",
        "card_border": "#E5E5EA",
        "tile_bg": "#FFFFFF",
        "tile_border": "#E5E5EA",
        "pill_bg": "#EAEAEF",
        "text": "#1D1D1F",
        "text_soft": "#424245",
        "muted": "#86868B",
        "accent": "#0066CC",
        "track": "#E5E5EA",
    },
    "dark": {
        "card_bg": "#161618",
        "card_border": "#2C2C2E",
        "tile_bg": "#202024",
        "tile_border": "#303036",
        "pill_bg": "#26262B",
        "text": "#F5F5F7",
        "text_soft": "#C7C7CC",
        "muted": "#8E8E93",
        "accent": "#2997FF",
        "track": "#2C2C2E",
    },
}

LANG_PALETTE: dict[str, dict[str, str]] = {
    "light": {
        "C++": "#0066CC",
        "C": "#5856D6",
        "Rust": "#C95D1E",
        "Python": "#248A3D",
        "JavaScript": "#B28400",
        "TypeScript": "#007AFF",
        "Shell": "#636366",
        "Java": "#A25823",
        "Kotlin": "#7D57C1",
        "Go": "#008299",
        "DTS": "#0D8A7B",
    },
    "dark": {
        "C++": "#409CFF",
        "C": "#7D7AFF",
        "Rust": "#FF9F0A",
        "Python": "#30D158",
        "JavaScript": "#FFD60A",
        "TypeScript": "#5AC8FA",
        "Shell": "#98989D",
        "Java": "#E08955",
        "Kotlin": "#BF5AF2",
        "Go": "#64D2FF",
        "DTS": "#5DE6D5",
    },
}

MIME_BY_EXT = {
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate GitHub profile README from template and config.")
    parser.add_argument("--config", default="profile-data.yml")
    parser.add_argument("--template", default="README.template.md")
    parser.add_argument("--output", default="README.md")
    parser.add_argument("--banner-dir", default="assets/generated/banner")
    parser.add_argument("--cards-dir", default="assets/generated/cards")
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


def truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def visual_width(text: str) -> float:
    w = 0.0
    for ch in text:
        w += 1.0 if ord(ch) > 127 else 0.56
    return w


def resolve_lang_color(language: str, theme_mode: str) -> str:
    primary = language.split("/")[0].strip()
    palette = LANG_PALETTE["dark" if theme_mode == "dark" else "light"]
    return palette.get(primary, APPLE_PALETTE[theme_mode]["accent"])


def write_if_changed(path: Path, content: str) -> str:
    new_bytes = content.encode("utf-8")
    digest = hashlib.sha256(new_bytes).hexdigest()[:12]
    if path.exists() and path.read_bytes() == new_bytes:
        return digest
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new_bytes)
    return digest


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


def format_quick_links(profile: dict[str, Any]) -> str:
    items: list[tuple[str, str]] = []
    if profile.get("blog_url"):
        items.append(("个人博客", profile["blog_url"]))
    if profile.get("projects_url"):
        items.append(("全部项目", profile["projects_url"]))
    if profile.get("bilibili_url"):
        items.append(("Bilibili", profile["bilibili_url"]))
    if profile.get("rss_url"):
        items.append(("RSS 订阅", profile["rss_url"]))
    if profile.get("email"):
        items.append(("邮件联系", f"mailto:{profile['email']}"))
    anchors = [f'<a href="{escape(url, quote=True)}">{escape(label)}</a>' for label, url in items]
    return "&nbsp;&nbsp;/&nbsp;&nbsp;".join(anchors)


def render_banner_desktop_svg(banner_cfg: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    bio_lines = banner_cfg.get("bio_lines", [])[:2]
    bio_svg = "\n".join(
        f'  <text x="36" y="{124 + idx * 24}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="14">{escape(line)}</text>'
        for idx, line in enumerate(bio_lines)
    )

    tiles_svg: list[str] = []
    col_x = [504, 678]
    row_y = [24, 108]
    for idx, tile in enumerate(banner_cfg.get("tiles", [])[:4]):
        tx = col_x[idx % 2]
        ty = row_y[idx // 2]
        tiles_svg.append(
            f'  <rect x="{tx}" y="{ty}" width="164" height="74" rx="14" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <text x="{tx + 16}" y="{ty + 31}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="13.5" font-weight="600">{escape(tile["title"])}</text>\n'
            f'  <text x="{tx + 16}" y="{ty + 52}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="11.5">{escape(tile["detail"])}</text>'
        )

    title = banner_cfg.get("title", "KiLiminal")
    subtitle = banner_cfg.get("subtitle", "@Hi-Jiajun")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 206" width="880" height="206" role="img" aria-label="{escape(title, quote=True)}">
  <rect x="0.5" y="0.5" width="879" height="205" rx="22" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <circle cx="42" cy="38" r="3.5" fill="{p["accent"]}" />
  <text x="54" y="42" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="12.5" font-weight="500">{escape(banner_cfg.get("kicker", ""))}</text>
  <text x="36" y="86" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="34" font-weight="700" letter-spacing="-0.6">{escape(title)}<tspan fill="{p["muted"]}" font-size="15.5" font-weight="400">  {escape(subtitle)}</tspan></text>
{bio_svg}
  <text x="36" y="180" fill="{p["accent"]}" font-family='{MONO_FONT}' font-size="12.5" font-weight="500">{escape(banner_cfg.get("domain", ""))}</text>
{chr(10).join(tiles_svg)}
</svg>
'''


def render_banner_mobile_svg(banner_cfg: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    bio_lines = banner_cfg.get("mobile_bio_lines") or banner_cfg.get("bio_lines", [])[:2]
    bio_svg = "\n".join(
        f'  <text x="22" y="{98 + idx * 21}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="13">{escape(line)}</text>'
        for idx, line in enumerate(bio_lines[:2])
    )

    tiles_svg: list[str] = []
    col_x = [18, 199]
    row_y = [138, 194]
    for idx, tile in enumerate(banner_cfg.get("tiles", [])[:4]):
        tx = col_x[idx % 2]
        ty = row_y[idx // 2]
        tiles_svg.append(
            f'  <rect x="{tx}" y="{ty}" width="173" height="48" rx="12" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <text x="{tx + 12}" y="{ty + 21}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12.5" font-weight="600">{escape(tile["title"])}</text>\n'
            f'  <text x="{tx + 12}" y="{ty + 38}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="10.5">{escape(tile["detail"])}</text>'
        )

    title = banner_cfg.get("title", "KiLiminal")
    subtitle = banner_cfg.get("subtitle", "@Hi-Jiajun")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 390 256" width="390" height="256" role="img" aria-label="{escape(title, quote=True)}">
  <rect x="0.5" y="0.5" width="389" height="255" rx="20" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <circle cx="27" cy="30" r="3" fill="{p["accent"]}" />
  <text x="37" y="34" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11.5" font-weight="500">{escape(banner_cfg.get("kicker", ""))}</text>
  <text x="22" y="68" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="26" font-weight="700" letter-spacing="-0.4">{escape(title)}<tspan fill="{p["muted"]}" font-size="13.5" font-weight="400">  {escape(subtitle)}</tspan></text>
{bio_svg}
{chr(10).join(tiles_svg)}
</svg>
'''


def render_banner_section(banner_cfg: dict[str, Any], banner_dir: Path) -> str:
    dl_p = banner_dir / "banner-light.svg"
    dd_p = banner_dir / "banner-dark.svg"
    ml_p = banner_dir / "banner-mobile-light.svg"
    md_p = banner_dir / "banner-mobile-dark.svg"

    dl_h = write_if_changed(dl_p, render_banner_desktop_svg(banner_cfg, "light"))
    dd_h = write_if_changed(dd_p, render_banner_desktop_svg(banner_cfg, "dark"))
    ml_h = write_if_changed(ml_p, render_banner_mobile_svg(banner_cfg, "light"))
    md_h = write_if_changed(md_p, render_banner_mobile_svg(banner_cfg, "dark"))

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
    category: str,
    summary_lines: list[str],
    language: str,
    stars: int,
    pushed: str,
    theme_mode: str,
) -> str:
    p = APPLE_PALETTE[theme_mode]
    lang_c = resolve_lang_color(language, theme_mode)
    pill_w = max(62, int(visual_width(category) * 12.2 + 20))
    lang_dot_x = round(400 - visual_width(language) * 11.5 - 9, 1)

    lines_svg = "\n".join(
        f'  <text x="20" y="{88 + idx * 21}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="13">{escape(line)}</text>'
        for idx, line in enumerate(summary_lines[:2])
    )
    left_meta = f"★ {stars}" if stars > 0 else "原创开源"

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 148" width="420" height="148" role="img" aria-label="{escape(repo_name, quote=True)}">
  <rect x="0.5" y="0.5" width="419" height="147" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <rect x="20" y="16" width="{pill_w}" height="22" rx="11" fill="{p["pill_bg"]}" />
  <text x="{20 + pill_w / 2:.1f}" y="31" fill="{p["text_soft"]}" font-family='{SANS_FONT}' font-size="11.5" font-weight="500" text-anchor="middle">{escape(category)}</text>
  <circle cx="{lang_dot_x}" cy="27" r="4" fill="{lang_c}" />
  <text x="400" y="31" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11.5" font-weight="500" text-anchor="end">{escape(language)}</text>
  <text x="20" y="62" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="17.5" font-weight="600" letter-spacing="-0.2">{escape(repo_name)}</text>
{lines_svg}
  <text x="20" y="133" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11">{escape(left_meta)}</text>
  <text x="400" y="133" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="10.5" text-anchor="end">{escape(pushed)}</text>
</svg>
'''


def render_card_mobile_svg(
    repo_name: str,
    category: str,
    mobile_lines: list[str],
    language: str,
    pushed: str,
    theme_mode: str,
) -> str:
    p = APPLE_PALETTE[theme_mode]
    lang_c = resolve_lang_color(language, theme_mode)
    title_size = "15" if len(repo_name) <= 17 else ("13.4" if len(repo_name) <= 21 else "12.2")
    short_lang = language.split("/")[0].strip()
    short_date = pushed[5:] if len(pushed) >= 10 else pushed

    lines_svg = "\n".join(
        f'  <text x="16" y="{80 + idx * 20}" fill="{p["text_soft"]}" font-family=\'{SANS_FONT}\' font-size="12.5">{escape(line)}</text>'
        for idx, line in enumerate(mobile_lines[:2])
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 148" width="216" height="148" role="img" aria-label="{escape(repo_name, quote=True)}">
  <rect x="0.5" y="0.5" width="215" height="147" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <text x="16" y="27" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" font-weight="500">{escape(category)}</text>
  <circle cx="198" cy="23" r="4" fill="{lang_c}" />
  <text x="16" y="53" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="{title_size}" font-weight="600" letter-spacing="-0.2">{escape(repo_name)}</text>
{lines_svg}
  <text x="16" y="132" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11">{escape(short_lang)}</text>
  <text x="200" y="132" fill="{p["muted"]}" font-family='{MONO_FONT}' font-size="10.5" text-anchor="end">{escape(short_date)}</text>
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
        sum_lines = entry.get("summary_lines", [])
        mob_lines = entry.get("mobile_lines") or sum_lines

        dl_p = cards_dir / f"{repo_name}-light.svg"
        dd_p = cards_dir / f"{repo_name}-dark.svg"
        ml_p = cards_dir / f"{repo_name}-mobile-light.svg"
        md_p = cards_dir / f"{repo_name}-mobile-dark.svg"

        dl_h = write_if_changed(dl_p, render_card_desktop_svg(repo_name, cat, sum_lines, language, stars, pushed, "light"))
        dd_h = write_if_changed(dd_p, render_card_desktop_svg(repo_name, cat, sum_lines, language, stars, pushed, "dark"))
        ml_h = write_if_changed(ml_p, render_card_mobile_svg(repo_name, cat, mob_lines, language, pushed, "light"))
        md_h = write_if_changed(md_p, render_card_mobile_svg(repo_name, cat, mob_lines, language, pushed, "dark"))

        pic = render_responsive_picture(
            desktop_light=(dl_p, dl_h),
            desktop_dark=(dd_p, dd_h),
            mobile_light=(ml_p, ml_h),
            mobile_dark=(md_p, md_h),
            alt=repo_name,
            width="49%",
        )
        cards.append(f'<a href="{escape(repo_url, quote=True)}">{pic}</a>')

    rows: list[str] = []
    for i in range(0, len(cards), 2):
        pair = cards[i : i + 2]
        rows.append("<p align=\"center\">\n  " + "&nbsp;".join(pair) + "\n</p>")
    featured_html = "\n\n".join(rows)

    more_entries = projects_cfg.get("more", [])
    if not more_entries:
        return featured_html, ""

    lines = [
        "<details>",
        f"<summary>更多仓库（{len(more_entries)}）</summary>\n",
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


def prune_stale_cards(cards_dir: Path, expected_repos: set[str]) -> None:
    if not cards_dir.exists():
        return
    suffixes = ("-light", "-dark", "-mobile-light", "-mobile-dark")
    expected_stems = {f"{repo}{suf}" for repo in expected_repos for suf in suffixes}
    for existing in cards_dir.glob("*.svg"):
        if existing.stem not in expected_stems:
            existing.unlink()


def fetch_qr_image(url: str, cache_dir: Path | None = None) -> tuple[bytes, str]:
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
        content_type = MIME_BY_EXT.get(ext, "application/octet-stream")

    if cache_dir:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(body)
        meta_path.write_text(json.dumps({"url": url, "content_type": content_type}), encoding="utf-8")
    return body, content_type


def render_sponsor_card_svg(name_zh: str, name_en: str, qr_bytes: bytes, qr_mime: str) -> str:
    b64 = base64.b64encode(qr_bytes).decode("ascii")
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 264" width="220" height="264" role="img" aria-label="{escape(name_en, quote=True)} QR code">
  <style>
    .card {{ fill: #F5F5F7; stroke: #E5E5EA; }}
    .qr-box {{ fill: #FFFFFF; }}
    .title {{ fill: #1D1D1F; font-weight: 600; }}
    @media (prefers-color-scheme: dark) {{
      .card {{ fill: #161618; stroke: #2C2C2E; }}
      .title {{ fill: #F5F5F7; }}
    }}
  </style>
  <rect class="card" x="0.5" y="0.5" width="219" height="263" rx="18" stroke-width="1" />
  <rect class="qr-box" x="20" y="20" width="180" height="180" rx="12" />
  <image href="data:{qr_mime};base64,{b64}" x="28" y="28" width="164" height="164" preserveAspectRatio="xMidYMid meet" />
  <text x="110" y="234" class="title" text-anchor="middle" font-family='{SANS_FONT}' font-size="14">{escape(name_zh)}</text>
</svg>
'''


def render_sponsor_section(methods: list[dict[str, str]], sponsors_dir: Path) -> str:
    imgs: list[str] = []
    expected: set[str] = set()
    qr_cache_dir = sponsors_dir / ".qr_cache"
    for method in methods:
        slug = method["slug"]
        expected.add(slug)
        qr_bytes, qr_mime = fetch_qr_image(method["qr_url"], cache_dir=qr_cache_dir)
        svg = render_sponsor_card_svg(
            name_zh=method["name_zh"],
            name_en=method["name_en"],
            qr_bytes=qr_bytes,
            qr_mime=qr_mime,
        )
        card_path = sponsors_dir / f"{slug}.svg"
        card_hash = write_if_changed(card_path, svg)
        imgs.append(
            f'<img width="196" src="./{card_path.as_posix()}?v={card_hash}" alt="{escape(method["name_zh"], quote=True)}" />'
        )

    if sponsors_dir.exists():
        for existing in sponsors_dir.glob("*.svg"):
            if existing.stem not in expected:
                existing.unlink()

    return "<p align=\"center\">\n  " + "&nbsp;&nbsp;&nbsp;".join(imgs) + "\n</p>"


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


def fetch_blog_posts(rss_url: str | None, rss_file: str | None = None, limit: int = 5) -> list[dict[str, str]]:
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
        desc = truncate(clean_rss_text(item.findtext("description")), 78)
        if title and link:
            posts.append({"title": title, "link": link, "date": date_str, "desc": desc})
    return posts


def format_blog_section(posts: list[dict[str, str]], blog_url: str | None) -> str:
    lines: list[str] = []
    for post in posts:
        safe_title = post["title"].replace("[", "\\[").replace("]", "\\]")
        desc_part = f"：{post['desc']}" if post["desc"] else ""
        lines.append(f"- `{post['date']}` [{safe_title}]({post['link']}){desc_part}")
    if blog_url:
        if lines:
            lines.append("")
        lines.append(f"[查看全部文章]({blog_url}/posts/)")
    return "\n".join(lines) if lines else "暂无文章"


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
                repository {
                  nameWithOwner
                  isPrivate
                }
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
                    st = node.get("state")
                    if st == "MERGED":
                        counts[nwo]["merged"] += 1
                    elif st == "OPEN":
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


def render_upstream_section(
    username: str,
    upstream_cfg: dict[str, Any],
    token: str | None = None,
) -> str:
    items = upstream_cfg.get("items", [])
    if not items:
        return ""

    target_repos = {r for item in items for r in item.get("repos", [])}
    counts = fetch_upstream_prs(username, target_repos, token=token)

    lines: list[str] = []
    for item in items:
        repos: list[str] = item.get("repos", [])
        if not repos:
            continue
        merged = sum(counts.get(r.lower(), {}).get("merged", 0) for r in repos)
        open_n = sum(counts.get(r.lower(), {}).get("open", 0) for r in repos)

        if len(repos) == 1:
            r0 = repos[0]
            repo_links = f"[{r0}](https://github.com/{r0})"
            pr_url = f"https://github.com/{r0}/pulls?q={parse.quote(f'is:pr author:{username}')}"
        else:
            owner0 = repos[0].split("/")[0]
            formatted: list[str] = []
            for idx, r in enumerate(repos):
                label = r if idx == 0 or not r.startswith(f"{owner0}/") else r.split("/", 1)[1]
                formatted.append(f"[{label}](https://github.com/{r})")
            repo_links = " / ".join(formatted)
            repo_quals = " ".join(f"repo:{r}" for r in repos)
            pr_url = f"https://github.com/pulls?q={parse.quote(f'is:pr author:{username} {repo_quals}')}"

        badge_parts: list[str] = []
        if merged > 0:
            badge_parts.append(f"{merged} 已合并")
        if open_n > 0:
            badge_parts.append(f"{open_n} 在审")
        status_label = "，".join(badge_parts) if badge_parts else "参与维护"
        lines.append(f"- **{repo_links}**（[{status_label}]({pr_url})）：{item['note_zh']}")

    return "\n".join(lines)


def fetch_user_stats(
    username: str,
    exclude_repos: set[str],
    token: str | None = None,
) -> dict[str, Any]:
    if token:
        query = """
        query($login: String!) {
          user(login: $login) {
            name
            login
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
                    node { name color }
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

    results = []
    for (name, _), pct in zip(sorted_items, raw_pcts):
        results.append({"name": name, "pct": pct, "color": resolve_lang_color(name, theme_mode)})
    return results


def render_overview_desktop_svg(stats: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    fmt = lambda v: f"{v:,}" if isinstance(v, int) else "-"
    metrics = [
        ("近一年提交", fmt(stats.get("commits_1y"))),
        ("Pull Requests", fmt(stats.get("total_prs"))),
        ("公开原创库", fmt(stats.get("original_repos"))),
        ("参与仓库", fmt(stats.get("contributed_to"))),
        ("Issues", fmt(stats.get("total_issues"))),
        ("Star 总数", fmt(stats.get("total_stars"))),
    ]

    cells: list[str] = []
    col_x = [20, 152, 284]
    row_y = [52, 110]
    for idx, (label, val) in enumerate(metrics):
        x = col_x[idx % 3]
        y = row_y[idx // 3]
        cells.append(
            f'  <rect x="{x}" y="{y}" width="116" height="48" rx="12" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <text x="{x + 12}" y="{y + 19}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="11">{escape(label)}</text>\n'
            f'  <text x="{x + 12}" y="{y + 39}" fill="{p["text"]}" font-family=\'{MONO_FONT}\' font-size="15.5" font-weight="600">{escape(val)}</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 176" width="420" height="176" role="img" aria-label="代码与协作概览">
  <rect x="0.5" y="0.5" width="419" height="175" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <text x="20" y="34" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="15" font-weight="600">代码与协作</text>
  <text x="400" y="34" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" text-anchor="end">自动同步</text>
{chr(10).join(cells)}
</svg>
'''


def render_overview_mobile_svg(stats: dict[str, Any], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    fmt = lambda v: f"{v:,}" if isinstance(v, int) else "-"
    metrics = [
        ("近一年提交", fmt(stats.get("commits_1y"))),
        ("Pull Requests", fmt(stats.get("total_prs"))),
        ("公开原创库", fmt(stats.get("original_repos"))),
        ("参与仓库", fmt(stats.get("contributed_to"))),
    ]

    cells: list[str] = []
    col_x = [14, 112]
    row_y = [48, 108]
    for idx, (label, val) in enumerate(metrics):
        x = col_x[idx % 2]
        y = row_y[idx // 2]
        cells.append(
            f'  <rect x="{x}" y="{y}" width="90" height="50" rx="11" fill="{p["tile_bg"]}" stroke="{p["tile_border"]}" stroke-width="1" />\n'
            f'  <text x="{x + 10}" y="{y + 19}" fill="{p["muted"]}" font-family=\'{SANS_FONT}\' font-size="10.5">{escape(label)}</text>\n'
            f'  <text x="{x + 10}" y="{y + 40}" fill="{p["text"]}" font-family=\'{MONO_FONT}\' font-size="15" font-weight="600">{escape(val)}</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 176" width="216" height="176" role="img" aria-label="代码与协作">
  <rect x="0.5" y="0.5" width="215" height="175" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <text x="16" y="31" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14" font-weight="600">代码与协作</text>
{chr(10).join(cells)}
</svg>
'''


def render_languages_desktop_svg(languages: list[dict[str, Any]], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    bar_x, bar_y, bar_w, bar_h = 20, 52, 380, 9
    clip_id = f"lang-clip-{theme_mode}"

    segments: list[str] = []
    cursor_x = float(bar_x)
    for idx, item in enumerate(languages):
        seg_w = (bar_w - (cursor_x - bar_x)) if idx == len(languages) - 1 else (bar_w * item["pct"] / 100.0)
        if seg_w <= 0:
            continue
        segments.append(
            f'    <rect x="{cursor_x:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="{bar_h}" fill="{escape(item["color"], quote=True)}" />'
        )
        cursor_x += seg_w

    legend: list[str] = []
    col_x = [20, 220]
    row_y = [90, 118, 146]
    for idx, item in enumerate(languages[:6]):
        x = col_x[idx % 2]
        y = row_y[idx // 2]
        legend.append(
            f'  <circle cx="{x + 5}" cy="{y - 4}" r="4" fill="{escape(item["color"], quote=True)}" />\n'
            f'  <text x="{x + 16}" y="{y}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12.5" font-weight="500">{escape(item["name"])}</text>\n'
            f'  <text x="{x + 180}" y="{y}" fill="{p["muted"]}" font-family=\'{MONO_FONT}\' font-size="11.5" text-anchor="end">{item["pct"]:.1f}%</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 176" width="420" height="176" role="img" aria-label="常用语言">
  <defs>
    <clipPath id="{clip_id}">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4.5" />
    </clipPath>
  </defs>
  <rect x="0.5" y="0.5" width="419" height="175" rx="18" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <text x="20" y="34" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="15" font-weight="600">常用语言</text>
  <text x="400" y="34" fill="{p["muted"]}" font-family='{SANS_FONT}' font-size="11" text-anchor="end">公开原创库</text>
  <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4.5" fill="{p["track"]}" />
  <g clip-path="url(#{clip_id})">
{chr(10).join(segments)}
  </g>
{chr(10).join(legend)}
</svg>
'''


def render_languages_mobile_svg(languages: list[dict[str, Any]], theme_mode: str) -> str:
    p = APPLE_PALETTE[theme_mode]
    bar_x, bar_y, bar_w, bar_h = 16, 46, 184, 8
    clip_id = f"lang-m-clip-{theme_mode}"

    segments: list[str] = []
    cursor_x = float(bar_x)
    for idx, item in enumerate(languages):
        seg_w = (bar_w - (cursor_x - bar_x)) if idx == len(languages) - 1 else (bar_w * item["pct"] / 100.0)
        if seg_w <= 0:
            continue
        segments.append(
            f'    <rect x="{cursor_x:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="{bar_h}" fill="{escape(item["color"], quote=True)}" />'
        )
        cursor_x += seg_w

    legend: list[str] = []
    for idx, item in enumerate(languages[:4]):
        y = 78 + idx * 24
        legend.append(
            f'  <circle cx="21" cy="{y - 4}" r="4" fill="{escape(item["color"], quote=True)}" />\n'
            f'  <text x="32" y="{y}" fill="{p["text"]}" font-family=\'{SANS_FONT}\' font-size="12" font-weight="500">{escape(item["name"])}</text>\n'
            f'  <text x="200" y="{y}" fill="{p["muted"]}" font-family=\'{MONO_FONT}\' font-size="11" text-anchor="end">{item["pct"]:.1f}%</text>'
        )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 216 176" width="216" height="176" role="img" aria-label="常用语言">
  <defs>
    <clipPath id="{clip_id}">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4" />
    </clipPath>
  </defs>
  <rect x="0.5" y="0.5" width="215" height="175" rx="16" fill="{p["card_bg"]}" stroke="{p["card_border"]}" stroke-width="1" />
  <text x="16" y="31" fill="{p["text"]}" font-family='{SANS_FONT}' font-size="14" font-weight="600">常用语言</text>
  <rect x="{bar_x}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4" fill="{p["track"]}" />
  <g clip-path="url(#{clip_id})">
{chr(10).join(segments)}
  </g>
{chr(10).join(legend)}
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
    cards_dir = Path(args.cards_dir)
    sponsors_dir = Path(args.sponsors_dir)
    stats_dir = Path(args.stats_dir)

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

    prune_stale_cards(cards_dir, card_repos)
    featured_html, more_projects_md = render_projects_blocks(
        config["projects"], repo_map, cards_dir, username
    )
    blog_posts = fetch_blog_posts(
        profile.get("rss_url"),
        rss_file=args.rss_file,
        limit=int(profile.get("max_blog_posts", 5)),
    )

    values = {
        "BANNER_SECTION": render_banner_section(config.get("banner", {}), banner_dir),
        "QUICK_LINKS": format_quick_links(profile),
        "FEATURED_CARDS": featured_html,
        "MORE_PROJECTS": more_projects_md,
        "UPSTREAM_SECTION": render_upstream_section(username, config.get("upstream", {}), token=token),
        "BLOG_POSTS": format_blog_section(blog_posts, profile.get("blog_url")),
        "STATS_SECTION": render_stats_section(username, config["stats"], stats_dir, token=token),
        "SPONSOR_CARDS": render_sponsor_section(config["sponsor"]["methods"], sponsors_dir),
        "FOOTER_ZH": profile["footer_zh"],
    }

    output = AUTO_GENERATED_NOTICE + render_template(template_text, values)
    output_path.write_text(output.rstrip() + "\n", encoding="utf-8", newline="\n")

    if args.strict:
        validate_strict(
            config,
            repo_map,
            [config_path, template_path, output_path, banner_dir, cards_dir, sponsors_dir, stats_dir],
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
