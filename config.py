"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   Obeida Trading Bot — Configuration Module                          ║
║   الإعدادات والثوابت والترجمات والبروميت                              ║
║                                                                      ║
║   Version: 9.2                                                       ║
║   هذا الملف لا يستورد من أي ملف آخر داخل المشروع                      ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import hashlib
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import pytz


# ══════════════════════════════════════════════════════════════════════
# 1) الإصدار والتوقيت
# ══════════════════════════════════════════════════════════════════════
VERSION = "9.2"
PROMPT_VERSION = "v" + VERSION
START_TIME = time.time()


# ══════════════════════════════════════════════════════════════════════
# 2) المتغيرات البيئية الإلزامية
# ══════════════════════════════════════════════════════════════════════
def _req_env(*names):
    """يعيد أول متغير بيئي موجود من القائمة، أو يرفع خطأ."""
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    raise ValueError(f"{' / '.join(names)} مطلوب")


TOKEN = _req_env('TOKEN')
API_KEY = _req_env('MISTRAL_KEY', 'API_KEY')
API_URL = os.environ.get('MISTRAL_URL', "https://codex-relay.codes/v1/chat/completions")
ANALYSIS_MODELS = [m.strip() for m in os.environ.get('ANALYSIS_MODELS', 'gpt-6-astra').split(',') if m.strip()]
MODEL_CHAT = os.environ.get('MODEL_CHAT', 'gpt-6-luna')


# ══════════════════════════════════════════════════════════════════════
# 3) قاعدة البيانات (Supabase / PostgreSQL)
# ══════════════════════════════════════════════════════════════════════
# الأولوية: DATABASE_URL → Supabase الرسمي → SQLite (توافق خلفي)
DATABASE_URL = os.environ.get('DATABASE_URL')
SUPABASE_URL = os.environ.get('SUPABASE_URL') or os.environ.get('NEXT_PUBLIC_SUPABASE_URL')
SUPABASE_KEY = os.environ.get('SUPABASE_KEY') or os.environ.get('NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY')

# أسماء المخططات في Supabase
SCHEMA_MAIN = 'obeida'         # المخطط الرئيسي (المستخدمون، الإشارات، الإعدادات...)
SCHEMA_SUB = 'obeida_sub'      # مخطط الاشتراكات

# مسارات الملفات (تستخدم فقط إذا لم يوجد DATABASE_URL)
DB_NAME = os.environ.get('DB_NAME', "abood-gpt.db")
SUB_DB = os.environ.get('SUBSCRIPTION_DB_NAME', "subscription_system.db")
IMAGE_CACHE_DIR = os.environ.get('IMAGE_CACHE_DIR', "image_cache")
BACKUP_DIR = os.environ.get('BACKUP_DIR', "backups")
MAX_IMAGE_SIZE = (1600, 1600)
IMAGE_QUALITY = 90

for _d in (IMAGE_CACHE_DIR, BACKUP_DIR):
    try:
        os.makedirs(_d, exist_ok=True)
    except Exception:
        pass

# هل نستخدم Supabase؟
USE_SUPABASE = bool(DATABASE_URL or (SUPABASE_URL and SUPABASE_KEY))


# ══════════════════════════════════════════════════════════════════════
# 4) الأدمن الرئيسي
# ══════════════════════════════════════════════════════════════════════
ADMIN_ID = int(os.environ.get('ADMIN_ID', '6207431030'))
ADMIN_USERNAME = os.environ.get('ADMIN_USERNAME', 'admin')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD')
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(12)
    print(f"⚠️ ADMIN_PASSWORD غير مضبوط. كلمة مرور مؤقتة للوحة الويب: {ADMIN_PASSWORD}")

SECRET_KEY = os.environ.get('FLASK_SECRET_KEY') or hashlib.sha256(("flask|" + TOKEN).encode()).hexdigest()


# ══════════════════════════════════════════════════════════════════════
# 5) القنوات الافتراضية
# ══════════════════════════════════════════════════════════════════════
DEFAULT_CHANNELS = {
    'main': '@ObeidaTrading',       # القناة الرئيسية (النشر)
    'support': '@Sz2zv',
    'group': '@engtopwin1',         # 🆕 مجموعة الأخبار التلقائية
    'backup': '',
}


# ══════════════════════════════════════════════════════════════════════
# 6) الفريمات وأنواع الصفقات
# ══════════════════════════════════════════════════════════════════════
CANDLE_SPEEDS = ["S5", "S10", "S15", "S30", "M1", "M2", "M3", "M5", "M10", "M15", "M30", "H1", "H4", "D1", "W1"]
TRADE_TIMES = ["قصير (1m-15m)", "متوسط (4h-Daily)", "طويل (Weekly-Monthly)"]

DURATION_LABELS = {
    TRADE_TIMES[0]: ("صفقة قصيرة المدى (1-15 دقيقة)", "Short-term (1-15 min)"),
    TRADE_TIMES[1]: ("صفقة متوسطة المدى (4 ساعات - يومي)", "Mid-term (4h - Daily)"),
    TRADE_TIMES[2]: ("صفقة طويلة المدى (أسبوعي - شهري)", "Long-term (Weekly - Monthly)"),
}

FRAME_RANK = {f: i for i, f in enumerate(CANDLE_SPEEDS)}
MTF_SETS = {0: ['M5', 'M15', 'H1'], 1: ['H1', 'H4', 'D1'], 2: ['D1', 'W1']}

TV_INTERVALS = {
    "S5": "5S", "S10": "10S", "S15": "15S", "S30": "30S",
    "M1": "1", "M2": "2", "M3": "3", "M5": "5", "M10": "10", "M15": "15", "M30": "30",
    "H1": "60", "H4": "240", "D1": "D", "W1": "W",
}


# ══════════════════════════════════════════════════════════════════════
# 7) حالات المحادثة
# ══════════════════════════════════════════════════════════════════════
(
    MAIN_MENU, SETTINGS_HUB, SETTINGS_CANDLE, SETTINGS_TIME, SETTINGS_MODE,
    SETTINGS_TZ, SETTINGS_LANG, CHAT_MODE, ANALYZE_CAT, ANALYZE_ASSET,
    ANALYZE_MODE, RECOMMENDATION_MODE, CATEGORY_SELECTION, SUPPORT_MODE,
    ACTIVATE_CODE_MODE, CALC_CAPITAL, CALC_RISK, CALC_ENTRY, CALC_SL, ADMIN_MAIN,
    STORE_MENU, AUTO_SIGNAL_MENU, CONTEST_MENU, HELP_MENU,
) = range(24)


# ══════════════════════════════════════════════════════════════════════
# 8) الباقات
# ══════════════════════════════════════════════════════════════════════
DEFAULT_PLAN = 'pro'

PLANS = {
    'basic': {'ar': 'Basic 🥉', 'en': 'Basic 🥉', 'mtf': 1, 'draw': False},
    'pro': {'ar': 'Pro 🥈', 'en': 'Pro 🥈', 'mtf': 1, 'draw': True},   # ⚙️ mtf=1 افتراضي (فريم واحد فقط)
    'vip': {'ar': 'VIP 🥇', 'en': 'VIP 🥇', 'mtf': 1, 'draw': True},   # ⚙️ mtf=1 افتراضي
    'trial': {'ar': 'تجريبي 🎁', 'en': 'Trial 🎁', 'mtf': 1, 'draw': False},
}


def plan_name(plan, lang='ar'):
    """اسم الباقة حسب اللغة."""
    return PLANS.get(plan or DEFAULT_PLAN, PLANS[DEFAULT_PLAN])['en' if lang == 'en' else 'ar']


# ══════════════════════════════════════════════════════════════════════
# 9) أنواع الاشتراك
# ══════════════════════════════════════════════════════════════════════
SUBSCRIPTION_TYPES = {
    'trial3h': {'name': 'تجريبي 3 ساعات', 'duration': 3 * 3600,  'points_cost': 5,   'price_usdt': None},
    'hourly':  {'name': 'ساعة',            'duration': 3600,       'points_cost': None, 'price_usdt': None},
    'daily':   {'name': 'يوم',             'duration': 86400,      'points_cost': None, 'price_usdt': 3.0},
    'weekly':  {'name': 'أسبوع',           'duration': 7 * 86400,  'points_cost': None, 'price_usdt': 10.0},
    'biweekly':{'name': 'أسبوعان',         'duration': 14 * 86400, 'points_cost': None, 'price_usdt': 18.0},
    'monthly': {'name': 'شهر',             'duration': 30 * 86400, 'points_cost': None, 'price_usdt': 30.0},
    'yearly':  {'name': 'سنة',             'duration': 365 * 86400,'points_cost': None, 'price_usdt': None},
    'lifetime':{'name': 'مدى الحياة',      'duration': -1,         'points_cost': None, 'price_usdt': None},
}

SUB_BUTTONS = [
    ('trial3h', '🎁 تجريبي 3 ساعات'),
    ('daily', '📅 يوم'),
    ('weekly', '📆 أسبوع'),
    ('biweekly', '📆 أسبوعان'),
    ('monthly', '🗓️ شهر'),
]


# ══════════════════════════════════════════════════════════════════════
# 10) مكافآت الإحالة المتدرجة
# (عدد الإحالات, النوع, القيمة)
# ══════════════════════════════════════════════════════════════════════
REFERRAL_TIERS = [
    (5,  'points', 50),
    (10, 'days',   1),
    (25, 'days',   7),
    (50, 'days',   30),
]


# ══════════════════════════════════════════════════════════════════════
# 11) إعدادات النظام (ميتاداتا)
# (type, label, min, max, default)
# ══════════════════════════════════════════════════════════════════════
SETTINGS_META = {
    'trial_analyses': ('int', '🎁 تحليلات تجريبية مجانية', 0, 50, 0),                    # ⚙️ 0 افتراضي
    'analysis_requires_subscription': ('bool', '🔒 التحليل يتطلب اشتراكاً', 0, 1, 1),
    'channel_auto_post': ('bool', '📢 النشر التلقائي بالقناة', 0, 1, 1),
    'channel_min_confidence': ('int', '📊 حد الثقة للنشر %', 0, 100, 85),
    'support_enabled': ('bool', '🆘 الدعم الفني', 0, 1, 1),
    'maintenance': ('bool', '🛠 وضع الصيانة', 0, 1, 0),
    'maintenance_message': ('text', '📝 رسالة الصيانة', 0, 0, '🛠 البوت تحت الصيانة حالياً، نعود قريباً.'),
    'rate_limit_per_minute': ('int', '⏱ حد الطلبات/دقيقة', 1, 300, 60),
    'referral_points': ('int', '👥 نقاط الإحالة', 0, 1000, 1),
    'analysis_points': ('int', '⭐ نقاط لكل تحليل', 0, 100, 1),
    'chat_points': ('int', '⭐ نقاط لكل دردشة', 0, 100, 1),
    'redeem_hour_cost': ('int', '🎁 نقاط الساعة (استبدال)', 1, 100000, 20),
    'news_warning_minutes': ('int', '📰 نافذة تحذير الأخبار (دقيقة)', 5, 240, 45),
    'daily_report_hour_utc': ('int', '🕘 ساعة التقرير اليومي (UTC)', 0, 23, 18),
    'limit_basic_analyses': ('int', '🥉 تحليلات Basic/يوم (-1 بلا حد)', -1, 10000, 5),
    'limit_pro_analyses': ('int', '🥈 تحليلات Pro/يوم', -1, 10000, 20),
    'limit_vip_analyses': ('int', '🥇 تحليلات VIP/يوم', -1, 10000, 100),
    'limit_basic_chat': ('int', '🥉 دردشات Basic/يوم', -1, 10000, 10),
    'limit_pro_chat': ('int', '🥈 دردشات Pro/يوم', -1, 10000, 50),
    'limit_vip_chat': ('int', '🥇 دردشات VIP/يوم', -1, 10000, -1),
    'limit_basic_recs': ('int', '🥉 توصيات Basic/يوم (-1 بلا حد)', -1, 10000, 10),
    'limit_pro_recs': ('int', '🥈 توصيات Pro/يوم', -1, 10000, 40),
    'limit_vip_recs': ('int', '🥇 توصيات VIP/يوم', -1, 10000, 200),
    'limit_free_chat': ('int', '💬 دردشات غير المشتركين/يوم (0=مغلق)', 0, 1000, 0),      # ⚙️ 0 افتراضي
    'channel_approval': ('bool', '📝 اعتماد الأدمن قبل النشر بالقناة', 0, 1, 1),
    'approval_ttl_min': ('int', '⏳ مهلة الاعتماد (دقيقة)', 1, 240, 15),
    'channel_daily_report': ('bool', '📊 تقرير النتائج اليومي بالقناة', 0, 1, 1),
    'channel_report_hour_utc': ('int', '🕗 ساعة تقرير القناة (UTC)', 0, 23, 20),
    'no_trade_filter': ('int', '🚫 فلتر عدم التداول (0=إيقاف 1=تحذير 2=منع)', 0, 2, 2),
    'dead_market_ratio_pct': ('int', '😴 حد «السوق الميت» % من التقلب المعتاد', 10, 100, 50),
    'price_hourly': ('int', '💵 سعر ساعة', 0, 100000, 1),
    'price_daily': ('int', '💵 سعر يوم', 0, 100000, 3),
    'price_weekly': ('int', '💵 سعر أسبوع', 0, 100000, 15),
    'price_monthly': ('int', '💵 سعر شهر', 0, 100000, 40),
    'price_yearly': ('int', '💵 سعر سنة', 0, 100000, 300),
    'price_lifetime': ('int', '💵 سعر مدى الحياة', 0, 1000000, 500),
    'store_enabled': ('bool', '🛒 المتجر مفعّل', 0, 1, 1),
    'contests_enabled': ('bool', '🏆 المسابقات مفعّلة', 0, 1, 1),
    'auto_signal_default_interval': ('int', '⏱ فاصل التوصية الآلية (دقيقة)', 5, 240, 30),
}

DEFAULT_SETTINGS = {k: v[4] for k, v in SETTINGS_META.items()}


# ══════════════════════════════════════════════════════════════════════
# 12) التصنيفات والأصول (أسماء عربية)
# ══════════════════════════════════════════════════════════════════════
CATEGORIES = {
    "أزواج العملات 🏛️": [
        "EUR/USD (OTC)", "GBP/USD (OTC)", "USD/JPY (OTC)", "USD/CHF (OTC)",
        "AUD/USD (OTC)", "USD/CAD (OTC)", "NZD/USD (OTC)", "EUR/GBP (OTC)",
        "EUR/JPY (OTC)", "GBP/JPY (OTC)", "EUR/CHF (OTC)", "AUD/JPY (OTC)",
    ],
    "مؤشرات الأسواق 📊": [
        "S&P 500 (OTC)", "Dow Jones (OTC)", "Nasdaq 100 (OTC)",
        "DAX 40 (OTC)", "CAC 40 (OTC)", "FTSE 100 (OTC)",
    ],
    "سلع وطاقة 🕯️": ["Gold (OTC)", "Silver (OTC)", "UKOIL (OTC)", "USOIL (OTC)", "Natural Gas (OTC)"],
    "أسهم الشركات 🍎": [
        "Apple (OTC)", "Amazon (OTC)", "Google (OTC)", "Facebook (OTC)",
        "Microsoft (OTC)", "Tesla (OTC)", "Netflix (OTC)", "Intel (OTC)",
    ],
}


# ══════════════════════════════════════════════════════════════════════
# 13) ترجمة أسماء الأصول (عربي/إنجليزي)
# ══════════════════════════════════════════════════════════════════════
SYMBOL_TRANSLATIONS = {
    # أزواج العملات
    "EUR/USD (OTC)": {"ar": "يورو/دولار", "en": "EUR/USD"},
    "GBP/USD (OTC)": {"ar": "جنيه/دولار", "en": "GBP/USD"},
    "USD/JPY (OTC)": {"ar": "دولار/ين", "en": "USD/JPY"},
    "USD/CHF (OTC)": {"ar": "دولار/فرنك", "en": "USD/CHF"},
    "AUD/USD (OTC)": {"ar": "أسترالي/دولار", "en": "AUD/USD"},
    "USD/CAD (OTC)": {"ar": "دولار/كندي", "en": "USD/CAD"},
    "NZD/USD (OTC)": {"ar": "نيوزيلندي/دولار", "en": "NZD/USD"},
    "EUR/GBP (OTC)": {"ar": "يورو/جنيه", "en": "EUR/GBP"},
    "EUR/JPY (OTC)": {"ar": "يورو/ين", "en": "EUR/JPY"},
    "GBP/JPY (OTC)": {"ar": "جنيه/ين", "en": "GBP/JPY"},
    "EUR/CHF (OTC)": {"ar": "يورو/فرنك", "en": "EUR/CHF"},
    "AUD/JPY (OTC)": {"ar": "أسترالي/ين", "en": "AUD/JPY"},
    # المؤشرات
    "S&P 500 (OTC)": {"ar": "S&P 500", "en": "S&P 500"},
    "Dow Jones (OTC)": {"ar": "داو جونز", "en": "Dow Jones"},
    "Nasdaq 100 (OTC)": {"ar": "ناسداك 100", "en": "Nasdaq 100"},
    "DAX 40 (OTC)": {"ar": "داكس 40", "en": "DAX 40"},
    "CAC 40 (OTC)": {"ar": "كاك 40", "en": "CAC 40"},
    "FTSE 100 (OTC)": {"ar": "فوتسي 100", "en": "FTSE 100"},
    # السلع
    "Gold (OTC)": {"ar": "ذهب 🥇", "en": "Gold"},
    "Silver (OTC)": {"ar": "فضة 🥈", "en": "Silver"},
    "UKOIL (OTC)": {"ar": "نفط برنت 🛢", "en": "UK Oil"},
    "USOIL (OTC)": {"ar": "نفط أمريكي 🛢", "en": "US Oil"},
    "Natural Gas (OTC)": {"ar": "غاز طبيعي 🔥", "en": "Natural Gas"},
    # الأسهم
    "Apple (OTC)": {"ar": "آبل 🍎", "en": "Apple"},
    "Amazon (OTC)": {"ar": "أمازون 📦", "en": "Amazon"},
    "Google (OTC)": {"ar": "جوجل 🔍", "en": "Google"},
    "Facebook (OTC)": {"ar": "فيسبوك 📘", "en": "Facebook"},
    "Microsoft (OTC)": {"ar": "مايكروسوفت 🪟", "en": "Microsoft"},
    "Tesla (OTC)": {"ar": "تسلا 🚗", "en": "Tesla"},
    "Netflix (OTC)": {"ar": "نتفليكس 🎬", "en": "Netflix"},
    "Intel (OTC)": {"ar": "إنتل 💻", "en": "Intel"},
}


def translate_symbol(symbol, lang='ar'):
    """يعيد اسم الأصل حسب اللغة (مع fallback للاسم الأصلي)."""
    if not symbol:
        return symbol
    tr = SYMBOL_TRANSLATIONS.get(symbol)
    if tr:
        return tr.get(lang, symbol)
    return symbol


# ══════════════════════════════════════════════════════════════════════
# 14) رموز TradingView
# ══════════════════════════════════════════════════════════════════════
TRADINGVIEW_SYMBOLS = {
    "EUR/USD (OTC)": "FX:EURUSD", "GBP/USD (OTC)": "FX:GBPUSD", "USD/JPY (OTC)": "FX:USDJPY",
    "USD/CHF (OTC)": "FX:USDCHF", "AUD/USD (OTC)": "FX:AUDUSD", "USD/CAD (OTC)": "FX:USDCAD",
    "NZD/USD (OTC)": "FX:NZDUSD", "EUR/GBP (OTC)": "FX:EURGBP", "EUR/JPY (OTC)": "FX:EURJPY",
    "GBP/JPY (OTC)": "FX:GBPJPY", "EUR/CHF (OTC)": "FX:EURCHF", "AUD/JPY (OTC)": "FX:AUDJPY",
    "S&P 500 (OTC)": "SP:SPX", "Dow Jones (OTC)": "DJ:DJI", "Nasdaq 100 (OTC)": "NASDAQ:NDX",
    "DAX 40 (OTC)": "GER30", "CAC 40 (OTC)": "FRA40", "FTSE 100 (OTC)": "UK100",
    "Gold (OTC)": "TVC:GOLD", "Silver (OTC)": "TVC:SILVER", "UKOIL (OTC)": "TVC:UKOIL",
    "USOIL (OTC)": "TVC:USOIL", "Natural Gas (OTC)": "TVC:NATGAS",
    "Apple (OTC)": "NASDAQ:AAPL", "Amazon (OTC)": "NASDAQ:AMZN", "Google (OTC)": "NASDAQ:GOOGL",
    "Facebook (OTC)": "NASDAQ:META", "Microsoft (OTC)": "NASDAQ:MSFT", "Tesla (OTC)": "NASDAQ:TSLA",
    "Netflix (OTC)": "NASDAQ:NFLX", "Intel (OTC)": "NASDAQ:INTC",
}


# ══════════════════════════════════════════════════════════════════════
# 15) المناطق الزمنية
# ══════════════════════════════════════════════════════════════════════
TIMEZONES = [
    "Asia/Gaza", "Asia/Riyadh", "Africa/Cairo", "Asia/Dubai", "Asia/Amman",
    "Asia/Baghdad", "Asia/Kuwait", "Asia/Qatar", "Africa/Algiers",
    "Africa/Casablanca", "Africa/Tunis", "Europe/Istanbul", "Europe/London",
    "Europe/Paris", "America/New_York", "UTC",
]


# ══════════════════════════════════════════════════════════════════════
# 16) أزرار الواجهة (عربي/إنجليزي)
# ══════════════════════════════════════════════════════════════════════
K = {
    'analyze': ("📊 تحليل شارت", "📊 Analyze Chart"),
    'recommend': ("📈 توصية", "📈 Signals"),
    'chat': ("💬 دردشة", "💬 Chat"),
    'settings': ("⚙️ الإعدادات", "⚙️ Settings"),
    'account': ("👤 حسابي", "👤 My Account"),
    'support': ("🆘 الدعم الفني", "🆘 Support"),
    'admin': ("👑 لوحة الأدمن", "👑 Admin Panel"),
    'activate': ("🔑 تفعيل اشتراك", "🔑 Activate"),
    'channel': ("📢 القناة", "📢 Channel"),
    'store': ("🛒 المتجر", "🛒 Store"),
    'home': ("🏠 القائمة الرئيسية", "🏠 Main Menu"),
    'cancel': ("❌ إلغاء", "❌ Cancel"),
    'back': ("🔙 رجوع", "🔙 Back"),
    'stopchat': ("🛑 إيقاف الدردشة", "🛑 Stop Chat"),
    'calc': ("🧮 حاسبة الحجم", "🧮 Position Calc"),
    'redeem': ("🎁 استبدال النقاط", "🎁 Redeem Points"),
    'top': ("🏆 المتصدرون", "🏆 Leaderboard"),
    'history': ("📜 سجل إشاراتي", "📜 My Signals"),
    'referral': ("👥 الإحالة", "👥 Referral"),
    'skip': ("⏭ تحليل عام", "⏭ Generic analysis"),
    'change_asset': ("🔁 تغيير الأصل", "🔁 Change asset"),
    'set_candle': ("⏱ الشموع والمدة", "⏱ Candles & Duration"),
    'set_mode': ("🛡️ وضع التحليل", "🛡️ Analysis Mode"),
    'set_tz': ("🌍 المنطقة الزمنية", "🌍 Timezone"),
    'set_lang': ("🌐 اللغة", "🌐 Language"),
    'mode_normal': ("⚖️ عادي", "⚖️ Normal"),
    'mode_caution': ("🛡️ حذر", "🛡️ Caution"),
    'auto_signal': ("📈 توصية آلية", "📈 Auto Signals"),
    'contests': ("🏆 المسابقات", "🏆 Contests"),
    'help': ("📖 المساعدة", "📖 Help"),
}

ADMIN_BUTTONS = ["📊 الإحصائيات", "👥 المستخدمين", "🎫 أكواد التفعيل", "⚙️ إعدادات النظام", "📢 القنوات",
                 "📨 إذاعة", "🆘 التذاكر", "📜 سجل العمليات", "🛠 النظام", "🏆 المسابقات"]


def kl(key, lang='ar'):
    """يعيد نص الزر حسب اللغة."""
    v = K.get(key)
    if not v:
        return key
    return v[1] if lang == 'en' else v[0]


def is_btn(text, key):
    """هل النص يطابق زراً معيناً؟"""
    if key not in K:
        return False
    return text in K[key]


# ══════════════════════════════════════════════════════════════════════
# 17) الرسائل (عربي/إنجليزي)
# ══════════════════════════════════════════════════════════════════════
M = {
    'welcome_sub': (
        "🚀 **Obeida Trading V{v}**\n\n✅ اشتراكك: {plan} — {name}\n🕐 الجلسة: {session}\n📊 التقلب: {vol}\n\nاختر من القائمة:",
        "🚀 **Obeida Trading V{v}**\n\n✅ Subscription: {plan} — {name}\n🕐 Session: {session}\n📊 Volatility: {vol}\n\nChoose from the menu:",
    ),
    'welcome_locked': (
        "🚀 **Obeida Trading V{v}**\n\n⚠️ **ليس لديك اشتراك نشط**\n\n🔑 اضغط **تفعيل اشتراك** وأدخل الكود، أو **اشترِ من المتجر** أو تواصل مع الإدارة.\n{trial}\n🕐 الجلسة: {session}\n\nاختر من القائمة:",
        "🚀 **Obeida Trading V{v}**\n\n⚠️ **You have no active subscription**\n\n🔑 Tap **Activate** and enter your code, **buy from the store**, or contact support.\n{trial}\n🕐 Session: {session}\n\nChoose from the menu:",
    ),
    'trial_line': ("🎁 لديك {n} تحليل تجريبي مجاني.", "🎁 You have {n} free trial analyses."),
    'need_sub': ("⚠️ **هذه الميزة للمشتركين فقط**\n\n🔑 فعّل اشتراكك أولاً.", "⚠️ **This feature is for subscribers only**\n\n🔑 Activate your subscription first."),
    'rate_limited': ("⚠️ طلبات كثيرة. انتظر دقيقة.", "⚠️ Too many requests. Wait a minute."),
    'main_menu': ("🏠 القائمة الرئيسية:", "🏠 Main menu:"),
    'pick_cat': ("📊 **اختر قسم الأصل** (أو تحليل عام):", "📊 **Choose the asset category** (or generic analysis):"),
    'pick_asset': ("📍 {cat}\nاختر الأصل (أو اكتب الرمز يدوياً):", "📍 {cat}\nChoose the asset (or type the symbol):"),
    'send_chart': (
        "📊 **جاهز للتحليل**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 أرسل صورة الشارت:",
        "📊 **Ready**\n💎 {asset} | ⚙️ {candle} | 🎯 {tt} | {mode}\n\n📤 Send the chart image:",
    ),
    'another_chart': ("🔽 أرسل صورة أخرى.", "🔽 Send another image."),
    'send_image': ("📤 أرسل صورة الشارت.", "📤 Send the chart image."),
    'analyzing': ("🧠 **جاري تحليل الشارت...**\n⏳ 10-30 ثانية", "🧠 **Analyzing the chart...**\n⏳ 10-30 seconds"),
    'sub_required': ("⚠️ التحليل للمشتركين فقط.\n\n🔑 فعّل اشتراكك: /activate\n🛒 أو اشترِ من المتجر.", "⚠️ Analysis is for subscribers only.\n\n🔑 Activate: /activate\n🛒 Or buy from the store."),
    'trial_over': ("🎁 انتهت تحليلاتك التجريبية المجانية.\n\n🔑 فعّل اشتراكاً: /activate\n🛒 أو اشترِ من المتجر.", "🎁 Your free trial analyses are over.\n\n🔑 Activate: /activate\n🛒 Or buy from the store."),
    'daily_limit': ("⛔ بلغت حدك اليومي ({limit} {what}) لباقة {plan}.\nيتجدد غداً (UTC) أو ارفع باقتك.", "⛔ You reached your daily limit ({limit} {what}) for {plan}.\nIt resets tomorrow (UTC) or upgrade your plan."),
    'feature_off': ("🚧 هذه الميزة غير متاحة لك حالياً.", "🚧 This feature is not available to you right now."),
    'analyzing_rec': ("📈 **جاري إعداد التوصية...**\n⏳ 10-30 ثانية", "📈 **Preparing the signal...**\n⏳ 10-30 seconds"),
    'chat_free_note': ("ℹ️ متبقي لك {n} رسالة مجانية اليوم. للمزيد: /activate", "ℹ️ {n} free message(s) left today. For more: /activate"),
    'blocked': ("🚫 حسابك محظور. تواصل مع الإدارة.", "🚫 Your account is blocked. Contact support."),
    'img_fail': ("❌ فشل قراءة الصورة. حاول مرة أخرى.", "❌ Could not read the image. Try again."),
    'img_invalid': ("⚠️ الصورة غير صالحة للتحليل.\nأرسل لقطة أوضح تظهر فيها الشموع والأسعار والوقت.", "⚠️ The image is not valid for analysis.\nSend a clearer screenshot showing candles, prices and time."),
    'err_auth': ("❌ خطأ في مفتاح مزوّد الذكاء الاصطناعي. تم إبلاغ الإدارة.", "❌ AI provider key error. Admin notified."),
    'err_quota': ("❌ رصيد مزوّد الذكاء الاصطناعي منتهٍ. تم إبلاغ الإدارة.", "❌ AI provider quota exhausted. Admin notified."),
    'err_rate': ("⏳ المزوّد مشغول حالياً. أعد المحاولة بعد قليل.", "⏳ Provider is busy. Try again shortly."),
    'err_server': ("⚠️ خطأ مؤقت من المزوّد. أعد المحاولة.", "⚠️ Temporary provider error. Try again."),
    'err_network': ("⚠️ مشكلة اتصال. أعد المحاولة.", "⚠️ Network problem. Try again."),
    'err_empty': ("⚠️ رد فارغ من النموذج. أعد المحاولة.", "⚠️ Empty model response. Try again."),
    'err_bad': ("⚠️ الطلب غير مقبول (ربما الصورة كبيرة). جرّب صورة أخرى.", "⚠️ Request rejected (image maybe too large). Try another."),
    'err_unknown': ("❌ تعذر إكمال التحليل حالياً. أعد المحاولة.", "❌ Could not complete the analysis. Try again."),
    'act_prompt': (
        "🔑 **تفعيل الاشتراك**\n\nأرسل كود التفعيل:\nمثال: `OBEIDA-XXXX-XXXX`\n\nأو اضغط إلغاء.",
        "🔑 **Activate subscription**\n\nSend your activation code:\nExample: `OBEIDA-XXXX-XXXX`\n\nOr tap Cancel.",
    ),
    'act_ok': (
        "🎉 **تم تفعيل اشتراكك بنجاح!**\n\n💎 الباقة: {plan}\n⏳ المدة: {name}\n📅 ينتهي: {end}\n✅ الكود: `{code}`\n\n🚀 استمتع بكل الميزات.",
        "🎉 **Subscription activated!**\n\n💎 Plan: {plan}\n⏳ Duration: {name}\n📅 Ends: {end}\n✅ Code: `{code}`\n\n🚀 Enjoy all features.",
    ),
    'act_locked': ("⛔ محاولات خاطئة كثيرة. انتظر {m} دقيقة.", "⛔ Too many wrong attempts. Wait {m} min."),
    'act_retry': ("{msg}\n\nأعد المحاولة أو اضغط إلغاء.", "{msg}\n\nTry again or tap Cancel."),
    'promo_days': ("🎁 تمت إضافة {n} يوم إلى اشتراكك. ينتهي: {end}", "🎁 {n} day(s) added to your subscription. Ends: {end}"),
    'promo_points': ("🎁 تمت إضافة {n} نقطة إلى رصيدك.", "🎁 {n} points added to your balance."),
    'promo_percent': ("🎟 تم حفظ خصم {n}% لتجديدك القادم.", "🎟 {n}% discount saved for your next renewal."),
    'promo_bad': ("❌ الكود غير صالح أو مستخدم.", "❌ Invalid or already used code."),
    'settings_hub': (
        "⚙️ **الإعدادات**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}",
        "⚙️ **Settings**\n\n⏱ {candle} | 🎯 {tt}\n{mode}\n🌍 {tz}\n🌐 {lng}",
    ),
    'candle_prompt': ("⏱ اختر سرعة الشموع:", "⏱ Choose candle speed:"),
    'time_prompt': ("✅ {c}\n\n🎯 اختر مدة الصفقة:", "✅ {c}\n\n🎯 Choose the trade duration:"),
    'saved': ("✅ تم الحفظ.", "✅ Saved."),
    'bad_choice': ("❌ خيار غير صحيح.", "❌ Invalid choice."),
    'mode_prompt': (
        "🛡️ اختر وضع التحليل:\n• عادي: تحليل كامل\n• حذر: إشارات أقل وأكثر تحفظاً.",
        "🛡️ Choose analysis mode:\n• Normal: full analysis\n• Cautious: fewer, stricter signals.",
    ),
    'tz_prompt': ("🌍 اختر منطقتك الزمنية أو اكتبها.\nالحالية: {cur}", "🌍 Pick your timezone or type it.\nCurrent: {cur}"),
    'tz_bad': ("❌ منطقة زمنية غير معروفة. مثال: Asia/Riyadh", "❌ Unknown timezone. Example: Asia/Riyadh"),
    'lang_prompt': ("🌐 اختر اللغة / Choose language:", "🌐 Choose language / اختر اللغة:"),
    'chat_prompt': ("💬 **وضع الدردشة**\n\nأرسل سؤالك أو اضغط إيقاف:", "💬 **Chat mode**\n\nSend your question or tap Stop:"),
    'chat_only_sub': ("⚠️ الدردشة للمشتركين فقط.", "⚠️ Chat is for subscribers only."),
    'chat_limit': ("⛔ بلغت حد الدردشة اليومي ({limit}).", "⛔ You reached the daily chat limit ({limit})."),
    'thinking': ("🤔 أفكر...", "🤔 Thinking..."),
    'chat_err': ("❌ تعذر الرد الآن. أعد المحاولة.", "❌ Could not reply now. Try again."),
    'rec_menu': ("📈 **نظام التوصيات**\n\nاختر القسم:", "📈 **Signals**\n\nChoose a category:"),
    'rec_pick': ("📍 {cat}\nاختر الأصل:", "📍 {cat}\nChoose the asset:"),
    'rec_fetch': ("📸 سحب شارت {symbol} ({frames})...", "📸 Fetching {symbol} chart ({frames})..."),
    'rec_fail': ("❌ فشل سحب الشارت. حاول لاحقاً.", "❌ Could not fetch the chart. Try later."),
    'rec_next': ("🔽 اختر قسماً آخر:", "🔽 Choose another category:"),
    'unknown': ("❌ خيار غير معروف.", "❌ Unknown option."),
    'support_prompt': ("🆘 **الدعم الفني**\n\nأرسل رسالتك (أو اضغط إلغاء):", "🆘 **Support**\n\nSend your message (or tap Cancel):"),
    'support_off': ("⚠️ الدعم معطل حالياً.", "⚠️ Support is disabled right now."),
    'support_sent': ("✅ تم إرسال رسالتك (#{tid}).", "✅ Your message was sent (#{tid})."),
    'channel_txt': ("📢 **قناتنا الرسمية:**\n\n{ch}\n🔗 {url}", "📢 **Our official channel:**\n\n{ch}\n🔗 {url}"),
    'account': (
        "👤 **تفاصيل حسابك**\n\n🆔 ID: `{uid}`\n📛 الاسم: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 الاشتراك: {sub}{end}\n📈 تحليلات اليوم: {au}/{al}\n📉 توصيات اليوم: {ru}/{rl}\n💬 دردشات اليوم: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {an} | دردشات: {ch} | توصيات: {rc}\n🎯 نتائج: ✅ {w} | ❌ {l} | ➖ {d} | نسبة النجاح: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ نقاطك: **{pts}** | 👥 إحالات: **{refs}**\n{disc}",
        "👤 **Your account**\n\n🆔 ID: `{uid}`\n📛 Name: {name}\n🔗 Username: @{uname}\n━━━━━━━━━━━━━━━━━━\n💎 Subscription: {sub}{end}\n📈 Analyses today: {au}/{al}\n📉 Signals today: {ru}/{rl}\n💬 Chats today: {cu}/{cl}\n{trial}━━━━━━━━━━━━━━━━━━\n📊 Analyses: {an} | Chats: {ch} | Signals: {rc}\n🎯 Results: ✅ {w} | ❌ {l} | ➖ {d} | Win rate: {wr}\n━━━━━━━━━━━━━━━━━━\n⭐ Points: **{pts}** | 👥 Referrals: **{refs}**\n{disc}",
    ),
    'referral': (
        "👥 **نظام الإحالة**\n\n⭐ نقاطك: {pts}\n👥 إحالاتك: {refs}\n🎁 مكافأة كل إحالة: {rp} نقطة\n\n🏅 **المكافآت المتدرجة:**\n{tiers}\n\n🔗 رابطك:\n`{link}`",
        "👥 **Referral system**\n\n⭐ Points: {pts}\n👥 Referrals: {refs}\n🎁 Reward per referral: {rp} point\n\n🏅 **Tier rewards:**\n{tiers}\n\n🔗 Your link:\n`{link}`",
    ),
    'redeem': (
        "🎁 **استبدال النقاط باشتراك**\n\n⭐ رصيدك: {pts}\n💱 سعر الساعة: {cost} نقطة\n💎 كود تجريبي (3 ساعات): 5 نقاط\n\nاختر:",
        "🎁 **Redeem points for subscription time**\n\n⭐ Balance: {pts}\n💱 Hour price: {cost} points\n💎 Trial code (3h): 5 points\n\nChoose:",
    ),
    'redeem_ok': ("✅ تم استبدال {cost} نقطة بـ {hours}. ينتهي: {end}", "✅ Redeemed {cost} points for {hours}. Ends: {end}"),
    'redeem_fail': ("❌ رصيدك غير كافٍ.", "❌ Not enough points."),
    'top_title': ("🏆 **المتصدرون — {kind}**\n━━━━━━━━━━━━━━━━━━\n", "🏆 **Leaderboard — {kind}**\n━━━━━━━━━━━━━━━━━━\n"),
    'top_empty': ("لا توجد بيانات بعد.", "No data yet."),
    'calc_cap': ("🧮 **حاسبة حجم الصفقة**\n\n💰 أدخل رأس المال (رقم):", "🧮 **Position size calculator**\n\n💰 Enter your capital (number):"),
    'calc_risk': ("⚠️ أدخل نسبة المخاطرة % (مثال 1):", "⚠️ Enter risk % per trade (e.g. 1):"),
    'calc_entry': ("📍 أدخل سعر الدخول:", "📍 Enter the entry price:"),
    'calc_sl': ("🛑 أدخل سعر وقف الخسارة:", "🛑 Enter the stop-loss price:"),
    'calc_bad': ("❌ رقم غير صالح. أعد الإدخال:", "❌ Invalid number. Try again:"),
    'calc_result': (
        "🧮 **نتيجة الحاسبة**\n━━━━━━━━━━━━━━━━━━\n💰 رأس المال: {cap}\n⚠️ المخاطرة: {risk}% = {amt}\n📍 الدخول: {entry} | 🛑 الوقف: {sl}\n📏 المسافة: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 الحجم: **{units}** وحدة\n🎚 ≈ **{lots}** لوت\n{tps}\n⚠️ تقريبي: قيمة النقطة تختلف.",
        "🧮 **Calculator result**\n━━━━━━━━━━━━━━━━━━\n💰 Capital: {cap}\n⚠️ Risk: {risk}% = {amt}\n📍 Entry: {entry} | 🛑 SL: {sl}\n📏 Distance: {dist}\n━━━━━━━━━━━━━━━━━━\n📦 Size: **{units}** units\n🎚 ≈ **{lots}** lots\n{tps}\n⚠️ Approximate: pip value varies.",
    ),
    'history_empty': ("لا توجد إشارات بعد.", "No signals yet."),
    'history_title': ("📜 **آخر إشاراتك**\n━━━━━━━━━━━━━━━━━━\n", "📜 **Your latest signals**\n━━━━━━━━━━━━━━━━━━\n"),
    'copy_hdr': ("📋 **انسخ النص:**\n\n{t}", "📋 **Copy the text:**\n\n{t}"),
    'expiry_3d': ("⏳ **تنبيه:** اشتراكك ({name}) ينتهي خلال {h} ساعة ({end}).\n🔑 جدّد: /activate", "⏳ **Heads-up:** your subscription ({name}) ends in {h}h ({end}).\n🔑 Renew: /activate"),
    'expiry_1d': ("⚠️ **اشتراكك ({name}) ينتهي خلال {h} ساعة!**\n📅 {end}\n🔑 جدّد الآن: /activate", "⚠️ **Your subscription ({name}) ends in only {h}h!**\n📅 {end}\n🔑 Renew now: /activate"),
    'expired': ("⌛ انتهى اشتراكك. جدّد عبر /activate", "⌛ Your subscription has ended. Renew via /activate"),
    'news_warn': (
        "📰 **تحذير أخبار:** خبر عالي التأثير ({cur}) «{title}» بعد {m} دقيقة.",
        "📰 **News warning:** high-impact {cur} event «{title}» in {m} min.",
    ),
    'news_past': (
        "📰 **تنبيه:** خبر عالي التأثير ({cur}) «{title}» صدر قبل {m} دقيقة.",
        "📰 **Notice:** high-impact {cur} event «{title}» released {m} min ago.",
    ),
    # ─── المتجر ───
    'store_intro': (
        "🛒 **المتجر**\n\nاختر الباقة للشراء عبر USDT أو تواصل مع الإدارة:\n💵 الأسعار:\n• يوم: 3 USDT\n• أسبوع: 10 USDT\n• أسبوعان: 18 USDT\n• شهر: 30 USDT\n\nاختر:",
        "🛒 **Store**\n\nChoose a plan to buy with USDT or contact support:\n💵 Prices:\n• Day: 3 USDT\n• Week: 10 USDT\n• Biweek: 18 USDT\n• Month: 30 USDT\n\nChoose:",
    ),
    'store_paid': ("✅ تم استلام الدفع! كودك:\n`{code}`\n💎 {plan} — {name}", "✅ Payment received! Your code:\n`{code}`\n💎 {plan} — {name}"),
    'store_pending': ("⏳ بانتظار الدفع...\n💰 المبلغ: {amount} USDT\n📮 العنوان:\n`{address}`\n\nسيتم إرسال الكود تلقائياً بعد التأكيد.", "⏳ Awaiting payment...\n💰 Amount: {amount} USDT\n📮 Address:\n`{address}`\n\nYou'll receive the code automatically after confirmation."),
    'store_error': ("❌ خطأ في المتجر. حاول لاحقاً أو تواصل مع الإدارة.", "❌ Store error. Try later or contact support."),
    # ─── التوصية الآلية ───
    'auto_signal_intro': (
        "📈 **التوصية الآلية**\n\nهل تريد أن يبحث البوت تلقائياً عن صفقات مناسبة ويرسلها لك؟\n\n⚙️ اختر الإعدادات:",
        "📈 **Auto Signals**\n\nWant the bot to search for signals automatically and send them to you?\n\n⚙️ Configure:",
    ),
    'auto_signal_enabled': ("✅ التوصية الآلية مفعّلة. الفاصل: {n} دقيقة.", "✅ Auto signals enabled. Interval: {n} min."),
    'auto_signal_disabled': ("⏸ التوصية الآلية متوقفة.", "⏸ Auto signals disabled."),
    # ─── المسابقات ───
    'contest_intro': ("🏆 **المسابقات**\n\nاختر:", "🏆 **Contests**\n\nChoose:"),
    'contest_registered': ("✅ تم تسجيلك باسم «{name}».", "✅ Registered as «{name}»."),
    'contest_already': ("⚠️ سجلت مسبقاً.", "⚠️ Already registered."),
    'contest_ended': ("⌛ انتهت المسابقة.", "⌛ Contest ended."),
    'contest_vote_ok': ("✅ تم تصويتك.", "✅ Vote counted."),
    'contest_vote_dup': ("⚠️ صوّت مسبقاً.", "⚠️ Already voted."),
    # ─── المساعدة ───
    'help_menu': ("📖 **مركز المساعدة**\n\nاختر ما تريد شرحه:", "📖 **Help Center**\n\nChoose a topic:"),
    'help_chart': ("📊 **شرح تحليل الشارت**\n\n1️⃣ اضغط «📊 تحليل شارت»\n2️⃣ أرسل صورة الشارت مباشرة\n3️⃣ انتظر 10-30 ثانية\n4️⃣ ستحصل على: القرار + الدخول + الوقف + TP1/2/3 + الثقة\n\n💡 نصائح:\n• استخدم شارت واضح\n• تأكد من ظهور الأسعار\n• الفريم المختار من الإعدادات", "📊 **Chart Analysis Guide**\n\n1️⃣ Tap «📊 Analyze Chart»\n2️⃣ Send the chart image directly\n3️⃣ Wait 10-30 seconds\n4️⃣ You'll get: Decision + Entry + SL + TP1/2/3 + Confidence\n\n💡 Tips:\n• Use a clear chart\n• Make sure prices are visible\n• Timeframe from settings"),
    'help_signals': ("📈 **شرح التوصيات**\n\n• التوصية العادية: من تحليل الصورة\n• التوصية الآلية: بحث مستمر (اختياري)\n• التوصية خاصة بك فقط\n• الأدمن يمكنه نشرها بالقناة\n\n⚙️ الإعدادات:\n• الفاصل الزمني\n• الفريم\n• الأصول المفضلة\n• حد الثقة", "📈 **Signals Guide**\n\n• Manual signal: from image analysis\n• Auto signal: continuous search (optional)\n• Your signal is private\n• Admin can publish to channel\n\n⚙️ Settings:\n• Time interval\n• Timeframe\n• Preferred assets\n• Min confidence"),
    'help_buttons': ("🎛️ **شرح الأزرار**\n\n📊 تحليل شارت: تحليل صورة\n💬 دردشة: محادثة مع AI\n🧮 حاسبة: حجم الصفقة\n⚙️ الإعدادات: الفريم، اللغة، المنطقة\n👤 حسابي: تفاصيل اشتراكك\n🛒 المتجر: شراء USDT\n🎁 استبدال: نقاط → اشتراك\n🏆 متصدرون: أفضل المستخدمين\n📜 سجلي: إشاراتك السابقة\n👥 إحالة: رابطك\n🆘 دعم: تواصل معنا\n📢 قناة: قناتنا الرسمية", "🎛️ **Buttons Guide**\n\n📊 Analyze Chart: image analysis\n💬 Chat: talk to AI\n🧮 Calculator: position size\n⚙️ Settings: timeframe, language, timezone\n👤 Account: your subscription\n🛒 Store: buy with USDT\n🎁 Redeem: points → subscription\n🏆 Leaderboard: top users\n📜 History: your signals\n👥 Referral: your link\n🆘 Support: contact us\n📢 Channel: our official channel"),
}

# ══════════════════════════════════════════════════════════════════════
# 18) أسماء الجلسات والتقلب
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


def tr(key, lang='ar', **kw):
    """ترجمة رسالة مع تنسيق."""
    v = M.get(key)
    if not v:
        return key
    s = v[1] if lang == 'en' else v[0]
    return s.format(**kw) if kw else s


# ══════════════════════════════════════════════════════════════════════
# 19) البروميت (ثنائي اللغة)
# ══════════════════════════════════════════════════════════════════════
L = {
    'ar': dict(
        tech='📊 **التحليل الفني:**', protocol='بروتوكول الفشل الذاتي', valid='الصورة صالحة',
        invalid='الصورة غير صالحة - يرجى إرسال صورة أوضح', asset_seen='الأصل في الصورة',
        platform_time='الوقت على المنصة', structure='حالة الهيكل', liquidity='خريطة السيولة', pattern='نمط الشموع',
        execs='🎯 **الإشارة التنفيذية:**', recs='🎯 **التوصية:**', price='السعر الحالي', candle_state='حالة الشمعة',
        decision='القرار الفني', strength='قوة الإشارة', entry_type='نوع الدخول', entry_time='وقت الدخول',
        targets='💰 **الأهداف والوقف:**', entry='نقطة الدخول', tp1='TP1', tp2='TP2', tp3='TP3', sl='وقف الخسارة',
        risk='⚠️ **المخاطر:**', conf='مستوى الثقة', trap='تنبيه فخ السيولة', timing='⏳ **التوقيت:**',
        duration='المدة المتوقعة', reason='السبب'
    ),
    'en': dict(
        tech='📊 **Technical analysis:**', protocol='Self-check protocol', valid='Image valid',
        invalid='Image invalid - please send a clearer image', asset_seen='Asset in image',
        platform_time='Platform time', structure='Structure', liquidity='Liquidity map', pattern='Candle pattern',
        execs='🎯 **Execution signal:**', recs='🎯 **Recommendation:**', price='Current price', candle_state='Candle state',
        decision='Technical decision', strength='Signal strength', entry_type='Entry type', entry_time='Entry timing',
        targets='💰 **Targets & stop:**', entry='Entry point', tp1='TP1', tp2='TP2', tp3='TP3', sl='Stop loss',
        risk='⚠️ **Risk:**', conf='Confidence level', trap='Liquidity trap alert', timing='⏳ **Timing:**',
        duration='Expected duration', reason='Reason'
    ),
}

H = {
    'ar': dict(
        title_a='تحليل شارت Obeida V' + VERSION, title_r='توصية Obeida V' + VERSION,
        asset='الأصل', frame='الفريم', type='نوع الصفقة', session='الجلسة',
        channel='القناة', disclaimer='⚠️ إدارة رأس المال واجبة — ليست نصيحة مالية.',
        caution='🛡️ وضع الحذر', rr='نسبة R:R',
        bad_levels='⚠️ المستويات المقترحة غير منطقية — لا تدخل قبل التحقق.',
        generic='من الصورة', counted_no='ℹ️ لم يُحتسب من رصيدك: لا توجد إشارة واضحة.'
    ),
    'en': dict(
        title_a='Obeida Chart Analysis V' + VERSION, title_r='Obeida Signal V' + VERSION,
        asset='Asset', frame='Timeframe', type='Trade type', session='Session',
        channel='Channel', disclaimer='⚠️ Manage your capital — not financial advice.',
        caution='🛡️ Cautious mode', rr='R:R',
        bad_levels='⚠️ Suggested levels look illogical — verify before entry.',
        generic='from image', counted_no='ℹ️ Not counted against your quota: no clear signal.'
    ),
}

DEC_LABEL = {
    'buy': ('شراء 🟢', 'Buy 🟢'),
    'sell': ('بيع 🔴', 'Sell 🔴'),
    'wait': ('انتظار 🟡', 'Wait 🟡'),
}

WHAT_LABEL = {
    'analysis': ('تحليل', 'analyses'),
    'rec': ('توصية', 'signals'),
}


def lab_re(key):
    """يعيد regex للعثور على تسمية معينة (عربي أو إنجليزي)."""
    return '|'.join(re.escape(x) for x in {L['ar'][key], L['en'][key]})


def _example(kind, lang):
    """مثال تنسيق (أرقامه وهمية) — يُثبّت أسلوب الرد."""
    l = L[lang]
    ar = lang == 'ar'
    tp = [("سيولة قريبة", "مقاومة رئيسية", "سيولة خارجية"), ("near liquidity", "main resistance", "external liquidity")][0 if ar else 1]
    rec = (
        f"• **{l['protocol']}:** {l['valid']}\n{l['recs']}\n"
        f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n"
        f"• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
        f"• **{l['price']}:** 1.1992\n• **{l['entry']}:** 1.1990\n"
        f"• 🎯 **TP1:** 1.2020\n• 🎯 **TP2:** 1.2060\n• 🎯 **TP3:** 1.2100\n"
        f"• 🛑 **{l['sl']}:** 1.1955\n"
        f"• **{l['conf']}:** 74\n"
        f"• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}\n"
        f"• **{l['reason']}:** {'كسر هيكلي صاعد وإعادة اختبار الدعم' if ar else 'Bullish BOS, support retest'}"
    )
    if kind == 'rec':
        return rec
    return (
        f"{l['tech']}\n"
        f"• **{l['protocol']}:** {l['valid']}\n"
        f"• **{l['platform_time']}:** 13:54\n"
        f"• **{l['structure']}:** {'صاعد؛ قمم وقيعان أعلى' if ar else 'Bullish; higher highs/lows'}\n"
        f"• **{l['liquidity']}:** {'BSL فوق 1.2020 / SSL تحت 1.1950' if ar else 'BSL above 1.2020 / SSL below 1.1950'}\n"
        f"• **{l['pattern']}:** {'ابتلاع شرائي عند الدعم' if ar else 'Bullish engulfing at support'}\n\n"
        f"{l['execs']}\n"
        f"• **{l['price']}:** 1.1992\n"
        f"• **{l['candle_state']}:** {'مفتوحة خضراء' if ar else 'Open, green'}\n"
        f"• **{l['decision']}:** {'شراء 🟢' if ar else 'Buy 🟢'}\n"
        f"• **{l['strength']}:** {'عالية 🔥' if ar else 'High 🔥'}\n"
        f"• **{l['entry_type']}:** {'إعادة اختبار' if ar else 'Retest'}\n"
        f"• **{l['entry_time']}:** {'بعد إغلاق الشمعة' if ar else 'After candle close'}\n\n"
        f"{l['targets']}\n"
        f"• **{l['entry']}:** 1.1990\n"
        f"• 🎯 **TP1:** 1.2020 — {tp[0]}\n• 🎯 **TP2:** 1.2060 — {tp[1]}\n• 🎯 **TP3:** 1.2100 — {tp[2]}\n"
        f"• 🛑 **{l['sl']}:** 1.1955 — {'تحت آخر قاع هيكلي' if ar else 'below last swing low'}\n\n"
        f"{l['risk']}\n• **{l['conf']}:** 74\n• **{l['trap']}:** {'غير نشط' if ar else 'inactive'}\n\n"
        f"{l['timing']}\n• **{l['duration']}:** {'10-15 دقيقة' if ar else '10-15 min'}"
    )


def build_prompt(symbol, frames, trade_time, session, lang, mode, n_images, tz='UTC', kind='analysis', market=None):
    """يبني البروميت للنموذج."""
    l = L[lang]
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    multi = ''
    if n_images > 1:
        multi = (
            f"\n📚 الصور المرفقة ({n_images}) هي نفس الأصل بفريمات مختلفة بالترتيب: {', '.join(frames)}. "
            f"الفريم الأعلى يحدد الاتجاه والسيولة والأدنى يحدد توقيت الدخول؛ ولا تتجاهل أي صورة."
        )
    caution = ''
    if mode == 'caution':
        caution = (
            "\n🛡️ **وضع الحذر:** لا تعطِ شراء/بيع إلا إذا كانت الثقة ≥ 75 والمساحة حتى TP1 ≥ 1.5 ضعف المخاطرة؛ "
            "وإلا اجعل القرار احتفاظ. اجعل الوقف محافظاً."
        )
    lang_rule = '' if lang == 'ar' else "\n🌐 Write the ENTIRE answer in English with exactly the English labels shown in the example."
    seen = ''
    if kind == 'analysis' and symbol == 'CHART':
        seen = f"\n- أضف بعد سطر «{l['protocol']}» سطراً **{l['asset_seen']}:** باسم الأصل والفريم كما يظهران في الصورة."
    what = ("توصية تنفيذية مختصرة جاهزة للدخول" if kind == 'rec' else "تحليل فني منظم للشارت")
    market_line = market_prompt_line(market)
    return f"""أنت محلل أسواق محترف (SMC / Wyckoff / Price Action). المطلوب: {what}.

📋 **بيانات الجلسة:** الأصل: {symbol} | الفريم/الفريمات: {', '.join(frames)} | نوع الصفقة: {dur}
الجلسة: {session['session']} ({session['utc_time']}) — التقلب: {session['volatility']} | منطقة المستخدم: {tz}{market_line}{multi}{caution}{lang_rule}

🧭 **قواعد القرار (إلزامية):**
1) إذا كانت الصورة صالحة فيجب أن تعطي **اتجاهاً (شراء أو بيع) مع أرقام كاملة**: دخول ووقف وTP1 وTP2 وTP3 وثقة رقمية.
2) «احتفاظ» مسموح فقط إذا كان السعر في نطاق عرضي ضيق بلا أي ميل؛ وحتى حينها اكتب خطة مشروطة بأرقام.
3) عدم اليقين **يخفّض رقم الثقة** ولا يلغي الإشارة. الثقة رقم دائماً (0-100).
4) الأرقام من محور السعر الظاهر في الصورة: الوقف خلف آخر قمة/قاع هيكلي، والأهداف عند أقرب سيولة/مقاومة/دعم ظاهرة.
5) لا تكتب «—» إلا لرقم غير مقروء فعلاً. لا تخترع أسعاراً غير ظاهرة.
6) الزخم وحده ليس أماناً: الشموع القوية عند قمة/قاع قد تعني استنفاداً؛ الذيول الطويلة = رفض سعري.
7) إن كانت الصورة غير صالحة اكتب سطر «{l['protocol']}» بقيمة «{l['invalid']}» فقط.

✍️ **الأسلوب:** كل سطر قصير (حتى 15 كلمة)، بلا فقرات، بلا شرح خارج التنسيق.{seen}
📌 هذا مثال للتنسيق فقط (أرقامه وهمية ولا تُنسخ):
━━━━━━━━━━━━━━━━━━
{_example(kind, lang)}
━━━━━━━━━━━━━━━━━━
اكتب الآن إجابتك بنفس التنسيق باستخدام أرقام الصورة الفعلية.
"""


def market_prompt_line(market):
    """سطر بيانات السوق في البروميت (اختياري)."""
    if not market:
        return ''
    try:
        return (
            f"\n📡 **بيانات السوق الفعلية (موثوقة ومحسوبة بالكود):** آخر سعر {market['last']:.5f} | "
            f"ATR(14)={market['atr']:.5f} ({market['atr_pct']:.3f}%) | "
            f"أعلى/أدنى آخر 50 شمعة: {market['hi']:.5f}/{market['lo']:.5f}. "
            f"استخدمها لمعايرة محور السعر وواقعية الوقف والأهداف."
        )
    except Exception:
        return ''


def build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind='analysis', seen=None):
    """يبني رأس رسالة التحليل."""
    h = H[lang]
    emoji = {'buy': '🟢', 'sell': '🔴'}.get(decision, '🟡')
    dur = DURATION_LABELS.get(trade_time, (trade_time, trade_time))[1 if lang == 'en' else 0]
    shown = (seen or h['generic']) if symbol == 'CHART' else translate_symbol(symbol, lang)
    icon = '📊' if kind == 'analysis' else '📈'
    lines = [
        f"{emoji} {icon} **{h['title_a'] if kind == 'analysis' else h['title_r']}** {emoji}",
        "━━━━━━━━━━━━━━━━━━",
        f"💎 **{h['asset']}:** {shown}",
        f"⏱️ **{h['frame']}:** {', '.join(frames)}",
        f"🎯 **{h['type']}:** {dur}",
        f"🌍 **{h['session']}:** {session['session']} — {session['volatility']}",
        f"🕐 **UTC:** {session['utc_time']} | **{tz}:** {session['local_time']}",
    ]
    if mode == 'caution':
        lines.append(h['caution'])
    lines.append("━━━━━━━━━━━━━━━━━━")
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════
# 20) قوالب الإذاعة الافتراضية
# ══════════════════════════════════════════════════════════════════════
DEFAULT_BC_TEMPLATES = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /activate."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت."),
}


# ══════════════════════════════════════════════════════════════════════
# 21) أعلام الميزات (Feature Flags)
# ══════════════════════════════════════════════════════════════════════
ALL_PLAN_KEYS = ['basic', 'pro', 'vip', 'trial']

FLAG_DEFS = {
    'chat': ('💬 الدردشة', 'all'),
    'calc': ('🧮 حاسبة الحجم', 'all'),
    'redeem': ('🎁 استبدال النقاط', 'all'),
    'leaderboard': ('🏆 المتصدرون', 'all'),
    'draw_levels': ('🖼 رسم المستويات', 'pro,vip'),
    'multi_timeframe': ('📚 تعدد الفريمات', 'all'),
    'models_detail': ('🔍 تفاصيل النماذج', 'vip'),         # ⚙️ VIP فقط (مخفي افتراضياً)
    'news_alerts': ('📰 تحذيرات الأخبار', 'all'),
    'market_data': ('📡 بيانات السوق الفعلية', 'all'),
    'no_trade_filter': ('🚫 فلتر عدم التداول', 'all'),
    'store': ('🛒 المتجر', 'all'),
    'auto_signals': ('📈 التوصية الآلية', 'all'),
    'contests': ('🏆 المسابقات', 'all'),
}


# ══════════════════════════════════════════════════════════════════════
# 22) أدوات الوقت
# ══════════════════════════════════════════════════════════════════════
def parse_when(text, tzname='UTC', now_utc=None):
    """
    يحوّل نص الوقت إلى UTC (datetime بدون tzinfo) أو None.
    الصيغ: +30m / +2h / +1d  —  HH:MM  —  YYYY-MM-DD HH:MM
    """
    text = (text or '').strip()
    now_utc = now_utc or datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        tz = pytz.timezone(tzname)
    except Exception:
        tz = pytz.UTC

    def localize(naive):
        return tz.localize(naive) if hasattr(tz, 'localize') else naive.replace(tzinfo=tz)

    m = re.fullmatch(r'\+\s*(\d+)\s*([mhd])', text.lower())
    if m:
        n, u = int(m.group(1)), m.group(2)
        delta = timedelta(minutes=n) if u == 'm' else timedelta(hours=n) if u == 'h' else timedelta(days=n)
        return now_utc + delta
    try:
        m = re.fullmatch(r'(\d{1,2}):(\d{2})', text)
        if m:
            local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
            naive = local_now.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0, tzinfo=None)
            cand = localize(naive)
            if cand <= local_now:
                cand = localize(naive + timedelta(days=1))
        else:
            cand = localize(datetime.strptime(text, '%Y-%m-%d %H:%M'))
        return cand.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


def now_iso():
    return datetime.now().isoformat()


def utc_day():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d')


# ══════════════════════════════════════════════════════════════════════
# 23) التحقق من التهيئة
# ══════════════════════════════════════════════════════════════════════
def verify_config():
    """يتحقق من التهيئة الأساسية."""
    issues = []
    if not TOKEN or ':' not in TOKEN:
        issues.append("TOKEN غير صالح")
    if not API_KEY:
        issues.append("MISTRAL_KEY غير مضبوط")
    if not ANALYSIS_MODELS:
        issues.append("ANALYSIS_MODELS فارغة")
    if issues:
        raise ValueError("❌ مشاكل التهيئة:\n- " + "\n- ".join(issues))
    return True
