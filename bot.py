#!/usr/bin/env python3
"""
Telegram Financial News Bot
- Fetches RSS from ForexLive, Investing.com, CoinDesk every 15 min
- Detects high-impact keywords
- Analyzes impact on major assets
- Sends alerts, 9 AM brief, 11 PM recap
"""

import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
import json
import time
import datetime
import os
import sys
import logging
import hashlib
import re
from pathlib import Path

BOT_TOKEN = "8699212126:AAFwK821h0oo3sPvTbAxyEvzhIEAMKIgrJo"
CHAT_ID   = "7386615465"
STATE_FILE = Path.home() / ".news_bot_seen.json"
LOG_FILE   = Path.home() / "news_bot.log"

RSS_FEEDS = [
    ("ForexLive",     "https://www.forexlive.com/feed/news"),
    ("Investing.com", "https://www.investing.com/rss/news.rss"),
    ("CoinDesk",      "https://www.coindesk.com/arc/outboundfeeds/rss/"),
]

KEYWORD_GROUPS = {
    "fed":       (["fed ", "federal reserve", "fomc", "powell", "rate hike", "rate cut", "interest rate", "monetary policy", "quantitative"], 3),
    "inflation": (["cpi", "pce", "inflation", "consumer price", "core inflation"], 3),
    "jobs":      (["nfp", "non-farm", "nonfarm", "unemployment", "jobless", "payroll"], 3),
    "war":       (["war", "military strike", "invasion", "conflict", "sanction", "geopolit", "nuclear"], 2),
    "opec":      (["opec", "oil cut", "oil production", "saudi", "crude output"], 2),
    "crypto":    (["btc etf", "bitcoin etf", "sec crypto", "crypto ban", "coinbase"], 2),
    "recession": (["recession", "gdp miss", "contraction", "stagflat"], 3),
    "bank":      (["bank failure", "bank crisis", "svb", "credit suisse", "bank run"], 3),
    "china":     (["china", "prc", "beijing", "yuan", "renminbi", "tariff"], 1),
    "earnings":  (["earnings", "quarterly results", "beats estimates", "misses estimates"], 1),
    "general":   (["risk off", "risk on", "safe haven", "flight to quality", "dollar rally", "dollar weakness"], 1),
}

IMPACT_MAP = {
    "fed":       {"EUR/USD": (-1, 2), "GBP/USD": (-1, 2), "USD/JPY": (+1, 2), "Gold": (+1, 2), "Oil": (0, 1), "BTC": (-1, 1), "NQ": (-1, 2), "ES": (-1, 2), "YM": (-1, 2)},
    "inflation": {"EUR/USD": (-1, 2), "GBP/USD": (-1, 1), "USD/JPY": (+1, 1), "Gold": (+1, 3), "Oil": (+1, 1), "BTC": (+1, 1), "NQ": (-1, 2), "ES": (-1, 1), "YM": (-1, 1)},
    "jobs":      {"EUR/USD": (-1, 2), "GBP/USD": (-1, 2), "USD/JPY": (+1, 2), "Gold": (-1, 1), "Oil": (+1, 1), "BTC": (0, 0), "NQ": (+1, 1), "ES": (+1, 1), "YM": (+1, 1)},
    "war":       {"EUR/USD": (-1, 2), "GBP/USD": (-1, 1), "USD/JPY": (-1, 1), "Gold": (+1, 3), "Oil": (+1, 2), "BTC": (+1, 1), "NQ": (-1, 2), "ES": (-1, 2), "YM": (-1, 2)},
    "opec":      {"EUR/USD": (0, 0), "GBP/USD": (0, 0), "USD/JPY": (0, 0), "Gold": (+1, 1), "Oil": (+1, 3), "BTC": (0, 0), "NQ": (-1, 1), "ES": (-1, 1), "YM": (-1, 1)},
    "crypto":    {"EUR/USD": (0, 0), "GBP/USD": (0, 0), "USD/JPY": (0, 0), "Gold": (0, 0), "Oil": (0, 0), "BTC": (+1, 3), "NQ": (+1, 1), "ES": (0, 0), "YM": (0, 0)},
    "recession": {"EUR/USD": (-1, 1), "GBP/USD": (-1, 1), "USD/JPY": (-1, 2), "Gold": (+1, 2), "Oil": (-1, 2), "BTC": (-1, 2), "NQ": (-1, 3), "ES": (-1, 3), "YM": (-1, 3)},
    "bank":      {"EUR/USD": (-1, 1), "GBP/USD": (-1, 1), "USD/JPY": (-1, 1), "Gold": (+1, 2), "Oil": (-1, 1), "BTC": (+1, 1), "NQ": (-1, 2), "ES": (-1, 2), "YM": (-1, 2)},
    "china":     {"EUR/USD": (-1, 1), "GBP/USD": (-1, 1), "USD/JPY": (0, 0), "Gold": (+1, 1), "Oil": (+1, 1), "BTC": (-1, 1), "NQ": (-1, 1), "ES": (-1, 1), "YM": (-1, 1)},
    "earnings":  {"EUR/USD": (0, 0), "GBP/USD": (0, 0), "USD/JPY": (0, 0), "Gold": (0, 0), "Oil": (0, 0), "BTC": (0, 0), "NQ": (+1, 2), "ES": (+1, 2), "YM": (+1, 2)},
    "general":   {"EUR/USD": (0, 0), "GBP/USD": (0, 0), "USD/JPY": (0, 0), "Gold": (0, 0), "Oil": (0, 0), "BTC": (0, 0), "NQ": (0, 0), "ES": (0, 0), "YM": (0, 0)},
}

ASSETS = ["EUR/USD", "GBP/USD", "USD/JPY", "Gold", "Oil", "BTC", "NQ", "ES", "YM"]
ASSET_EMOJI = {"EUR/USD": "🇪🇺", "GBP/USD": "🇬🇧", "USD/JPY": "🇯🇵", "Gold": "🥇", "Oil": "🛢️", "BTC": "₿", "NQ": "📊", "ES": "📈", "YM": "🏛️"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)])
log = logging.getLogger(__name__)

def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {"seen": [], "daily_news": [], "last_brief": "", "last_recap": ""}

def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))

def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = json.dumps({"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}).encode()
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            resp = json.loads(r.read())
            if not resp.get("ok"):
                log.error(f"Telegram error: {resp}")
            return resp.get("ok", False)
    except Exception as e:
        log.error(f"Telegram send failed: {e}")
        return False

def fetch_rss(name, url):
    headers = {"User-Agent": "Mozilla/5.0 (compatible; NewsBot/1.0)", "Accept": "application/rss+xml, application/xml, text/xml"}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = r.read()
        root = ET.fromstring(data)
        items = []
        for item in root.iter("item"):
            title = item.findtext("title", "").strip()
            link  = item.findtext("link", "").strip()
            desc  = item.findtext("description", "").strip()
            pub   = item.findtext("pubDate", "").strip()
            if title:
                items.append({"source": name, "title": title, "link": link, "desc": re.sub(r"<[^>]+>", "", desc)[:300], "pub": pub, "id": hashlib.md5(title.encode()).hexdigest()[:12]})
        log.info(f"Fetched {len(items)} items from {name}")
        return items
    except Exception as e:
        log.error(f"RSS fetch failed {name}: {e}")
        return []

def detect_keywords(text):
    text_lower = text.lower()
    matched = {}
    for group, (keywords, weight) in KEYWORD_GROUPS.items():
        for kw in keywords:
            if kw in text_lower:
                matched[group] = weight
                break
    return matched

def analyze_impact(matched_groups):
    scores = {a: 0 for a in ASSETS}
    for group, weight in matched_groups.items():
        if group not in IMPACT_MAP:
            continue
        for asset, (direction, confidence) in IMPACT_MAP[group].items():
            scores[asset] += direction * confidence * weight
    results = {}
    for asset, score in scores.items():
        if score >= 3:
            results[asset] = ("BUY 🟢", score)
        elif score <= -3:
            results[asset] = ("SELL 🔴", score)
        else:
            results[asset] = ("WAIT ⚪", score)
    return results

def format_alert(item, matched_groups, impact):
    now = datetime.datetime.now().strftime("%H:%M")
    lines = [f"🚨 <b>MARKET ALERT</b> [{now}]", f"📰 <b>{item['source']}</b>", f"<b>{item['title']}</b>", ""]
    if item.get("desc"):
        lines.append(f"<i>{item['desc'][:200]}</i>")
        lines.append("")
    lines.append(f"🏷️ <b>Keywords:</b> {', '.join(matched_groups.keys()).upper()}")
    lines.append("")
    lines.append("📊 <b>Asset Signals:</b>")
    for asset in ASSETS:
        signal, score = impact[asset]
        emoji = ASSET_EMOJI.get(asset, "")
        lines.append(f"  {emoji} {asset:<10} {signal}")
    if item.get("link"):
        lines.append(f"\n🔗 <a href='{item['link']}'>Read more</a>")
    return "\n".join(lines)

def format_morning_brief(news_cache):
    ny_time = datetime.datetime.now().strftime("%A, %B %d %Y")
    lines = [f"☀️ <b>9 AM NEW YORK BRIEF</b>", f"📅 {ny_time}", "", "Top stories from the last 12 hours:", ""]
    seen_ids = set()
    count = 0
    for item in reversed(news_cache[-50:]):
        if item["id"] in seen_ids:
            continue
        seen_ids.add(item["id"])
        matched = detect_keywords(item["title"] + " " + item.get("desc", ""))
        if not matched:
            continue
        impact = analyze_impact(matched)
        buys  = [a for a in ASSETS if impact[a][0].startswith("BUY")]
        sells = [a for a in ASSETS if impact[a][0].startswith("SELL")]
        lines.append(f"• <b>{item['source']}</b>: {item['title']}")
        if buys:
            lines.append(f"  📈 Bullish: {', '.join(buys)}")
        if sells:
            lines.append(f"  📉 Bearish: {', '.join(sells)}")
        lines.append("")
        count += 1
        if count >= 5:
            break
    if count == 0:
        lines.append("No high-impact news overnight. Markets opening quietly.")
    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append("Good luck trading today! 💪")
    return "\n".join(lines)

def format_evening_recap(news_cache):
    ny_date = datetime.datetime.now().strftime("%B %d, %Y")
    lines = [f"🌙 <b>DAILY RECAP — {ny_date}</b>", "", "Today's high-impact headlines:", ""]
    seen_ids = set()
    count = 0
    for item in reversed(news_cache[-100:]):
        if item["id"] in seen_ids:
            continue
        seen_ids.add(item["id"])
        matched = detect_keywords(item["title"] + " " + item.get("desc", ""))
        if not matched:
            continue
        impact = analyze_impact(matched)
        dominant = sorted(impact.items(), key=lambda x: abs(x[1][1]), reverse=True)[:3]
        summary = " | ".join(f"{a}: {s}" for a, (s, _) in dominant if abs(_) >= 2)
        lines.append(f"• {item['title']}")
        if summary:
            lines.append(f"  → {summary}")
        lines.append("")
        count += 1
        if count >= 8:
            break
    if count == 0:
        lines.append("Quiet day — no major market-moving events.")
    lines.append("━━━━━━━━━━━━━━━━━━━━")
    lines.append("Rest up. Tomorrow is another opportunity. 🎯")
    return "\n".join(lines)

def main():
    log.info("News bot starting up…")
    state = load_state()
    seen_ids   = set(state.get("seen", []))
    news_cache = state.get("daily_news", [])
    last_brief = state.get("last_brief", "")
    last_recap = state.get("last_recap", "")

    def ny_hour():
        utc_now = datetime.datetime.utcnow()
        month = utc_now.month
        offset = -4 if 3 <= month <= 11 else -5
        ny = utc_now + datetime.timedelta(hours=offset)
        return ny.hour, ny.strftime("%Y-%m-%d")

    send_telegram("🤖 <b>News Bot Online</b>\nMonitoring ForexLive, Investing.com, CoinDesk every 15 min.")

    while True:
        try:
            now_hour, today_str = ny_hour()
            brief_key = f"brief_{today_str}"
            if now_hour == 9 and last_brief != brief_key:
                send_telegram(format_morning_brief(news_cache))
                last_brief = brief_key
                news_cache = []
            recap_key = f"recap_{today_str}"
            if now_hour == 23 and last_recap != recap_key:
                send_telegram(format_evening_recap(news_cache))
                last_recap = recap_key
            for name, url in RSS_FEEDS:
                items = fetch_rss(name, url)
                for item in items:
                    if item["id"] in seen_ids:
                        continue
                    seen_ids.add(item["id"])
                    news_cache.append(item)
                    if len(news_cache) > 200:
                        news_cache = news_cache[-200:]
                    full_text = item["title"] + " " + item.get("desc", "")
                    matched = detect_keywords(full_text)
                    if not matched:
                        continue
                    if sum(matched.values()) < 3:
                        continue
                    impact = analyze_impact(matched)
                    send_telegram(format_alert(item, matched, impact))
                    time.sleep(1)
            seen_list = list(seen_ids)[-2000:]
            save_state({"seen": seen_list, "daily_news": news_cache[-200:], "last_brief": last_brief, "last_recap": last_recap})
            log.info(f"Cycle done. Sleeping 15 min.")
            time.sleep(15 * 60)
        except KeyboardInterrupt:
            break
        except Exception as e:
            log.error(f"Main loop error: {e}", exc_info=True)
            time.sleep(60)

if __name__ == "__main__":
    main()
