#!/usr/bin/env python3
"""Generate a self-contained mobile-first PWA web dashboard in dashboard/."""
from __future__ import annotations

import argparse
import json
import math
import struct
import zlib
from pathlib import Path
from typing import Any, Dict

from common import (
    LATEST_TRADES_PATH,
    ROOT_DIR,
    WEEKLY_SUMMARY_PATH,
    load_json,
)

DASHBOARD_DIR = ROOT_DIR / "dashboard"
DASHBOARD_PATH = DASHBOARD_DIR / "index.html"

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#2563eb"/>
      <stop offset="100%" stop-color="#06b6d4"/>
    </linearGradient>
  </defs>
  <rect width="512" height="512" rx="112" fill="url(#g)"/>
  <circle cx="256" cy="256" r="168" fill="none" stroke="rgba(255,255,255,0.22)" stroke-width="14"/>
  <circle cx="256" cy="256" r="108" fill="none" stroke="rgba(255,255,255,0.34)" stroke-width="12"/>
  <path d="M156 266 L256 172 L356 266 V356 H286 V294 H226 V356 H156 Z" fill="#ffffff"/>
  <circle cx="348" cy="166" r="24" fill="#34d399" stroke="#ffffff" stroke-width="8"/>
</svg>
"""

MANIFEST_JSON = {
    "name": "HomeRadar · 내 집 갈아타기",
    "short_name": "HomeRadar",
    "description": "내 보유 아파트 중심 실거래가·전세가율·갈아타기 갭 트래커",
    "start_url": "./",
    "scope": "./",
    "display": "standalone",
    "orientation": "portrait",
    "background_color": "#f6f8fb",
    "theme_color": "#2563eb",
    "lang": "ko",
    "icons": [
        {
            "src": "./icon-192.png",
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any maskable",
        },
        {
            "src": "./icon-512.png",
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any maskable",
        },
        {
            "src": "./icon.svg",
            "sizes": "any",
            "type": "image/svg+xml",
            "purpose": "any",
        },
    ],
}

SERVICE_WORKER_JS = """const CACHE_NAME = "homeradar-pwa-v2";
const PRECACHE = ["./", "./index.html", "./manifest.webmanifest", "./icon-192.png", "./icon-512.png", "./icon.svg"];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(PRECACHE)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  if (event.request.method !== "GET") return;
  event.respondWith(
    fetch(event.request)
      .then(resp => {
        if (resp && resp.status === 200) {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, clone));
        }
        return resp;
      })
      .catch(() => caches.match(event.request).then(hit => hit || caches.match("./index.html")))
  );
});
"""


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def _generate_app_icon_png(size: int) -> bytes:
    """Generate a crisp HomeRadar PNG app icon (pure Python stdlib, no Pillow needed)."""
    raw = bytearray()
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    r_outer = size * 0.34
    r_inner = size * 0.22
    dot_x = size * 0.68
    dot_y = size * 0.32
    dot_r = size * 0.055

    for y in range(size):
        raw.append(0)  # PNG filter type 0 (None)
        ny = y / float(size)
        for x in range(size):
            nx = x / float(size)
            # Smooth blue (#2563eb) to cyan (#06b6d4) diagonal gradient
            t = (nx + ny) * 0.5
            r = int(37 + (6 - 37) * t)
            g = int(99 + (182 - 99) * t)
            b = int(235 + (212 - 235) * t)

            # Radar rings
            dist = math.hypot(x - cx, y - cy)
            if abs(dist - r_outer) < size * 0.015:
                r = int(r * 0.78 + 255 * 0.22)
                g = int(g * 0.78 + 255 * 0.22)
                b = int(b * 0.78 + 255 * 0.22)
            elif abs(dist - r_inner) < size * 0.013:
                r = int(r * 0.68 + 255 * 0.32)
                g = int(g * 0.68 + 255 * 0.32)
                b = int(b * 0.68 + 255 * 0.32)

            # Minimal house silhouette centered in icon
            in_roof = (0.33 <= ny <= 0.52) and (abs(nx - 0.50) <= (ny - 0.33) * 1.15)
            in_body = (0.51 <= ny <= 0.70) and (0.32 <= nx <= 0.68)
            in_door = (0.58 <= ny <= 0.70) and (0.44 <= nx <= 0.56)
            if (in_roof or in_body) and not in_door:
                r, g, b = 255, 255, 255

            # Emerald radar ping dot (top right)
            dd = math.hypot(x - dot_x, y - dot_y)
            if dd <= dot_r:
                r, g, b = 52, 211, 153
            elif dd <= dot_r + size * 0.014:
                r, g, b = 255, 255, 255

            raw.extend((r, g, b, 255))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="theme-color" content="#2563eb" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="default" />
  <meta name="apple-mobile-web-app-title" content="HomeRadar" />
  <meta name="mobile-web-app-capable" content="yes" />
  <link rel="manifest" href="./manifest.webmanifest" />
  <link rel="icon" type="image/svg+xml" href="./icon.svg" />
  <link rel="apple-touch-icon" sizes="192x192" href="./icon-192.png" />
  <title>HomeRadar · 내 집 갈아타기</title>
  <style>
    :root {
      --outer-bg: #e9eef5;
      --bg: #f6f8fb;
      --surface: #ffffff;
      --surface-2: #f1f5f9;
      --border: #e2e8f0;
      --text: #0f172a;
      --muted: #64748b;
      --primary: #2563eb;
      --primary-soft: rgba(37, 99, 235, 0.11);
      --success: #059669;
      --success-soft: rgba(5, 150, 105, 0.13);
      --warning: #d97706;
      --warning-soft: rgba(217, 119, 6, 0.13);
      --danger: #dc2626;
      --danger-soft: rgba(220, 38, 38, 0.12);
      --c1: #2563eb;
      --c2: #10b981;
      --c3: #f59e0b;
      --c4: #8b5cf6;
      --c5: #ec4899;
      --c6: #06b6d4;
      --shadow: 0 1px 3px rgba(15, 23, 42, 0.06);
      --frame-shadow: 0 16px 48px rgba(15, 23, 42, 0.12);
    }
    html.dark {
      --outer-bg: #050814;
      --bg: #0b1120;
      --surface: #111827;
      --surface-2: #1e293b;
      --border: #263244;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --primary: #60a5fa;
      --primary-soft: rgba(96, 165, 250, 0.16);
      --success: #34d399;
      --success-soft: rgba(52, 211, 153, 0.15);
      --warning: #fbbf24;
      --warning-soft: rgba(251, 191, 36, 0.15);
      --danger: #f87171;
      --danger-soft: rgba(248, 113, 113, 0.15);
      --c1: #60a5fa;
      --c2: #34d399;
      --c3: #fbbf24;
      --c4: #a78bfa;
      --c5: #f472b6;
      --c6: #22d3ee;
      --shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
      --frame-shadow: 0 16px 48px rgba(0, 0, 0, 0.55);
    }
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    html, body {
      margin: 0; padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", "Pretendard", "Noto Sans KR", "Segoe UI", sans-serif;
      background: var(--outer-bg);
      color: var(--text);
      line-height: 1.45;
      overflow-x: hidden;
      -webkit-font-smoothing: antialiased;
    }

    .app-shell {
      max-width: 430px;
      min-height: 100dvh;
      margin: 0 auto;
      background: var(--bg);
      position: relative;
      display: flex;
      flex-direction: column;
      box-shadow: var(--frame-shadow);
      transition: max-width 0.2s ease;
    }
    @media (max-width: 480px) {
      body { background: var(--bg); }
      .app-shell { max-width: 100%; box-shadow: none; }
      #wideBtn { display: none; }
    }

    body.wide-mode { background: var(--bg); }
    body.wide-mode .app-shell { max-width: 1120px; box-shadow: none; }
    body.wide-mode .bottom-nav { display: none; }
    body.wide-mode main { padding-bottom: 48px; }
    body.wide-mode .tab-panel { display: block !important; margin-bottom: 18px; }
    body.wide-mode .wide-two-col {
      display: grid; grid-template-columns: 360px 1fr; gap: 16px; align-items: start;
    }
    body.wide-mode .kpi-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }

    .top-bar {
      position: sticky; top: 0; z-index: 30;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
      padding: calc(10px + env(safe-area-inset-top, 0px)) 14px 10px;
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
    }
    .brand { display: flex; align-items: center; gap: 9px; min-width: 0; }
    .logo {
      width: 32px; height: 32px; border-radius: 10px; flex-shrink: 0;
      background: linear-gradient(135deg, #2563eb, #06b6d4);
      color: #fff; font-weight: 800; font-size: 13px;
      display: flex; align-items: center; justify-content: center;
    }
    .brand-text { min-width: 0; }
    .brand-text h1 {
      margin: 0; font-size: 15px; font-weight: 800; letter-spacing: -0.02em;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .brand-text p {
      margin: 1px 0 0; font-size: 11px; color: var(--muted);
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }
    .top-actions { display: flex; align-items: center; gap: 5px; flex-shrink: 0; }
    .pill {
      display: inline-flex; align-items: center;
      padding: 4px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 700;
    }
    .pill.mock { color: var(--warning); background: var(--warning-soft); }
    .pill.live { color: var(--success); background: var(--success-soft); }
    .icon-btn {
      cursor: pointer; border: 1px solid var(--border); background: var(--surface-2);
      color: var(--text); border-radius: 9px; padding: 6px 8px; font-size: 11px; font-weight: 700;
      white-space: nowrap;
    }
    .icon-btn.accent {
      background: var(--primary-soft); color: var(--primary); border-color: transparent;
    }
    .icon-btn:active { transform: scale(0.97); }

    main {
      flex: 1;
      padding: 12px 12px calc(76px + env(safe-area-inset-bottom, 0px));
    }

    .warn-strip {
      background: var(--warning-soft); color: var(--text);
      border: 1px solid rgba(217, 119, 6, 0.25);
      border-radius: 12px; padding: 9px 12px; font-size: 11.5px;
      margin-bottom: 12px;
    }

    .kpi-grid {
      display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 9px; margin-bottom: 12px;
    }
    .kpi-card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 12px; box-shadow: var(--shadow);
    }
    .kpi-label { font-size: 11px; font-weight: 600; color: var(--muted); margin-bottom: 4px; }
    .kpi-value {
      font-size: 18px; font-weight: 800; letter-spacing: -0.02em;
      font-variant-numeric: tabular-nums;
    }
    .kpi-sub { font-size: 11px; color: var(--muted); margin-top: 3px; }

    .card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 16px; padding: 14px; box-shadow: var(--shadow);
      margin-bottom: 12px;
    }
    .sec-head {
      display: flex; align-items: center; justify-content: space-between;
      gap: 8px; margin-bottom: 12px;
    }
    .sec-head h2 { margin: 0; font-size: 15px; font-weight: 800; letter-spacing: -0.01em; }
    .sec-head span { font-size: 11px; color: var(--muted); }

    .tab-panel { display: none; }
    .tab-panel.active { display: block; }

    .quick-budget {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 11px 13px; margin-bottom: 12px;
      box-shadow: var(--shadow);
    }
    .quick-budget-top {
      display: flex; justify-content: space-between; align-items: center;
      font-size: 12px; margin-bottom: 6px;
    }
    .quick-budget-top strong { color: var(--primary); font-variant-numeric: tabular-nums; }

    input[type="range"] {
      -webkit-appearance: none; appearance: none;
      width: 100%; height: 6px; border-radius: 999px;
      background: var(--surface-2); outline: none; cursor: pointer;
    }
    input[type="range"]::-webkit-slider-thumb {
      -webkit-appearance: none; appearance: none;
      width: 22px; height: 22px; border-radius: 50%;
      background: var(--primary); border: 2.5px solid var(--surface);
      box-shadow: 0 2px 6px rgba(37, 99, 235, 0.35);
    }
    input[type="range"]::-moz-range-thumb {
      width: 22px; height: 22px; border-radius: 50%;
      background: var(--primary); border: 2.5px solid var(--surface);
      box-shadow: 0 2px 6px rgba(37, 99, 235, 0.35);
    }

    .ladder-list { display: grid; gap: 10px; }
    .ladder-card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 13px; box-shadow: var(--shadow);
    }
    .ladder-head {
      display: flex; justify-content: space-between; align-items: flex-start;
      gap: 8px; margin-bottom: 6px;
    }
    .tier-chip {
      display: inline-block; padding: 2px 7px; border-radius: 6px;
      font-size: 10.5px; font-weight: 700; background: var(--surface-2); color: var(--muted);
      margin-bottom: 3px;
    }
    .apt-title { font-size: 14.5px; font-weight: 800; letter-spacing: -0.01em; }
    .apt-sub { font-size: 11.5px; color: var(--muted); }
    .status-badge {
      padding: 4px 8px; border-radius: 999px; font-size: 11px; font-weight: 700;
      white-space: nowrap; flex-shrink: 0;
    }
    .status-badge.ok { background: var(--success-soft); color: var(--success); }
    .status-badge.close { background: var(--warning-soft); color: var(--warning); }
    .status-badge.need { background: var(--surface-2); color: var(--muted); }

    .bar-track {
      position: relative; height: 12px; border-radius: 6px;
      background: var(--surface-2); overflow: hidden; margin: 9px 0;
    }
    .bar-seg { position: absolute; top: 0; bottom: 0; }
    .bar-marker {
      position: absolute; top: -2px; bottom: -2px; width: 2.5px;
      background: var(--text); z-index: 3;
    }
    .ladder-nums {
      display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px;
      background: var(--surface-2); border-radius: 10px; padding: 8px 9px;
      font-size: 11px; margin-top: 8px;
    }
    .ladder-nums div span { display: block; color: var(--muted); font-size: 10.5px; }
    .ladder-nums div strong { font-size: 12.5px; font-variant-numeric: tabular-nums; }
    .study-note { font-size: 11px; color: var(--muted); margin-top: 7px; }
    .asking-row {
      display: flex; align-items: center; justify-content: space-between; gap: 6px;
      margin-top: 8px; padding-top: 8px; border-top: 1px dashed var(--border);
      flex-wrap: wrap;
    }
    .naver-link {
      display: inline-flex; align-items: center; gap: 4px;
      padding: 5px 9px; border-radius: 8px; font-size: 11px; font-weight: 700;
      text-decoration: none; background: rgba(3, 199, 90, 0.13); color: #03a94d;
      white-space: nowrap;
    }
    html.dark .naver-link { background: rgba(3, 199, 90, 0.18); color: #2ee87c; }
    .asking-input-wrap {
      display: inline-flex; align-items: center; gap: 5px; font-size: 11px; color: var(--muted);
    }
    .asking-input {
      width: 68px; padding: 4px 7px; border-radius: 7px;
      border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
      font-size: 12px; font-weight: 700; text-align: right; font-variant-numeric: tabular-nums;
    }
    .asking-diff {
      font-size: 10.5px; font-weight: 700; padding: 2px 6px; border-radius: 6px;
      background: var(--primary-soft); color: var(--primary); font-variant-numeric: tabular-nums;
    }
    .base-asking-bar {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 10px 12px; margin-bottom: 10px;
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      flex-wrap: wrap; box-shadow: var(--shadow); font-size: 11.5px;
    }
    .seg-toggle.cols-3 { grid-template-columns: repeat(3, 1fr); }
    .sibling-box {
      background: var(--surface-2); border: 1px solid var(--border);
      border-radius: 11px; padding: 9px 11px; margin-top: 8px; font-size: 11px;
    }
    .sibling-box.warn {
      background: var(--warning-soft); border-color: rgba(217, 119, 6, 0.28);
    }
    .sibling-head {
      font-weight: 700; color: var(--text); margin-bottom: 5px;
      display: flex; align-items: center; justify-content: space-between; gap: 6px; flex-wrap: wrap;
    }
    .sibling-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 4px; }
    .sibling-chip {
      display: inline-flex; align-items: center; gap: 4px;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 7px; padding: 3px 7px; font-size: 10.5px;
      font-variant-numeric: tabular-nums; color: var(--text);
    }
    .sibling-est {
      margin-top: 6px; font-size: 11px; font-weight: 700; color: var(--primary);
    }

    .slider-block { margin-bottom: 14px; }
    .slider-row {
      display: flex; justify-content: space-between; align-items: baseline;
      font-size: 12px; margin-bottom: 7px;
    }
    .slider-row label { color: var(--muted); font-weight: 600; }
    .slider-row strong { font-size: 14px; font-variant-numeric: tabular-nums; }
    .budget-summary {
      background: var(--surface-2); border-radius: 12px; padding: 12px;
      display: grid; gap: 7px; font-size: 12px;
    }
    .b-row { display: flex; justify-content: space-between; align-items: center; }
    .b-row.accent {
      padding-top: 8px; border-top: 1px solid var(--border);
      font-size: 14px; font-weight: 800; color: var(--primary);
    }
    .rate-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 7px; margin-top: 10px; }
    .rate-box {
      background: var(--surface-2); border: 1px solid var(--border);
      border-radius: 10px; padding: 8px 6px; text-align: center; font-size: 10.5px;
    }
    .rate-box b { display: block; font-size: 13px; margin: 2px 0; font-variant-numeric: tabular-nums; }
    .btn-row { display: grid; grid-template-columns: 1fr auto; gap: 8px; margin-top: 12px; }
    .primary-btn {
      padding: 11px; border: 0; border-radius: 12px;
      background: var(--primary); color: #fff; font-size: 12.5px; font-weight: 700; cursor: pointer;
    }
    .ghost-btn {
      padding: 11px 13px; border: 1px solid var(--border); border-radius: 12px;
      background: var(--surface-2); color: var(--muted); font-size: 12px; font-weight: 700; cursor: pointer;
    }
    .privacy-note {
      margin-top: 8px; font-size: 11px; color: var(--muted); text-align: center;
    }

    .seg-toggle {
      display: grid; grid-template-columns: 1fr 1fr; gap: 4px;
      background: var(--surface-2); border-radius: 11px; padding: 3px;
      border: 1px solid var(--border); margin-bottom: 10px;
    }
    .seg-toggle button {
      border: 0; background: transparent; color: var(--muted);
      padding: 8px 6px; border-radius: 8px; font-size: 12px; font-weight: 700; cursor: pointer;
    }
    .seg-toggle button.active {
      background: var(--surface); color: var(--text); box-shadow: var(--shadow);
    }
    .legend-scroll {
      display: flex; gap: 6px; overflow-x: auto; padding-bottom: 6px;
      margin-bottom: 8px; scrollbar-width: none;
    }
    .legend-scroll::-webkit-scrollbar { display: none; }
    .legend-chip {
      display: inline-flex; align-items: center; gap: 5px; flex-shrink: 0;
      padding: 5px 9px; border-radius: 999px; border: 1px solid var(--border);
      background: var(--surface); color: var(--text); font-size: 11.5px; font-weight: 600;
      cursor: pointer;
    }
    .dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
    .chart-readout {
      margin-top: 8px; padding: 9px 11px; border-radius: 10px;
      background: var(--surface-2); font-size: 12px; color: var(--muted);
      min-height: 38px; display: flex; align-items: center; justify-content: space-between; gap: 8px;
    }

    .sort-bar {
      display: flex; gap: 6px; overflow-x: auto; padding-bottom: 6px; margin-bottom: 8px;
      scrollbar-width: none;
    }
    .sort-bar::-webkit-scrollbar { display: none; }
    .sort-chip {
      flex-shrink: 0; padding: 5px 10px; border-radius: 999px;
      border: 1px solid var(--border); background: var(--surface); color: var(--muted);
      font-size: 11.5px; font-weight: 600; cursor: pointer;
    }
    .sort-chip.active { background: var(--primary-soft); color: var(--primary); border-color: transparent; }
    .prop-card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 12px 13px; margin-bottom: 9px; cursor: pointer;
    }
    .prop-card-top { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .prop-metrics {
      display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px;
      margin-top: 9px; padding-top: 9px; border-top: 1px solid var(--border);
      font-size: 11px;
    }
    .prop-metrics div span { display: block; color: var(--muted); font-size: 10px; }
    .prop-metrics div strong { font-size: 12px; font-variant-numeric: tabular-nums; }
    .trade-drawer {
      margin-top: 10px; padding-top: 10px; border-top: 1px dashed var(--border);
      display: grid; gap: 6px;
    }
    .trade-row {
      display: flex; justify-content: space-between; align-items: center;
      background: var(--surface-2); border-radius: 8px; padding: 7px 10px;
      font-size: 11.5px; font-variant-numeric: tabular-nums;
    }

    .feed-list { display: grid; gap: 8px; }
    .feed-card {
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 12px; padding: 11px 12px; font-size: 12px;
    }
    .tag {
      display: inline-block; padding: 2px 7px; border-radius: 6px;
      font-size: 10.5px; font-weight: 700; margin-right: 5px;
    }
    .tag.bargain { background: var(--success-soft); color: var(--success); }
    .tag.high { background: var(--danger-soft); color: var(--danger); }
    .tag.strong { background: var(--primary-soft); color: var(--primary); }

    .bottom-nav {
      position: fixed; bottom: 0; left: 50%; transform: translateX(-50%);
      width: 100%; max-width: 430px; z-index: 40;
      background: var(--surface); border-top: 1px solid var(--border);
      display: grid; grid-template-columns: repeat(4, 1fr);
      padding: 6px 6px calc(6px + env(safe-area-inset-bottom, 0px));
    }
    .nav-btn {
      border: 0; background: transparent; color: var(--muted);
      padding: 6px 4px; border-radius: 10px; cursor: pointer;
      display: flex; flex-direction: column; align-items: center; gap: 2px;
      font-size: 10.5px; font-weight: 700;
    }
    .nav-btn .nav-ico { font-size: 16px; line-height: 1.1; }
    .nav-btn.active { color: var(--primary); background: var(--primary-soft); }

    /* Install Modal */
    .modal-backdrop {
      position: fixed; inset: 0; background: rgba(15, 23, 42, 0.55);
      display: none; align-items: flex-end; justify-content: center; z-index: 80;
    }
    .modal-backdrop.open { display: flex; }
    .modal-sheet {
      width: 100%; max-width: 430px; background: var(--surface);
      border-radius: 20px 20px 0 0; padding: 20px 18px calc(22px + env(safe-area-inset-bottom, 0px));
      border-top: 1px solid var(--border);
    }
    .modal-sheet h3 { margin: 0 0 8px; font-size: 16px; font-weight: 800; }
    .modal-sheet ol { margin: 10px 0 14px; padding-left: 18px; font-size: 13px; color: var(--muted); display: grid; gap: 6px; }
    .modal-sheet strong { color: var(--text); }

    .toast {
      position: fixed; bottom: 82px; left: 50%; transform: translate(-50%, 8px);
      background: var(--text); color: var(--bg);
      padding: 9px 15px; border-radius: 999px; font-size: 12px; font-weight: 700;
      opacity: 0; transition: all 0.2s; pointer-events: none; z-index: 60; white-space: nowrap;
    }
    .toast.show { opacity: 1; transform: translate(-50%, 0); }

    /* One-line Conclusion Hero Card */
    .summary-hero {
      background: var(--surface);
      border: 1.5px solid var(--primary);
      border-radius: 15px;
      padding: 13px 14px;
      margin-bottom: 12px;
      box-shadow: var(--shadow);
    }
    .summary-hero-top {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      margin-bottom: 6px;
    }
    .summary-hero-tag {
      font-size: 11px; font-weight: 800; color: var(--primary);
      background: var(--primary-soft); padding: 3px 8px; border-radius: 999px;
    }
    .summary-hero-btn {
      border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
      border-radius: 8px; padding: 4px 8px; font-size: 11px; font-weight: 700; cursor: pointer;
    }
    .summary-hero-main {
      font-size: 13.5px; font-weight: 700; line-height: 1.5; color: var(--text);
    }
    .summary-hero-main strong { color: var(--primary); }
    .summary-hero-sub {
      font-size: 11.5px; color: var(--muted); margin-top: 5px; line-height: 1.45;
    }
  </style>
</head>
<body>
  <div class="app-shell">
    <header class="top-bar">
      <div class="brand">
        <div class="logo">HR</div>
        <div class="brand-text">
          <h1>HomeRadar</h1>
          <p id="subtitle">로딩 중...</p>
        </div>
      </div>
      <div class="top-actions">
        <span id="sourcePill" class="pill mock">Mock</span>
        <button id="refreshBtn" class="icon-btn" title="최신 화면 새로고침">↻</button>
        <button id="installBtn" class="icon-btn accent" title="홈 화면에 앱 설치">설치</button>
        <button id="wideBtn" class="icon-btn" title="PC 넓게 보기">PC</button>
        <button id="themeBtn" class="icon-btn" title="다크 모드">다크</button>
      </div>
    </header>

    <main>
      <div id="warnStrip" class="warn-strip" style="display:none;"></div>
      <section class="summary-hero" id="summaryHero"></section>
      <section class="kpi-grid" id="kpiGrid"></section>

      <div class="wide-two-col">
        <section id="panel-budget" class="tab-panel">
          <div class="card">
            <div class="sec-head">
              <h2>내 자금 · 대출 시뮬레이터</h2>
              <span id="budgetHint">🔒 내 기기 자동저장</span>
            </div>

            <div class="slider-block">
              <div class="slider-row">
                <label for="slMortgage">기존 주담대 잔액 (매도 상환)</label>
                <strong id="valMortgage">3.00억</strong>
              </div>
              <input id="slMortgage" type="range" min="0" max="10" step="0.5" value="3.0" />
            </div>

            <div class="slider-block">
              <div class="slider-row">
                <label for="slCash">추가 보유 현금 (예적금·주식)</label>
                <strong id="valCash">1.50억</strong>
              </div>
              <input id="slCash" type="range" min="0" max="8" step="0.25" value="1.5" />
            </div>

            <div class="slider-block">
              <div class="slider-row">
                <label for="slIncome">부부합산 연소득 (DSR 40%)</label>
                <strong id="valIncome">1.00억</strong>
              </div>
              <input id="slIncome" type="range" min="0.4" max="3.0" step="0.1" value="1.0" />
            </div>

            <div class="slider-block">
              <div class="slider-row">
                <label for="slRate">예상 주담대 금리 (30년)</label>
                <strong id="valRate">4.2%</strong>
              </div>
              <input id="slRate" type="range" min="3.0" max="6.0" step="0.1" value="4.2" />
            </div>

            <div class="slider-block">
              <div class="slider-row">
                <label for="slLtv">적용 LTV 한도</label>
                <strong id="valLtv">70%</strong>
              </div>
              <input id="slLtv" type="range" min="40" max="70" step="5" value="70" />
            </div>

            <div class="budget-summary" id="budgetSummary"></div>
            <div class="rate-grid" id="rateGrid"></div>

            <div class="btn-row">
              <button id="copyJsonBtn" class="primary-btn">자금 조건 JSON 복사</button>
              <button id="resetBudgetBtn" class="ghost-btn">초기화</button>
            </div>
            <div class="privacy-note">입력하신 금액은 서버로 전송되지 않고 이 기기 브라우저에만 저장됩니다.</div>
          </div>
        </section>

        <section id="panel-ladder" class="tab-panel active">
          <div class="quick-budget">
            <div class="quick-budget-top">
              <span style="color:var(--muted); font-weight:600;">추가 보유 현금 빠르게 조절</span>
              <strong id="quickCashLabel">1.50억 · 최대 18.64억</strong>
            </div>
            <input id="quickCashSlider" type="range" min="0" max="8" step="0.25" value="1.5" />
          </div>

          <div class="seg-toggle cols-3" style="margin-bottom:10px;">
            <button id="basisReal">실거래가</button>
            <button id="basisEst" class="active">타평형 추정</button>
            <button id="basisAsking">호가 반영</button>
          </div>

          <div class="base-asking-bar">
            <div style="display:flex; align-items:center; gap:6px; flex-wrap:wrap;">
              <strong style="font-size:12px;">내 집 호가</strong>
              <a id="baseNaverLink" class="naver-link" href="#" target="_blank" rel="noopener noreferrer">네이버 매물 ↗</a>
            </div>
            <div class="asking-input-wrap">
              <input id="baseAskingInput" class="asking-input" type="number" inputmode="decimal" step="0.1" min="1" max="100" placeholder="예: 15.0" />
              <span>억</span>
              <span id="baseAskingDiff" class="asking-diff" style="display:none;"></span>
            </div>
          </div>
          <div id="baseSiblingBox" style="margin-bottom:10px;"></div>

          <div class="sec-head" style="padding: 0 2px;">
            <h2>갈아타기 3단계 사다리</h2>
            <span id="ladderSub">내 집 13.98억 기준</span>
          </div>
          <div class="ladder-list" id="ladderList"></div>
        </section>
      </div>

      <section id="panel-trend" class="tab-panel">
        <div class="card">
          <div class="sec-head">
            <h2 id="chartTitle">최근 6개월 실거래가 추이</h2>
            <span id="chartUnit">단위: 억원</span>
          </div>
          <div class="seg-toggle">
            <button id="modePrice" class="active">매매가 추이 (억)</button>
            <button id="modeGap">내 집 대비 갭 (+억)</button>
          </div>
          <div class="legend-scroll" id="chartLegend"></div>
          <svg id="trendSvg" viewBox="0 0 360 225" style="width:100%; height:auto; display:block;"></svg>
          <div class="chart-readout" id="chartReadout">
            <span>그래프 점을 탭하면 월별 가격과 갭이 표시됩니다.</span>
          </div>
        </div>
      </section>

      <section id="panel-list" class="tab-panel">
        <div class="sec-head" style="padding: 0 2px;">
          <h2>단지별 핵심 지표 (탭하여 실거래 보기)</h2>
          <span id="propCount">6곳</span>
        </div>
        <div class="sort-bar" id="sortBar">
          <button class="sort-chip active" data-sort="order">사다리순</button>
          <button class="sort-chip" data-sort="median">중간값순</button>
          <button class="sort-chip" data-sort="pyeong">평당가순</button>
          <button class="sort-chip" data-sort="jeonse">전세가율순</button>
        </div>
        <div id="propCards"></div>

        <div class="sec-head" style="padding: 6px 2px 0;">
          <h2>최근 2주 특이 거래 (급매 · 신고가)</h2>
          <span id="notableCount">0건</span>
        </div>
        <div class="feed-list" id="notableFeed"></div>
      </section>
    </main>

    <nav class="bottom-nav" aria-label="하단 메뉴">
      <button class="nav-btn active" data-tab="ladder">
        <span class="nav-ico">🪜</span>
        <span>사다리</span>
      </button>
      <button class="nav-btn" data-tab="budget">
        <span class="nav-ico">💰</span>
        <span>자금 시뮬</span>
      </button>
      <button class="nav-btn" data-tab="trend">
        <span class="nav-ico">📈</span>
        <span>추이 차트</span>
      </button>
      <button class="nav-btn" data-tab="list">
        <span class="nav-ico">🏢</span>
        <span>단지 · 특이</span>
      </button>
    </nav>
  </div>

  <!-- PWA Install Guide Sheet -->
  <div id="installModal" class="modal-backdrop">
    <div class="modal-sheet">
      <h3>📱 스마트폰 홈 화면에 앱으로 추가</h3>
      <div style="font-size:12.5px; color:var(--muted);">
        앱스토어 설치 없이 바탕화면에 <strong>HomeRadar</strong> 아이콘이 생겨 전체 화면 앱처럼 실행됩니다.
      </div>
      <ol>
        <li><strong>아이폰 (Safari)</strong>: 하단 중앙 <strong>공유 버튼(□↑)</strong> → 아래로 내려 <strong>[홈 화면에 추가]</strong> → <strong>[추가]</strong></li>
        <li><strong>안드로이드 (Chrome)</strong>: 우측 상단 <strong>메뉴(⋮)</strong> → <strong>[앱 설치]</strong> 또는 <strong>[홈 화면에 추가]</strong></li>
      </ol>
      <button id="closeInstallModal" class="primary-btn" style="width:100%;">확인</button>
    </div>
  </div>

  <div id="toast" class="toast">저장되었습니다</div>

  <script>
    const PAYLOAD = __HOMERADAR_PAYLOAD__;
    const SUMMARY = PAYLOAD.summary;
    const RECENT_TRADES = PAYLOAD.recent_trades;
    const RECENT_SIBLING_TRADES = PAYLOAD.recent_sibling_trades || {};
    const COLORS = ["var(--c1)", "var(--c2)", "var(--c3)", "var(--c4)", "var(--c5)", "var(--c6)"];
    const STORAGE_KEY = "homeradar_budget_v1";
    const ASKING_KEY = "homeradar_asking_v1";
    const THEME_KEY = "homeradar_theme_v1";

    const baseProp = SUMMARY.base_property;
    const allProps = [baseProp, ...SUMMARY.watch_list].map((p, idx) => ({
      ...p,
      _order: idx,
      _color: COLORS[idx % COLORS.length],
    }));
    const watchProps = allProps.slice(1);
    const finInit = SUMMARY.financial_summary || {};
    const TX_COST_PCT = finInit.transaction_cost_pct ?? 3.5;
    const DSR_LIMIT_PCT = finInit.dsr_limit_pct ?? 40.0;
    const TERM_YEARS = finInit.loan_term_years ?? 30;
    const DEFAULTS = {
      mortgage: finInit.enabled ? +(finInit.existing_mortgage_10k / 10000).toFixed(1) : 3.0,
      cash: finInit.enabled ? +(finInit.available_cash_10k / 10000).toFixed(2) : 1.5,
      income: finInit.enabled ? +(finInit.annual_income_10k / 10000).toFixed(1) : 1.0,
      rate: finInit.enabled ? +finInit.expected_mortgage_rate_pct.toFixed(1) : 4.2,
      ltv: finInit.enabled ? Math.round(finInit.ltv_limit_pct) : 70,
    };

    let priceBasis = "real"; // "real" | "asking"
    let askingPrices = {};   // { [propId]: eokNumber }
    let chartMode = "price";
    let focusedPropId = null;
    let expandedPropId = null;
    let sortKey = "order";
    let deferredInstallPrompt = null;

    function buildNaverUrl(prop) {
      if (prop.naver_complex_no) {
        return `https://fin.land.naver.com/complexes/${encodeURIComponent(prop.naver_complex_no)}`;
      }
      const q = `${prop.umd_nm || ""} ${prop.name} 아파트 매물 실거래가`.trim();
      return `https://m.search.naver.com/search.naver?query=${encodeURIComponent(q)}`;
    }

    function loadAskingLocal() {
      try {
        const raw = localStorage.getItem(ASKING_KEY);
        return raw ? JSON.parse(raw) : {};
      } catch (_) {
        return {};
      }
    }

    function saveAskingLocal() {
      try {
        localStorage.setItem(ASKING_KEY, JSON.stringify(askingPrices));
      } catch (_) {}
    }

    function effectivePrice10k(prop) {
      const askEok = askingPrices[prop.id];
      const est = prop.sibling_signal && prop.sibling_signal.estimated_price_10k;
      if (priceBasis === "asking" && typeof askEok === "number" && askEok > 0) {
        return askEok * 10000;
      }
      if ((priceBasis === "estimate" || priceBasis === "asking") && typeof est === "number" && est > 0) {
        return est;
      }
      return prop.median_3m_price_10k || 0;
    }

    function setPriceBasis(nextBasis) {
      priceBasis = nextBasis;
      ["basisReal", "basisEst", "basisAsking"].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        const match =
          (id === "basisReal" && nextBasis === "real") ||
          (id === "basisEst" && nextBasis === "estimate") ||
          (id === "basisAsking" && nextBasis === "asking");
        el.classList.toggle("active", match);
      });
    }

    function renderSiblingBoxHtml(prop, compact = false) {
      const sig = prop.sibling_signal;
      if (!sig || !sig.newer_areas || sig.newer_areas.length === 0) return "";
      const isWarn = Boolean(sig.smaller_area_inversion || sig.is_stale);
      const daysTxt = sig.days_since_latest_trade != null
        ? `${prop.target_area_sqm}㎡ 마지막 거래 ${sig.days_since_latest_trade}일 전`
        : "타깃 평형 이후 타 평형 거래";
      const headerTxt = sig.smaller_area_inversion
        ? `⚠️ ${daysTxt} · 작은 평수 역전`
        : (sig.is_stale ? `📌 ${daysTxt} · 같은 단지 타 평형 참고` : `📌 이후 같은 단지 타 평형 거래`);
      const chips = sig.newer_areas.map(a => {
        const maxPart = a.max_newer_price_10k > a.latest_price_10k ? ` · 최고 ${fmtEokDec(a.max_newer_price_10k)}` : "";
        const grPart = a.growth_since_target_pct != null ? ` (${a.growth_since_target_pct >= 0 ? "+" : ""}${a.growth_since_target_pct.toFixed(1)}%)` : "";
        return `<span class="sibling-chip"><strong>${a.relation} ${a.area_sqm}㎡</strong> ${a.newer_count}건 · 최근 ${fmtEokDec(a.latest_price_10k)}${maxPart}${grPart}</span>`;
      }).join("");
      const estHtml = sig.estimated_price_10k
        ? `<div class="sibling-est">✨ ${prop.target_area_sqm}㎡ 추정 현재가: ${fmtEokDec(sig.estimated_price_10k)} <span style="font-weight:500; color:var(--muted);">(${sig.estimation_basis})</span></div>`
        : "";
      const invHtml = !compact && sig.inversion_note
        ? `<div style="color:var(--text); margin-bottom:4px;">${sig.inversion_note}</div>`
        : "";
      return `
        <div class="sibling-box ${isWarn ? "warn" : ""}">
          <div class="sibling-head"><span>${headerTxt}</span></div>
          ${invHtml}
          <div class="sibling-chips">${chips}</div>
          ${estHtml}
        </div>
      `;
    }

    function fmtEok(manwon, signed = false) {
      if (manwon == null || Number.isNaN(manwon)) return "-";
      const rounded = Math.round(manwon);
      const sign = rounded < 0 ? "-" : (signed && rounded > 0 ? "+" : "");
      const abs = Math.abs(rounded);
      const eok = Math.floor(abs / 10000);
      const man = abs % 10000;
      if (eok > 0 && man > 0) return `${sign}${eok}억 ${man.toLocaleString()}만`;
      if (eok > 0) return `${sign}${eok}억`;
      return `${sign}${man.toLocaleString()}만`;
    }

    function fmtEokDec(manwon, signed = false) {
      if (manwon == null || Number.isNaN(manwon)) return "-";
      const v = manwon / 10000;
      return signed ? `${v >= 0 ? "+" : ""}${v.toFixed(2)}억` : `${v.toFixed(2)}억`;
    }

    function calcDsrMaxLoan10k(annualIncome10k, dsrPct, ratePct, years) {
      const maxMonthly = (annualIncome10k * (dsrPct / 100)) / 12;
      const n = years * 12;
      const r = (ratePct / 100) / 12;
      if (r <= 0) return maxMonthly * n;
      return maxMonthly * ((1 - Math.pow(1 + r, -n)) / r);
    }

    function calcMonthlyPmt10k(principal10k, ratePct, years) {
      if (principal10k <= 0) return 0;
      const n = years * 12;
      const r = (ratePct / 100) / 12;
      if (r <= 0) return principal10k / n;
      return principal10k * ((r * Math.pow(1 + r, n)) / (Math.pow(1 + r, n) - 1));
    }

    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.classList.add("show");
      setTimeout(() => el.classList.remove("show"), 2000);
    }

    function applyBudgetInputs(vals) {
      document.getElementById("slMortgage").value = vals.mortgage;
      document.getElementById("slCash").value = vals.cash;
      document.getElementById("quickCashSlider").value = vals.cash;
      document.getElementById("slIncome").value = vals.income;
      document.getElementById("slRate").value = vals.rate;
      document.getElementById("slLtv").value = vals.ltv;
    }

    function saveBudgetLocal() {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify({
          mortgage: parseFloat(document.getElementById("slMortgage").value),
          cash: parseFloat(document.getElementById("slCash").value),
          income: parseFloat(document.getElementById("slIncome").value),
          rate: parseFloat(document.getElementById("slRate").value),
          ltv: parseFloat(document.getElementById("slLtv").value),
        }));
      } catch (_) {}
    }

    function loadBudgetLocal() {
      try {
        const raw = localStorage.getItem(STORAGE_KEY);
        if (!raw) return DEFAULTS;
        const parsed = JSON.parse(raw);
        return { ...DEFAULTS, ...parsed };
      } catch (_) {
        return DEFAULTS;
      }
    }

    function initApp() {
      const meta = SUMMARY.metadata;
      document.getElementById("subtitle").textContent =
        `${baseProp.name} ${baseProp.target_area_sqm}㎡ · ${meta.iso_week}`;
      const srcPill = document.getElementById("sourcePill");
      const isLive = meta.status === "live" || (meta.data_source === "molit_api" && meta.status !== "cached_fallback" && meta.status !== "fallback");
      if (!isLive) {
        srcPill.textContent = "Mock/시드";
        srcPill.className = "pill mock";
      } else {
        srcPill.textContent = "실거래";
        srcPill.className = "pill live";
      }
      const warns = [...(meta.warnings || []), ...(meta.diagnostics || [])];
      if (warns.length > 0) {
        const strip = document.getElementById("warnStrip");
        strip.style.display = "block";
        strip.textContent = `⚠️ ${warns[0]}`;
      }
      document.getElementById("ladderSub").textContent = `내 집 ${fmtEokDec(baseProp.median_3m_price_10k)} 기준`;
      document.getElementById("propCount").textContent = `${allProps.length}곳`;

      // Restore theme & budget from localStorage
      try {
        if (localStorage.getItem(THEME_KEY) === "dark") {
          document.documentElement.classList.add("dark");
          document.getElementById("themeBtn").textContent = "라이트";
        }
      } catch (_) {}
      applyBudgetInputs(loadBudgetLocal());
      askingPrices = loadAskingLocal();
      document.getElementById("baseNaverLink").href = buildNaverUrl(baseProp);
      if (askingPrices[baseProp.id] > 0) {
        document.getElementById("baseAskingInput").value = askingPrices[baseProp.id];
        setPriceBasis("asking");
      } else if (baseProp.sibling_signal && baseProp.sibling_signal.estimated_price_10k) {
        setPriceBasis("estimate");
      } else {
        setPriceBasis("real");
      }
      document.getElementById("baseSiblingBox").innerHTML = renderSiblingBoxHtml(baseProp, false);

      // Hide install button if already running as installed standalone PWA
      const isStandalone = window.matchMedia("(display-mode: standalone)").matches || window.navigator.standalone === true;
      if (isStandalone) {
        document.getElementById("installBtn").style.display = "none";
      }

      // Register Service Worker on HTTPS or localhost
      if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "127.0.0.1" || location.hostname === "localhost")) {
        navigator.serviceWorker.register("./sw.js").catch(() => {});
      }
    }

    function getSim() {
      const mortgage10k = parseFloat(document.getElementById("slMortgage").value) * 10000;
      const cash10k = parseFloat(document.getElementById("slCash").value) * 10000;
      const income10k = parseFloat(document.getElementById("slIncome").value) * 10000;
      const ratePct = parseFloat(document.getElementById("slRate").value);
      const ltvPct = parseFloat(document.getElementById("slLtv").value);
      const baseMedian = effectivePrice10k(baseProp);

      const homeEquity = Math.max(0, baseMedian - mortgage10k);
      const ownCapital = homeEquity + cash10k;
      const dsrMaxLoan = calcDsrMaxLoan10k(income10k, DSR_LIMIT_PCT, ratePct, TERM_YEARS);
      const txRate = TX_COST_PCT / 100;
      const ltvRate = ltvPct / 100;
      const vDsr = (ownCapital + dsrMaxLoan) / (1 + txRate);
      const vLtv = (1 + txRate - ltvRate) > 0 ? ownCapital / (1 + txRate - ltvRate) : Infinity;
      const maxPrice = Math.min(vDsr, vLtv);
      const binding = vDsr <= vLtv ? "DSR" : "LTV";
      return {
        mortgage10k, cash10k, income10k, ratePct, ltvPct,
        baseMedian, homeEquity, ownCapital, dsrMaxLoan, maxPrice, binding, txRate, ltvRate
      };
    }

    function renderAllBudgetViews() {
      const s = getSim();
      document.getElementById("valMortgage").textContent = fmtEokDec(s.mortgage10k);
      document.getElementById("valCash").textContent = fmtEokDec(s.cash10k);
      document.getElementById("valIncome").textContent = fmtEokDec(s.income10k);
      document.getElementById("valRate").textContent = `${s.ratePct.toFixed(1)}%`;
      document.getElementById("valLtv").textContent = `${s.ltvPct.toFixed(0)}%`;
      document.getElementById("quickCashLabel").textContent =
        `${fmtEokDec(s.cash10k)} · 최대 ${fmtEokDec(s.maxPrice)}`;

      document.getElementById("budgetSummary").innerHTML = `
        <div class="b-row"><span>내 집 순자산 (매도가-대출)</span><strong>${fmtEok(s.homeEquity)}</strong></div>
        <div class="b-row"><span>보유 자기자본 (순자산+현금)</span><strong>${fmtEok(s.ownCapital)}</strong></div>
        <div class="b-row"><span>DSR ${DSR_LIMIT_PCT}% 최대 주담대</span><strong>${fmtEok(s.dsrMaxLoan)}</strong></div>
        <div class="b-row accent"><span>최대 가용 매수가 (${s.binding})</span><span>${fmtEok(s.maxPrice)}</span></div>
      `;

      document.getElementById("rateGrid").innerHTML = [-0.5, 0, 0.5].map(delta => {
        const r = Math.max(1.0, s.ratePct + delta);
        const loan = calcDsrMaxLoan10k(s.income10k, DSR_LIMIT_PCT, r, TERM_YEARS);
        const vDsr = (s.ownCapital + loan) / (1 + s.txRate);
        const vLtv = (1 + s.txRate - s.ltvRate) > 0 ? s.ownCapital / (1 + s.txRate - s.ltvRate) : Infinity;
        const maxP = Math.min(vDsr, vLtv);
        const pmt1 = calcMonthlyPmt10k(10000, r, TERM_YEARS);
        return `
          <div class="rate-box">
            <span style="color:var(--muted);">${delta === 0 ? "기준" : `${delta > 0 ? "+" : ""}${delta.toFixed(1)}%p`} (${r.toFixed(1)}%)</span>
            <b>${fmtEokDec(maxP)}</b>
            <span style="color:var(--muted);">1억/월${Math.round(pmt1)}만</span>
          </div>
        `;
      }).join("");

      const baseAsk = askingPrices[baseProp.id];
      const baseReal = baseProp.median_3m_price_10k || 0;
      const baseDiffEl = document.getElementById("baseAskingDiff");
      if (typeof baseAsk === "number" && baseAsk > 0 && baseReal > 0) {
        const pct = ((baseAsk * 10000 - baseReal) / baseReal) * 100;
        baseDiffEl.style.display = "inline-block";
        baseDiffEl.textContent = `실거래 대비 ${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
      } else {
        baseDiffEl.style.display = "none";
      }
      const baseHasEst = Boolean(baseProp.sibling_signal && baseProp.sibling_signal.estimated_price_10k);
      const baseBasisLabel =
        priceBasis === "asking" && baseAsk > 0
          ? "호가"
          : (priceBasis === "estimate" || priceBasis === "asking") && baseHasEst
            ? "타평형 추정"
            : "실거래";
      document.getElementById("ladderSub").textContent =
        `내 집 ${fmtEokDec(s.baseMedian)} (${baseBasisLabel} 기준)`;

      const maxScale = Math.max(
        s.maxPrice * 1.05,
        ...watchProps.map(p => effectivePrice10k(p) * (1 + s.txRate) * 1.04),
        230000
      );

      let feasibleCnt = 0;
      let minGapProp = null;
      const feasibleList = [];
      const unreachableList = [];

      document.getElementById("ladderList").innerHTML = watchProps.map(p => {
        const realMed = p.median_3m_price_10k || 0;
        const askEok = askingPrices[p.id];
        const hasAsk = typeof askEok === "number" && askEok > 0;
        const med = effectivePrice10k(p);
        const usingAsk = priceBasis === "asking" && hasAsk;
        const rawGap = med - s.baseMedian;
        const txCost = med * s.txRate;
        const totalGap = rawGap + txCost;
        const reqLoan = Math.max(0, med + txCost - s.ownCapital);
        const maxLoanTarget = Math.min(med * s.ltvRate, s.dsrMaxLoan);
        const surplus = maxLoanTarget - reqLoan;
        const pmt = calcMonthlyPmt10k(reqLoan, s.ratePct, TERM_YEARS);

        if (!minGapProp || rawGap < minGapProp.rawGap) {
          minGapProp = { name: p.name, rawGap, totalGap };
        }

        let bCls = "need", bTxt = `부족 ${fmtEokDec(Math.abs(surplus))}`;
        if (surplus >= 0) {
          feasibleCnt++;
          bCls = "ok";
          bTxt = `진입 가능`;
          feasibleList.push({ p, med, rawGap, totalGap, pmt, surplus });
        } else {
          unreachableList.push({ p, med, rawGap, totalGap, pmt, deficit: Math.abs(surplus) });
          if (surplus >= -5000) {
            bCls = "close";
            bTxt = `소폭 부족`;
          }
        }

        const basePct = (s.baseMedian / maxScale) * 100;
        const gapPct = Math.max(0, rawGap / maxScale) * 100;
        const txPct = (txCost / maxScale) * 100;
        const markPct = Math.min(99, (s.maxPrice * (1 + s.txRate) / maxScale) * 100);
        const diffPct = hasAsk && realMed > 0 ? ((askEok * 10000 - realMed) / realMed) * 100 : null;
        const diffBadge = diffPct !== null
          ? `<span class="asking-diff">실거래 대비 ${diffPct >= 0 ? "+" : ""}${diffPct.toFixed(1)}%</span>`
          : "";

        return `
          <article class="ladder-card">
            <div class="ladder-head">
              <div>
                <div class="tier-chip">${p.tier}</div>
                <div class="apt-title">${p.name} <span class="apt-sub">${p.target_area_sqm}㎡</span></div>
                <div class="apt-sub">${usingAsk ? `입력 호가 ${fmtEok(med)} (실거래 ${fmtEokDec(realMed)})` : `3개월 실거래 중간값 ${fmtEok(realMed)}`}</div>
              </div>
              <span class="status-badge ${bCls}">${bTxt}</span>
            </div>
            <div class="bar-track">
              <div class="bar-seg" style="left:0; width:${basePct.toFixed(1)}%; background:var(--c1); opacity:0.45;"></div>
              <div class="bar-seg" style="left:${basePct.toFixed(1)}%; width:${gapPct.toFixed(1)}%; background:${surplus >= 0 ? 'var(--success)' : 'var(--muted)'}; opacity:0.8;"></div>
              <div class="bar-seg" style="left:${(basePct + gapPct).toFixed(1)}%; width:${txPct.toFixed(1)}%; background:var(--warning); opacity:0.8;"></div>
              <div class="bar-marker" style="left:${markPct.toFixed(1)}%;"></div>
            </div>
            <div class="ladder-nums">
              <div><span>단순 갭</span><strong>${fmtEokDec(rawGap, true)}</strong></div>
              <div><span>부대비 포함</span><strong>${fmtEokDec(totalGap, true)}</strong></div>
              <div><span>예상 월원리금</span><strong>월 ${Math.round(pmt).toLocaleString()}만</strong></div>
            </div>
            <div class="asking-row">
              <a class="naver-link" href="${buildNaverUrl(p)}" target="_blank" rel="noopener noreferrer">네이버 매물 ↗</a>
              <div class="asking-input-wrap">
                <span>최저 호가</span>
                <input class="asking-input watch-asking-input" data-pid="${p.id}" type="number" inputmode="decimal" step="0.1" min="1" max="100" placeholder="억 입력" value="${hasAsk ? askEok : ""}" />
                <span>억</span>
                ${diffBadge}
              </div>
            </div>
            <div class="study-note">💡 ${p.study_note || ""}</div>
            ${renderSiblingBoxHtml(p, true)}
          </article>
        `;
      }).join("");

      document.querySelectorAll(".watch-asking-input").forEach(inp => {
        inp.addEventListener("change", () => {
          const pid = inp.getAttribute("data-pid");
          const val = parseFloat(inp.value);
          if (Number.isFinite(val) && val > 0) {
            askingPrices[pid] = val;
            if (priceBasis !== "asking") {
              setPriceBasis("asking");
            }
            saveAskingLocal();
            renderAllBudgetViews();
            showToast("호가를 반영했습니다 (내 기기 저장)");
          } else {
            delete askingPrices[pid];
            saveAskingLocal();
            renderAllBudgetViews();
            showToast("호가를 삭제하고 실거래가로 복원했습니다");
          }
        });
      });

      // Render One-line Conclusion Hero Card
      const heroEl = document.getElementById("summaryHero");
      if (feasibleList.length > 0) {
        const best = feasibleList[feasibleList.length - 1];
        const nextUp = unreachableList.sort((a, b) => a.deficit - b.deficit)[0];
        const nextLine = nextUp
          ? `다음 단계 <strong>${nextUp.p.name}</strong>까지는 시드 <strong>${fmtEokDec(nextUp.deficit)}</strong>이 더 필요합니다.`
          : `관심 사다리 5곳 모두 현재 예산 사정권 안에 있습니다.`;
        heroEl.innerHTML = `
          <div class="summary-hero-top">
            <span class="summary-hero-tag">💡 오늘의 한 줄 결론</span>
            <button type="button" class="summary-hero-btn" id="heroBudgetBtn">💰 내 예산 맞추기</button>
          </div>
          <div class="summary-hero-main">
            현재 예산(최대 ${fmtEokDec(s.maxPrice)})으로 <strong>${best.p.name} (${best.p.target_area_sqm}㎡)</strong>까지 진입 가능합니다.
          </div>
          <div class="summary-hero-sub">
            내 집 대비 단순 갭 <strong>${fmtEokDec(best.rawGap, true)}</strong> (부대비 포함 ${fmtEokDec(best.totalGap, true)}) · 예상 월 원리금 <strong>약 ${Math.round(best.pmt).toLocaleString()}만 원</strong><br/>
            ${nextLine}
          </div>
        `;
      } else {
        const closest = unreachableList.sort((a, b) => a.deficit - b.deficit)[0];
        heroEl.innerHTML = `
          <div class="summary-hero-top">
            <span class="summary-hero-tag">💡 오늘의 한 줄 결론</span>
            <button type="button" class="summary-hero-btn" id="heroBudgetBtn">💰 내 예산 맞추기</button>
          </div>
          <div class="summary-hero-main">
            현재 예산(최대 ${fmtEokDec(s.maxPrice)}) 기준 아직 진입 가능한 단지가 없습니다.
          </div>
          <div class="summary-hero-sub">
            ${closest ? `가장 가까운 <strong>${closest.p.name}</strong>(단순 갭 ${fmtEokDec(closest.rawGap, true)})까지 시드 <strong>${fmtEokDec(closest.deficit)}</strong>이 더 필요하거나, 갭 축소를 기다려보세요.` : "자금 시뮬 탭에서 내 예산 조건을 먼저 맞춰보세요."}
          </div>
        `;
      }
      const heroBtn = document.getElementById("heroBudgetBtn");
      if (heroBtn) heroBtn.addEventListener("click", () => switchTab("budget"));

      const notables = SUMMARY.notable_trades || [];
      const bargainCnt = notables.filter(n => n.tags.includes("급매")).length;
      const highCnt = notables.filter(n => n.tags.includes("신고가")).length;

      document.getElementById("kpiGrid").innerHTML = `
        <div class="kpi-card">
          <div class="kpi-label">내 아파트 (${baseProp.target_area_sqm}㎡ · ${baseBasisLabel})</div>
          <div class="kpi-value">${fmtEokDec(s.baseMedian)}</div>
          <div class="kpi-sub">${baseBasisLabel !== "실거래" ? `공식 84㎡ ${fmtEokDec(baseRealMed)} · ` : ""}전세가율 ${baseProp.jeonse_ratio_pct ?? "-"}%</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">최소 1단계 갭</div>
          <div class="kpi-value" style="color:var(--primary);">${minGapProp ? fmtEokDec(minGapProp.rawGap, true) : "-"}</div>
          <div class="kpi-sub">${minGapProp ? minGapProp.name : "-"}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">시뮬 최대 예산</div>
          <div class="kpi-value" style="color:var(--success);">${fmtEokDec(s.maxPrice)}</div>
          <div class="kpi-sub">사정권 ${feasibleCnt}/${watchProps.length}곳 (${s.binding})</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">2주 특이 거래</div>
          <div class="kpi-value">${notables.length}건</div>
          <div class="kpi-sub">급매 ${bargainCnt} · 신고가 ${highCnt}</div>
        </div>
      `;
    }

    function renderChart() {
      const svg = document.getElementById("trendSvg");
      const readout = document.getElementById("chartReadout");
      const legend = document.getElementById("chartLegend");
      const isWide = document.body.classList.contains("wide-mode");

      const W = isWide ? 920 : 360;
      const H = isWide ? 280 : 225;
      svg.setAttribute("viewBox", `0 0 ${W} ${H}`);

      const months = [...new Set(allProps.flatMap(p => (p.monthly_trend || []).map(m => m.month)))].sort();
      const baseByMonth = Object.fromEntries((baseProp.monthly_trend || []).map(m => [m.month, m.median_price_10k / 10000]));
      const targetProps = chartMode === "price" ? allProps : watchProps;

      document.getElementById("chartTitle").textContent =
        chartMode === "price" ? "최근 6개월 실거래가 추이" : "내 집 대비 갭(Gap) 추이";
      document.getElementById("chartUnit").textContent =
        chartMode === "price" ? "월별 중간값 (억원)" : "내 집 대비 차액 (+억원)";

      const seriesList = targetProps.map(p => {
        const byM = Object.fromEntries((p.monthly_trend || []).map(m => [m.month, m.median_price_10k / 10000]));
        let last = Object.values(byM)[0] || 0;
        const values = months.map(m => {
          if (byM[m] != null) last = byM[m];
          return chartMode === "price" ? last : +(last - (baseByMonth[m] ?? (baseProp.median_3m_price_10k / 10000))).toFixed(2);
        });
        return { prop: p, values };
      });

      const flat = seriesList.flatMap(s => s.values);
      const yMin = Math.floor(Math.min(...flat) - 0.8);
      const yMax = Math.ceil(Math.max(...flat) + 0.8);
      const pad = { l: 40, r: 14, t: 14, b: 28 };
      const plotW = W - pad.l - pad.r;
      const plotH = H - pad.t - pad.b;
      const xAt = i => pad.l + (months.length > 1 ? (i / (months.length - 1)) * plotW : plotW / 2);
      const yAt = v => pad.t + plotH - ((v - yMin) / (yMax - yMin || 1)) * plotH;

      const step = (yMax - yMin) > 7 ? 2 : 1;
      let html = "";
      for (let y = yMin; y <= yMax; y += step) {
        const py = yAt(y);
        html += `<line x1="${pad.l}" y1="${py}" x2="${W - pad.r}" y2="${py}" stroke="var(--border)" stroke-dasharray="3,3" stroke-width="1"/>`;
        html += `<text x="${pad.l - 6}" y="${py + 4}" text-anchor="end" fill="var(--muted)" font-size="10.5">${chartMode === "gap" && y > 0 ? "+" : ""}${y}억</text>`;
      }
      months.forEach((m, i) => {
        html += `<text x="${xAt(i)}" y="${H - 6}" text-anchor="middle" fill="var(--muted)" font-size="10.5">${m.slice(2)}</text>`;
      });

      seriesList.forEach(({ prop, values }) => {
        const dimmed = focusedPropId && focusedPropId !== prop.id;
        const opacity = dimmed ? 0.18 : 1;
        const sw = focusedPropId === prop.id ? 3.2 : (prop.role === "base" ? 2.6 : 2.1);
        const pts = values.map((v, i) => `${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`).join(" ");
        html += `<polyline fill="none" stroke="${prop._color}" stroke-width="${sw}" opacity="${opacity}" ${prop.role === "base" ? 'stroke-dasharray="5,3"' : ''} points="${pts}"/>`;
        values.forEach((v, i) => {
          html += `<circle class="pt" data-pid="${prop.id}" data-mi="${i}" cx="${xAt(i).toFixed(1)}" cy="${yAt(v).toFixed(1)}" r="${isWide ? 4.5 : 5}" fill="${prop._color}" stroke="var(--surface)" stroke-width="1.5" opacity="${opacity}" style="cursor:pointer;"/>`;
        });
      });

      svg.innerHTML = html;

      svg.querySelectorAll(".pt").forEach(el => {
        const showPoint = () => {
          const pid = el.getAttribute("data-pid");
          const mi = parseInt(el.getAttribute("data-mi"), 10);
          const s = seriesList.find(x => x.prop.id === pid);
          if (!s) return;
          const v = s.values[mi];
          const month = months[mi];
          const bVal = baseByMonth[month];
          const extra = chartMode === "price" && s.prop.role !== "base" && bVal
            ? ` (갭 +${(v - bVal).toFixed(2)}억)` : "";
          readout.innerHTML = `
            <span><strong style="color:var(--text);">${s.prop.name}</strong> · ${month}</span>
            <strong style="color:${s.prop._color}; font-variant-numeric:tabular-nums;">${chartMode === "gap" ? "+" : ""}${v.toFixed(2)}억${extra}</strong>
          `;
        };
        el.addEventListener("click", showPoint);
        el.addEventListener("mouseenter", showPoint);
      });

      legend.innerHTML = targetProps.map(p => {
        const active = focusedPropId === p.id;
        return `
          <button class="legend-chip" data-id="${p.id}" style="opacity:${focusedPropId && !active ? 0.45 : 1}; border-color:${active ? p._color : 'var(--border)'};">
            <span class="dot" style="background:${p._color};"></span>
            <span>${p.name}</span>
          </button>
        `;
      }).join("");

      legend.querySelectorAll(".legend-chip").forEach(btn => {
        btn.addEventListener("click", () => {
          const id = btn.getAttribute("data-id");
          focusedPropId = focusedPropId === id ? null : id;
          renderChart();
        });
      });
    }

    function renderPropCards() {
      const sorted = [...allProps].sort((a, b) => {
        const getter = {
          order: x => x._order,
          median: x => -(x.median_3m_price_10k ?? 0),
          pyeong: x => -(x.price_per_pyeong_exclu_10k ?? 0),
          jeonse: x => -(x.jeonse_ratio_pct ?? 0),
        }[sortKey];
        return getter(a) - getter(b);
      });

      document.getElementById("propCards").innerHTML = sorted.map(p => {
        const lt = p.latest_trade;
        const isOpen = expandedPropId === p.id;
        const trades = (RECENT_TRADES[p.id] || []).slice(-5).reverse();
        const sibTrades = (RECENT_SIBLING_TRADES[p.id] || []).slice(-5).reverse();
        const drawer = isOpen ? `
          <div class="trade-drawer">
            <div style="font-size:11px; color:var(--muted);">💡 ${p.study_note || ""} (타깃 ${p.target_area_sqm}㎡ 최근 매매 ${p.trade_count_12m ?? trades.length}건)</div>
            ${trades.map(t => `
              <div class="trade-row">
                <strong>${fmtEok(t.price_krw_10k)}</strong>
                <span style="color:var(--muted);">${t.deal_date} · ${t.floor ?? "-"}층 · ${t.area_sqm}㎡</span>
              </div>
            `).join("")}
            ${sibTrades.length ? `
              <div style="font-size:11px; font-weight:700; color:var(--muted); margin-top:4px;">같은 단지 타 평형 최근 실거래</div>
              ${sibTrades.map(t => `
                <div class="trade-row">
                  <strong>${fmtEok(t.price_krw_10k)} <span style="font-weight:500; color:var(--primary);">(${t.area_sqm}㎡)</span></strong>
                  <span style="color:var(--muted);">${t.deal_date} · ${t.floor ?? "-"}층</span>
                </div>
              `).join("")}
            ` : ""}
          </div>
        ` : "";

        return `
          <div class="prop-card" data-pid="${p.id}">
            <div class="prop-card-top">
              <div>
                <span class="tier-chip" style="margin-right:4px;">${p.tier}</span>
                <strong style="font-size:14px;">${p.name}</strong>
                <span style="font-size:11.5px; color:var(--muted);"> ${p.target_area_sqm}㎡</span>
              </div>
              <div style="display:flex; align-items:center; gap:6px;">
                <a class="naver-link prop-naver-link" href="${buildNaverUrl(p)}" target="_blank" rel="noopener noreferrer" style="padding:3px 7px; font-size:10.5px;">네이버 ↗</a>
                <span style="font-size:12px; color:var(--muted);">${isOpen ? "▲" : "▼"}</span>
              </div>
            </div>
            <div class="prop-metrics">
              <div><span>3M 중간값</span><strong>${fmtEokDec(p.median_3m_price_10k)}</strong></div>
              <div><span>최근 실거래</span><strong>${lt ? fmtEokDec(lt.price_krw_10k) : "-"}</strong></div>
              <div><span>평당가</span><strong>${p.price_per_pyeong_exclu_10k ? `${p.price_per_pyeong_exclu_10k.toLocaleString()}만` : "-"}</strong></div>
              <div><span>전세가율</span><strong>${p.jeonse_ratio_pct != null ? `${p.jeonse_ratio_pct.toFixed(1)}%` : "-"}</strong></div>
            </div>
            ${renderSiblingBoxHtml(p, true)}
            ${drawer}
          </div>
        `;
      }).join("");

      document.querySelectorAll(".prop-naver-link").forEach(a => {
        a.addEventListener("click", e => e.stopPropagation());
      });

      document.querySelectorAll(".prop-card").forEach(card => {
        card.addEventListener("click", () => {
          const pid = card.getAttribute("data-pid");
          expandedPropId = expandedPropId === pid ? null : pid;
          renderPropCards();
        });
      });
    }

    function renderNotables() {
      const list = SUMMARY.notable_trades || [];
      document.getElementById("notableCount").textContent = `${list.length}건`;
      const el = document.getElementById("notableFeed");
      if (!list.length) {
        el.innerHTML = `<div class="feed-card" style="color:var(--muted);">최근 2주 특이 거래가 없습니다.</div>`;
        return;
      }
      el.innerHTML = list.map(n => {
        const tags = n.tags.map(t => {
          const cls = t === "급매" ? "bargain" : (t === "신고가" ? "high" : "strong");
          return `<span class="tag ${cls}">${t}</span>`;
        }).join("");
        const vs = n.vs_median_pct != null ? `${n.vs_median_pct >= 0 ? "+" : ""}${n.vs_median_pct.toFixed(1)}%` : "";
        return `
          <div class="feed-card">
            <div style="margin-bottom:4px;">${tags}<strong>${n.property_name}</strong> <span style="color:var(--muted); font-size:11px;">${n.tier || ""}</span></div>
            <div style="display:flex; justify-content:space-between; font-variant-numeric:tabular-nums;">
              <strong>${fmtEok(n.price_krw_10k)}</strong>
              <span style="color:var(--muted); font-size:11px;">${n.deal_date} · ${n.floor ?? "-"}층 (${vs})</span>
            </div>
          </div>
        `;
      }).join("");
    }

    function switchTab(tab) {
      document.querySelectorAll(".tab-panel").forEach(p => {
        p.classList.toggle("active", p.id === `panel-${tab}`);
      });
      document.querySelectorAll(".nav-btn").forEach(b => {
        b.classList.toggle("active", b.getAttribute("data-tab") === tab);
      });
      if (tab === "trend") renderChart();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }

    // Event bindings
    document.querySelectorAll(".nav-btn").forEach(btn => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });

    ["slMortgage", "slCash", "slIncome", "slRate", "slLtv"].forEach(id => {
      document.getElementById(id).addEventListener("input", () => {
        if (id === "slCash") {
          document.getElementById("quickCashSlider").value = document.getElementById("slCash").value;
        }
        saveBudgetLocal();
        renderAllBudgetViews();
      });
    });

    document.getElementById("quickCashSlider").addEventListener("input", e => {
      document.getElementById("slCash").value = e.target.value;
      saveBudgetLocal();
      renderAllBudgetViews();
    });

    document.getElementById("resetBudgetBtn").addEventListener("click", () => {
      try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
      applyBudgetInputs(DEFAULTS);
      renderAllBudgetViews();
      showToast("기본값으로 초기화했습니다");
    });

    document.getElementById("basisReal").addEventListener("click", () => {
      setPriceBasis("real");
      renderAllBudgetViews();
    });
    document.getElementById("basisEst").addEventListener("click", () => {
      setPriceBasis("estimate");
      renderAllBudgetViews();
    });
    document.getElementById("basisAsking").addEventListener("click", () => {
      setPriceBasis("asking");
      renderAllBudgetViews();
    });
    document.getElementById("baseAskingInput").addEventListener("change", e => {
      const val = parseFloat(e.target.value);
      if (Number.isFinite(val) && val > 0) {
        askingPrices[baseProp.id] = val;
        if (priceBasis !== "asking") {
          setPriceBasis("asking");
        }
        saveAskingLocal();
        renderAllBudgetViews();
        showToast("내 집 호가를 반영했습니다");
      } else {
        delete askingPrices[baseProp.id];
        saveAskingLocal();
        renderAllBudgetViews();
        showToast("내 집 호가를 복원했습니다");
      }
    });

    document.getElementById("modePrice").addEventListener("click", () => {
      chartMode = "price";
      document.getElementById("modePrice").classList.add("active");
      document.getElementById("modeGap").classList.remove("active");
      focusedPropId = null;
      renderChart();
    });
    document.getElementById("modeGap").addEventListener("click", () => {
      chartMode = "gap";
      document.getElementById("modeGap").classList.add("active");
      document.getElementById("modePrice").classList.remove("active");
      focusedPropId = null;
      renderChart();
    });

    document.querySelectorAll(".sort-chip").forEach(btn => {
      btn.addEventListener("click", () => {
        sortKey = btn.getAttribute("data-sort");
        document.querySelectorAll(".sort-chip").forEach(b => b.classList.toggle("active", b === btn));
        renderPropCards();
      });
    });

    document.getElementById("themeBtn").addEventListener("click", () => {
      const dark = document.documentElement.classList.toggle("dark");
      document.getElementById("themeBtn").textContent = dark ? "라이트" : "다크";
      try { localStorage.setItem(THEME_KEY, dark ? "dark" : "light"); } catch (_) {}
    });

    document.getElementById("refreshBtn").addEventListener("click", async () => {
      showToast("최신 데이터 확인 중...");
      try {
        if ("caches" in window) {
          const keys = await caches.keys();
          await Promise.all(keys.map(k => caches.delete(k)));
        }
        if ("serviceWorker" in navigator) {
          const regs = await navigator.serviceWorker.getRegistrations();
          await Promise.all(regs.map(r => r.update()));
        }
      } catch (_) {}
      location.reload();
    });

    document.getElementById("wideBtn").addEventListener("click", () => {
      const wide = document.body.classList.toggle("wide-mode");
      document.getElementById("wideBtn").textContent = wide ? "모바일" : "PC";
      renderChart();
    });

    window.addEventListener("beforeinstallprompt", e => {
      e.preventDefault();
      deferredInstallPrompt = e;
    });

    document.getElementById("installBtn").addEventListener("click", async () => {
      if (deferredInstallPrompt) {
        deferredInstallPrompt.prompt();
        await deferredInstallPrompt.userChoice;
        deferredInstallPrompt = null;
      } else {
        document.getElementById("installModal").classList.add("open");
      }
    });
    document.getElementById("closeInstallModal").addEventListener("click", () => {
      document.getElementById("installModal").classList.remove("open");
    });
    document.getElementById("installModal").addEventListener("click", e => {
      if (e.target.id === "installModal") e.target.classList.remove("open");
    });

    document.getElementById("copyJsonBtn").addEventListener("click", () => {
      const s = getSim();
      const snippet = JSON.stringify({
        enabled: true,
        available_cash_krw_10k: Math.round(s.cash10k),
        existing_mortgage_krw_10k: Math.round(s.mortgage10k),
        annual_income_krw_10k: Math.round(s.income10k),
        expected_mortgage_rate_pct: Number(s.ratePct.toFixed(1)),
        loan_term_years: TERM_YEARS,
        ltv_limit_pct: Number(s.ltvPct.toFixed(1)),
        dsr_limit_pct: DSR_LIMIT_PCT,
        transaction_cost_pct: TX_COST_PCT
      }, null, 2);
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(snippet).then(() => showToast("자금 조건 JSON 복사 완료!"));
      } else {
        showToast("클립보드 권한이 없어 수동 복사가 필요합니다.");
      }
    });

    initApp();
    renderAllBudgetViews();
    renderChart();
    renderPropCards();
    renderNotables();
  </script>
</body>
</html>
"""


def build_dashboard(
    summary_path: Path = WEEKLY_SUMMARY_PATH,
    trades_path: Path = LATEST_TRADES_PATH,
    output_path: Path = DASHBOARD_PATH,
) -> Path:
    summary: Dict[str, Any] = load_json(summary_path)
    recent_trades: Dict[str, Any] = {}
    recent_sibling_trades: Dict[str, Any] = {}
    if trades_path.exists():
        trades_data = load_json(trades_path)
        for pid, entry in trades_data.get("properties", {}).items():
            recent_trades[pid] = entry.get("trades", [])[-10:]
            recent_sibling_trades[pid] = entry.get("sibling_trades", [])[-10:]

    payload = {
        "summary": summary,
        "recent_trades": recent_trades,
        "recent_sibling_trades": recent_sibling_trades,
    }
    serialized = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>")
    html = HTML_TEMPLATE.replace("__HOMERADAR_PAYLOAD__", serialized)

    out_dir = output_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")

    # Write PWA bundle assets alongside index.html (and mirror to docs/ for GitHub Pages)
    targets = [out_dir]
    if out_dir == DASHBOARD_DIR:
        targets.append(ROOT_DIR / "docs")

    icon_192 = _generate_app_icon_png(192)
    icon_512 = _generate_app_icon_png(512)
    manifest_text = json.dumps(MANIFEST_JSON, ensure_ascii=False, indent=2)

    for target_dir in targets:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "index.html").write_text(html, encoding="utf-8")
        (target_dir / "manifest.webmanifest").write_text(manifest_text, encoding="utf-8")
        (target_dir / "sw.js").write_text(SERVICE_WORKER_JS, encoding="utf-8")
        (target_dir / "icon.svg").write_text(ICON_SVG, encoding="utf-8")
        (target_dir / "icon-192.png").write_bytes(icon_192)
        (target_dir / "icon-512.png").write_bytes(icon_512)
        (target_dir / ".nojekyll").write_text("", encoding="utf-8")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="HomeRadar: 모바일 우선 PWA 웹 대시보드(dashboard/) 생성기"
    )
    parser.add_argument("--summary", type=Path, default=WEEKLY_SUMMARY_PATH)
    parser.add_argument("--trades", type=Path, default=LATEST_TRADES_PATH)
    parser.add_argument("--output", type=Path, default=DASHBOARD_PATH)
    args = parser.parse_args()

    out = build_dashboard(args.summary, args.trades, args.output)
    print(f"[완료] 모바일 PWA 대시보드 패키지 생성 -> {out.parent}")
    print("  - index.html, manifest.webmanifest, sw.js, icon.svg, icon-192.png, icon-512.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
