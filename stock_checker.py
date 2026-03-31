#!/usr/bin/env python3
"""Bambu Lab PETG HF stock monitor — Discord notifications."""

import json
import os
import re
import socket
import time
import logging
from datetime import datetime, timezone

import requests
import urllib3.util.connection
from dotenv import load_dotenv

load_dotenv()

DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
PROXY_URL = os.environ["PROXY_URL"]
PROXY_SECRET = os.environ["PROXY_SECRET"]
PRODUCT_URL = "https://us.store.bambulab.com/products/petg-hf"
CHECK_INTERVAL = 60  # seconds
SUMMARY_INTERVAL = 7 * 60 * 60  # 7 hours in seconds
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_state.json")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bambu-stock")


def fetch_variants() -> list[dict]:
    """Fetch product page via CF Worker proxy and extract variant availability."""
    # Force IPv6 for workers.dev (IPv4 cert may not be ready)
    orig_family = urllib3.util.connection.allowed_gai_family
    urllib3.util.connection.allowed_gai_family = lambda: socket.AF_INET6
    try:
        resp = requests.get(
            PROXY_URL,
            params={"url": PRODUCT_URL},
            headers={"X-Proxy-Secret": PROXY_SECRET},
            timeout=30,
        )
        resp.raise_for_status()
    finally:
        urllib3.util.connection.allowed_gai_family = orig_family

    html = resp.text

    # Extract JSON-LD blocks
    pattern = r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>'
    matches = re.findall(pattern, html, re.DOTALL)

    variants = []
    for raw in matches:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        # ProductGroup with hasVariant array
        if data.get("@type") == "ProductGroup" and "hasVariant" in data:
            for v in data["hasVariant"]:
                offer = v.get("offers", {})
                # Rewrite URL to always point to US store
                url = offer.get("url", PRODUCT_URL)
                url = url.replace("ca.store.bambulab.com", "us.store.bambulab.com")
                variants.append({
                    "name": v.get("name", "Unknown"),
                    "sku": v.get("sku", ""),
                    "price": offer.get("price", "?"),
                    "currency": offer.get("priceCurrency", "USD"),
                    "available": offer.get("availability", "").endswith("InStock"),
                    "url": url,
                })
            break

        # Fallback: single Product with offers
        if data.get("@type") == "Product":
            offer = data.get("offers", {})
            variants.append({
                "name": data.get("name", "Unknown"),
                "sku": data.get("sku", ""),
                "price": offer.get("price", "?"),
                "currency": offer.get("priceCurrency", "USD"),
                "available": offer.get("availability", "").endswith("InStock"),
                "url": offer.get("url", PRODUCT_URL),
            })

    if not variants:
        log.warning("No variants found — page structure may have changed")

    return variants


def load_state() -> dict[str, bool]:
    """Load previous availability state from disk."""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {}


def save_state(state: dict[str, bool]):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def send_discord(title: str, description: str, color: int = 0x00FF00):
    """Send an embed to Discord via webhook."""
    payload = {
        "embeds": [{
            "title": title,
            "description": description,
            "color": color,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "footer": {"text": "Bambu Stock Bot"},
        }]
    }
    try:
        r = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
        r.raise_for_status()
        log.info("Discord notification sent")
    except Exception as e:
        log.error("Failed to send Discord notification: %s", e)


def check_stock():
    """Check stock and notify on changes."""
    variants = fetch_variants()
    if not variants:
        return

    prev_state = load_state()
    new_state = {}
    newly_in_stock = []

    for v in variants:
        key = v["sku"] or v["name"]
        new_state[key] = v["available"]

        was_available = prev_state.get(key)
        if v["available"] and was_available is not True:
            newly_in_stock.append(v)

    if newly_in_stock:
        lines = []
        for v in newly_in_stock:
            lines.append(f"**{v['name']}**\n"
                         f"Price: {v['currency']} {v['price']}\n"
                         f"[Buy Now]({v['url']})")
        description = "\n\n".join(lines)
        send_discord("🟢 PETG HF Back In Stock!", description)

    # Log summary
    in_stock = [v["name"] for v in variants if v["available"]]
    oos = [v["name"] for v in variants if not v["available"]]
    log.info("In stock (%d): %s", len(in_stock), ", ".join(in_stock) if in_stock else "none")
    log.info("Out of stock (%d): %s", len(oos), ", ".join(oos) if oos else "none")

    save_state(new_state)
    return variants


def send_summary(variants: list[dict]):
    """Send a full stock summary to Discord."""
    in_stock = [v for v in variants if v["available"]]
    oos = [v for v in variants if not v["available"]]

    lines = []
    if in_stock:
        lines.append("**In Stock:**")
        for v in in_stock:
            lines.append(f"  🟢 {v['name']} — {v['currency']} {v['price']}")
    else:
        lines.append("**In Stock:** None")

    lines.append("")
    lines.append(f"**Out of Stock ({len(oos)}):**")
    for v in oos:
        lines.append(f"  🔴 {v['name']}")

    lines.append(f"\n[Product Page]({PRODUCT_URL})")
    send_discord("📊 PETG HF Stock Summary", "\n".join(lines), color=0x9B59B6)


def main():
    log.info("Starting Bambu PETG HF stock monitor (interval=%ds)", CHECK_INTERVAL)
    send_discord("🔔 Stock Monitor Started",
                 f"Monitoring **PETG HF** (US store) every {CHECK_INTERVAL}s\n[Product Page]({PRODUCT_URL})",
                 color=0x3498DB)

    last_summary = 0
    while True:
        try:
            variants = check_stock()
            now = time.monotonic()
            if variants and now - last_summary >= SUMMARY_INTERVAL:
                send_summary(variants)
                last_summary = now
        except Exception as e:
            log.error("Check failed: %s", e)
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
