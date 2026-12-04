"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   Obeida Trading Bot — Utilities Layer                               ║
║   الأدوات المساعدة (نصوص، تيليجرام، لوحات مفاتيح، ترجمة)             ║
║                                                                      ║
║   Version: 9.2                                                       ║
║   يستورد من: config.py + database.py                                 ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import html
import logging
import os
import re
import time
from functools import wraps

from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest

from config import (
    ADMIN_ID, ADMIN_BUTTONS, CANDLE_SPEEDS, CATEGORIES, K, SYMBOL_TRANSLATIONS,
    TIMEZONES, TRADE_TIMES, plan_name, translate_symbol, tr,
)
from database import (
    Admins, SystemSettings, SubscriptionSystem, get_lang, get_plan,
    is_subscribed, trial_left,
)

log = logging.getLogger("obeida.utils")


# ══════════════════════════════════════════════════════════════════════
# 1) أدوات النصوص
# ══════════════════════════════════════════════════════════════════════
def md_to_html(text):
    """يحوّل **bold** و `code` إلى HTML (آمن)."""
    s = html.escape(text or '', quote=False)
    s = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s, flags=re.S)
    s = re.sub(r'`([^`\n]+)`', r'<code>\1</code>', s)
    return s


def strip_md(text):
    """يزيل ** و `"""
    return (text or '').replace('**', '').replace('`', '')


def split_text(text, limit=3800):
    """يقسّم النص الطويل إلى أجزاء."""
    text = text or ''
    if len(text) <= limit:
        return [text]
    chunks, cur = [], ''
    for line in text.split('\n'):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ''
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks


# ══════════════════════════════════════════════════════════════════════
# 2) أدوات تيليجرام
# ══════════════════════════════════════════════════════════════════════
async def _safe_reply(message, text, **kw):
    """يرسل رسالة آمنة (HTML أو نص عادي)."""
    kw.pop('parse_mode', None)
    chunks = split_text(text)
    last = None
    for i, ch in enumerate(chunks):
        k = dict(kw) if i == len(chunks) - 1 else {a: b for a, b in kw.items() if a != 'reply_markup'}
        try:
            last = await message.reply_text(md_to_html(ch), parse_mode=ParseMode.HTML, **k)
        except BadRequest:
            last = await message.reply_text(strip_md(ch), **k)
    return last


async def _safe_edit(msg, text, **kw):
    """يعدّل رسالة آمنة."""
    kw.pop('parse_mode', None)
    try:
        await msg.edit_text(md_to_html(text), parse_mode=ParseMode.HTML, **kw)
        return True
    except BadRequest as e:
        if 'not modified' in str(e).lower():
            return True
    except Exception:
        return False
    try:
        await msg.edit_text(strip_md(text), **kw)
        return True
    except Exception:
        return False


async def _deliver(message, wait_msg, text, markup=None):
    """يعدّل رسالة الانتظار بالنتيجة (أو يرسل جديدة)."""
    chunks = split_text(text)
    for i, ch in enumerate(chunks):
        mk = markup if i == len(chunks) - 1 else None
        if i == 0 and wait_msg is not None:
            if await _safe_edit(wait_msg, ch, reply_markup=mk):
                continue
        await _safe_reply(message, ch, reply_markup=mk)


async def _send(bot, chat_id, text, **kw):
    """يرسل رسالة (HTML أو نص)."""
    kw.pop('parse_mode', None)
    try:
        return await bot.send_message(
            chat_id=chat_id, text=md_to_html(text),
            parse_mode=ParseMode.HTML, **kw,
        )
    except BadRequest:
        return await bot.send_message(chat_id=chat_id, text=strip_md(text), **kw)


async def notify_admins(bot, text, perm=None, **kw):
    """يرسل إشعاراً لكل الأدمن (أو من لديه صلاحية)."""
    for aid in Admins.all_ids():
        if perm and not Admins.has_perm(aid, perm):
            continue
        try:
            await _send(bot, aid, text, **kw)
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════
# 3) أدوات الأرقام
# ══════════════════════════════════════════════════════════════════════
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


def fmt_price(x):
    """يُنسّق السعر (5 أرقام عشرية أو 2)."""
    if x is None:
        return '—'
    return f"{x:.5f}".rstrip('0').rstrip('.') if abs(x) < 100 else f"{x:.2f}"


# ══════════════════════════════════════════════════════════════════════
# 4) أدوات الصور
# ══════════════════════════════════════════════════════════════════════
def compress_image(path, max_size=(1600, 1600), quality=90):
    """يضغط الصورة (JPEG)."""
    from PIL import Image
    try:
        with Image.open(path) as img:
            if img.mode in ('RGBA', 'LA', 'P'):
                img = img.convert('RGBA')
                bg = Image.new('RGB', img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[-1])
                img = bg
            elif img.mode != 'RGB':
                img = img.convert('RGB')
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            out = f"{os.path.splitext(path)[0]}_c.jpg"
            img.save(out, 'JPEG', quality=quality, optimize=True)
            return out
    except Exception as e:
        log.warning("compress: %s", e)
        return path


def encode_image(path):
    """يقرأ الصورة → base64."""
    import base64
    try:
        with open(path, 'rb') as f:
            return base64.b64encode(f.read()).decode()
    except Exception:
        return None


def safe_remove(path):
    """يحذف ملفاً بأمان."""
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def keep_path(sid, i):
    """مسار الصورة المحفوظة للتحليل."""
    from config import IMAGE_CACHE_DIR
    return os.path.join(IMAGE_CACHE_DIR, f"keep_{sid}_{i}.jpg")


def cleanup_old_images(max_age_hours=3):
    """ينظف صور الكاش القديمة."""
    from config import IMAGE_CACHE_DIR
    now = time.time()
    try:
        for f in os.listdir(IMAGE_CACHE_DIR):
            p = os.path.join(IMAGE_CACHE_DIR, f)
            if os.path.isfile(p) and now - os.path.getmtime(p) > max_age_hours * 3600:
                safe_remove(p)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# 5) لوحات المفاتيح الرئيسية
# ══════════════════════════════════════════════════════════════════════
def kb_main(uid, lang):
    """لوحة المفاتيح الرئيسية (مشترك)."""
    k = lambda x: K[x][1 if lang == 'en' else 0]
    rows = [
        [k('analyze'), k('chat')],
        [k('calc'), k('settings')],
        [k('account'), k('store')],
        [k('redeem'), k('referral')],
        [k('history'), k('top')],
        [k('support'), k('channel')],
    ]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_locked(uid, lang):
    """لوحة المفاتيح لغير المشتركين."""
    k = lambda x: K[x][1 if lang == 'en' else 0]
    rows = []
    if trial_left(uid) > 0:
        rows.append([k('analyze')])
    if (SystemSettings.get('limit_free_chat', 0) or 0) > 0:
        rows.append([k('chat'), k('calc')])
    rows += [
        [k('activate'), k('store')],
        [k('account'), k('redeem')],
        [k('settings'), k('referral')],
        [k('top'), k('history')],
        [k('support'), k('channel')],
    ]
    if Admins.is_admin(uid):
        rows.append([k('admin')])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def kb_for(uid, lang):
    """اختيار اللوحة المناسبة."""
    return kb_main(uid, lang) if is_subscribed(uid) else kb_locked(uid, lang)


def kb_simple(lang, *keys):
    """لوحة بسيطة (زر في كل صف)."""
    rows = [[K[k][1 if lang == 'en' else 0]] for k in keys if k in K]
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def admin_main_keyboard():
    """لوحة الأدمن."""
    return ReplyKeyboardMarkup([
        ["📊 الإحصائيات", "👥 المستخدمين"],
        ["🎫 أكواد التفعيل", "⚙️ إعدادات النظام"],
        ["📢 القنوات", "📨 إذاعة"],
        ["🆘 التذاكر", "📜 سجل العمليات"],
        ["🛠 النظام", "🏆 المسابقات"],
        [K['home'][0]],
    ], resize_keyboard=True)


def grid(items, n):
    """يقسم قائمة إلى صفوف."""
    return [items[i:i + n] for i in range(0, len(items), n)]


# ══════════════════════════════════════════════════════════════════════
# 6) لوحة الإشارة (بعد التحليل)
# ══════════════════════════════════════════════════════════════════════
SIGBTN = {
    'ar': {
        'win': '✅ ربحت', 'loss': '❌ خسرت', 'draw': '➖ تعادل',
        'draw_lv': '🖼 رسم المستويات', 'redo': '🔄 إعادة التحليل',
        'calc': '🧮 حاسبة تلقائية',
    },
    'en': {
        'win': '✅ Win', 'loss': '❌ Loss', 'draw': '➖ Draw',
        'draw_lv': '🖼 Draw levels', 'redo': '🔄 Re-analyze',
        'calc': '🧮 Auto calc',
    },
}


def signal_kb(sid, lang, plan, p, uid=None):
    """
    لوحة الإشارة — ⚙️ محدّثة:
    - ❌ حذف زر "تفاصيل النماذج"
    - ✅ حاسبة تلقائية (بدل "حاسبة الحجم")
    - ✅ زر "رجوع" (بدل "تغيير الأصل")
    """
    b = SIGBTN[lang]
    rows = [[
        InlineKeyboardButton(b['win'], callback_data=f"res_{sid}_win"),
        InlineKeyboardButton(b['loss'], callback_data=f"res_{sid}_loss"),
        InlineKeyboardButton(b['draw'], callback_data=f"res_{sid}_draw"),
    ]]
    second = []
    # زر رسم المستويات (Pro/VIP فقط)
    if p.get('levels_valid') and p.get('decision') in ('buy', 'sell'):
        if plan in ('pro', 'vip') or (uid and Admins.is_admin(uid)):
            second.append(InlineKeyboardButton(b['draw_lv'], callback_data=f"draw_{sid}"))
    if second:
        rows.append(second)
    last = [InlineKeyboardButton(b['redo'], callback_data=f"redo_{sid}")]
    # حاسبة تلقائية (دائماً)
    if p.get('levels_valid') and p.get('entry') and p.get('sl'):
        last.append(InlineKeyboardButton(b['calc'], callback_data=f"calc_{sid}"))
    rows.append(last)
    return InlineKeyboardMarkup(rows)


# ══════════════════════════════════════════════════════════════════════
# 7) أدوات الأدمن
# ══════════════════════════════════════════════════════════════════════
def parse_buttons(text):
    """يحوّل `[النص|https://رابط]` إلى أزرار."""
    btns, lines = [], []
    for line in (text or '').split('\n'):
        m = re.fullmatch(r'\s*\[(.+?)\|(https?://\S+)\]\s*', line)
        if m:
            btns.append((m.group(1), m.group(2)))
        else:
            lines.append(line)
    return "\n".join(lines).strip(), btns


def sparkline(vals):
    """رسم خط صغير."""
    bars = "▁▂▃▄▅▆▇█"
    mx = max(vals) if vals and max(vals) > 0 else 1
    return "".join(bars[min(7, int(v / mx * 7))] for v in vals)


async def _guard(update, perm):
    """يتحقق من صلاحية أدمن."""
    uid = update.effective_user.id
    if Admins.has_perm(uid, perm):
        return True
    try:
        await _safe_reply(update.effective_message, "⛔ لا تملك صلاحية.")
    except Exception:
        pass
    return False


def admin_cmd(perm):
    """decorator للأوامر الإدارية."""
    def deco(fn):
        @wraps(fn)
        async def w(update, context):
            if Admins.has_perm(update.effective_user.id, perm):
                return await fn(update, context)
        return w
    return deco


# ══════════════════════════════════════════════════════════════════════
# 8) 🆕 ترجمة الأصول
# ══════════════════════════════════════════════════════════════════════
def format_symbol(symbol, lang='ar'):
    """يعيد اسم الأصل المترجم (مع fallback)."""
    if not symbol:
        return symbol
    return translate_symbol(symbol, lang)


# ══════════════════════════════════════════════════════════════════════
# 9) 🆕 زر الرجوع
# ══════════════════════════════════════════════════════════════════════
def back_button(lang='ar'):
    """زر رجوع بلغة معينة."""
    return K['back'][1 if lang == 'en' else 0]


def home_button(lang='ar'):
    """زر القائمة الرئيسية."""
    return K['home'][1 if lang == 'en' else 0]


def cancel_button(lang='ar'):
    """زر إلغاء."""
    return K['cancel'][1 if lang == 'en' else 0]


# ══════════════════════════════════════════════════════════════════════
# 10) 🆕 أدوات مفيدة
# ══════════════════════════════════════════════════════════════════════
def format_datetime(iso_str, lang='ar'):
    """ينسّق تاريخ ISO."""
    if not iso_str:
        return '—'
    try:
        dt = __import__('datetime').datetime.fromisoformat(iso_str)
        return dt.strftime('%Y-%m-%d %H:%M')
    except Exception:
        return iso_str[:16]


def human_duration(seconds):
    """يحوّل ثواني إلى نص مقروء."""
    if seconds is None:
        return '∞'
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}ث"
    if seconds < 3600:
        return f"{seconds // 60}د"
    if seconds < 86400:
        return f"{seconds // 3600}س {(seconds % 3600) // 60}د"
    return f"{seconds // 86400}ي {(seconds % 86400) // 3600}س"


def days_until(iso_str):
    """عدد الأيام المتبقية."""
    if not iso_str:
        return None
    try:
        import datetime as _dt
        end = _dt.datetime.fromisoformat(iso_str)
        return max(0, (end - _dt.datetime.now()).days)
    except Exception:
        return None
