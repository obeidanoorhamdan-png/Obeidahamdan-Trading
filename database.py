"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   Obeida Trading Bot — Database Layer                                ║
║   طبقة قواعد البيانات (Supabase + SQLite للتوافق)                    ║
║                                                                      ║
║   Version: 9.2                                                       ║
║   يستورد من: config.py فقط                                           ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import string
import threading
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from config import (
    ADMIN_ID, ALL_PLAN_KEYS, DATABASE_URL, DB_NAME, DEFAULT_CHANNELS, DEFAULT_PLAN,
    DEFAULT_SETTINGS, FLAG_DEFS, SCHEMA_MAIN, SCHEMA_SUB, SETTINGS_META,
    SUB_DB, SUBSCRIPTION_TYPES, SUPABASE_KEY, SUPABASE_URL, TRADE_TIMES,
    USE_SUPABASE, now_iso, utc_day,
)

log = logging.getLogger("obeida.db")


# ══════════════════════════════════════════════════════════════════════
# 1) الاتصال بقاعدة البيانات
# ══════════════════════════════════════════════════════════════════════
class DBPool:
    """
    مدير اتصالات موحّد:
    - Supabase → اتصال PostgreSQL عبر psycopg2 (pool بسيط)
    - SQLite → ملف محلي (توافق خلفي)
    """
    _pg_pool = None
    _pg_lock = threading.Lock()
    _pg_available = None

    @classmethod
    def _check_pg(cls):
        """هل psycopg2 متاح؟"""
        if cls._pg_available is not None:
            return cls._pg_available
        try:
            import psycopg2  # noqa
            cls._pg_available = True
        except ImportError:
            cls._pg_available = False
        return cls._pg_available

    @classmethod
    def _get_pg_pool(cls):
        """يحصل على pool بسيط (singleton)."""
        if cls._pg_pool is not None:
            return cls._pg_pool
        with cls._pg_lock:
            if cls._pg_pool is not None:
                return cls._pg_pool
            if not cls._check_pg():
                return None
            url = DATABASE_URL
            if not url and SUPABASE_URL and SUPABASE_KEY:
                # بناء DATABASE_URL من Supabase URL (افتراضي: pooler)
                ref = SUPABASE_URL.replace("https://", "").split(".")[0]
                url = f"postgresql://postgres.{ref}:{SUPABASE_KEY}@aws-0-eu-central-1.pooler.supabase.com:6543/postgres"
            if not url:
                return None
            try:
                import psycopg2.pool
                cls._pg_pool = psycopg2.pool.SimpleConnectionPool(1, 10, dsn=url)
                log.info("✅ PostgreSQL pool ready (Supabase)")
            except Exception as e:
                log.warning("PostgreSQL pool failed: %s — falling back to SQLite", e)
                cls._pg_pool = None
            return cls._pg_pool

    @classmethod
    def is_postgres(cls):
        return cls._get_pg_pool() is not None


# متغير للتحقق السريع
def using_postgres():
    return DBPool.is_postgres()


# ══════════════════════════════════════════════════════════════════════
# 2) سياق اتصال موحّد (SQLite + PostgreSQL)
# ══════════════════════════════════════════════════════════════════════
@contextmanager
def db_conn(db_name=None):
    """
    يعيد اتصالاً بقاعدة البيانات.
    - إذا Postgres متاح → يستخدمه (db_name يُتجاهل)
    - وإلا → SQLite
    """
    pool = DBPool._get_pg_pool()
    if pool is not None:
        conn = None
        try:
            conn = pool.getconn()
            conn.autocommit = False
            # ضبط search_path حسب قاعدة البيانات المطلوبة
            schema = SCHEMA_SUB if db_name == SUB_DB else SCHEMA_MAIN
            with conn.cursor() as cur:
                cur.execute(f"SET search_path TO {schema}, public")
            yield _PGWrapper(conn, schema)
        finally:
            if conn is not None:
                try:
                    pool.putconn(conn)
                except Exception:
                    pass
    else:
        # SQLite fallback
        name = db_name or DB_NAME
        conn = sqlite3.connect(name, timeout=30, check_same_thread=False)
        try:
            yield _SQLiteWrapper(conn)
        finally:
            conn.close()


class _SQLiteWrapper:
    """wrapper لـ SQLite يدعم execute + commit + rowcount."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(sql, params)

    def executemany(self, sql, params):
        return self._conn.executemany(sql, params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def cursor(self):
        return self._conn.cursor()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class _PGWrapper:
    """wrapper لـ PostgreSQL يحول ? إلى %s تلقائياً."""

    def __init__(self, conn, schema):
        self._conn = conn
        self._schema = schema

    def _convert(self, sql):
        """يحوّل placeholder من ? إلى %s (psycopg2)."""
        # مهم: لا نستخدم replace مباشر لأن ? قد تكون في string
        # لكن للتبسيط والأمان (كل استعلاماتنا بسيطة) نستخدم replace
        return sql.replace('?', '%s')

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        cur.execute(self._convert(sql), params)
        return cur

    def executemany(self, sql, params):
        cur = self._conn.cursor()
        cur.executemany(self._convert(sql), params)
        return cur

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()

    def cursor(self):
        return self._conn.cursor()


# ══════════════════════════════════════════════════════════════════════
# 3) أدوات مساعدة للجداول
# ══════════════════════════════════════════════════════════════════════
def ensure_column(db, table, column, ddl):
    """يضيف عموداً إذا لم يكن موجوداً (SQLite فقط)."""
    if using_postgres():
        return
    with db_conn(db) as c:
        try:
            cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
        except Exception:
            return
        if column not in cols:
            try:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                c.commit()
            except Exception:
                pass


def log_change(action, user_id, details=""):
    """يسجل تغييراً في data_log."""
    try:
        with db_conn() as c:
            c.execute(
                "INSERT INTO data_log (action, user_id, details, timestamp) VALUES (?, ?, ?, ?)",
                (action, user_id, str(details)[:500], now_iso()),
            )
            c.commit()
    except Exception:
        pass


def audit(admin_id, action, target='', details=''):
    """يسجل عملية أدمن."""
    try:
        with db_conn() as c:
            c.execute(
                "INSERT INTO admin_audit (admin_id, action, target, details, ts) VALUES (?, ?, ?, ?, ?)",
                (admin_id, action, str(target), str(details)[:300], now_iso()),
            )
            c.commit()
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# 4) Cache (Redis/Memory)
# ══════════════════════════════════════════════════════════════════════
_MISS = object()


class Cache:
    """get/set/delete + عدّاد نوافذ زمنية."""
    _mem = {}
    _lock = threading.Lock()
    _redis = None
    _tried = False

    @classmethod
    def _client(cls):
        if cls._tried:
            return cls._redis
        cls._tried = True
        url = os.environ.get('REDIS_URL')
        if url:
            try:
                import redis
                r = redis.Redis.from_url(url, socket_timeout=1.5, socket_connect_timeout=1.5, decode_responses=True)
                r.ping()
                cls._redis = r
                log.info("✅ Redis connected")
            except Exception as e:
                log.warning("Redis غير متاح (%s) — استخدام ذاكرة العملية", e)
        return cls._redis

    @classmethod
    def get(cls, key):
        r = cls._client()
        if r:
            try:
                v = r.get('ob:' + key)
                return _MISS if v is None else json.loads(v)['v']
            except Exception:
                pass
        with cls._lock:
            item = cls._mem.get(key)
            if item and item[1] > time.time():
                return item[0]
            cls._mem.pop(key, None)
        return _MISS

    @classmethod
    def get_value(cls, key, default=None):
        v = cls.get(key)
        return default if v is _MISS else v

    @classmethod
    def set(cls, key, value, ttl=30):
        r = cls._client()
        if r:
            try:
                r.setex('ob:' + key, int(ttl), json.dumps({'v': value}))
                return
            except Exception:
                pass
        with cls._lock:
            cls._mem[key] = (value, time.time() + ttl)

    @classmethod
    def delete(cls, key):
        r = cls._client()
        if r:
            try:
                r.delete('ob:' + key)
            except Exception:
                pass
        with cls._lock:
            cls._mem.pop(key, None)

    @classmethod
    def incr_window(cls, key, ttl=60):
        r = cls._client()
        if r:
            try:
                p = r.pipeline()
                p.incr('ob:' + key)
                p.expire('ob:' + key, int(ttl))
                return int(p.execute()[0])
            except Exception:
                pass
        with cls._lock:
            val, exp = cls._mem.get(key, (0, 0))
            if exp < time.time():
                val, exp = 0, time.time() + ttl
            cls._mem[key] = (val + 1, exp)
            return val + 1

    @classmethod
    def cleanup(cls):
        now = time.time()
        with cls._lock:
            for k in [k for k, (_v, e) in cls._mem.items() if e < now]:
                cls._mem.pop(k, None)


# ══════════════════════════════════════════════════════════════════════
# 5) الإعدادات والقنوات
# ══════════════════════════════════════════════════════════════════════
class SystemSettings:
    @staticmethod
    def get(key, default=None):
        meta = SETTINGS_META.get(key)
        hit = Cache.get(f"set:{key}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM system_settings WHERE key = ?", (key,)).fetchone()
            if row is not None:
                if meta and meta[0] == 'text':
                    val = row[0]
                else:
                    try:
                        val = int(row[0])
                    except (ValueError, TypeError):
                        val = row[0]
                Cache.set(f"set:{key}", val, 15)
                return val
        except Exception as e:
            log.debug("SystemSettings.get(%s): %s", key, e)
        return default if default is not None else DEFAULT_SETTINGS.get(key)

    @staticmethod
    def set(key, value, updated_by=None):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO system_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=EXCLUDED.updated_at",
                    (key, str(value), updated_by, now_iso()),
                )
            except Exception:
                # SQLite قد لا يدعم ON CONFLICT على كل الإصدارات
                c.execute("DELETE FROM system_settings WHERE key = ?", (key,))
                c.execute(
                    "INSERT INTO system_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)",
                    (key, str(value), updated_by, now_iso()),
                )
            c.commit()
        Cache.delete(f"set:{key}")
        log_change("settings_update", updated_by or 0, f"{key}={value}")


class ChannelSettings:
    @staticmethod
    def get(key='main'):
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM channel_settings WHERE key = ?", (key,)).fetchone()
            return row[0] if row and row[0] else DEFAULT_CHANNELS.get(key, '')
        except Exception:
            return DEFAULT_CHANNELS.get(key, '')

    @staticmethod
    def set(key, value):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO channel_settings (key, value, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                    (key, value, now_iso()),
                )
            except Exception:
                c.execute("DELETE FROM channel_settings WHERE key = ?", (key,))
                c.execute("INSERT INTO channel_settings (key, value, updated_at) VALUES (?, ?, ?)", (key, value, now_iso()))
            c.commit()


# ══════════════════════════════════════════════════════════════════════
# 6) الأدمن
# ══════════════════════════════════════════════════════════════════════
ALL_PERMS = {
    'approve': 'اعتماد النشر', 'stats': 'الإحصائيات', 'users': 'المستخدمين',
    'codes': 'الأكواد', 'broadcast': 'الإذاعة', 'settings': 'الإعدادات والقنوات',
    'tickets': 'التذاكر', 'system': 'النظام',
}


class Admins:
    @staticmethod
    def is_owner(uid):
        return uid == ADMIN_ID

    @staticmethod
    def is_admin(uid):
        if uid == ADMIN_ID:
            return True
        try:
            with db_conn() as c:
                return c.execute("SELECT 1 FROM admins WHERE user_id = ?", (uid,)).fetchone() is not None
        except Exception:
            return False

    @staticmethod
    def has_perm(uid, perm):
        if uid == ADMIN_ID:
            return True
        try:
            with db_conn() as c:
                row = c.execute("SELECT perms FROM admins WHERE user_id = ?", (uid,)).fetchone()
            if not row:
                return False
            perms = (row[0] or '').split(',')
            return 'all' in perms or perm in perms
        except Exception:
            return False

    @staticmethod
    def add(uid, perms, by):
        perms = 'all' if perms in (None, '', 'all') else ','.join(p for p in perms.split(',') if p in ALL_PERMS)
        if not perms:
            return False
        try:
            with db_conn() as c:
                try:
                    c.execute(
                        "INSERT INTO admins (user_id, perms, added_by, added_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT (user_id) DO UPDATE SET perms=EXCLUDED.perms, added_by=EXCLUDED.added_by",
                        (uid, perms, by, now_iso()),
                    )
                except Exception:
                    c.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
                    c.execute("INSERT INTO admins (user_id, perms, added_by, added_at) VALUES (?, ?, ?, ?)", (uid, perms, by, now_iso()))
                c.commit()
            return True
        except Exception:
            return False

    @staticmethod
    def remove(uid):
        with db_conn() as c:
            cur = c.execute("DELETE FROM admins WHERE user_id = ?", (uid,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def list():
        with db_conn() as c:
            return c.execute("SELECT user_id, perms, added_by, added_at FROM admins").fetchall()

    @staticmethod
    def all_ids():
        return list({ADMIN_ID} | {r[0] for r in Admins.list()})


# ══════════════════════════════════════════════════════════════════════
# 7) الاستخدام اليومي والحدود
# ══════════════════════════════════════════════════════════════════════
class Usage:
    @staticmethod
    def today(uid, feature):
        try:
            with db_conn() as c:
                row = c.execute(
                    "SELECT count FROM daily_usage WHERE user_id=? AND day=? AND feature=?",
                    (uid, utc_day(), feature),
                ).fetchone()
            return row[0] if row else 0
        except Exception:
            return 0

    @staticmethod
    def inc(uid, feature):
        try:
            with db_conn() as c:
                if using_postgres():
                    c.execute(
                        "INSERT INTO daily_usage (user_id, day, feature, count) VALUES (?, ?, ?, 1) "
                        "ON CONFLICT (user_id, day, feature) DO UPDATE SET count = daily_usage.count + 1",
                        (uid, utc_day(), feature),
                    )
                else:
                    c.execute(
                        "INSERT INTO daily_usage (user_id, day, feature, count) VALUES (?, ?, ?, 1) "
                        "ON CONFLICT(user_id, day, feature) DO UPDATE SET count = count + 1",
                        (uid, utc_day(), feature),
                    )
                c.commit()
        except Exception as e:
            log.debug("Usage.inc: %s", e)


def plan_limit(plan, feature):
    """-1 = بلا حد."""
    if plan in (None, 'trial'):
        return -1
    return SystemSettings.get(f'limit_{plan}_{feature}', -1)


# ══════════════════════════════════════════════════════════════════════
# 8) أكواد التفعيل
# ══════════════════════════════════════════════════════════════════════
class ActivationCodes:
    @staticmethod
    def generate_code(sub_type, created_by=ADMIN_ID, expires_days=None, assigned_to=None, notes='', plan=DEFAULT_PLAN, source='admin'):
        """يولّد كوداً جديداً."""
        if sub_type not in SUBSCRIPTION_TYPES or plan not in ('basic', 'pro', 'vip'):
            return None
        duration = SUBSCRIPTION_TYPES[sub_type]['duration']
        expires_at = (datetime.now() + timedelta(days=expires_days)).isoformat() if expires_days else None
        alphabet = string.ascii_uppercase + string.digits
        for _ in range(20):
            code = 'OBEIDA-' + ''.join(secrets.choice(alphabet) for _ in range(4)) + '-' + \
                   ''.join(secrets.choice(alphabet) for _ in range(4))
            try:
                with db_conn() as c:
                    c.execute(
                        "INSERT INTO activation_codes "
                        "(code, subscription_type, duration_seconds, created_by, expires_at, assigned_to, notes, plan, created_at, source) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (code, sub_type, duration, created_by, expires_at, assigned_to, notes, plan, now_iso(), source),
                    )
                    c.commit()
                return {
                    'code': code, 'sub_type': sub_type, 'duration': duration, 'plan': plan,
                    'expires_at': expires_at, 'assigned_to': assigned_to,
                }
            except Exception:
                continue
        return None

    @staticmethod
    def validate_and_use(code, user_id):
        """(نجاح, رسالة, بيانات)."""
        with db_conn() as c:
            row = c.execute(
                "SELECT subscription_type, duration_seconds, used_by, expires_at, assigned_to, plan, disabled "
                "FROM activation_codes WHERE code = ?",
                (code,),
            ).fetchone()
            if not row:
                return False, "❌ كود غير موجود", None
            sub_type, duration, used_by, expires_at, assigned_to, plan, disabled = row
            if disabled:
                return False, "❌ الكود معطّل", None
            if used_by is not None:
                return False, "❌ الكود مستخدم مسبقاً", None
            if expires_at:
                try:
                    if datetime.fromisoformat(expires_at) < datetime.now():
                        return False, "❌ انتهت صلاحية الكود", None
                except ValueError:
                    pass
            if assigned_to and assigned_to != user_id:
                return False, "❌ الكود مخصص لمستخدم آخر", None
            cur = c.execute(
                "UPDATE activation_codes SET used_by = ?, used_at = ? "
                "WHERE code = ? AND used_by IS NULL AND COALESCE(disabled,0) = 0",
                (user_id, now_iso(), code),
            )
            if cur.rowcount == 0:
                return False, "❌ الكود مستخدم مسبقاً", None
            c.commit()
        return True, "✅ تم التفعيل", {
            'sub_type': sub_type, 'duration': duration, 'plan': plan or DEFAULT_PLAN,
        }

    @staticmethod
    def disable_code(code):
        with db_conn() as c:
            cur = c.execute(
                "UPDATE activation_codes SET disabled = 1 WHERE code = ? AND used_by IS NULL",
                (code,),
            )
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def delete_code(code):
        with db_conn() as c:
            cur = c.execute("DELETE FROM activation_codes WHERE code = ? AND used_by IS NULL", (code,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def get_stats():
        with db_conn() as c:
            total = c.execute("SELECT COUNT(*) FROM activation_codes").fetchone()[0]
            used = c.execute("SELECT COUNT(*) FROM activation_codes WHERE used_by IS NOT NULL").fetchone()[0]
            disabled = c.execute(
                "SELECT COUNT(*) FROM activation_codes WHERE used_by IS NULL AND COALESCE(disabled,0)=1"
            ).fetchone()[0]
        return {'total': total, 'used': used, 'disabled': disabled, 'available': total - used - disabled}

    @staticmethod
    def list_codes(limit=20, only_unused=True):
        q = "SELECT code, subscription_type, used_by, created_at, expires_at, plan FROM activation_codes"
        if only_unused:
            q += " WHERE used_by IS NULL AND COALESCE(disabled,0)=0"
        q += " ORDER BY created_at DESC LIMIT ?"
        with db_conn() as c:
            return c.execute(q, (limit,)).fetchall()

    @staticmethod
    def revenue_since(days):
        """إيراد تقديري من الأكواد المستخدمة خلال آخر N يوم."""
        since = (datetime.now() - timedelta(days=days)).isoformat()
        total = 0
        with db_conn() as c:
            rows = c.execute(
                "SELECT subscription_type, COUNT(*) FROM activation_codes "
                "WHERE used_by IS NOT NULL AND used_at >= ? GROUP BY subscription_type",
                (since,),
            ).fetchall()
        for t, n in rows:
            total += n * (SystemSettings.get(f'price_{t}', 0) or 0)
        return total


# ══════════════════════════════════════════════════════════════════════
# 9) أكواد الهدايا والخصم
# ══════════════════════════════════════════════════════════════════════
class Promo:
    KINDS = {'days': 'أيام اشتراك', 'points': 'نقاط', 'percent': 'خصم %'}

    @staticmethod
    def create(kind, value, max_uses=1, days=None, code=None, by=ADMIN_ID):
        if kind not in Promo.KINDS or value <= 0:
            return None
        code = (code or 'GIFT-' + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(6))).upper()
        exp = (datetime.now() + timedelta(days=days)).isoformat() if days else None
        try:
            with db_conn() as c:
                c.execute(
                    "INSERT INTO promo_codes (code, kind, value, max_uses, expires_at, created_by, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (code, kind, value, max_uses, exp, by, now_iso()),
                )
                c.commit()
            return code
        except Exception:
            return None

    @staticmethod
    def redeem(code, uid):
        """(ok, kind, value) أو (False, reason, None)."""
        code = code.strip().upper()
        with db_conn() as c:
            row = c.execute("SELECT kind, value FROM promo_codes WHERE code = ?", (code,)).fetchone()
            if not row:
                return False, 'invalid', None
            try:
                c.execute(
                    "INSERT INTO promo_redemptions (code, user_id, redeemed_at) VALUES (?, ?, ?)",
                    (code, uid, now_iso()),
                )
            except Exception:
                return False, 'used', None
            cur = c.execute(
                "UPDATE promo_codes SET used_count = used_count + 1 "
                "WHERE code = ? AND active = 1 AND (max_uses <= 0 OR used_count < max_uses) "
                "AND (expires_at IS NULL OR expires_at > ?)",
                (code, now_iso()),
            )
            if cur.rowcount == 0:
                c.rollback()
                return False, 'invalid', None
            c.commit()
        kind, value = row
        if kind == 'days':
            SubscriptionSystem.add_subscription(uid, 'daily', duration_seconds=value * 86400, plan=None)
        elif kind == 'points':
            ReferralSystem.add_points(uid, value, f'promo {code}')
        elif kind == 'percent':
            with db_conn() as c:
                try:
                    c.execute(
                        "INSERT INTO user_discounts (user_id, percent, code, created_at) VALUES (?,?,?,?) "
                        "ON CONFLICT (user_id) DO UPDATE SET percent=EXCLUDED.percent, code=EXCLUDED.code",
                        (uid, value, code, now_iso()),
                    )
                except Exception:
                    c.execute("DELETE FROM user_discounts WHERE user_id = ?", (uid,))
                    c.execute(
                        "INSERT INTO user_discounts (user_id, percent, code, created_at) VALUES (?,?,?,?)",
                        (uid, value, code, now_iso()),
                    )
                c.commit()
        return True, kind, value

    @staticmethod
    def get_discount(uid):
        with db_conn() as c:
            row = c.execute("SELECT percent FROM user_discounts WHERE user_id = ?", (uid,)).fetchone()
        return row[0] if row else 0

    @staticmethod
    def list(limit=30):
        with db_conn() as c:
            return c.execute(
                "SELECT code, kind, value, max_uses, used_count, expires_at, active "
                "FROM promo_codes ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

    @staticmethod
    def deactivate(code):
        with db_conn() as c:
            cur = c.execute("UPDATE promo_codes SET active = 0 WHERE code = ?", (code.upper(),))
            c.commit()
            return cur.rowcount > 0


# ══════════════════════════════════════════════════════════════════════
# 10) الإحالة والنقاط
# ══════════════════════════════════════════════════════════════════════
class ReferralSystem:
    @staticmethod
    def get_or_create_user(uid):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO user_points (user_id, points, total_earned, updated_at) VALUES (?, 0, 0, ?) "
                    "ON CONFLICT (user_id) DO NOTHING",
                    (uid, now_iso()),
                )
            except Exception:
                pass
            c.commit()
            return c.execute("SELECT points, total_earned FROM user_points WHERE user_id = ?", (uid,)).fetchone()

    @staticmethod
    def add_points(uid, points, reason=''):
        if not points:
            return
        earned = points if points > 0 else 0
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO user_points (user_id, points, total_earned, updated_at) VALUES (?, MAX(?,0), ?, ?) "
                    "ON CONFLICT (user_id) DO UPDATE SET "
                    "points = MAX(user_points.points + ?, 0), "
                    "total_earned = user_points.total_earned + ?, "
                    "updated_at = EXCLUDED.updated_at",
                    (uid, points, earned, now_iso(), points, earned),
                )
            except Exception:
                row = c.execute("SELECT points FROM user_points WHERE user_id = ?", (uid,)).fetchone()
                cur = row[0] if row else 0
                new = max(cur + points, 0)
                if row:
                    c.execute(
                        "UPDATE user_points SET points = ?, total_earned = total_earned + ?, updated_at = ? WHERE user_id = ?",
                        (new, earned, now_iso(), uid),
                    )
                else:
                    c.execute(
                        "INSERT INTO user_points (user_id, points, total_earned, updated_at) VALUES (?, ?, ?, ?)",
                        (uid, new, earned, now_iso()),
                    )
            c.commit()
        log_change("points", uid, f"{points} ({reason})")

    @staticmethod
    def get_points(uid):
        row = ReferralSystem.get_or_create_user(uid)
        return row[0] if row else 0

    @staticmethod
    def spend_points(uid, cost):
        """خصم ذري: يرجع True عند النجاح."""
        with db_conn() as c:
            cur = c.execute(
                "UPDATE user_points SET points = points - ?, updated_at = ? WHERE user_id = ? AND points >= ?",
                (cost, now_iso(), uid, cost),
            )
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def add_referral(referrer_id, referred_id):
        try:
            with db_conn() as c:
                c.execute(
                    "INSERT INTO referrals (referrer_id, referred_id, created_at) VALUES (?, ?, ?)",
                    (referrer_id, referred_id, now_iso()),
                )
                c.commit()
        except Exception:
            return False, []
        ReferralSystem.add_points(referrer_id, SystemSettings.get('referral_points', 1), f"إحالة {referred_id}")
        return True, ReferralSystem.grant_tiers(referrer_id)

    @staticmethod
    def get_referral_count(uid):
        with db_conn() as c:
            return c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (uid,)).fetchone()[0]

    @staticmethod
    def grant_tiers(uid):
        from config import REFERRAL_TIERS
        count = ReferralSystem.get_referral_count(uid)
        granted = []
        for threshold, kind, value in REFERRAL_TIERS:
            if count < threshold:
                continue
            try:
                with db_conn() as c:
                    c.execute(
                        "INSERT INTO referral_rewards (user_id, tier, granted_at) VALUES (?, ?, ?) "
                        "ON CONFLICT DO NOTHING",
                        (uid, threshold, now_iso()),
                    )
                    c.commit()
            except Exception:
                continue
            if kind == 'points':
                ReferralSystem.add_points(uid, value, f'tier {threshold}')
            else:
                SubscriptionSystem.add_subscription(uid, 'daily', duration_seconds=value * 86400, plan=None)
            granted.append((threshold, kind, value))
        return granted

    @staticmethod
    def tiers_text(lang='ar', count=0):
        from config import REFERRAL_TIERS
        lines = []
        for th, kind, val in REFERRAL_TIERS:
            reward = (f"{val} نقطة" if lang == 'ar' else f"{val} points") if kind == 'points' else \
                     (f"{val} يوم اشتراك" if lang == 'ar' else f"{val} day(s) subscription")
            lines.append(f"{'✅' if count >= th else '▫️'} {th} → {reward}")
        return "\n".join(lines)

    @staticmethod
    def get_referral_link(bot_username, uid):
        return f"https://t.me/{bot_username}?start=ref_{uid}"

    @staticmethod
    def leaderboard(kind='points', limit=10):
        with db_conn() as c:
            if kind == 'refs':
                return c.execute(
                    "SELECT referrer_id, COUNT(*) as n FROM referrals GROUP BY referrer_id ORDER BY n DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return c.execute(
                "SELECT user_id, total_earned FROM user_points WHERE total_earned > 0 "
                "ORDER BY total_earned DESC LIMIT ?",
                (limit,),
            ).fetchall()


# ══════════════════════════════════════════════════════════════════════
# 11) الدعم
# ══════════════════════════════════════════════════════════════════════
class SupportSystem:
    @staticmethod
    def create_ticket(uid, username, subject, message):
        with db_conn() as c:
            cur = c.execute(
                "INSERT INTO support_tickets (user_id, username, subject, status, created_at) VALUES (?, ?, ?, 'open', ?) "
                "RETURNING id" if using_postgres() else
                "INSERT INTO support_tickets (user_id, username, subject, status, created_at) VALUES (?, ?, ?, 'open', ?)",
                (uid, username, f"{subject}: {message[:500]}", now_iso()),
            )
            c.commit()
            if using_postgres():
                return cur.fetchone()[0]
            return cur.lastrowid

    @staticmethod
    def add_reply(tid, reply):
        with db_conn() as c:
            c.execute(
                "UPDATE support_tickets SET admin_reply=?, replied_at=?, status='answered' WHERE id=?",
                (reply, now_iso(), tid),
            )
            c.commit()
            row = c.execute("SELECT user_id FROM support_tickets WHERE id = ?", (tid,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def get_open():
        with db_conn() as c:
            return c.execute(
                "SELECT id, user_id, username, subject, created_at, status FROM support_tickets "
                "WHERE status IN ('open','answered') ORDER BY created_at DESC LIMIT 30"
            ).fetchall()


# ══════════════════════════════════════════════════════════════════════
# 12) الإشارات
# ══════════════════════════════════════════════════════════════════════
class SignalStore:
    COLS = (
        "id, user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, "
        "agreement, models_json, text, plan, lang, result, created_at, kind, hidden_code"
    )

    @staticmethod
    def add(uid, symbol, frames, trade_time, p, agreement, models, text, plan, lang, kind='analysis', hidden_code=None):
        if not hidden_code:
            hidden_code = secrets.token_hex(8)
        with db_conn() as c:
            sql = (
                "INSERT INTO signals "
                "(user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, "
                "agreement, models_json, text, plan, lang, kind, created_at, hidden_code) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            )
            params = (
                uid, symbol, ','.join(frames), trade_time, p.get('decision'), p.get('confidence'),
                p.get('entry'), p.get('sl'), p.get('tp1'), p.get('tp2'), p.get('tp3'),
                agreement, json.dumps(models, ensure_ascii=False), text, plan, lang, kind, now_iso(), hidden_code,
            )
            if using_postgres():
                sql += " RETURNING id"
                cur = c.execute(sql, params)
                c.commit()
                return cur.fetchone()[0]
            cur = c.execute(sql, params)
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(sid):
        with db_conn() as c:
            row = c.execute(f"SELECT {SignalStore.COLS} FROM signals WHERE id = ?", (sid,)).fetchone()
        if not row:
            return None
        return dict(zip(SignalStore.COLS.split(', '), row))

    @staticmethod
    def last(uid):
        with db_conn() as c:
            row = c.execute(
                f"SELECT {SignalStore.COLS} FROM signals WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
        if not row:
            return None
        return dict(zip(SignalStore.COLS.split(', '), row))

    @staticmethod
    def recent(uid, n=10):
        with db_conn() as c:
            return c.execute(
                "SELECT id, symbol, decision, confidence, result, created_at, kind FROM signals "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (uid, n),
            ).fetchall()

    @staticmethod
    def set_result(sid, uid, result):
        if result not in ('win', 'loss', 'draw'):
            return False
        with db_conn() as c:
            cur = c.execute(
                "UPDATE signals SET result = ?, result_at = ? WHERE id = ? AND user_id = ?",
                (result, now_iso(), sid, uid),
            )
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def stats(uid=None, since_days=None):
        if using_postgres():
            q = "SELECT COUNT(*), SUM(CASE WHEN result='win' THEN 1 ELSE 0 END), " \
                "SUM(CASE WHEN result='loss' THEN 1 ELSE 0 END), SUM(CASE WHEN result='draw' THEN 1 ELSE 0 END) " \
                "FROM signals WHERE 1=1"
        else:
            q = "SELECT COUNT(*), SUM(result='win'), SUM(result='loss'), SUM(result='draw') FROM signals WHERE 1=1"
        args = []
        if uid is not None:
            q += " AND user_id = ?"
            args.append(uid)
        if since_days is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime('%Y-%m-%d %H:%M:%S')
            q += " AND created_at >= ?"
            args.append(cutoff)
        with db_conn() as c:
            row = c.execute(q, args).fetchone()
        t, w, l, d = row[0], row[1] or 0, row[2] or 0, row[3] or 0
        wr = f"{w / (w + l) * 100:.0f}%" if (w + l) else "—"
        return {'total': t or 0, 'win': w, 'loss': l, 'draw': d, 'winrate': wr}

    @staticmethod
    def export_rows():
        with db_conn() as c:
            cur = c.execute(
                "SELECT id, user_id, symbol, candle, trade_time, decision, confidence, entry, sl, tp1, tp2, tp3, "
                "agreement, plan, result, created_at FROM signals ORDER BY id"
            )
            return [d[0] for d in cur.description], cur.fetchall()

    @staticmethod
    def tag(sid, **cols):
        allowed = {k: v for k, v in cols.items() if k in ('prompt_ver', 'session_key', 'mode')}
        if not allowed:
            return
        with db_conn() as c:
            c.execute(
                f"UPDATE signals SET {', '.join(k + ' = ?' for k in allowed)} WHERE id = ?",
                (*allowed.values(), sid),
            )
            c.commit()

    @staticmethod
    def mark_posted(sid):
        with db_conn() as c:
            c.execute("UPDATE signals SET posted = 1, posted_at = ? WHERE id = ?", (now_iso(), sid))
            c.commit()

    @staticmethod
    def pending_eval():
        with db_conn() as c:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=3)).strftime('%Y-%m-%d %H:%M:%S')
            return c.execute(
                "SELECT id, symbol, decision, entry, sl, tp1, tp2, tp3, created_at FROM signals "
                "WHERE posted = 1 AND auto_result IS NULL AND created_at >= ?",
                (cutoff,),
            ).fetchall()

    @staticmethod
    def set_auto_result(sid, res):
        if res not in ('win', 'loss', 'expired'):
            return False
        with db_conn() as c:
            c.execute("UPDATE signals SET auto_result = ? WHERE id = ?", (res, sid))
            c.commit()
        return True


# ══════════════════════════════════════════════════════════════════════
# 13) الاشتراكات (المستخدمون + الاشتراكات النشطة)
# ══════════════════════════════════════════════════════════════════════
class SubscriptionSystem:
    @staticmethod
    def register_user(uid, username=None, first_name=None, last_name=None, language_code=None, is_bot=False):
        """يرجع True إذا كان المستخدم جديداً."""
        with db_conn(SUB_DB) as c:
            exists = c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone()
            if exists:
                c.execute(
                    "UPDATE users SET last_active = ?, username = COALESCE(?, username), "
                    "first_name = COALESCE(?, first_name) WHERE user_id = ?",
                    (now_iso(), username, first_name, uid),
                )
            else:
                c.execute(
                    "INSERT INTO users (user_id, username, first_name, last_name, language_code, is_bot, created_at, last_active) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    (uid, username, first_name, last_name, language_code, 1 if is_bot else 0, now_iso(), now_iso()),
                )
            c.commit()
        return not exists

    @staticmethod
    def add_subscription(uid, sub_type, added_by=ADMIN_ID, duration_seconds=None, plan=DEFAULT_PLAN, extend=True):
        """يضيف اشتراكاً. extend=True: تمديد فوق المتبقي."""
        if sub_type not in SUBSCRIPTION_TYPES:
            return False, "نوع غير صالح"
        dur = duration_seconds if duration_seconds is not None else SUBSCRIPTION_TYPES[sub_type]['duration']
        now = datetime.now()
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute(
                    "INSERT INTO users (user_id, created_at, last_active) VALUES (?, ?, ?)",
                    (uid, now_iso(), now_iso()),
                )
            cur_row = c.execute(
                "SELECT id, end_date, plan FROM active_subscriptions "
                "WHERE user_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
                (uid,),
            ).fetchone()
            cur_valid = False
            cur_end = None
            if cur_row:
                if cur_row[1] is None:
                    cur_valid = True
                else:
                    try:
                        cur_end = datetime.fromisoformat(cur_row[1])
                        cur_valid = cur_end > now
                    except ValueError:
                        pass
            if plan is None:
                plan = cur_row[2] if cur_row and cur_valid and cur_row[2] else 'basic'
            base = now
            lifetime_kept = False
            if extend and cur_valid:
                if cur_row[1] is None:
                    lifetime_kept = True
                elif cur_end:
                    base = cur_end
            end = None if (dur < 0 or lifetime_kept) else base + timedelta(seconds=dur)
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            name = 'مدى الحياة' if end is None else SUBSCRIPTION_TYPES[sub_type]['name']
            c.execute(
                "INSERT INTO active_subscriptions "
                "(user_id, subscription_type, subscription_name, start_date, end_date, is_active, added_by, plan, added_at) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (uid, sub_type if end else 'lifetime', name, now.isoformat(),
                 end.isoformat() if end else None, added_by, plan, now_iso()),
            )
            c.commit()
        return True, {'name': name, 'end': end.isoformat() if end else None, 'plan': plan}

    @staticmethod
    def extend_days(uid, days, added_by=ADMIN_ID):
        return SubscriptionSystem.add_subscription(uid, 'daily', added_by, duration_seconds=int(days * 86400), plan=None)

    @staticmethod
    def check_subscription(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
                if row and row[0] == 1:
                    return False, "محظور", None
                row = c.execute(
                    "SELECT subscription_type, subscription_name, start_date, end_date, plan "
                    "FROM active_subscriptions WHERE user_id = ? AND is_active = 1 "
                    "ORDER BY id DESC LIMIT 1",
                    (uid,),
                ).fetchone()
                if not row:
                    return False, "لا اشتراك", None
                sub_type, name, start, end, plan = row
                if end:
                    try:
                        if datetime.fromisoformat(end) < datetime.now():
                            return False, "انتهى", None
                    except ValueError:
                        pass
                return True, name, {
                    'type': sub_type, 'name': name, 'start': start, 'end': end,
                    'plan': plan or DEFAULT_PLAN,
                }
        except Exception as e:
            return False, str(e), None

    @staticmethod
    def is_blocked(uid):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT is_blocked FROM users WHERE user_id = ?", (uid,)).fetchone()
            return bool(row and row[0])
        except Exception:
            return False

    @staticmethod
    def increment_usage(uid, feature):
        try:
            with db_conn(SUB_DB) as c:
                if using_postgres():
                    c.execute(
                        "INSERT INTO usage_stats (user_id, feature, count, last_used) VALUES (?, ?, 1, ?) "
                        "ON CONFLICT (user_id, feature) DO UPDATE SET count = usage_stats.count + 1, last_used = EXCLUDED.last_used",
                        (uid, feature, now_iso()),
                    )
                else:
                    c.execute(
                        "INSERT INTO usage_stats (user_id, feature, count, last_used) VALUES (?, ?, 1, ?) "
                        "ON CONFLICT(user_id, feature) DO UPDATE SET count = count + 1, last_used = ?",
                        (uid, feature, now_iso(), now_iso()),
                    )
                c.commit()
        except Exception:
            pass

    @staticmethod
    def get_user_stats(uid):
        try:
            with db_conn(SUB_DB) as c:
                return dict(c.execute("SELECT feature, count FROM usage_stats WHERE user_id = ?", (uid,)).fetchall())
        except Exception:
            return {}

    @staticmethod
    def get_user_row(uid):
        with db_conn(SUB_DB) as c:
            return c.execute(
                "SELECT user_id, username, first_name, created_at, last_active, is_blocked "
                "FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()

    @staticmethod
    def get_all_users(limit=100):
        with db_conn(SUB_DB) as c:
            return c.execute(
                "SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked, "
                "a.subscription_name, a.end_date, a.plan "
                "FROM users u LEFT JOIN active_subscriptions a ON u.user_id = a.user_id AND a.is_active = 1 "
                "ORDER BY u.created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

    @staticmethod
    def find_users(q, limit=15):
        q = q.strip().lstrip('@')
        with db_conn(SUB_DB) as c:
            base = (
                "SELECT u.user_id, u.username, u.first_name, u.created_at, u.last_active, u.is_blocked, "
                "a.subscription_name, a.end_date, a.plan "
                "FROM users u LEFT JOIN active_subscriptions a ON u.user_id = a.user_id AND a.is_active = 1 "
            )
            if q.isdigit():
                return c.execute(base + "WHERE u.user_id = ? LIMIT ?", (int(q), limit)).fetchall()
            like = f"%{q}%"
            return c.execute(base + "WHERE u.username LIKE ? OR u.first_name LIKE ? LIMIT ?", (like, like, limit)).fetchall()

    @staticmethod
    def display_name(uid, mask=True):
        try:
            with db_conn(SUB_DB) as c:
                row = c.execute("SELECT username, first_name FROM users WHERE user_id = ?", (uid,)).fetchone()
        except Exception:
            row = None
        name = (row[1] or row[0]) if row else None
        if not name:
            return f"user{str(uid)[-3:]}"
        if mask:
            return name[:2] + "***"
        return name

    @staticmethod
    def get_stats():
        s = {'total_users': 0, 'active_users': 0, 'blocked_users': 0}
        try:
            with db_conn(SUB_DB) as c:
                s['total_users'] = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                s['blocked_users'] = c.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 1").fetchone()[0]
                s['active_users'] = c.execute(
                    "SELECT COUNT(DISTINCT user_id) FROM active_subscriptions "
                    "WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)",
                    (now_iso(),),
                ).fetchone()[0]
        except Exception:
            pass
        return s

    @staticmethod
    def plan_counts():
        with db_conn(SUB_DB) as c:
            rows = c.execute(
                "SELECT COALESCE(plan,'pro'), COUNT(DISTINCT user_id) FROM active_subscriptions "
                "WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?) GROUP BY 1",
                (now_iso(),),
            ).fetchall()
        return dict(rows)

    @staticmethod
    def new_users_by_day(days=7):
        with db_conn(SUB_DB) as c:
            rows = c.execute(
                "SELECT SUBSTRING(created_at, 1, 10) as d, COUNT(*) FROM users "
                "WHERE created_at >= ? GROUP BY d",
                ((datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d'),),
            ).fetchall()
        d = {r[0]: r[1] for r in rows}
        out = []
        for i in range(days - 1, -1, -1):
            day = (datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d')
            out.append((day, d.get(day, 0)))
        return out

    @staticmethod
    def block_user(uid, reason=""):
        with db_conn(SUB_DB) as c:
            if not c.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                c.execute(
                    "INSERT INTO users (user_id, created_at, last_active) VALUES (?, ?, ?)",
                    (uid, now_iso(), now_iso()),
                )
            c.execute("UPDATE users SET is_blocked = 1, blocked_reason = ? WHERE user_id = ?", (reason, uid))
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
        return True

    @staticmethod
    def unblock_user(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE users SET is_blocked = 0, blocked_reason = NULL WHERE user_id = ?", (uid,))
            c.commit()
        return True

    @staticmethod
    def revoke_subscription(uid):
        with db_conn(SUB_DB) as c:
            c.execute("UPDATE active_subscriptions SET is_active = 0 WHERE user_id = ? AND is_active = 1", (uid,))
            c.commit()
        return True

    @staticmethod
    def audience_ids(aud):
        now = now_iso()
        active = "SELECT DISTINCT user_id FROM active_subscriptions WHERE is_active = 1 AND (end_date IS NULL OR end_date > ?)"
        with db_conn(SUB_DB) as c:
            if aud == 'subscribed':
                rows = c.execute(f"SELECT user_id FROM users WHERE is_blocked = 0 AND user_id IN ({active})", (now,)).fetchall()
            elif aud == 'expired':
                rows = c.execute(
                    f"SELECT user_id FROM users WHERE is_blocked = 0 "
                    f"AND user_id IN (SELECT user_id FROM active_subscriptions) "
                    f"AND user_id NOT IN ({active})",
                    (now,),
                ).fetchall()
            elif aud == 'none':
                rows = c.execute(
                    "SELECT user_id FROM users WHERE is_blocked = 0 AND user_id NOT IN (SELECT user_id FROM active_subscriptions)"
                ).fetchall()
            else:
                rows = c.execute("SELECT user_id FROM users WHERE is_blocked = 0").fetchall()
        return [r[0] for r in rows]


# ══════════════════════════════════════════════════════════════════════
# 14) إعدادات المستخدم
# ══════════════════════════════════════════════════════════════════════
USER_COLS = ("candle", "trade_time", "chat_context", "country_timezone", "lang", "analysis_mode", "capital", "risk_pct")


def ensure_main_user(uid):
    with db_conn() as c:
        try:
            c.execute(
                "INSERT INTO users (user_id, created_at) VALUES (?, ?) ON CONFLICT (user_id) DO NOTHING",
                (uid, now_iso()),
            )
        except Exception:
            pass
        c.commit()


def save_user_setting(uid, col, val):
    if col not in USER_COLS:
        raise ValueError("عمود غير مسموح")
    ensure_main_user(uid)
    with db_conn() as c:
        c.execute(f"UPDATE users SET {col} = ? WHERE user_id = ?", (val, uid))
        c.commit()
    if col == 'lang':
        Cache.delete(f"lang:{uid}")


def get_user_setting(uid):
    d = {
        'candle': 'M1', 'trade_time': TRADE_TIMES[0], 'country_timezone': 'Asia/Gaza',
        'lang': 'ar', 'analysis_mode': 'normal', 'trial_used': 0,
        'capital': None, 'risk_pct': 1.0,
    }
    try:
        with db_conn() as c:
            row = c.execute(
                "SELECT candle, trade_time, country_timezone, lang, analysis_mode, trial_used, capital, risk_pct "
                "FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()
        if row:
            for k, v in zip(
                ('candle', 'trade_time', 'country_timezone', 'lang', 'analysis_mode', 'trial_used', 'capital', 'risk_pct'),
                row,
            ):
                if v is not None:
                    d[k] = v
    except Exception:
        pass
    return d


def get_lang(uid):
    hit = Cache.get(f"lang:{uid}")
    if hit is not _MISS:
        return hit
    lang = 'en' if get_user_setting(uid)['lang'] == 'en' else 'ar'
    Cache.set(f"lang:{uid}", lang, 60)
    return lang


def get_user_timezone(uid):
    return get_user_setting(uid)['country_timezone'] or 'Asia/Gaza'


def trial_left(uid):
    total = SystemSettings.get('trial_analyses', 0) or 0
    return max(0, total - (get_user_setting(uid)['trial_used'] or 0))


def consume_trial(uid):
    ensure_main_user(uid)
    with db_conn() as c:
        c.execute("UPDATE users SET trial_used = COALESCE(trial_used,0) + 1 WHERE user_id = ?", (uid,))
        c.commit()


def is_subscribed(uid):
    if Admins.is_admin(uid):
        return True
    ok, _, _ = SubscriptionSystem.check_subscription(uid)
    return ok


def get_plan(uid):
    if Admins.is_admin(uid):
        return 'vip'
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        return det.get('plan') or DEFAULT_PLAN
    return 'trial' if trial_left(uid) > 0 else None


def analysis_access(uid, kind='analysis'):
    """(ok, reason, info) kind: analysis | rec."""
    feat_limit = 'analyses' if kind == 'analysis' else 'recs'
    feat_use = 'analysis' if kind == 'analysis' else 'rec'
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'trial': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = det.get('plan') or DEFAULT_PLAN
        limit = plan_limit(plan, feat_limit)
        if limit >= 0 and Usage.today(uid, feat_use) >= limit:
            return False, 'daily_limit', {'plan': plan, 'limit': limit}
        return True, None, {'plan': plan, 'trial': False}
    if SystemSettings.get('analysis_requires_subscription', 1) == 0:
        return True, None, {'plan': 'trial', 'trial': False}
    if trial_left(uid) > 0:
        return True, None, {'plan': 'trial', 'trial': True}
    return False, ('trial_over' if (SystemSettings.get('trial_analyses', 0) or 0) > 0 else 'sub_required'), {}


def chat_access(uid):
    if Admins.is_admin(uid):
        return True, None, {'plan': 'vip', 'limit': -1, 'free': False}
    if SubscriptionSystem.is_blocked(uid):
        return False, 'blocked', {}
    ok, _, det = SubscriptionSystem.check_subscription(uid)
    if ok:
        plan = det.get('plan') or DEFAULT_PLAN
        limit = plan_limit(plan, 'chat')
        if limit >= 0 and Usage.today(uid, 'chat') >= limit:
            return False, 'chat_limit', {'limit': limit}
        return True, None, {'plan': plan, 'limit': limit, 'free': False}
    limit = SystemSettings.get('limit_free_chat', 0) or 0
    if limit <= 0:
        return False, 'chat_only_sub', {}
    if Usage.today(uid, 'chat') >= limit:
        return False, 'chat_limit', {'limit': limit}
    return True, None, {'plan': 'free', 'limit': limit, 'free': True}


# ══════════════════════════════════════════════════════════════════════
# 15) RateLimiter + ActivationGuard
# ══════════════════════════════════════════════════════════════════════
class RateLimiter:
    def is_allowed(self, uid, limit=None):
        if Admins.is_owner(uid):
            return True
        limit = limit or SystemSettings.get('rate_limit_per_minute', 60)
        return Cache.incr_window(f"rl:{uid}:{int(time.time() // 60)}", 70) <= limit

    def cleanup(self):
        Cache.cleanup()


rate_limiter = RateLimiter()


class ActivationGuard:
    @staticmethod
    def _recent(uid):
        now = time.time()
        return [t for t in Cache.get_value(f"actfail:{uid}", []) if now - t < 600]

    @classmethod
    def locked_minutes(cls, uid):
        recent = cls._recent(uid)
        if len(recent) >= 5:
            return max(1, int((600 - (time.time() - recent[0])) / 60) + 1)
        return 0

    @classmethod
    def record_fail(cls, uid):
        Cache.set(f"actfail:{uid}", cls._recent(uid) + [time.time()], 600)

    @classmethod
    def reset(cls, uid):
        Cache.delete(f"actfail:{uid}")


# ══════════════════════════════════════════════════════════════════════
# 16) أعلام الميزات
# ══════════════════════════════════════════════════════════════════════
class Flags:
    @staticmethod
    def get(key):
        hit = Cache.get(f"flag:{key}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn() as c:
                row = c.execute(
                    "SELECT enabled, plans, rollout FROM feature_flags WHERE key = ?", (key,)
                ).fetchone()
            val = {'enabled': bool(row[0]), 'plans': row[1] or '', 'rollout': row[2]} if row else None
        except Exception:
            val = None
        Cache.set(f"flag:{key}", val, 15)
        return val

    @staticmethod
    def override(key, uid):
        hit = Cache.get(f"flagu:{key}:{uid}")
        if hit is not _MISS:
            return hit
        try:
            with db_conn() as c:
                row = c.execute(
                    "SELECT state FROM feature_flag_users WHERE key = ? AND user_id = ?", (key, uid)
                ).fetchone()
            val = row[0] if row else None
        except Exception:
            val = None
        Cache.set(f"flagu:{key}:{uid}", val, 15)
        return val

    @staticmethod
    def is_on(key, uid, plan=None):
        if Admins.is_admin(uid):
            return True
        ov = Flags.override(key, uid)
        if ov == 'allow':
            return True
        if ov == 'deny':
            return False
        f = Flags.get(key)
        if f is None:
            return True
        if not f['enabled']:
            return False
        if f['plans'] != 'all':
            plan = plan or get_plan(uid) or 'none'
            if plan not in f['plans'].split(','):
                return False
        r = f['rollout']
        if r < 100 and int(hashlib.sha256(f"{key}:{uid}".encode()).hexdigest(), 16) % 100 >= r:
            return False
        return True

    @staticmethod
    def set(key, enabled=None, plans=None, rollout=None):
        if key not in FLAG_DEFS:
            return False
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO feature_flags (key, enabled, plans, rollout) VALUES (?, 1, 'all', 100) "
                    "ON CONFLICT (key) DO NOTHING",
                    (key,),
                )
            except Exception:
                pass
            if enabled is not None:
                c.execute("UPDATE feature_flags SET enabled = ? WHERE key = ?", (1 if enabled else 0, key))
            if plans is not None:
                c.execute("UPDATE feature_flags SET plans = ? WHERE key = ?", (plans, key))
            if rollout is not None:
                c.execute("UPDATE feature_flags SET rollout = ? WHERE key = ?", (max(0, min(100, int(rollout))), key))
            c.commit()
        Cache.delete(f"flag:{key}")
        return True

    @staticmethod
    def set_user(key, uid, state):
        if key not in FLAG_DEFS or state not in ('allow', 'deny', 'clear'):
            return False
        with db_conn() as c:
            if state == 'clear':
                c.execute("DELETE FROM feature_flag_users WHERE key = ? AND user_id = ?", (key, uid))
            else:
                try:
                    c.execute(
                        "INSERT INTO feature_flag_users (key, user_id, state) VALUES (?, ?, ?) "
                        "ON CONFLICT (key, user_id) DO UPDATE SET state=EXCLUDED.state",
                        (key, uid, state),
                    )
                except Exception:
                    c.execute("DELETE FROM feature_flag_users WHERE key = ? AND user_id = ?", (key, uid))
                    c.execute(
                        "INSERT INTO feature_flag_users (key, user_id, state) VALUES (?, ?, ?)",
                        (key, uid, state),
                    )
            c.commit()
        Cache.delete(f"flagu:{key}:{uid}")
        return True

    @staticmethod
    def list():
        try:
            with db_conn() as c:
                rows = c.execute("SELECT key, enabled, plans, rollout FROM feature_flags").fetchall()
                ov = dict(c.execute("SELECT key, COUNT(*) FROM feature_flag_users GROUP BY key").fetchall())
        except Exception:
            return []
        return [
            {
                'key': k, 'label': FLAG_DEFS.get(k, (k,))[0],
                'enabled': bool(e), 'plans': p, 'rollout': r, 'overrides': ov.get(k, 0),
            }
            for k, e, p, r in rows if k in FLAG_DEFS
        ]

    @staticmethod
    def plans_set(plans):
        return set(ALL_PLAN_KEYS) if plans == 'all' else {p for p in plans.split(',') if p}

    @staticmethod
    def toggle_plan(key, plan):
        f = Flags.get(key)
        if not f or plan not in ALL_PLAN_KEYS:
            return False
        cur = Flags.plans_set(f['plans'])
        cur ^= {plan}
        Flags.set(key, plans='all' if cur == set(ALL_PLAN_KEYS) else ','.join(p for p in ALL_PLAN_KEYS if p in cur))
        return True


# ══════════════════════════════════════════════════════════════════════
# 17) اعتماد النشر
# ══════════════════════════════════════════════════════════════════════
class PendingPosts:
    @staticmethod
    def create(signal_id, text):
        with db_conn() as c:
            sql = "INSERT INTO pending_posts (signal_id, text, status, created_at) VALUES (?, ?, 'pending', ?)"
            if using_postgres():
                sql += " RETURNING id"
                cur = c.execute(sql, (signal_id, text, now_iso()))
                c.commit()
                return cur.fetchone()[0]
            cur = c.execute(sql, (signal_id, text, now_iso()))
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(pid):
        with db_conn() as c:
            row = c.execute("SELECT * FROM pending_posts WHERE id = ?", (pid,)).fetchone()
        if not row:
            return None
        keys = ('id', 'signal_id', 'text', 'status', 'created_at', 'decided_by', 'decided_at')
        return dict(zip(keys, row))

    @staticmethod
    def decide(pid, admin_id, status):
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).isoformat()
        q = "UPDATE pending_posts SET status = ?, decided_by = ?, decided_at = ? WHERE id = ? AND status = 'pending'"
        args = [status, admin_id, now_iso(), pid]
        if status == 'approved':
            q += " AND created_at >= ?"
            args.append(cutoff)
        with db_conn() as c:
            cur = c.execute(q, args)
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def expire_old():
        cutoff = (datetime.now() - timedelta(minutes=SystemSettings.get('approval_ttl_min', 15))).isoformat()
        with db_conn() as c:
            cur = c.execute(
                "UPDATE pending_posts SET status = 'expired', decided_at = ? "
                "WHERE status = 'pending' AND created_at < ?",
                (now_iso(), cutoff),
            )
            c.commit()
            return cur.rowcount

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute(
                "SELECT id, signal_id, text, created_at FROM pending_posts "
                "WHERE status = 'pending' ORDER BY id DESC LIMIT 20"
            ).fetchall()


# ══════════════════════════════════════════════════════════════════════
# 18) الإذاعة
# ══════════════════════════════════════════════════════════════════════
class Broadcasts:
    @staticmethod
    def templates():
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates ORDER BY key").fetchall()

    @staticmethod
    def get_template(key):
        with db_conn() as c:
            return c.execute("SELECT key, title, body FROM bc_templates WHERE key = ?", (key,)).fetchone()

    @staticmethod
    def save_template(key, title, body):
        import re as _re
        if not _re.fullmatch(r'[a-z0-9_]{1,20}', key or '') or not body:
            return False
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO bc_templates (key, title, body, updated_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (key) DO UPDATE SET title=EXCLUDED.title, body=EXCLUDED.body, updated_at=EXCLUDED.updated_at",
                    (key, title or '', body, now_iso()),
                )
            except Exception:
                c.execute("DELETE FROM bc_templates WHERE key = ?", (key,))
                c.execute(
                    "INSERT INTO bc_templates (key, title, body, updated_at) VALUES (?, ?, ?, ?)",
                    (key, title or '', body, now_iso()),
                )
            c.commit()
        return True

    @staticmethod
    def delete_template(key):
        with db_conn() as c:
            cur = c.execute("DELETE FROM bc_templates WHERE key = ?", (key,))
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def schedule(run_at_utc, audience, text, photo, buttons, by):
        with db_conn() as c:
            sql = (
                "INSERT INTO scheduled_broadcasts (run_at, audience, text, photo, buttons, created_by, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)"
            )
            params = (run_at_utc.isoformat(), audience, text, photo, json.dumps(buttons or []), by, now_iso())
            if using_postgres():
                sql += " RETURNING id"
                cur = c.execute(sql, params)
                c.commit()
                return cur.fetchone()[0]
            cur = c.execute(sql, params)
            c.commit()
            return cur.lastrowid

    @staticmethod
    def list_pending():
        with db_conn() as c:
            return c.execute(
                "SELECT id, run_at, audience, text, photo, buttons, created_by FROM scheduled_broadcasts "
                "WHERE status = 'pending' ORDER BY run_at"
            ).fetchall()

    @staticmethod
    def cancel(bid):
        with db_conn() as c:
            cur = c.execute(
                "UPDATE scheduled_broadcasts SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
                (bid,),
            )
            c.commit()
            return cur.rowcount > 0

    @staticmethod
    def claim_due(now_utc=None):
        now = (now_utc or datetime.now(timezone.utc).replace(tzinfo=None)).isoformat()
        out = []
        with db_conn() as c:
            rows = c.execute(
                "SELECT id, audience, text, photo, buttons, created_by FROM scheduled_broadcasts "
                "WHERE status = 'pending' AND run_at <= ?",
                (now,),
            ).fetchall()
            for row in rows:
                cur = c.execute(
                    "UPDATE scheduled_broadcasts SET status = 'running' WHERE id = ? AND status = 'pending'",
                    (row[0],),
                )
                if cur.rowcount:
                    out.append(row)
            c.commit()
        return out

    @staticmethod
    def finish(bid, result):
        with db_conn() as c:
            c.execute(
                "UPDATE scheduled_broadcasts SET status = 'sent', result = ? WHERE id = ?", (result, bid)
            )
            c.commit()


# ══════════════════════════════════════════════════════════════════════
# 19) 🆕 المتجر — أكواد المتجر والطلبات
# ══════════════════════════════════════════════════════════════════════
class StoreOrders:
    @staticmethod
    def create(user_id, plan, sub_type, amount_usdt, network=None, provider=None):
        with db_conn() as c:
            sql = (
                "INSERT INTO store_orders (user_id, plan, sub_type, amount_usdt, network, status, provider, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)"
            )
            params = (user_id, plan, sub_type, amount_usdt, network, provider, now_iso())
            if using_postgres():
                sql += " RETURNING id"
                cur = c.execute(sql, params)
                c.commit()
                return cur.fetchone()[0]
            cur = c.execute(sql, params)
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(order_id):
        with db_conn() as c:
            row = c.execute(
                "SELECT id, user_id, plan, sub_type, amount_usdt, network, status, provider, provider_ref, "
                "tx_hash, code, created_at, paid_at FROM store_orders WHERE id = ?",
                (order_id,),
            ).fetchone()
        if not row:
            return None
        keys = (
            'id', 'user_id', 'plan', 'sub_type', 'amount_usdt', 'network', 'status', 'provider',
            'provider_ref', 'tx_hash', 'code', 'created_at', 'paid_at',
        )
        return dict(zip(keys, row))

    @staticmethod
    def mark_paid(order_id, tx_hash=None, provider_ref=None):
        with db_conn() as c:
            c.execute(
                "UPDATE store_orders SET status = 'paid', paid_at = ?, tx_hash = COALESCE(?, tx_hash), "
                "provider_ref = COALESCE(?, provider_ref) WHERE id = ? AND status IN ('pending','manual')",
                (now_iso(), tx_hash, provider_ref, order_id),
            )
            c.commit()

    @staticmethod
    def set_code(order_id, code):
        with db_conn() as c:
            c.execute("UPDATE store_orders SET code = ? WHERE id = ?", (code, order_id))
            c.commit()

    @staticmethod
    def user_orders(uid, limit=10):
        with db_conn() as c:
            return c.execute(
                "SELECT id, plan, sub_type, amount_usdt, status, code, created_at FROM store_orders "
                "WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (uid, limit),
            ).fetchall()


class StorePrices:
    @staticmethod
    def get(sub_type, plan='basic'):
        with db_conn() as c:
            row = c.execute(
                "SELECT price_usdt, points_cost, active FROM store_prices WHERE sub_type = ? AND plan = ?",
                (sub_type, plan),
            ).fetchone()
        if not row:
            return None
        return {'price_usdt': row[0], 'points_cost': row[1], 'active': bool(row[2])}

    @staticmethod
    def list_for_plan(plan='basic'):
        with db_conn() as c:
            return c.execute(
                "SELECT sub_type, price_usdt, points_cost, active FROM store_prices "
                "WHERE plan = ? AND active = 1 ORDER BY sub_type",
                (plan,),
            ).fetchall()

    @staticmethod
    def set_price(sub_type, plan, price_usdt=None, points_cost=None):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO store_prices (sub_type, plan, price_usdt, points_cost, active) VALUES (?, ?, ?, ?, 1) "
                    "ON CONFLICT (sub_type, plan) DO UPDATE SET price_usdt=EXCLUDED.price_usdt, points_cost=EXCLUDED.points_cost",
                    (sub_type, plan, price_usdt, points_cost),
                )
            except Exception:
                c.execute("DELETE FROM store_prices WHERE sub_type = ? AND plan = ?", (sub_type, plan))
                c.execute(
                    "INSERT INTO store_prices (sub_type, plan, price_usdt, points_cost, active) VALUES (?, ?, ?, ?, 1)",
                    (sub_type, plan, price_usdt, points_cost),
                )
            c.commit()


# ══════════════════════════════════════════════════════════════════════
# 20) 🆕 التوصية الآلية
# ══════════════════════════════════════════════════════════════════════
class UserSignalPrefs:
    @staticmethod
    def get_or_create(uid):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO user_signal_prefs (user_id, enabled, interval_min, candle, trade_time, symbols, "
                    "min_confidence, last_symbol_idx, updated_at) VALUES (?, 0, 30, 'M5', ?, '', 75, 0, ?) "
                    "ON CONFLICT (user_id) DO NOTHING",
                    (uid, TRADE_TIMES[0], now_iso()),
                )
            except Exception:
                pass
            c.commit()
            row = c.execute(
                "SELECT enabled, interval_min, candle, trade_time, symbols, min_confidence, last_run, last_symbol_idx "
                "FROM user_signal_prefs WHERE user_id = ?",
                (uid,),
            ).fetchone()
        if not row:
            return {
                'enabled': 0, 'interval_min': 30, 'candle': 'M5', 'trade_time': TRADE_TIMES[0],
                'symbols': '', 'min_confidence': 75, 'last_run': None, 'last_symbol_idx': 0,
            }
        return {
            'enabled': row[0], 'interval_min': row[1], 'candle': row[2], 'trade_time': row[3],
            'symbols': row[4], 'min_confidence': row[5], 'last_run': row[6], 'last_symbol_idx': row[7] or 0,
        }

    @staticmethod
    def update(uid, **fields):
        allowed = ('enabled', 'interval_min', 'candle', 'trade_time', 'symbols', 'min_confidence', 'last_run', 'last_symbol_idx')
        cols = {k: v for k, v in fields.items() if k in allowed}
        if not cols:
            return False
        with db_conn() as c:
            set_sql = ', '.join(f"{k} = ?" for k in cols)
            c.execute(
                f"UPDATE user_signal_prefs SET {set_sql}, updated_at = ? WHERE user_id = ?",
                (*cols.values(), now_iso(), uid),
            )
            c.commit()
        return True

    @staticmethod
    def get_active():
        """يعيد المستخدمين الذين فعّلوا التوصية الآلية."""
        with db_conn() as c:
            return c.execute(
                "SELECT user_id, enabled, interval_min, candle, trade_time, symbols, min_confidence, last_run, last_symbol_idx "
                "FROM user_signal_prefs WHERE enabled = 1"
            ).fetchall()


# ══════════════════════════════════════════════════════════════════════
# 21) 🆕 المسابقات
# ══════════════════════════════════════════════════════════════════════
class Contests:
    @staticmethod
    def create(title, kind='subscription', prize_kind=None, prize_value=None, prize_text=None, details='',
               duration_hours=10, chat_id=None, reg_label='📝 تسجيل', vote_emoji='❤️', created_by=None):
        start = datetime.now()
        end = start + timedelta(hours=duration_hours)
        with db_conn() as c:
            sql = (
                "INSERT INTO contests (title, kind, prize_kind, prize_value, prize_text, details, "
                "duration_hours, starts_at, ends_at, status, chat_id, reg_label, vote_emoji, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)"
            )
            params = (
                title, kind, prize_kind, prize_value, prize_text, details, duration_hours,
                start.isoformat(), end.isoformat(), chat_id, reg_label, vote_emoji, created_by, now_iso(),
            )
            if using_postgres():
                sql += " RETURNING id"
                cur = c.execute(sql, params)
                c.commit()
                return cur.fetchone()[0]
            cur = c.execute(sql, params)
            c.commit()
            return cur.lastrowid

    @staticmethod
    def get(cid):
        with db_conn() as c:
            row = c.execute(
                "SELECT id, title, kind, prize_kind, prize_value, prize_text, details, duration_hours, "
                "starts_at, ends_at, status, chat_id, message_id, reg_label, vote_emoji, winner_user_id, "
                "created_by, created_at FROM contests WHERE id = ?",
                (cid,),
            ).fetchone()
        if not row:
            return None
        keys = (
            'id', 'title', 'kind', 'prize_kind', 'prize_value', 'prize_text', 'details', 'duration_hours',
            'starts_at', 'ends_at', 'status', 'chat_id', 'message_id', 'reg_label', 'vote_emoji',
            'winner_user_id', 'created_by', 'created_at',
        )
        return dict(zip(keys, row))

    @staticmethod
    def active():
        with db_conn() as c:
            return c.execute(
                "SELECT id, title, ends_at FROM contests WHERE status = 'active' ORDER BY ends_at"
            ).fetchall()

    @staticmethod
    def due_to_finish():
        with db_conn() as c:
            return c.execute(
                "SELECT id FROM contests WHERE status = 'active' AND ends_at <= ?",
                (now_iso(),),
            ).fetchall()

    @staticmethod
    def finish(cid, winner_id=None):
        with db_conn() as c:
            c.execute(
                "UPDATE contests SET status = 'finished', winner_user_id = ? WHERE id = ?",
                (winner_id, cid),
            )
            c.commit()

    @staticmethod
    def set_message_id(cid, mid):
        with db_conn() as c:
            c.execute("UPDATE contests SET message_id = ? WHERE id = ?", (mid, cid))
            c.commit()


class ContestEntries:
    @staticmethod
    def add(cid, uid, name):
        with db_conn() as c:
            try:
                sql = (
                    "INSERT INTO contest_entries (contest_id, user_id, name, votes, created_at) "
                    "VALUES (?, ?, ?, 0, ?)"
                )
                if using_postgres():
                    sql += " RETURNING id"
                    cur = c.execute(sql, (cid, uid, name[:40], now_iso()))
                    c.commit()
                    return cur.fetchone()[0]
                cur = c.execute(sql, (cid, uid, name[:40], now_iso()))
                c.commit()
                return cur.lastrowid
            except Exception:
                return None

    @staticmethod
    def list_for(cid, limit=50):
        with db_conn() as c:
            return c.execute(
                "SELECT id, user_id, name, votes, message_id FROM contest_entries "
                "WHERE contest_id = ? ORDER BY votes DESC, id ASC LIMIT ?",
                (cid, limit),
            ).fetchall()

    @staticmethod
    def top(cid):
        with db_conn() as c:
            return c.execute(
                "SELECT user_id, name, votes FROM contest_entries "
                "WHERE contest_id = ? ORDER BY votes DESC, id ASC LIMIT 1",
                (cid,),
            ).fetchone()

    @staticmethod
    def inc_votes(eid):
        with db_conn() as c:
            c.execute("UPDATE contest_entries SET votes = votes + 1 WHERE id = ?", (eid,))
            c.commit()

    @staticmethod
    def user_has_entry(cid, uid):
        with db_conn() as c:
            return c.execute(
                "SELECT 1 FROM contest_entries WHERE contest_id = ? AND user_id = ?", (cid, uid)
            ).fetchone() is not None

    @staticmethod
    def set_message_id(eid, mid):
        with db_conn() as c:
            c.execute("UPDATE contest_entries SET message_id = ? WHERE id = ?", (mid, eid))
            c.commit()


class ContestVotes:
    @staticmethod
    def vote(cid, voter_id, entry_id):
        """يرجع True إذا كان التصويت جديداً."""
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO contest_votes (contest_id, voter_id, entry_id, voted_at) VALUES (?, ?, ?, ?)",
                    (cid, voter_id, entry_id, now_iso()),
                )
                c.commit()
                return True
            except Exception:
                return False

    @staticmethod
    def has_voted(cid, voter_id):
        with db_conn() as c:
            return c.execute(
                "SELECT 1 FROM contest_votes WHERE contest_id = ? AND voter_id = ?", (cid, voter_id)
            ).fetchone() is not None


# ══════════════════════════════════════════════════════════════════════
# 22) 🆕 إشعار التحديث + الأخبار + /clear
# ══════════════════════════════════════════════════════════════════════
class VersionHistory:
    @staticmethod
    def check_and_mark(version):
        """يرجع True إذا كان الإصدار جديداً ويجب إشعار المستخدمين."""
        with db_conn() as c:
            row = c.execute("SELECT 1 FROM version_history WHERE version = ?", (version,)).fetchone()
            if row:
                return False
            c.execute(
                "INSERT INTO version_history (version, notified, created_at) VALUES (?, 0, ?)",
                (version, now_iso()),
            )
            c.commit()
        return True

    @staticmethod
    def mark_notified(version):
        with db_conn() as c:
            c.execute(
                "UPDATE version_history SET notified = 1, notified_at = ? WHERE version = ?",
                (now_iso(), version),
            )
            c.commit()


class NewsPosts:
    @staticmethod
    def was_posted(event_key):
        with db_conn() as c:
            return c.execute("SELECT 1 FROM news_posts WHERE event_key = ?", (event_key,)).fetchone() is not None

    @staticmethod
    def mark(event_key, chat_id, message_id, title, currency, event_time):
        with db_conn() as c:
            try:
                c.execute(
                    "INSERT INTO news_posts (event_key, chat_id, message_id, title, currency, event_time, posted_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (event_key) DO NOTHING",
                    (event_key, chat_id, message_id, title, currency, event_time, now_iso()),
                )
                c.commit()
            except Exception:
                pass

    @staticmethod
    def cleanup_older_than(days=1):
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
        with db_conn() as c:
            cur = c.execute("DELETE FROM news_posts WHERE posted_at < ?", (cutoff,))
            c.commit()
            return cur.rowcount


class BotMessages:
    @staticmethod
    def record(chat_id, message_id, kind='misc', ref_id=None):
        try:
            with db_conn() as c:
                c.execute(
                    "INSERT INTO bot_messages (chat_id, message_id, kind, ref_id, created_at) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    (str(chat_id), message_id, kind, ref_id, now_iso()),
                )
                c.commit()
        except Exception:
            pass

    @staticmethod
    def list_for_clear(chat_id, kind=None):
        with db_conn() as c:
            if kind:
                return c.execute(
                    "SELECT message_id FROM bot_messages WHERE chat_id = ? AND kind = ?",
                    (str(chat_id), kind),
                ).fetchall()
            return c.execute(
                "SELECT message_id FROM bot_messages WHERE chat_id = ?", (str(chat_id),)
            ).fetchall()

    @staticmethod
    def delete_all(chat_id, kind=None):
        with db_conn() as c:
            if kind:
                c.execute("DELETE FROM bot_messages WHERE chat_id = ? AND kind = ?", (str(chat_id), kind))
            else:
                c.execute("DELETE FROM bot_messages WHERE chat_id = ?", (str(chat_id),))
            c.commit()


class BotKV:
    @staticmethod
    def get(key, default=None):
        try:
            with db_conn() as c:
                row = c.execute("SELECT value FROM bot_kv WHERE key = ?", (key,)).fetchone()
            return row[0] if row else default
        except Exception:
            return default

    @staticmethod
    def set(key, value):
        try:
            with db_conn() as c:
                try:
                    c.execute(
                        "INSERT INTO bot_kv (key, value, updated_at) VALUES (?, ?, ?) "
                        "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=EXCLUDED.updated_at",
                        (key, value, now_iso()),
                    )
                except Exception:
                    c.execute("DELETE FROM bot_kv WHERE key = ?", (key,))
                    c.execute(
                        "INSERT INTO bot_kv (key, value, updated_at) VALUES (?, ?, ?)",
                        (key, value, now_iso()),
                    )
                c.commit()
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════
# 23) التهيئة الشاملة
# ══════════════════════════════════════════════════════════════════════
def init_all_dbs():
    """
    إذا Postgres متاح → يفترض أن الجداول موجودة (نُفّذ SQL).
    وإلا → ينشئ الجداول في SQLite (توافق خلفي).
    """
    if using_postgres():
        # تحقق سريع من وجود الجداول الأساسية
        try:
            with db_conn() as c:
                c.execute("SELECT 1 FROM users LIMIT 1")
            log.info("✅ PostgreSQL/Supabase ready")
            return
        except Exception as e:
            log.warning("PostgreSQL موجود لكن الجداول غير منشأة: %s", e)
            log.warning("⚠️ نفّذ supabase_schema.sql أولاً في Supabase Dashboard")
            return

    # SQLite: إنشاء الجداول
    log.info("📦 استخدام SQLite — إنشاء الجداول تلقائياً")
    from config import (  # noqa
        DEFAULT_SETTINGS, DEFAULT_CHANNELS, FLAG_DEFS, ALL_PLAN_KEYS,
    )
    with db_conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, candle TEXT DEFAULT 'M1',
            trade_time TEXT DEFAULT 'قصير (1m-15m)', chat_context TEXT DEFAULT '',
            last_analysis_context TEXT DEFAULT '', last_analysis_time DATETIME DEFAULT NULL,
            subscription_start DATETIME DEFAULT NULL, subscription_end DATETIME DEFAULT NULL,
            is_admin INTEGER DEFAULT 0, country_timezone TEXT DEFAULT 'Asia/Gaza',
            lang TEXT DEFAULT 'ar', analysis_mode TEXT DEFAULT 'normal',
            trial_used INTEGER DEFAULT 0, capital REAL, risk_pct REAL DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS data_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, user_id INTEGER, details TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, updated_by INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS channel_settings (
            key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins (
            user_id INTEGER PRIMARY KEY, perms TEXT NOT NULL DEFAULT 'all',
            added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admin_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER, action TEXT,
            target TEXT, details TEXT, ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS activation_codes (
            code TEXT PRIMARY KEY, subscription_type TEXT NOT NULL, duration_seconds INTEGER NOT NULL,
            used_by INTEGER DEFAULT NULL, used_at TIMESTAMP DEFAULT NULL, created_by INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, expires_at TIMESTAMP DEFAULT NULL,
            assigned_to INTEGER DEFAULT NULL, notes TEXT DEFAULT '',
            plan TEXT DEFAULT 'pro', disabled INTEGER DEFAULT 0, source TEXT DEFAULT 'admin', order_id INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS promo_codes (
            code TEXT PRIMARY KEY, kind TEXT NOT NULL, value INTEGER NOT NULL, max_uses INTEGER DEFAULT 1,
            used_count INTEGER DEFAULT 0, expires_at TEXT, active INTEGER DEFAULT 1,
            created_by INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS promo_redemptions (
            code TEXT, user_id INTEGER, redeemed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (code, user_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_discounts (
            user_id INTEGER PRIMARY KEY, percent INTEGER, code TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, referrer_id INTEGER NOT NULL,
            referred_id INTEGER UNIQUE NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_points (
            user_id INTEGER PRIMARY KEY, points INTEGER DEFAULT 0, total_earned INTEGER DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS referral_rewards (
            user_id INTEGER, tier INTEGER, granted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (user_id, tier))''')
        c.execute('''CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, username TEXT, subject TEXT,
            status TEXT DEFAULT 'open', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            admin_reply TEXT, replied_at TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, symbol TEXT, candle TEXT, trade_time TEXT,
            decision TEXT, confidence INTEGER, entry REAL, sl REAL, tp1 REAL, tp2 REAL, tp3 REAL,
            agreement TEXT, models_json TEXT, text TEXT, plan TEXT, lang TEXT, result TEXT, result_at TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, kind TEXT DEFAULT 'analysis',
            posted INTEGER DEFAULT 0, posted_at TEXT, auto_result TEXT, prompt_ver TEXT,
            session_key TEXT, mode TEXT, hidden_code TEXT UNIQUE, source TEXT DEFAULT 'manual')''')
        c.execute('''CREATE TABLE IF NOT EXISTS daily_usage (
            user_id INTEGER, day TEXT, feature TEXT, count INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, day, feature))''')
        c.execute('''CREATE TABLE IF NOT EXISTS feature_flags (
            key TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, plans TEXT DEFAULT 'all', rollout INTEGER DEFAULT 100)''')
        c.execute('''CREATE TABLE IF NOT EXISTS feature_flag_users (
            key TEXT, user_id INTEGER, state TEXT, PRIMARY KEY (key, user_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS pending_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id INTEGER, text TEXT, status TEXT DEFAULT 'pending',
            created_at TEXT, decided_by INTEGER, decided_at TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS bc_templates (
            key TEXT PRIMARY KEY, title TEXT, body TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS scheduled_broadcasts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_at TEXT NOT NULL, audience TEXT, text TEXT, photo TEXT,
            buttons TEXT, created_by INTEGER, status TEXT DEFAULT 'pending', result TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        # جداول جديدة
        c.execute('''CREATE TABLE IF NOT EXISTS store_prices (
            sub_type TEXT NOT NULL, plan TEXT NOT NULL, price_usdt REAL, points_cost INTEGER,
            active INTEGER DEFAULT 1, PRIMARY KEY (sub_type, plan))''')
        c.execute('''CREATE TABLE IF NOT EXISTS store_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, plan TEXT NOT NULL,
            sub_type TEXT NOT NULL, amount_usdt REAL, network TEXT, status TEXT DEFAULT 'pending',
            provider TEXT, provider_ref TEXT, tx_hash TEXT, code TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, paid_at TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_signal_prefs (
            user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, interval_min INTEGER DEFAULT 30,
            candle TEXT DEFAULT 'M5', trade_time TEXT DEFAULT 'قصير (1m-15m)',
            symbols TEXT DEFAULT '', min_confidence INTEGER DEFAULT 75, last_run TEXT,
            last_symbol_idx INTEGER DEFAULT 0, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS contests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, kind TEXT DEFAULT 'subscription',
            prize_kind TEXT, prize_value TEXT, prize_text TEXT, details TEXT, duration_hours INTEGER DEFAULT 10,
            starts_at TEXT, ends_at TEXT, status TEXT DEFAULT 'active', chat_id TEXT, message_id INTEGER,
            reg_label TEXT DEFAULT '📝 تسجيل', vote_emoji TEXT DEFAULT '❤️', winner_user_id INTEGER,
            created_by INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS contest_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT, contest_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            name TEXT NOT NULL, votes INTEGER DEFAULT 0, message_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE (contest_id, user_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS contest_votes (
            contest_id INTEGER NOT NULL, voter_id INTEGER NOT NULL, entry_id INTEGER NOT NULL,
            voted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (contest_id, voter_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS news_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT UNIQUE NOT NULL, chat_id TEXT,
            message_id INTEGER, title TEXT, currency TEXT, event_time TEXT,
            posted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, message_id INTEGER NOT NULL,
            kind TEXT DEFAULT 'misc', ref_id INTEGER, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (chat_id, message_id))''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_kv (
            key TEXT PRIMARY KEY, value TEXT, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.execute('''CREATE TABLE IF NOT EXISTS version_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, version TEXT UNIQUE NOT NULL, notified INTEGER DEFAULT 0,
            notified_at TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')
        c.commit()
        # إدراج الإعدادات الافتراضية
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)", (k, str(v)))
        for k, v in DEFAULT_CHANNELS.items():
            c.execute("INSERT OR IGNORE INTO channel_settings (key, value) VALUES (?, ?)", (k, v))
        for k, (label, plans) in FLAG_DEFS.items():
            c.execute(
                "INSERT OR IGNORE INTO feature_flags (key, enabled, plans, rollout) VALUES (?, 1, ?, 100)",
                (k, plans),
            )
        # أسعار المتجر الافتراضية
        for sub_type, cfg in SUBSCRIPTION_TYPES.items():
            for plan in ('basic', 'pro', 'vip'):
                c.execute(
                    "INSERT OR IGNORE INTO store_prices (sub_type, plan, price_usdt, points_cost, active) "
                    "VALUES (?, ?, ?, ?, 1)",
                    (sub_type, plan, cfg.get('price_usdt'), cfg.get('points_cost')),
                )
        c.commit()

    # قاعدة الاشتراكات (SQLite)
    with db_conn(SUB_DB) as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute('''CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT, language_code TEXT,
            is_bot INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_active TIMESTAMP DEFAULT CURRENT_TIMESTAMP, is_blocked INTEGER DEFAULT 0, blocked_reason TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS active_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, subscription_type TEXT NOT NULL,
            subscription_name TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT,
            is_active INTEGER DEFAULT 1, added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            plan TEXT DEFAULT 'pro', notified_3d INTEGER DEFAULT 0,
            notified_1d INTEGER DEFAULT 0, notified_end INTEGER DEFAULT 0)''')
        c.execute('''CREATE TABLE IF NOT EXISTS usage_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, feature TEXT NOT NULL,
            count INTEGER DEFAULT 0, last_used TIMESTAMP DEFAULT CURRENT_TIMESTAMP, UNIQUE(user_id, feature))''')
        c.commit()

    ensure_main_user(ADMIN_ID)
    log.info("✅ All DBs initialized (SQLite)")


# ══════════════════════════════════════════════════════════════════════
# 24) إحصائيات متقدمة
# ══════════════════════════════════════════════════════════════════════
def stats_timeseries(days=30):
    """يرجع سلاسل زمنية للوحة الويب."""
    dates = [(datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(days - 1, -1, -1)]

    def z():
        return {d: 0 for d in dates}

    ts = {
        'dates': dates, 'new_users': z(), 'analyses': z(), 'recs': z(),
        'wins': z(), 'losses': z(), 'revenue': z(), 'active': z(),
    }
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days - 1)).strftime('%Y-%m-%d')
    try:
        with db_conn(SUB_DB) as c:
            for d, n in c.execute(
                "SELECT SUBSTRING(created_at, 1, 10) as d, COUNT(*) FROM users WHERE created_at >= ? GROUP BY d",
                (cutoff,),
            ):
                if d in ts['new_users']:
                    ts['new_users'][d] = n
    except Exception:
        pass
    try:
        with db_conn() as c:
            for d, k, n in c.execute(
                "SELECT SUBSTRING(created_at, 1, 10) as d, COALESCE(kind,'analysis'), COUNT(*) "
                "FROM signals WHERE created_at >= ? GROUP BY d, 2",
                (cutoff,),
            ):
                if d in ts['analyses']:
                    ts['recs' if k == 'rec' else 'analyses'][d] += n
            for d, w, l in c.execute(
                "SELECT SUBSTRING(created_at, 1, 10) as d, "
                "SUM(CASE WHEN COALESCE(auto_result,result)='win' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN COALESCE(auto_result,result)='loss' THEN 1 ELSE 0 END) "
                "FROM signals WHERE created_at >= ? GROUP BY d",
                (cutoff,),
            ):
                if d in ts['wins']:
                    ts['wins'][d] = w or 0
                    ts['losses'][d] = l or 0
            for d, n in c.execute(
                "SELECT SUBSTRING(created_at, 1, 10) as d, COUNT(DISTINCT user_id) "
                "FROM signals WHERE created_at >= ? GROUP BY d",
                (cutoff,),
            ):
                if d in ts['active']:
                    ts['active'][d] = n
    except Exception:
        pass
    return {k: (v if k == 'dates' else [v[d] for d in dates]) for k, v in ts.items()}


def model_performance(limit=3000):
    """أداء النماذج."""
    try:
        with db_conn() as c:
            rows = c.execute(
                "SELECT symbol, candle, kind, decision, models_json, COALESCE(auto_result, result), "
                "prompt_ver, session_key, mode FROM signals "
                "WHERE COALESCE(auto_result, result) IN ('win','loss') ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    except Exception:
        return {'total': 0, 'latency': {}}
    dims = {k: {} for k in ('model', 'model×asset', 'asset', 'frame', 'session', 'mode', 'kind', 'prompt')}

    def _bucket(d, key, win):
        b = d.setdefault(key, [0, 0])
        b[0] += 1
        b[1] += 1 if win else 0

    for symbol, candle, kind, decision, mj, res, pv, sk, mode in rows:
        win = res == 'win'
        try:
            models = json.loads(mj or '[]')
        except ValueError:
            models = []
        frame = (candle or '').split(',')[0]
        for m in models:
            if m.get('ok') and m.get('decision') == decision:
                _bucket(dims['model'], m['model'], win)
                _bucket(dims['model×asset'], f"{m['model']} | {symbol}", win)
        for dim, key in (
            ('asset', symbol), ('frame', frame), ('session', sk or '—'),
            ('mode', mode or '—'), ('kind', kind or '—'), ('prompt', pv or '—'),
        ):
            _bucket(dims[dim], key, win)
    out = {
        dim: sorted(
            [(k, n, w, n - w, f"{w / n * 100:.0f}%") for k, (n, w) in d.items()],
            key=lambda x: -x[1],
        )
        for dim, d in dims.items()
    }
    out['total'] = len(rows)
    out['latency'] = {}
    return out
