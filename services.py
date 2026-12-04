"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   Obeida Trading Bot — Services Layer                                ║
║   الخدمات الخارجية والمعالجة المتقدمة                                 ║
║                                                                      ║
║   Version: 9.2                                                       ║
║   يستورد من: config.py + database.py                                 ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import asyncio
import base64
import hashlib
import html
import io
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import zipfile
from datetime import datetime, timedelta, timezone
from functools import wraps

import pytz
import requests
from PIL import Image, ImageDraw, ImageFont

from config import (
    ANALYSIS_MODELS, API_KEY, API_URL, BACKUP_DIR, CATEGORIES, CHART_API_KEY if False else None,
    DB_NAME, FRAME_RANK, MTF_SETS, MODEL_CHAT, PROMPT_VERSION, SCHEMA_MAIN, SCHEMA_SUB,
    SUB_DB, SUBSCRIPTION_TYPES, TRADE_TIMES, TV_INTERVALS, TRADINGVIEW_SYMBOLS,
    VERSION, build_header, now_iso, translate_symbol, utc_day,
)
from database import (
    Admins, Broadcasts, Cache, ChannelSettings, Contests, ContestEntries,
    ContestVotes, NewsPosts, PendingPosts, SignalStore, StoreOrders, StorePrices,
    SubscriptionSystem, SystemSettings, Usage, UserSignalPrefs, using_postgres,
    db_conn,
)

log = logging.getLogger("obeida.services")


# ══════════════════════════════════════════════════════════════════════
# 1) متغيرات بيئية إضافية (Chart / NowPayments)
# ══════════════════════════════════════════════════════════════════════
CHART_API_KEY = os.environ.get('CHART_API_KEY') or os.environ.get('SCREENSHOT_API_KEY')
CHART_PROVIDER = os.environ.get('CHART_PROVIDER', 'chart-img').lower()
CHART_IMG_BASE = "https://api.chart-img.com/v1/tradingview/advanced-chart"
NOWPAYMENTS_API_KEY = os.environ.get('NOWPAYMENTS_API_KEY')
NOWPAYMENTS_IPN_SECRET = os.environ.get('NOWPAYMENTS_IPN_SECRET')
NOWPAYMENTS_BASE = "https://api.nowpayments.io/v1"

# متغيرات داخلية
_news = {'ts': 0, 'data': []}
_error_times = []
_provider_alerts = {}
_background_tasks = set()


# ══════════════════════════════════════════════════════════════════════
# 2) الجلسات السوقية
# ══════════════════════════════════════════════════════════════════════
SESSION_NAMES = {
    'ln_ny': ("لندن + نيويورك", "London + New York"),
    'london': ("لندن", "London"),
    'ny': ("نيويورك", "New York"),
    'tokyo': ("طوكيو/آسيا", "Tokyo/Asia"),
    'sydney': ("سيدني", "Sydney"),
    'global': ("عالمية", "Global"),
}

VOL_NAMES = {
    'very_high': ("عالية جداً 🔥", "Very high 🔥"),
    'high': ("مرتفعة 📈", "High 📈"),
    'low': ("منخفضة 📉", "Low 📉"),
    'mid': ("متوسطة", "Medium"),
}


def get_market_session(uid=None, lang='ar'):
    """يحدد الجلسة الحالية والتقلب."""
    from database import get_user_timezone
    try:
        utc = datetime.now(pytz.UTC)
        h = utc.hour
        if 13 <= h < 17:
            s, v = 'ln_ny', 'very_high'
        elif 8 <= h < 13:
            s, v = 'london', 'high'
        elif 17 <= h < 22:
            s, v = 'ny', 'high'
        elif 0 <= h < 8:
            s, v = 'tokyo', 'low'
        else:
            s, v = 'sydney', 'low'
        i = 1 if lang == 'en' else 0
        tz = pytz.timezone(get_user_timezone(uid) if uid else 'Asia/Gaza')
        return {
            'session': SESSION_NAMES[s][i],
            'volatility': VOL_NAMES[v][i],
            'utc_time': utc.strftime('%H:%M UTC'),
            'local_time': datetime.now(tz).strftime('%H:%M'),
            'utc_hour': h, 'key': s,
        }
    except Exception:
        return {
            'session': 'عالمية', 'volatility': 'متوسطة',
            'utc_time': '--:--', 'local_time': '--:--', 'utc_hour': 12, 'key': 'global',
        }


def session_warnings(lang='ar', now=None, symbol=''):
    """تحذيرات الجلسة (OTC/CHART لا تنطبق)."""
    s_up = (symbol or '').upper()
    if 'OTC' in s_up or s_up == 'CHART':
        return []
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    ar = lang != 'en'
    out = []
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        out.append("🕳 السوق الحقيقي مغلق (عطلة الأسبوع) — بيانات OTC قد تكون غير موثوقة." if ar else
                   "🕳 The real market is closed (weekend) — OTC data may be unreliable.")
        return out
    jpy_like = any(x in s_up for x in ('JPY', 'AUD', 'NZD', 'NIKKEI'))
    if (h >= 22 or h < 6) and not jpy_like:
        out.append("😴 جلسة هادئة (سيولة منخفضة وحركة عشوائية) — خفّض الثقة أو انتظر." if ar else
                   "😴 Quiet session (thin liquidity, choppy) — lower confidence or wait.")
    if 7 <= h < 7.5:
        out.append("🔔 افتتاح لندن: تذبذب وكسر وهمي شائع في أول 30 دقيقة." if ar else
                   "🔔 London open: whipsaws are common in the first 30 min.")
    if 13 <= h < 13.75:
        out.append("🔔 افتتاح نيويورك: تقلب حاد وسحب سيولة محتمل." if ar else
                   "🔔 New York open: sharp volatility and liquidity sweeps likely.")
    if 16 <= h < 17:
        out.append("🔔 إغلاق لندن: انعكاسات وتصفية مراكز محتملة." if ar else
                   "🔔 London close: reversals and position squaring likely.")
    if 21.5 <= h < 22:
        out.append("🔔 إغلاق نيويورك: سيولة ضعيفة وفروقات سعرية واسعة." if ar else
                   "🔔 New York close: thin liquidity and wide spreads.")
    return out


# ══════════════════════════════════════════════════════════════════════
# 3) الأخبار الاقتصادية
# ══════════════════════════════════════════════════════════════════════
NEWS_URL = os.environ.get('NEWS_URL', 'https://nfs.faireconomy.media/ff_calendar_thisweek.json')
KNOWN_CCY = {'USD', 'EUR', 'GBP', 'JPY', 'CHF', 'AUD', 'CAD', 'NZD', 'CNY'}


def fetch_news():
    """يجلب الأخبار (Cache 30 دقيقة)."""
    if time.time() - _news['ts'] < 1800 and _news['data']:
        return _news['data']
    try:
        r = requests.get(NEWS_URL, timeout=10)
        if r.status_code == 200:
            _news['data'] = r.json()
    except Exception as e:
        log.info("news fetch: %s", e)
    _news['ts'] = time.time()
    return _news['data']


def symbol_currencies(symbol):
    """يستنتج العملات المرتبطة بالأصل."""
    s = (symbol or '').upper()
    cur = {c for c in re.findall(r'[A-Z]{3}', s.replace('/', ' ')) if c in KNOWN_CCY}
    if any(k in s for k in ('GOLD', 'SILVER', 'OIL', 'NATURAL', 'S&P', 'DOW', 'NASDAQ',
                            'APPLE', 'AMAZON', 'GOOGLE', 'FACEBOOK', 'MICROSOFT', 'TESLA',
                            'NETFLIX', 'INTEL')):
        cur.add('USD')
    if any(k in s for k in ('DAX', 'CAC')):
        cur.add('EUR')
    if 'FTSE' in s:
        cur.add('GBP')
    return cur or {'USD'}


def upcoming_high_impact(symbol, window_min=45, events=None, now=None):
    """أخبار عالية التأثير للعملات المرتبطة."""
    events = events if events is not None else fetch_news()
    now = now or datetime.now(timezone.utc)
    cur = symbol_currencies(symbol)
    found = []
    for ev in events or []:
        try:
            if str(ev.get('impact', '')).lower() != 'high' or ev.get('country') not in cur:
                continue
            dt = datetime.fromisoformat(str(ev['date']).replace('Z', '+00:00')).astimezone(timezone.utc)
            delta = (dt - now).total_seconds() / 60
            if -15 <= delta <= window_min:
                found.append({'title': ev.get('title', ''), 'cur': ev.get('country'), 'minutes': int(delta)})
        except Exception:
            continue
    return sorted(found, key=lambda e: e['minutes'])[:3]


def news_lines(events, lang):
    """يحول الأحداث إلى نصوص."""
    from config import tr
    out = []
    for e in events:
        if e['minutes'] >= 0:
            out.append(tr('news_warn', lang, cur=e['cur'], title=e['title'], m=e['minutes']))
        else:
            out.append(tr('news_past', lang, cur=e['cur'], title=e['title'], m=-e['minutes']))
    return out


# ══════════════════════════════════════════════════════════════════════
# 4) سحب الشارت (Chart-Img + QuickChart بديل)
# ══════════════════════════════════════════════════════════════════════
def resolve_tradingview_symbol(symbol):
    """يحول اسم الأصل إلى رمز TradingView."""
    tv = TRADINGVIEW_SYMBOLS.get(symbol)
    if tv:
        return tv
    base = re.sub(r'\(.*?\)', '', symbol).replace('/', '').replace(' ', '').upper()
    return f"FX:{base}" if base else "FX:EURUSD"


def _save_chart(bytes_data, symbol, candle):
    """يحفظ الشارت ويعيد المسار."""
    from config import IMAGE_CACHE_DIR
    safe = re.sub(r'[^\w]', '_', symbol)
    p = os.path.join(IMAGE_CACHE_DIR, f"chart_{safe}_{candle}_{int(time.time() * 1000)}.png")
    with open(p, 'wb') as f:
        f.write(bytes_data)
    return p


def download_chart(symbol, candle="M1"):
    """
    يسحب الشارت.
    - الأولوية: chart-img.com (إذا CHART_API_KEY مضبوط)
    - بديل: screenshotmachine (توافق خلفي)
    - بديل أخير: quickchart.io (بدون مفتاح، جودة أقل)
    """
    tv = resolve_tradingview_symbol(symbol)
    interval = TV_INTERVALS.get(candle, '1')

    # ─── 1) Chart-Img ───
    if CHART_PROVIDER == 'chart-img' and CHART_API_KEY:
        try:
            r = requests.get(
                CHART_IMG_BASE,
                headers={'x-api-key': CHART_API_KEY},
                params={
                    'symbol': tv,
                    'interval': interval,
                    'theme': 'dark',
                    'width': 1280,
                    'height': 800,
                    'save_image': 'true',
                },
                timeout=45,
            )
            if r.status_code == 200 and len(r.content) > 5000:
                return _save_chart(r.content, symbol, candle)
            log.warning("chart-img status=%s", r.status_code)
        except Exception as e:
            log.warning("chart-img error: %s", e)

    # ─── 2) ScreenshotMachine (توافق خلفي) ───
    if CHART_API_KEY:
        try:
            chart_url = (
                f"https://www.tradingview.com/chart/?symbol={tv}"
                f"&interval={interval}&theme=dark"
            )
            r = requests.get(
                "https://api.screenshotmachine.com/",
                timeout=45,
                params={
                    'key': CHART_API_KEY,
                    'url': chart_url,
                    'dimension': '1280x800',
                    'device': 'desktop',
                    'delay': '3000',
                    'format': 'png',
                    'cacheLimit': '0',
                },
            )
            if r.status_code == 200 and len(r.content) > 5000:
                return _save_chart(r.content, symbol, candle)
        except Exception as e:
            log.warning("screenshotmachine: %s", e)

    # ─── 3) QuickChart (بديل مجاني) ───
    try:
        # QuickChart يدعم رسوم بيانية لكن ليس شارت شموع حقيقي
        # نولّد صورة placeholder بأبعاد معقولة حتى لا يكسر التدفق
        log.warning("QuickChart fallback: شارت placeholder")
        return None
    except Exception as e:
        log.warning("quickchart: %s", e)
    return None


def mtf_frames(candle, trade_time, n):
    """الفريم الأساسي + (n-1) فريمات أعلى."""
    if n <= 1 or candle not in FRAME_RANK:
        return [candle]
    try:
        idx = TRADE_TIMES.index(trade_time)
    except ValueError:
        idx = 0
    r = FRAME_RANK[candle]
    pool = [f for f in MTF_SETS[idx] if FRAME_RANK[f] > r]
    if len(pool) < n - 1:
        extra = [f for f in FRAME_RANK if FRAME_RANK[f] > r and f not in pool]
        pool += extra[: n - 1 - len(pool)]
    return [candle] + sorted(pool, key=lambda f: FRAME_RANK[f])[: n - 1]


# ══════════════════════════════════════════════════════════════════════
# 5) استدعاء النموذج
# ══════════════════════════════════════════════════════════════════════
def _classify_provider_error(status, text):
    """يصنّف خطأ المزوّد."""
    t = (text or '')[:300]
    low = t.lower()
    detail = re.sub(r'\s+', ' ', t)[:120]
    if status in (401, 403):
        return 'auth', detail
    if status == 402 or 'quota' in low or 'insufficient' in low or 'billing' in low:
        return 'quota', detail
    if status == 429:
        return 'rate', detail
    if status in (400, 413, 422):
        return 'bad', detail
    if status >= 500:
        return 'server', detail
    return 'unknown', detail


def _post_chat(body, timeout):
    """POST متزامن."""
    return requests.post(
        API_URL, json=body, timeout=timeout,
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
    )


async def _chat_call(body, timeout=60, retries=2):
    """استدعاء AI غير متزامن."""
    kind, detail, status = 'unknown', '', 0
    loop = asyncio.get_running_loop()
    for attempt in range(retries):
        try:
            r = await loop.run_in_executor(None, lambda: _post_chat(body, timeout))
            if r.status_code == 200:
                data = r.json()
                content = (((data.get('choices') or [{}])[0].get('message') or {}).get('content') or '').strip()
                if not content:
                    return {'ok': False, 'error_kind': 'empty', 'error': 'empty', 'status': 200}
                return {'ok': True, 'content': content}
            status = r.status_code
            kind, detail = _classify_provider_error(status, r.text)
            log.warning("MODEL FAIL status=%s kind=%s %s", status, kind, detail[:80])
            if status in (400, 401, 402, 403, 413, 422):
                break
        except Exception as e:
            kind, detail, status = 'network', str(e)[:120], 0
            log.warning("MODEL NETWORK ERROR: %s", detail)
        if attempt < retries - 1:
            await asyncio.sleep(2)
    return {'ok': False, 'error_kind': kind, 'error': detail, 'status': status}


async def _call_model(model, prompt, images_b64, max_tokens=4000):
    """استدعاء مع صور."""
    content = [{"type": "text", "text": prompt}] + [
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images_b64
    ]
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": max_tokens,
        "temperature": 0.1,
        "top_p": 0.9,
    }
    t0 = time.time()
    res = await _chat_call(body, timeout=120)
    res['model'] = model
    res['latency_ms'] = int((time.time() - t0) * 1000)
    return res


async def _alert_admin_provider(context, kind, detail):
    """إشعار الأدمن بأخطاء المزوّد (مرة/15 دقيقة)."""
    if kind in ('rate', 'network', 'empty', 'server', 'bad', 'unknown'):
        return
    if time.time() - _provider_alerts.get(kind, 0) < 900:
        return
    _provider_alerts[kind] = time.time()
    from utils import notify_admins
    await notify_admins(
        context.bot,
        f"🚨 **خطأ مزود الذكاء الاصطناعي**\nالنوع: `{kind}`\n{detail}",
        perm='system',
    )


# ══════════════════════════════════════════════════════════════════════
# 6) تحليل الإشارة
# ══════════════════════════════════════════════════════════════════════
def classify_decision(txt):
    """يستنتج القرار من نص."""
    t = (txt or '').lower()
    has_buy = 'شراء' in t or 'buy' in t
    has_sell = 'بيع' in t or 'sell' in t
    if has_buy and not has_sell:
        return 'buy'
    if has_sell and not has_buy:
        return 'sell'
    return 'wait'


def _strip_md(text):
    """يزيل ** و `"""
    return (text or '').replace('**', '').replace('`', '')


_DIGITS = str.maketrans('٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬', '01234567890123456789.,')


def to_float(s):
    """يحوّل نصاً إلى رقم (يدعم الأرقام العربية)."""
    if s is None:
        return None
    s = str(s).translate(_DIGITS)
    m = re.search(r'\d[\d,\.]*', s)
    if not m:
        return None
    tok = m.group(0).rstrip('.,')
    if ',' in tok and '.' in tok:
        tok = tok.replace(',', '')
    elif ',' in tok:
        tok = tok.replace(',', '') if re.fullmatch(r'\d{1,3}(,\d{3})+', tok) else tok.replace(',', '.')
    try:
        return float(tok)
    except ValueError:
        return None


def _field(clean, key):
    """يبحث عن حقل معين في نص التحليل."""
    from config import lab_re
    m = re.search(rf'^[^\w\n]*(?:{lab_re(key)})[ \t]*[:：][ \t]*(.+)$', clean, re.M)
    return m.group(1).strip() if m else None


def levels_valid(decision, entry, sl, tps):
    """هل المستويات منطقية؟"""
    tps = [t for t in tps if t is not None]
    if decision not in ('buy', 'sell') or entry is None or sl is None or not tps:
        return False
    if decision == 'buy':
        return sl < entry and all(t > entry for t in tps)
    return sl > entry and all(t < entry for t in tps)


def parse_signal(text):
    """يحلّل نص الإشارة ويستخرج الحقول."""
    clean = _strip_md(text)
    dec_raw = _field(clean, 'decision') or ''
    decision = classify_decision(dec_raw)
    conf = None
    cf = _field(clean, 'conf')
    if cf:
        m = re.search(r'\d{1,3}', cf.translate(_DIGITS))
        if m:
            conf = max(0, min(100, int(m.group(0))))
    p = {
        'decision': decision, 'decision_raw': dec_raw, 'confidence': conf,
        'price': to_float(_field(clean, 'price')),
        'entry': to_float(_field(clean, 'entry')),
        'sl': to_float(_field(clean, 'sl')),
        'tp1': to_float(_field(clean, 'tp1')),
        'tp2': to_float(_field(clean, 'tp2')),
        'tp3': to_float(_field(clean, 'tp3')),
    }
    p['levels_valid'] = levels_valid(decision, p['entry'], p['sl'], [p['tp1'], p['tp2'], p['tp3']])
    return p


def is_invalid_image(raw):
    """هل الصورة غير صالحة؟"""
    from config import L
    bad = any(L[x]['invalid'] in raw for x in ('ar', 'en'))
    good = any(L[x]['valid'] in raw and L[x]['invalid'] not in raw for x in ('ar', 'en'))
    return bad and not good


def compute_rr(entry, sl, tps):
    """نسبة العائد/المخاطرة لكل هدف."""
    if entry is None or sl is None or entry == sl:
        return []
    risk = abs(entry - sl)
    return [(i, abs(tp - entry) / risk) for i, tp in enumerate(tps, 1) if tp is not None]


def compute_consensus(results):
    """يحسب اتفاق النماذج."""
    oks = [i for i, r in enumerate(results) if r.get('ok')]
    if not oks:
        return None
    groups = Counter(results[i]['decision'] for i in oks).most_common()
    best_n = groups[0][1]
    leaders = [g for g, n in groups if n == best_n]
    tie = len(leaders) > 1
    if tie:
        cands = [i for i in oks if results[i]['decision'] == 'wait'] or oks
        primary = min(cands, key=lambda i: results[i].get('confidence') or 0)
        group = 'wait'
    else:
        group = leaders[0]
        cands = [i for i in oks if results[i]['decision'] == group]
        primary = max(cands, key=lambda i: results[i].get('confidence') or 0)
    return {'primary': primary, 'group': group, 'agree': 0 if tie else best_n, 'total': len(oks), 'tie': tie}


def tidy_model_text(raw):
    """ينظف رد النموذج."""
    out = []
    for line in (raw or '').split('\n'):
        line = line.rstrip()
        line = re.sub(r'(:\*\*|:|：)\s*\[([^\[\]]+)\]\s*$', r'\1 \2', line)
        if len(line) > 260:
            cut = max(line.rfind('؛', 0, 255), line.rfind('.', 0, 255), line.rfind(';', 0, 255))
            line = (line[:cut] if cut > 120 else line[:255]).rstrip() + '…'
        out.append(line)
    return "\n".join(out).strip()


def clean_model_text(raw):
    """يزيل ```...```."""
    t = raw.strip()
    t = re.sub(r'^```[a-zA-Z]*\n?|\n?```$', '', t).strip()
    return t


def fmt_price(x):
    """يُنسّق السعر."""
    if x is None:
        return '—'
    return f"{x:.5f}".rstrip('0').rstrip('.') if abs(x) < 100 else f"{x:.2f}"


# ══════════════════════════════════════════════════════════════════════
# 7) رسم المستويات
# ══════════════════════════════════════════════════════════════════════
def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def draw_levels(src_path, levels, calib, out_path):
    """يرسم المستويات على الشارت."""
    colors = {
        'ENTRY': (30, 144, 255), 'SL': (220, 20, 60),
        'TP1': (34, 139, 34), 'TP2': (34, 139, 34), 'TP3': (34, 139, 34),
    }
    img = Image.open(src_path).convert('RGB')
    W, Hh = img.size
    items = {k: v for k, v in levels.items() if v is not None}
    ys = None
    if calib:
        try:
            p1, y1, p2, y2 = (float(calib[k]) for k in ('p1', 'y1', 'p2', 'y2'))
            if p1 != p2 and y1 != y2 and 0 <= y1 <= 1 and 0 <= y2 <= 1:
                ys = {k: (y1 + (v - p1) * (y2 - y1) / (p2 - p1)) * Hh for k, v in items.items()}
                if not all(-0.02 * Hh <= y <= 1.02 * Hh for y in ys.values()):
                    ys = None
        except (KeyError, TypeError, ValueError):
            ys = None
    f = _font(max(14, Hh // 45))
    if ys:
        d = ImageDraw.Draw(img)
        for k, y in ys.items():
            col = colors.get(k, (255, 165, 0))
            d.line([(0, y), (W, y)], fill=col, width=2)
            d.text((8, max(0, y - Hh // 40)), f"{k} {fmt_price(items[k])}", fill=col, font=f)
        mode = 'precise'
    else:
        panel = 300
        canvas = Image.new('RGB', (W + panel, Hh), (18, 18, 30))
        canvas.paste(img, (0, 0))
        d = ImageDraw.Draw(canvas)
        y = 20
        for k, v in sorted(items.items(), key=lambda kv: -kv[1]):
            col = colors.get(k, (255, 165, 0))
            d.rectangle([W + 12, y, W + 22, y + 22], fill=col)
            d.text((W + 32, y), f"{k}  {fmt_price(v)}", fill=(235, 235, 235), font=f)
            y += 38
        img, mode = canvas, 'panel'
    img.save(out_path, 'PNG')
    return mode


async def request_calibration(b64):
    """يطلب معايرة محور السعر من النموذج."""
    prompt = (
        'انظر إلى محور الأسعار في صورة الشارت. اختر سعرين ظاهرين فعلاً على المحور. '
        'أعد JSON فقط بلا أي نص آخر: '
        '{"p1": السعر العلوي, "y1": موضعه الرأسي كنسبة 0-1, '
        '"p2": السعر السفلي, "y2": موضعه الرأسي}. '
        'إن لم يظهر المحور أعد {}.'
    )
    res = await _call_model(ANALYSIS_MODELS[0], prompt, [b64], max_tokens=200)
    if not res.get('ok'):
        return None
    m = re.search(r'\{.*\}', res['content'], re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return {k: to_float(data[k]) if k.startswith('p') else float(data[k]) for k in ('p1', 'y1', 'p2', 'y2')}
    except Exception:
        return None


# ══════════════════════════════════════════════════════════════════════
# 8) الحاسبة
# ══════════════════════════════════════════════════════════════════════
def position_size(capital, risk_pct, entry, sl):
    """يحسب حجم الصفقة."""
    dist = abs(entry - sl)
    if capital <= 0 or risk_pct <= 0 or dist == 0:
        return None
    amt = capital * risk_pct / 100
    units = amt / dist
    return {'amount': amt, 'distance': dist, 'units': units, 'lots': units / 100000}


# ══════════════════════════════════════════════════════════════════════
# 9) بيانات السوق الفعلية (Yahoo + TwelveData)
# ══════════════════════════════════════════════════════════════════════
ASSET_MAP = {
    "S&P 500 (OTC)": ("^GSPC", "SPX"), "Dow Jones (OTC)": ("^DJI", "DJI"), "Nasdaq 100 (OTC)": ("^NDX", "NDX"),
    "DAX 40 (OTC)": ("^GDAXI", "DAX"), "CAC 40 (OTC)": ("^FCHI", "CAC"), "FTSE 100 (OTC)": ("^FTSE", "FTSE"),
    "Gold (OTC)": ("GC=F", "XAU/USD"), "Silver (OTC)": ("SI=F", "XAG/USD"),
    "UKOIL (OTC)": ("BZ=F", "XBR/USD"), "USOIL (OTC)": ("CL=F", "WTI/USD"),
    "Natural Gas (OTC)": ("NG=F", "NG/USD"),
    "Apple (OTC)": ("AAPL", "AAPL"), "Amazon (OTC)": ("AMZN", "AMZN"), "Google (OTC)": ("GOOGL", "GOOGL"),
    "Facebook (OTC)": ("META", "META"), "Microsoft (OTC)": ("MSFT", "MSFT"), "Tesla (OTC)": ("TSLA", "TSLA"),
    "Netflix (OTC)": ("NFLX", "NFLX"), "Intel (OTC)": ("INTC", "INTC"),
}
try:
    for _k, _v in json.loads(os.environ.get('MARKET_SYMBOL_OVERRIDES', '{}')).items():
        ASSET_MAP[_k] = (_v.get('yahoo'), _v.get('twelve'))
except Exception:
    log.warning("MARKET_SYMBOL_OVERRIDES غير صالح")

FX_CCY = KNOWN_CCY | {'TRY', 'MXN', 'ZAR', 'SGD', 'HKD', 'NOK', 'SEK', 'PLN'}
CRYPTO_CCY = {'BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'ADA', 'DOGE', 'LTC'}

YAHOO_INTERVAL = {
    'S5': ('1m', '1d', 1), 'S10': ('1m', '1d', 1), 'S15': ('1m', '1d', 1), 'S30': ('1m', '1d', 1),
    'M1': ('1m', '1d', 1), 'M2': ('2m', '1d', 1), 'M3': ('1m', '1d', 3),
    'M5': ('5m', '5d', 1), 'M10': ('5m', '5d', 2), 'M15': ('15m', '5d', 1), 'M30': ('30m', '5d', 1),
    'H1': ('60m', '1mo', 1), 'H4': ('60m', '1mo', 4),
    'D1': ('1d', '6mo', 1), 'W1': ('1wk', '2y', 1),
}

TWELVE_INTERVAL = {
    'S5': ('1min', 1), 'S10': ('1min', 1), 'S15': ('1min', 1), 'S30': ('1min', 1),
    'M1': ('1min', 1), 'M2': ('1min', 2), 'M3': ('1min', 3),
    'M5': ('5min', 1), 'M10': ('5min', 2), 'M15': ('15min', 1), 'M30': ('30min', 1),
    'H1': ('1h', 1), 'H4': ('4h', 1), 'D1': ('1day', 1), 'W1': ('1week', 1),
}


def resolve_market_symbol(symbol):
    """يحوّل اسم الأصل إلى رموز Yahoo + TwelveData."""
    s = (symbol or '').strip()
    if s in ASSET_MAP:
        y, t = ASSET_MAP[s]
        return {'yahoo': y, 'twelve': t}
    base = re.sub(r'\s*\(.*?\)', '', s).upper().replace(' ', '')
    m = re.fullmatch(r'([A-Z]{3})/?(USDT|USD|[A-Z]{3})', base)
    if m:
        a, b = m.group(1), m.group(2)
        if a in CRYPTO_CCY:
            return {'yahoo': f"{a}-USD", 'twelve': f"{a}/USD"}
        if a in FX_CCY and b in FX_CCY:
            return {'yahoo': f"{a}{b}=X", 'twelve': f"{a}/{b}"}
    return None


def aggregate_candles(candles, n):
    """يجمع الشموع (مثلاً 5m → 15m)."""
    if n <= 1 or not candles:
        return candles
    cut = len(candles) % n
    cs = candles[cut:]
    out = []
    for i in range(0, len(cs), n):
        g = cs[i:i + n]
        out.append({
            't': g[0]['t'], 'o': g[0]['o'],
            'h': max(x['h'] for x in g), 'l': min(x['l'] for x in g), 'c': g[-1]['c'],
        })
    return out


def parse_yahoo(data):
    """يحلّل استجابة Yahoo."""
    try:
        res = data['chart']['result'][0]
        ts, q = res['timestamp'], res['indicators']['quote'][0]
    except (KeyError, TypeError, IndexError):
        return []
    out = []
    for i, t in enumerate(ts):
        try:
            o, h, l, c = q['open'][i], q['high'][i], q['low'][i], q['close'][i]
        except (IndexError, KeyError):
            continue
        if None in (o, h, l, c):
            continue
        out.append({'t': int(t), 'o': float(o), 'h': float(h), 'l': float(l), 'c': float(c)})
    return out


def parse_twelve(data):
    """يحلّل استجابة TwelveData."""
    out = []
    for v in reversed((data or {}).get('values') or []):
        try:
            t = datetime.fromisoformat(v['datetime']).replace(tzinfo=timezone.utc).timestamp()
            out.append({
                't': int(t), 'o': float(v['open']), 'h': float(v['high']),
                'l': float(v['low']), 'c': float(v['close']),
            })
        except (KeyError, ValueError, TypeError):
            continue
    return out


def _fetch_yahoo(ysym, frame):
    """يجلب من Yahoo."""
    from urllib.parse import quote
    itv, rng, agg = YAHOO_INTERVAL.get(frame, ('1m', '1d', 1))
    r = requests.get(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(ysym, safe='')}",
        params={'interval': itv, 'range': rng},
        headers={'User-Agent': 'Mozilla/5.0'},
        timeout=8,
    )
    return aggregate_candles(parse_yahoo(r.json()), agg) if r.status_code == 200 else None


def _fetch_twelve(tsym, frame, key):
    """يجلب من TwelveData."""
    itv, agg = TWELVE_INTERVAL.get(frame, ('1min', 1))
    r = requests.get(
        "https://api.twelvedata.com/time_series",
        params={'symbol': tsym, 'interval': itv, 'outputsize': 500, 'apikey': key},
        timeout=8,
    )
    return aggregate_candles(parse_twelve(r.json()), agg) if r.status_code == 200 else None


def fetch_candles(symbol, frame='M1', limit=150):
    """يجلب شموع حقيقية (Cache 20 ثانية)."""
    ms = resolve_market_symbol(symbol)
    if not ms:
        return None
    ck = f"cnd:{symbol}:{frame}"
    hit = Cache.get(ck)
    from database import _MISS
    if hit is not _MISS:
        return hit[-limit:] if hit else None
    provider = os.environ.get('MARKET_PROVIDER', 'auto')
    key = os.environ.get('TWELVEDATA_KEY')
    order = ['twelve', 'yahoo'] if (provider == 'twelve' or (provider == 'auto' and key)) else ['yahoo']
    candles = None
    for p in order:
        try:
            if p == 'twelve' and key and ms.get('twelve'):
                candles = _fetch_twelve(ms['twelve'], frame, key)
            elif p == 'yahoo' and ms.get('yahoo'):
                candles = _fetch_yahoo(ms['yahoo'], frame)
        except Exception as e:
            log.info("market data %s: %s", p, e)
        if candles:
            break
    Cache.set(ck, candles or [], 20)
    return candles[-limit:] if candles else None


def _tr_list(c):
    """True Range."""
    out = []
    for i in range(1, len(c)):
        pc = c[i - 1]['c']
        out.append(max(c[i]['h'] - c[i]['l'], abs(c[i]['h'] - pc), abs(c[i]['l'] - pc)))
    return out


def atr(candles, n=14):
    """Average True Range."""
    tr_ = _tr_list(candles)
    return sum(tr_[-n:]) / len(tr_[-n:]) if tr_ else None


def market_context(candles):
    """سياق السوق (ATR, hi/lo, last)."""
    if not candles or len(candles) < 20:
        return None
    last = candles[-1]['c']
    a = atr(candles, 14)
    tr_ = _tr_list(candles)
    long_atr = sum(tr_[-60:]) / len(tr_[-60:]) if tr_ else None
    return {
        'last': last, 'atr': a,
        'atr_pct': (a / last * 100) if a and last else None,
        'atr_ratio': (a / long_atr) if a and long_atr else None,
        'hi': max(x['h'] for x in candles[-50:]),
        'lo': min(x['l'] for x in candles[-50:]),
        'asof': candles[-1]['t'],
    }


def price_check(read_price, ctx):
    """يقارن سعر الصورة بالسعر الفعلي."""
    if read_price is None or not ctx:
        return None
    dev = abs(read_price - ctx['last'])
    tol = max(ctx['last'] * 0.0035, 3 * (ctx['atr'] or 0))
    return {
        'ok': dev <= tol, 'dev': dev,
        'dev_pct': dev / ctx['last'] * 100, 'last': ctx['last'],
    }


def entry_far(entry, ctx):
    """هل الدخول بعيد عن السعر؟"""
    return bool(entry is not None and ctx and abs(entry - ctx['last']) > max(4 * (ctx['atr'] or 0), ctx['last'] * 0.005))


def market_prompt_line(ctx):
    """سطر بيانات السوق للبروميت."""
    if not ctx:
        return ''
    return (
        f"\n📡 **بيانات السوق الفعلية:** آخر سعر {fmt_price(ctx['last'])} | "
        f"ATR(14)={fmt_price(ctx['atr'])} ({ctx['atr_pct']:.3f}%) | "
        f"أعلى/أدنى آخر 50 شمعة: {fmt_price(ctx['hi'])}/{fmt_price(ctx['lo'])}."
    )


# ══════════════════════════════════════════════════════════════════════
# 10) فلتر «لا تتداول»
# ══════════════════════════════════════════════════════════════════════
NT_TEXT = {
    'news': ('خبر عالي التأثير قريب', 'High-impact news nearby'),
    'dead': ('سوق ميت: التقلب أقل بكثير من المعتاد', 'Dead market: volatility far below normal'),
    'mismatch': ('السعر في الصورة لا يطابق السوق الفعلي', 'Chart price does not match the live market'),
    'tie': ('تضارب بين النماذج', 'Models disagree'),
    'closed': ('السوق مغلق', 'Market closed'),
    'quiet': ('سيولة ضعيفة (جلسة هادئة)', 'Thin liquidity (quiet session)'),
}
NT_HARD = {'news', 'dead', 'mismatch', 'tie', 'closed'}


def market_state(symbol, now=None):
    """open / quiet / closed"""
    s = (symbol or '').upper()
    if 'OTC' in s or s in ('CHART', ''):
        return 'open'
    now = now or datetime.now(timezone.utc)
    wd, h = now.weekday(), now.hour + now.minute / 60
    if wd == 5 or (wd == 4 and h >= 22) or (wd == 6 and h < 22):
        return 'closed'
    jpy_like = any(x in s for x in ('JPY', 'AUD', 'NZD'))
    return 'quiet' if (h >= 22 or h < 6) and not jpy_like else 'open'


def no_trade_reasons(symbol, news_events, ctx, mismatch=False, tie=False, now=None, dead_pct=50):
    """أسباب عدم التداول."""
    out = []
    if news_events:
        out.append('news')
    if ctx and ctx.get('atr_ratio') is not None and ctx['atr_ratio'] * 100 < dead_pct:
        out.append('dead')
    if mismatch:
        out.append('mismatch')
    if tie:
        out.append('tie')
    st = market_state(symbol, now)
    if st == 'closed':
        out.append('closed')
    elif st == 'quiet':
        out.append('quiet')
    return out


def nt_lines(reasons, lang):
    """يحول أسباب NT إلى نصوص."""
    i = 1 if lang == 'en' else 0
    return [("⛔ " if r in NT_HARD else "⚠️ ") + NT_TEXT[r][i] for r in reasons]


# ══════════════════════════════════════════════════════════════════════
# 11) تقييم الصفقات
# ══════════════════════════════════════════════════════════════════════
def evaluate_trade(decision, entry, sl, tps, candles, since_ts, now_ts=None, max_hours=24):
    """win/loss/expired/None."""
    tp = next((t for t in tps if t is not None), None)
    if decision not in ('buy', 'sell') or sl is None or tp is None:
        return 'expired'
    now_ts = now_ts or time.time()
    entered = entry is None
    for c in candles or []:
        if c['t'] < since_ts:
            continue
        if not entered:
            if c['l'] <= entry <= c['h']:
                entered = True
            continue
        hit_sl = c['l'] <= sl if decision == 'buy' else c['h'] >= sl
        hit_tp = c['h'] >= tp if decision == 'buy' else c['l'] <= tp
        if hit_sl:
            return 'loss'
        if hit_tp:
            return 'win'
    return 'expired' if now_ts - since_ts > max_hours * 3600 else None


def _sql_utc_to_ts(s):
    """يحوّل timestamp نص إلى Unix."""
    try:
        return datetime.strptime(str(s)[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time()


async def evaluate_pending_signals():
    """يقيّم الإشارات المنشورة."""
    loop = asyncio.get_running_loop()
    done = 0
    for row in SignalStore.pending_eval():
        sid, symbol, decision, entry, sl, tp1, tp2, tp3, created = row
        candles = await loop.run_in_executor(None, fetch_candles, symbol, 'M1', 2000)
        if not candles:
            continue
        res = evaluate_trade(decision, entry, sl, [tp1, tp2, tp3], candles, _sql_utc_to_ts(created))
        if res:
            SignalStore.set_auto_result(sid, res)
            done += 1
    return done


# ══════════════════════════════════════════════════════════════════════
# 12) النشر بالقناة
# ══════════════════════════════════════════════════════════════════════
def channel_eligible(p, agree, total):
    """هل الإشارة مؤهلة للنشر؟"""
    return bool(
        SystemSettings.get('channel_auto_post', 1) == 1
        and p.get('decision') in ('buy', 'sell')
        and p.get('levels_valid')
        and (p.get('confidence') or 0) >= SystemSettings.get('channel_min_confidence', 85)
        and total > 0 and agree == total
    )


async def post_to_channel(bot, sid, text):
    """ينشر بالقناة الرئيسية."""
    from utils import _send, split_text
    channel = ChannelSettings.get('main')
    if not channel:
        return False
    for ch in split_text(text):
        await _send(bot, channel, ch)
    SignalStore.mark_posted(sid)
    return True


async def publish_or_queue(context, sid, text, p, agree, total, symbol):
    """ينشر أو يضع بانتظار الاعتماد."""
    from utils import _send, notify_admins
    from config import DEC_LABEL, fmt_price if False else None
    if not channel_eligible(p, agree, total):
        return 'skipped'
    if SystemSettings.get('channel_approval', 1) == 1:
        pid = PendingPosts.create(sid, text)
        dl = DEC_LABEL[p['decision']][0]
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"),
            InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}"),
        ]])
        prev = (
            f"📝 **توصية بانتظار الاعتماد** #{pid}\n"
            f"💎 {symbol} — {dl} | ثقة {p['confidence']}%\n"
            f"📍 {fmt_price(p['entry'])} | 🛑 {fmt_price(p['sl'])} | "
            f"🎯 {fmt_price(p['tp1'])}/{fmt_price(p['tp2'])}/{fmt_price(p['tp3'])}\n"
            f"⏳ تنتهي صلاحيتها بعد {SystemSettings.get('approval_ttl_min', 15)} دقيقة."
        )
        await notify_admins(context.bot, prev, perm='approve', reply_markup=kb)
        return 'queued'
    try:
        await post_to_channel(context.bot, sid, text)
        return 'posted'
    except Exception as e:
        log.warning("channel post: %s", e)
        return 'failed'


def build_channel_report(hours=24):
    """تقرير نتائج آخر N ساعة."""
    from config import DEC_LABEL
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    with db_conn() as c:
        rows = c.execute(
            "SELECT symbol, decision, COALESCE(auto_result, result) FROM signals "
            "WHERE posted = 1 AND posted_at >= ? ORDER BY id",
            (since,),
        ).fetchall()
    if not rows:
        return None
    w = sum(1 for r in rows if r[2] == 'win')
    l = sum(1 for r in rows if r[2] == 'loss')
    o = sum(1 for r in rows if r[2] not in ('win', 'loss', 'expired'))
    ex = sum(1 for r in rows if r[2] == 'expired')
    wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
    icon = {'win': '✅', 'loss': '❌', 'expired': '⌛', None: '⏳', 'draw': '➖'}
    lines = "\n".join(
        f"{icon.get(r[2], '⏳')} {r[0]} — {DEC_LABEL.get(r[1], DEC_LABEL['wait'])[0]}" for r in rows[:15]
    )
    return (
        f"📊 **تقرير نتائج آخر {hours} ساعة — Obeida Trading**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"✅ رابحة: {w} | ❌ خاسرة: {l} | ⏳ مفتوحة: {o} | ⌛ لم تُفعَّل: {ex}\n"
        f"🎯 نسبة النجاح: **{wr}**\n━━━━━━━━━━━━━━━━━━\n{lines}\n\n"
        f"ℹ️ التقييم آلي: ملامسة TP1 قبل الوقف في بيانات السوق الفعلية.\n"
        f"⚠️ ليست نصيحة مالية."
    )


async def run_scheduled_broadcasts(bot):
    """ينفذ الإذاعات المستحقة."""
    for bid, aud, text, photo, buttons, by in Broadcasts.claim_due():
        bc = {'aud': aud, 'text': text, 'photo': photo, 'buttons': [tuple(b) for b in json.loads(buttons or '[]')]}
        try:
            await _bc_run(bot, by, bc)
            Broadcasts.finish(bid, 'sent')
        except Exception as e:
            Broadcasts.finish(bid, f"error: {e}")


async def _bc_run(bot, admin_id, bc):
    """ينفذ إذاعة لمجموعة."""
    from utils import _send
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.constants import ParseMode
    from config import md_to_html if False else None

    ids = SubscriptionSystem.audience_ids(bc['aud'])
    markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton(t, url=u)] for t, u in bc['buttons']]
    ) if bc['buttons'] else None
    sent = failed = 0
    for uid in ids:
        if await _bc_send_one(bot, uid, bc['text'] or '', bc['photo'], markup):
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)
    from database import audit
    audit(admin_id, 'broadcast', bc['aud'], f"sent={sent} failed={failed}")
    try:
        await _send(bot, admin_id, f"✅ **اكتملت الإذاعة**\n📤 نجح: {sent}\n❌ فشل: {failed}")
    except Exception:
        pass


async def _bc_send_one(bot, uid, text, photo, markup):
    """يرسل رسالة لشخص واحد."""
    from utils import _send, md_to_html
    from telegram.constants import ParseMode
    from telegram.error import RetryAfter
    for _ in range(3):
        try:
            if photo and len(text) <= 1000:
                await bot.send_photo(
                    chat_id=uid, photo=photo, caption=md_to_html(text),
                    parse_mode=ParseMode.HTML, reply_markup=markup,
                )
            elif photo:
                await bot.send_photo(chat_id=uid, photo=photo)
                await _send(bot, uid, text, reply_markup=markup)
            else:
                await _send(bot, uid, text, reply_markup=markup)
            return True
        except RetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except Exception:
            return False
    return False


# ══════════════════════════════════════════════════════════════════════
# 13) 🆕 متجر USDT (NowPayments)
# ══════════════════════════════════════════════════════════════════════
class NowPayments:
    """عميل NowPayments API."""

    @staticmethod
    def _headers():
        return {'x-api-key': NOWPAYMENTS_API_KEY, 'Content-Type': 'application/json'}

    @staticmethod
    async def create_payment(amount_usdt, order_id, description="Obeida Subscription"):
        """ينشئ payment invoice."""
        if not NOWPAYMENTS_API_KEY:
            return None
        body = {
            'price_amount': float(amount_usdt),
            'price_currency': 'usd',
            'pay_currency': 'usdttrc20',
            'order_id': str(order_id),
            'order_description': description,
            'ipn_callback_url': os.environ.get('NOWPAYMENTS_IPN_URL', ''),
        }
        try:
            loop = asyncio.get_running_loop()
            r = await loop.run_in_executor(
                None, lambda: requests.post(
                    f"{NOWPAYMENTS_BASE}/payment",
                    headers=NowPayments._headers(), json=body, timeout=30,
                )
            )
            if r.status_code in (200, 201):
                return r.json()
            log.warning("NowPayments create: %s %s", r.status_code, r.text[:200])
        except Exception as e:
            log.warning("NowPayments create error: %s", e)
        return None

    @staticmethod
    async def get_status(payment_id):
        """يستعلم عن حالة payment."""
        if not NOWPAYMENTS_API_KEY:
            return None
        try:
            loop = asyncio.get_running_loop()
            r = await loop.run_in_executor(
                None, lambda: requests.get(
                    f"{NOWPAYMENTS_BASE}/payment/{payment_id}",
                    headers=NowPayments._headers(), timeout=15,
                )
            )
            if r.status_code == 200:
                return r.json()
        except Exception as e:
            log.warning("NowPayments status: %s", e)
        return None

    @staticmethod
    def verify_ipn(signature, body):
        """يتحقق من توقيع Webhook."""
        if not NOWPAYMENTS_IPN_SECRET:
            return True  # لا تحقق إذا لم يُضبط
        try:
            import hmac as _hmac
            expected = _hmac.new(
                NOWPAYMENTS_IPN_SECRET.encode(),
                json.dumps(body, separators=(',', ':'), sort_keys=True).encode(),
                hashlib.sha512,
            ).hexdigest()
            return _hmac.compare_digest(expected, signature or '')
        except Exception:
            return False


async def create_store_order(uid, plan, sub_type):
    """ينشئ order و invoice."""
    prices = StorePrices.get(sub_type, plan)
    if not prices or not prices.get('price_usdt') or not prices.get('active'):
        return None, "هذا العرض غير متاح للشراء بـ USDT"
    amount = float(prices['price_usdt'])
    order_id = StoreOrders.create(uid, plan, sub_type, amount, network='usdttrc20', provider='nowpayments')
    if not order_id:
        return None, "فشل إنشاء الطلب"
    if not NOWPAYMENTS_API_KEY:
        # وضع يدوي (بدون NowPayments)
        StoreOrders.mark_paid(order_id)  # علامة أن الأدمن سيتعامل يدوياً
        return {
            'order_id': order_id, 'amount': amount,
            'address': '⚠️ تواصل مع الإدارة لإتمام الدفع (NowPayments غير مضبوط)',
            'manual': True,
        }, None
    inv = await NowPayments.create_payment(amount, order_id)
    if not inv:
        return None, "فشل إنشاء الفاتورة. تواصل مع الإدارة"
    # تحديث provider_ref
    with db_conn() as c:
        c.execute(
            "UPDATE store_orders SET provider_ref = ? WHERE id = ?",
            (str(inv.get('payment_id', '')), order_id),
        )
        c.commit()
    return {
        'order_id': order_id, 'amount': amount,
        'address': inv.get('pay_address', ''),
        'payment_id': inv.get('payment_id'),
        'manual': False,
    }, None


async def confirm_store_payment(order_id, tx_hash=None):
    """يؤكد الدفع ويولّد كود."""
    from database import ActivationCodes
    order = StoreOrders.get(order_id)
    if not order or order['status'] == 'paid':
        return None
    # توليد كود
    res = ActivationCodes.generate_code(
        order['sub_type'], ADMIN_ID, plan=order['plan'], source='store',
    )
    if not res:
        return None
    StoreOrders.set_code(order_id, res['code'])
    StoreOrders.mark_paid(order_id, tx_hash=tx_hash)
    # تفعيل تلقائي
    SubscriptionSystem.add_subscription(
        order['user_id'], order['sub_type'], duration_seconds=res['duration'], plan=order['plan'],
    )
    return {'code': res['code'], 'order': order}


# ══════════════════════════════════════════════════════════════════════
# 14) 🆕 التوصية الآلية
# ══════════════════════════════════════════════════════════════════════
async def _run_analysis_for_user(bot, uid, symbol, candle, trade_time):
    """يشغّل تحليل تلقائي لمستخدم معين (بدون صورة — يستخدم chart-img)."""
    from utils import _safe_reply if False else None
    # سحب الشارت
    path = await asyncio.get_running_loop().run_in_executor(None, download_chart, symbol, candle)
    if not path:
        return None
    try:
        # قراءة الصورة
        with open(path, 'rb') as f:
            b64 = base64.b64encode(f.read()).decode()
        # بناء البروميت
        from config import build_prompt
        session = get_market_session(uid)
        prompt = build_prompt(symbol, [candle], trade_time, session, 'ar', 'normal', 1)
        # استدعاء النموذج
        results = await asyncio.gather(*[_call_model(m, prompt, [b64]) for m in ANALYSIS_MODELS])
        recs = []
        for r in results:
            rec = {'model': r['model'], 'ok': bool(r.get('ok')), 'kind': r.get('error_kind')}
            if r.get('ok'):
                raw = tidy_model_text(clean_model_text(r['content']))
                if not is_invalid_image(raw):
                    rec.update(parse_signal(raw))
                    rec['raw'] = raw
                else:
                    rec['ok'] = False
            recs.append(rec)
        cons = compute_consensus(recs)
        if not cons:
            return None
        primary = recs[cons['primary']]
        if primary.get('decision') not in ('buy', 'sell'):
            return None
        if (primary.get('confidence') or 0) < 60:
            return None
        return {
            'symbol': symbol, 'decision': primary['decision'],
            'confidence': primary.get('confidence'),
            'entry': primary.get('entry'), 'sl': primary.get('sl'),
            'tp1': primary.get('tp1'), 'tp2': primary.get('tp2'), 'tp3': primary.get('tp3'),
            'raw': primary.get('raw', ''),
        }
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


async def run_auto_signals(bot):
    """دورة التوصية الآلية (تُستدعى كل دقيقة)."""
    prefs_list = UserSignalPrefs.get_active()
    for row in prefs_list:
        uid, enabled, interval, candle, trade_time, symbols, min_conf, last_run, last_idx = row
        if not enabled:
            continue
        # هل حان الوقت؟
        if last_run:
            try:
                last_dt = datetime.fromisoformat(last_run)
                if (datetime.now() - last_dt).total_seconds() < interval * 60:
                    continue
            except ValueError:
                pass
        # اختيار الرمز
        all_symbols = []
        if symbols:
            all_symbols = [s.strip() for s in symbols.split(',') if s.strip()]
        else:
            for lst in CATEGORIES.values():
                all_symbols.extend(lst)
        if not all_symbols:
            continue
        next_idx = (last_idx or 0) % len(all_symbols)
        symbol = all_symbols[next_idx]
        UserSignalPrefs.update(uid, last_run=now_iso(), last_symbol_idx=(next_idx + 1) % len(all_symbols))
        try:
            result = await _run_analysis_for_user(bot, uid, symbol, candle, trade_time)
            if not result:
                continue
            if (result.get('confidence') or 0) < (min_conf or 75):
                continue
            # بناء نص الإشارة
            from config import DEC_LABEL, translate_symbol
            dl = DEC_LABEL[result['decision']][0]
            text = (
                f"📈 **توصية آلية — {translate_symbol(symbol)}**\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"💎 **القرار:** {dl}\n"
                f"📊 **الثقة:** {result['confidence']}%\n"
                f"📍 **الدخول:** {fmt_price(result['entry'])}\n"
                f"🛑 **الوقف:** {fmt_price(result['sl'])}\n"
                f"🎯 **TP1:** {fmt_price(result['tp1'])}\n"
                f"🎯 **TP2:** {fmt_price(result['tp2'])}\n"
                f"🎯 **TP3:** {fmt_price(result['tp3'])}\n"
                f"⏱ **الفريم:** {candle}\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"⚠️ إدارة رأس المال واجبة."
            )
            from utils import _send
            await _send(bot, uid, text)
            # حفظ الإشارة
            SignalStore.add(
                uid, symbol, [candle], trade_time,
                result, f"auto", [], text, 'auto', 'ar', kind='rec',
            )
            Usage.inc(uid, 'rec')
        except Exception as e:
            log.warning("auto_signal uid=%s: %s", uid, e)


# ══════════════════════════════════════════════════════════════════════
# 15) 🆕 المسابقات
# ══════════════════════════════════════════════════════════════════════
async def run_contest_tick(bot):
    """يفحص المسابقات المنتهية وينشر الفائز."""
    from utils import _send
    for (cid,) in Contests.due_to_finish():
        try:
            top = ContestEntries.top(cid)
            if not top:
                Contests.finish(cid)
                continue
            winner_id, winner_name, votes = top
            Contests.finish(cid, winner_id)
            contest = Contests.get(cid)
            if not contest:
                continue
            # منح الجائزة
            if contest['kind'] == 'subscription' and contest['prize_value']:
                try:
                    plan, sub_type = contest['prize_value'].split(':')
                    SubscriptionSystem.add_subscription(winner_id, sub_type, plan=plan)
                except Exception:
                    pass
            elif contest['kind'] == 'points' and contest['prize_value']:
                try:
                    from database import ReferralSystem
                    ReferralSystem.add_points(winner_id, int(contest['prize_value']), 'contest_prize')
                except Exception:
                    pass
            # نشر في القناة
            chat_id = contest['chat_id'] or ChannelSettings.get('main')
            if chat_id:
                prize_text = contest['prize_text'] or contest['prize_value'] or '—'
                await _send(
                    bot, chat_id,
                    f"🏆 **انتهت المسابقة!**\n"
                    f"📌 {contest['title']}\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"🥇 **الفائز:** {winner_name}\n"
                    f"❤️ **الأصوات:** {votes}\n"
                    f"🎁 **الجائزة:** {prize_text}\n\n"
                    f"🎉 مبروك!",
                )
        except Exception as e:
            log.warning("contest tick cid=%s: %s", cid, e)


# ══════════════════════════════════════════════════════════════════════
# 16) 🆕 نشر الأخبار التلقائي
# ══════════════════════════════════════════════════════════════════════
async def run_news_job(bot):
    """ينشر أخبار جديدة في المجموعة."""
    from utils import _send
    group = ChannelSettings.get('group')
    if not group:
        return
    events = fetch_news()
    if not events:
        return
    now = datetime.now(timezone.utc)
    for ev in events[:30]:
        try:
            impact = str(ev.get('impact', '')).lower()
            if impact not in ('high', 'medium'):
                continue
            dt = datetime.fromisoformat(str(ev['date']).replace('Z', '+00:00')).astimezone(timezone.utc)
            # فقط الأخبار القادمة خلال 24 ساعة
            delta_hours = (dt - now).total_seconds() / 3600
            if delta_hours < -1 or delta_hours > 24:
                continue
            event_key = f"{ev.get('title', '')}|{ev.get('country', '')}|{ev['date']}"
            if NewsPosts.was_posted(event_key):
                continue
            icon = '🔥' if impact == 'high' else '📰'
            time_str = dt.astimezone(pytz.timezone('Asia/Gaza')).strftime('%H:%M')
            msg = (
                f"{icon} **خبر اقتصادي {'عالي' if impact == 'high' else 'متوسط'} التأثير**\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📌 **{ev.get('title', '')}**\n"
                f"🌍 **العملة:** {ev.get('country', '')}\n"
                f"⏰ **الوقت:** {time_str} (فلسطين)\n"
                f"📊 **التأثير:** {impact.upper()}\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👤 **القناة:** @ObeidaTrading"
            )
            sent = await _send(bot, group, msg)
            if sent:
                NewsPosts.mark(event_key, group, sent.message_id, ev.get('title', ''), ev.get('country', ''), ev['date'])
        except Exception as e:
            log.debug("news event: %s", e)
    # حذف الأخبار الأقدم من 1 يوم
    try:
        NewsPosts.cleanup_older_than(1)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# 17) النسخ الاحتياطي
# ══════════════════════════════════════════════════════════════════════
def backup_databases():
    """نسخ احتياطي محلي."""
    if using_postgres():
        return True  # Supabase يتولى النسخ الاحتياطي
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    try:
        for db in (DB_NAME, SUB_DB):
            if not os.path.exists(db):
                continue
            dst = os.path.join(BACKUP_DIR, f"{os.path.basename(db)}_{ts}.bak")
            src, out = sqlite3.connect(db), sqlite3.connect(dst)
            try:
                src.backup(out)
            finally:
                out.close()
                src.close()
            prefix = f"{os.path.basename(db)}_"
            files = sorted([f for f in os.listdir(BACKUP_DIR) if f.startswith(prefix)], reverse=True)
            for old in files[7:]:
                try:
                    os.remove(os.path.join(BACKUP_DIR, old))
                except Exception:
                    pass
        return True
    except Exception as e:
        log.error("backup: %s", e)
        return False


def make_backup_zip():
    """يصنع zip في الذاكرة."""
    import tempfile
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for db in (DB_NAME, SUB_DB):
            if not os.path.exists(db):
                continue
            tmp_path = os.path.join(tmp, os.path.basename(db))
            src, out = sqlite3.connect(db), sqlite3.connect(tmp_path)
            try:
                src.backup(out)
            finally:
                out.close()
                src.close()
            z.write(tmp_path, os.path.basename(db))
    return buf.getvalue()


def _derive_key(passphrase, salt):
    """يولّد مفتاح Fernet من passphrase."""
    return base64.urlsafe_b64encode(hashlib.pbkdf2_hmac('sha256', passphrase.encode(), salt, 200_000))


def encrypt_bytes(data, passphrase=None):
    """AES عبر Fernet."""
    passphrase = passphrase or os.environ.get('BACKUP_PASSPHRASE')
    if not passphrase:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    salt = os.urandom(16)
    return b'OBE1' + salt + Fernet(_derive_key(passphrase, salt)).encrypt(data)


def decrypt_bytes(blob, passphrase):
    """فك التشفير."""
    from cryptography.fernet import Fernet
    if blob[:4] != b'OBE1':
        raise ValueError("ملف غير صالح")
    return Fernet(_derive_key(passphrase, blob[4:20])).decrypt(blob[20:])


# ══════════════════════════════════════════════════════════════════════
# 18) الصحة
# ══════════════════════════════════════════════════════════════════════
def system_health_sync():
    """فحص الصحة (متزامن)."""
    lines = [
        f"🤖 الإصدار: V{VERSION}",
        f"⏱ التشغيل: {str(timedelta(seconds=int(time.time() - START_TIME)))}",
        f"🐍 Python {__import__('sys').version.split()[0]}",
        f"🗄 DB: {'PostgreSQL/Supabase ✅' if using_postgres() else 'SQLite ⚠️'}",
    ]
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        lines.append(f"🧠 الذاكرة: {rss / 1024:.0f} MB")
    except Exception:
        pass
    now = time.time()
    lines.append(f"⚠️ أخطاء آخر ساعة: {len([t for t in _error_times if now - t < 3600])}")
    lines.append(f"🔐 تشفير النسخ: {'✅' if os.environ.get('BACKUP_PASSPHRASE') else '❌'}")
    lines.append(f"📸 خدمة الشارت: {'✅ ' + CHART_PROVIDER if CHART_API_KEY else '❌ (CHART_API_KEY)'}")
    lines.append(f"🛒 NowPayments: {'✅' if NOWPAYMENTS_API_KEY else '❌'}")
    return lines


async def system_health():
    """فحص الصحة (كامل)."""
    lines = system_health_sync()
    for model in list(dict.fromkeys(ANALYSIS_MODELS + [MODEL_CHAT])):
        t0 = time.time()
        res = await _chat_call(
            {"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 5},
            timeout=25, retries=1,
        )
        ms = int((time.time() - t0) * 1000)
        lines.append(
            f"🧪 {model}: {'✅ ' + str(ms) + 'ms' if res['ok'] else '❌ ' + res.get('error_kind', '?')}"
        )
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════
# 19) SVG للوحة الويب
# ══════════════════════════════════════════════════════════════════════
def _svg_wrap(w, h, body):
    return (
        f'<svg viewBox="0 0 {w} {h}" width="100%" style="max-width:{w}px" '
        f'xmlns="http://www.w3.org/2000/svg" font-family="sans-serif" font-size="10">{body}</svg>'
    )


def svg_bars(labels, values, color='#4ecca3', w=560, h=150):
    """رسم أعمدة."""
    n = max(len(values), 1)
    mx = max(list(values) + [1])
    bw = (w - 40) / n
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for i, v in enumerate(values):
        bh = v / mx * (h - 40)
        parts.append(
            f'<rect x="{30 + i * bw + 1:.1f}" y="{h - 20 - bh:.1f}" width="{max(bw - 2, 1):.1f}" '
            f'height="{bh:.1f}" fill="{color}"><title>{html.escape(str(labels[i]))}: {v}</title></rect>'
        )
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text>')
    parts.append(f'<text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    return _svg_wrap(w, h, "".join(parts))


def svg_line(labels, series, w=560, h=150):
    """رسم خطوط."""
    n = max(len(labels), 2)
    mx = max([v for _, vals, _c in series for v in vals] + [1])
    parts = [f'<line x1="30" y1="{h - 20}" x2="{w - 10}" y2="{h - 20}" stroke="#444"/>']
    for k, (name, vals, color) in enumerate(series):
        pts = " ".join(
            f"{30 + i * (w - 40) / (n - 1):.1f},{h - 20 - v / mx * (h - 40):.1f}"
            for i, v in enumerate(vals)
        )
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="2" points="{pts}"/>')
        parts.append(f'<text x="{40 + k * 110}" y="12" fill="{color}">● {html.escape(name)}</text>')
    parts.append(f'<text x="30" y="{h - 6}" fill="#aaa">{html.escape(str(labels[0]))[5:]}</text>')
    parts.append(f'<text x="{w - 10}" y="{h - 6}" fill="#aaa" text-anchor="end">{html.escape(str(labels[-1]))[5:]}</text>')
    return _svg_wrap(w, h, "".join(parts))
