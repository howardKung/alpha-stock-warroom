#!/usr/bin/env python3
"""
Unified Zero-Cost Discord Webhook Router (`notify_discord.py`) for Antigravity Group HQ.
Uses Python standard library only (`urllib.request`, `json`, `os`, `re`, `html`).
Converts existing HTML-formatted alerts cleanly into Discord Markdown Embeds (up to 4096 chars).

Channels -> Environment Variables:
  div1    -> DISCORD_WEBHOOK_DIV1     (第一事業部：金流與流量監控)
  div2    -> DISCORD_WEBHOOK_DIV2     (第二事業部：總戰情 / 每週深度體檢)
  div2_tw -> DISCORD_WEBHOOK_DIV2_TW  (第二事業部：台股盤前 / 盤中 20m / 盤後)
  div2_us -> DISCORD_WEBHOOK_DIV2_US  (第二事業部：美股盤前 / 盤中 20m / 盤後)
  div3    -> DISCORD_WEBHOOK_DIV3     (第三事業部：加密貨幣戰情部)
"""

import html as html_lib
import json
import os
import re
import urllib.request

CHANNEL_META = {
    "div1": ("DISCORD_WEBHOOK_DIV1", "💰 金流一部・收銀台雷達", 0xF59E0B),
    "div2": ("DISCORD_WEBHOOK_DIV2", "🏛️ Alpha 二部・總戰情室", 0x8B5CF6),
    "div2_tw": ("DISCORD_WEBHOOK_DIV2_TW", "🇹🇼 Alpha 二部・台股戰情官", 0x10B981),
    "div2_us": ("DISCORD_WEBHOOK_DIV2_US", "🇺🇸 Alpha 二部・美股戰情官", 0x38BDF8),
    "div3": ("DISCORD_WEBHOOK_DIV3", "🪙 三部・加密貨幣戰情官", 0xFBBF24),
}


def html_to_discord_md(text: str) -> str:
    """Convert Telegram-style HTML markup to clean Discord Markdown."""
    s = re.sub(r'<a\s+href="([^"]+)">(.*?)</a>', r'[\2](\1)', text, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"</?b>", "**", s, flags=re.IGNORECASE)
    s = re.sub(r"</?i>", "*", s, flags=re.IGNORECASE)
    s = re.sub(r"</?code>", "`", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    return html_lib.unescape(s).strip()


def get_webhook_url(channel: str) -> str:
    meta = CHANNEL_META.get(channel)
    if not meta:
        return ""
    env_key = meta[0]
    url = os.environ.get(env_key, "").strip()
    if not url and channel in ("div2_tw", "div2_us"):
        url = os.environ.get("DISCORD_WEBHOOK_DIV2", "").strip()
    return url


def send_discord_message(
    channel: str,
    text: str,
    *,
    is_html: bool = True,
    title: str | None = None,
    color: int | None = None,
) -> bool:
    """Send a rich Discord Embed via the channel's Webhook. Returns True if sent, False if unset."""
    webhook_url = get_webhook_url(channel)
    if not webhook_url:
        return False

    _, username, default_color = CHANNEL_META.get(channel, ("", "Antigravity HQ Bot", 0x38BDF8))
    md = html_to_discord_md(text) if is_html else text.strip()

    # Extract first line as embed title if not explicitly provided
    embed_title = title
    embed_desc = md
    if not embed_title and "\n" in md:
        first_line, rest = md.split("\n", 1)
        clean_first = first_line.replace("**", "").strip()
        if 0 < len(clean_first) <= 240:
            embed_title = clean_first
            embed_desc = rest.strip()

    if len(embed_desc) > 3950:
        embed_desc = embed_desc[:3920] + "\n...\n*(內容過長已截斷，請點擊戰情網檢視完整內容)*"

    embed = {
        "description": embed_desc,
        "color": color if color is not None else default_color,
    }
    if embed_title:
        embed["title"] = embed_title[:250]

    payload = json.dumps({
        "username": username,
        "embeds": [embed],
    }).encode("utf-8")

    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Antigravity-Group-DiscordBot/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status not in (200, 204):
            raise RuntimeError(f"Discord Webhook HTTP {resp.status}")
    return True
