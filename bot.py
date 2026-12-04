"""
╔══════════════════════════════════════════════════════════════════════╗
║                                                                      ║
║   Obeida Trading Bot — Main Entry Point                              ║
║   الملف الرئيسي (Handlers + Jobs + Flask + main)                     ║
║                                                                      ║
║   Version: 9.2                                                       ║
║   يستورد من: config.py + database.py + services.py + utils.py        ║
║                                                                      ║
╚══════════════════════════════════════════════════════════════════════╝
"""

import asyncio
import csv
import hmac
import io
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone
from functools import wraps

import pytz
import requests
from flask import Flask, abort, redirect, render_template_string, request, session, url_for
from telegram import (
    InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
    ReplyKeyboardMarkup, Update,
)
from telegram.constants import ParseMode
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut
from telegram.ext import (
    Application, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler,
    ContextTypes, ConversationHandler, MessageHandler, TypeHandler, filters,
)

# ══════════════════════════════════════════════════════════════════════
# الاستيرادات الداخلية
# ══════════════════════════════════════════════════════════════════════
from config import (
    ADMIN_BUTTONS, ADMIN_ID, ADMIN_PASSWORD, ADMIN_USERNAME, ALL_PLAN_KEYS,
    ANALYSIS_MODELS, CANDLE_SPEEDS, CATEGORIES,
    DB_NAME, DEC_LABEL, DEFAULT_PLAN, DURATION_LABELS, FRAME_RANK, K,
    MAIN_MENU, M, MODEL_CHAT, PLANS, PROMPT_VERSION, SCHEMA_MAIN, SCHEMA_SUB,
    SECRET_KEY, SETTINGS_META, SUB_BUTTONS, SUB_DB, SUBSCRIPTION_TYPES,
    TIMEZONES, TOKEN, TRADE_TIMES, VERSION, WHAT_LABEL,
    # الحالات
    ACTIVATE_CODE_MODE, ADMIN_MAIN, ANALYZE_ASSET, ANALYZE_CAT, ANALYZE_MODE,
    AUTO_SIGNAL_MENU, CALC_CAPITAL, CALC_ENTRY, CALC_RISK, CALC_SL,
    CATEGORY_SELECTION, CHAT_MODE, CONTEST_MENU, HELP_MENU,
    RECOMMENDATION_MODE, SETTINGS_CANDLE, SETTINGS_HUB, SETTINGS_LANG,
    SETTINGS_MODE, SETTINGS_TIME, SETTINGS_TZ, STORE_MENU, SUPPORT_MODE,
    # الدوال
    build_header, is_btn, kl, plan_name, tr, translate_symbol,
    FLAG_DEFS, build_prompt,
)
from database import (
    ActivationCodes, Admins, Broadcasts, Cache, ChannelSettings, Contests,
    ContestEntries, ContestVotes, PendingPosts, Promo, ReferralSystem,
    SignalStore, StoreOrders, StorePrices, SubscriptionSystem, SupportSystem,
    SystemSettings, Usage, UserSignalPrefs, VersionHistory,
    _MISS, analysis_access, audit, chat_access, consume_trial, ensure_main_user,
    get_lang, get_plan, get_user_setting, get_user_timezone, init_all_dbs,
    is_subscribed, log_change, now_iso, plan_limit, rate_limiter,
    save_user_setting, trial_left, using_postgres,
)
from services import (
    NowPayments, _alert_admin_provider, _bc_run, _call_model, _chat_call,
    build_channel_report, confirm_store_payment, create_store_order,
    download_chart, draw_levels, evaluate_pending_signals, fetch_candles,
    fmt_price, get_market_session, market_context, market_prompt_line,
    mtf_frames, news_lines, no_trade_reasons, nt_lines, parse_signal,
    post_to_channel, price_check, publish_or_queue, request_calibration,
    run_auto_signals, run_contest_tick, run_news_job, run_scheduled_broadcasts,
    session_warnings, system_health, compute_consensus, is_invalid_image,
    clean_model_text, tidy_model_text, entry_far, position_size,
    build_channel_report, upcoming_high_impact, _error_times,
)
from utils import (
    _deliver, _guard, _safe_edit, _safe_reply, _send, admin_cmd, admin_main_keyboard,
    back_button, cancel_button, cleanup_old_images, compress_image, days_until,
    encode_image, format_symbol, grid, home_button, human_duration,
    kb_for, kb_locked, kb_main, kb_simple, keep_path, md_to_html, notify_admins,
    parse_buttons, safe_remove, signal_kb, sparkline, to_float,
)


# ══════════════════════════════════════════════════════════════════════
# إعداد التسجيل
# ══════════════════════════════════════════════════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("obeida")


# ══════════════════════════════════════════════════════════════════════
# /start
# ══════════════════════════════════════════════════════════════════════
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    uid = user.id
    is_new = SubscriptionSystem.register_user(
        uid, user.username, user.first_name, user.last_name,
        user.language_code, user.is_bot,
    )
    ReferralSystem.get_or_create_user(uid)
    ensure_main_user(uid)

    # اللغة الافتراضية
    if is_new and user.language_code and user.language_code.startswith('en'):
        save_user_setting(uid, 'lang', 'en')
    lang = get_lang(uid)

    # الإحالة
    if is_new and context.args and context.args[0].startswith('ref_'):
        try:
            referrer = int(context.args[0][4:])
            if referrer != uid and SubscriptionSystem.get_user_row(referrer):
                ok, tiers = ReferralSystem.add_referral(referrer, uid)
                if ok:
                    msg = f"🎉 **إحالة ناجحة!** +{SystemSettings.get('referral_points', 1)} نقطة."
                    for th, kind, val in tiers:
                        msg += f"\n🏅 وصلت إلى {th} إحالات: +{val} {'نقطة' if kind == 'points' else 'يوم اشتراك'}!"
                    try:
                        await _send(context.bot, referrer, msg)
                    except Exception:
                        pass
        except (ValueError, IndexError):
            pass

    # الترحيب
    session = get_market_session(uid, lang)
    if is_subscribed(uid):
        ok, name, det = SubscriptionSystem.check_subscription(uid)
        plan = (det or {}).get('plan') if ok else 'vip'
        text = tr(
            'welcome_sub', lang, v=VERSION, plan=plan_name(plan, lang),
            name=name if ok else '👑', session=session['session'], vol=session['volatility'],
        )
    else:
        tl = trial_left(uid)
        text = tr(
            'welcome_locked', lang, v=VERSION, session=session['session'],
            trial=tr('trial_line', lang, n=tl) if tl > 0 else '',
        )
    await _safe_reply(update.effective_message, text, reply_markup=kb_for(uid, lang))
    return MAIN_MENU


# ══════════════════════════════════════════════════════════════════════
# العودة للقائمة الرئيسية
# ══════════════════════════════════════════════════════════════════════
async def return_to_main(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    context.user_data.pop('calc', None)
    await _safe_reply(update.effective_message, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def _flag_gate(msg, uid, lang, key):
    """يتحقق من تفعيل ميزة."""
    from database import Flags
    if Flags.is_on(key, uid):
        return True
    await _safe_reply(msg, tr('feature_off', lang))
    return False


async def deny_access(message, lang, reason, info=None, kind='analysis'):
    """يرفض الوصول برسالة مناسبة."""
    info = info or {}
    await _safe_reply(
        message,
        tr(
            reason, lang, limit=info.get('limit'),
            plan=plan_name(info.get('plan'), lang),
            what=WHAT_LABEL[kind][1 if lang == 'en' else 0],
        ),
    )


# ══════════════════════════════════════════════════════════════════════
# معالج القائمة الرئيسية
# ══════════════════════════════════════════════════════════════════════
async def handle_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    text = (msg.text or '').strip()
    user = update.effective_user
    uid = user.id
    SubscriptionSystem.register_user(uid, user.username, user.first_name)
    lang = get_lang(uid)
    B = lambda key: is_btn(text, key)

    # الأدمن
    if Admins.is_admin(uid) and (text in ADMIN_BUTTONS or B('admin')):
        return await handle_admin_main(update, context)

    # Rate limit
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return MAIN_MENU

    # التنقل الأساسي
    if B('home') or B('cancel'):
        return await return_to_main(update, context)

    if B('activate'):
        await _safe_reply(msg, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return ACTIVATE_CODE_MODE

    if B('account'):
        await show_my_account(update, context)
        return MAIN_MENU

    if B('support'):
        if not SystemSettings.get('support_enabled', 1):
            await _safe_reply(msg, tr('support_off', lang))
            return MAIN_MENU
        await _safe_reply(msg, tr('support_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
        return SUPPORT_MODE

    if B('channel'):
        ch = ChannelSettings.get('main')
        await _safe_reply(msg, tr('channel_txt', lang, ch=ch, url=f"https://t.me/{ch.lstrip('@')}"))
        return MAIN_MENU

    if B('referral'):
        await referral_command(update, context)
        return MAIN_MENU

    if B('top'):
        if await _flag_gate(msg, uid, lang, 'leaderboard'):
            await show_leaderboard(msg, lang, 'points')
        return MAIN_MENU

    if B('redeem'):
        if await _flag_gate(msg, uid, lang, 'redeem'):
            await show_redeem(msg, uid, lang)
        return MAIN_MENU

    if B('history'):
        await show_history(msg, uid, lang)
        return MAIN_MENU

    if B('settings'):
        return await show_settings_hub(update, context)

    if B('store'):
        if not await _flag_gate(msg, uid, lang, 'store'):
            return MAIN_MENU
        return await store_menu(update, context)

    if B('calc'):
        if not await _flag_gate(msg, uid, lang, 'calc'):
            return MAIN_MENU
        return await calc_start_text(update, context)

    # التحليل
    if B('analyze'):
        ok, reason, info = analysis_access(uid, 'analysis')
        if not ok:
            await deny_access(msg, lang, reason, info, 'analysis')
            return MAIN_MENU
        # ⚙️ حذف اختيار العملة — إرسال الصورة مباشرة
        await _safe_reply(
            msg, tr('send_image', lang),
            reply_markup=kb_simple(lang, 'home'),
        )
        context.user_data['asset'] = 'CHART'
        return ANALYZE_MODE

    # الدردشة
    if B('chat'):
        if not await _flag_gate(msg, uid, lang, 'chat'):
            return MAIN_MENU
        ok, reason, info = chat_access(uid)
        if not ok:
            await _safe_reply(
                msg, tr(reason, lang, limit=info.get('limit')),
                reply_markup=kb_for(uid, lang),
            )
            return MAIN_MENU
        await _safe_reply(msg, tr('chat_prompt', lang), reply_markup=kb_simple(lang, 'stopchat'))
        return CHAT_MODE

    return MAIN_MENU


# ══════════════════════════════════════════════════════════════════════
# الحساب
# ══════════════════════════════════════════════════════════════════════
async def show_my_account(update, context):
    user = update.effective_user
    uid = user.id
    lang = get_lang(uid)
    ok, name, det = SubscriptionSystem.check_subscription(uid)
    admin = Admins.is_admin(uid)
    plan = 'vip' if admin else ((det or {}).get('plan') if ok else None)
    end_info = ''
    if admin and not ok:
        sub = "👑 Admin"
    elif ok:
        sub = f"✅ {plan_name(plan, lang)} — {name}"
        if det.get('end'):
            try:
                end = datetime.fromisoformat(det['end'])
                rem = end - datetime.now()
                end_info = f"\n⏳ {rem.days}d {rem.seconds // 3600}h | 📅 {end.strftime('%Y-%m-%d %H:%M')}"
            except ValueError:
                pass
        else:
            end_info = "\n♾️"
    else:
        sub = "❌ —"

    lim = lambda f: ('∞' if plan_limit(plan, f) < 0 else plan_limit(plan, f))
    trial = f"🎁 {tr('trial_line', lang, n=trial_left(uid))}\n" if not ok and trial_left(uid) > 0 else ''
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    disc = Promo.get_discount(uid)

    text = tr(
        'account', lang, uid=uid, name=user.first_name or '—', uname=user.username or '—',
        sub=sub, end=end_info,
        au=Usage.today(uid, 'analysis'), al=lim('analyses'),
        ru=Usage.today(uid, 'rec'), rl=lim('recs'),
        cu=Usage.today(uid, 'chat'), cl=lim('chat'), trial=trial,
        an=stats.get('chart_analysis', 0), ch=stats.get('chat', 0), rc=stats.get('recommendation', 0),
        w=sg['win'], l=sg['loss'], d=sg['draw'], wr=sg['winrate'],
        pts=ReferralSystem.get_points(uid), refs=ReferralSystem.get_referral_count(uid),
        disc=(f"🎟 {disc}%" if disc else ''),
    )
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📋 نسخ" if lang == 'ar' else "📋 Copy", callback_data="copy_acc")]])
    context.user_data['copy_acc'] = text
    await _safe_reply(update.effective_message, text, reply_markup=kb)


# ══════════════════════════════════════════════════════════════════════
# الإحالة
# ══════════════════════════════════════════════════════════════════════
async def referral_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    refs = ReferralSystem.get_referral_count(uid)
    link = ReferralSystem.get_referral_link(context.bot.username, uid)
    await _safe_reply(
        update.effective_message,
        tr(
            'referral', lang, pts=ReferralSystem.get_points(uid), refs=refs,
            rp=SystemSettings.get('referral_points', 1),
            tiers=ReferralSystem.tiers_text(lang, refs), link=link,
        ),
    )


# ══════════════════════════════════════════════════════════════════════
# الاستبدال
# ══════════════════════════════════════════════════════════════════════
async def show_redeem(msg, uid, lang):
    cost = SystemSettings.get('redeem_hour_cost', 20)
    opts = [(1, '1h'), (6, '6h'), (24, '24h'), (72, '72h')]
    # إضافة كود تجريبي 3 ساعات = 5 نقاط
    rows = [InlineKeyboardButton(f"🎁 تجريبي 3س — 5⭐", callback_data="redeem_trial3h")]
    rows += [InlineKeyboardButton(f"{lbl} — {h * cost}⭐", callback_data=f"redeem_{h}") for h, lbl in opts]
    kb = InlineKeyboardMarkup(grid(rows, 2))
    await _safe_reply(
        msg,
        tr('redeem', lang, pts=ReferralSystem.get_points(uid), cost=cost),
        reply_markup=kb,
    )


# ══════════════════════════════════════════════════════════════════════
# المتصدرون
# ══════════════════════════════════════════════════════════════════════
async def show_leaderboard(msg, lang, kind, edit=False):
    rows = ReferralSystem.leaderboard(kind, 10)
    kname = ("النقاط" if kind == 'points' else "الإحالات") if lang == 'ar' else (
        "Points" if kind == 'points' else "Referrals")
    text = tr('top_title', lang, kind=kname)
    if not rows:
        text += tr('top_empty', lang)
    medals = ['🥇', '🥈', '🥉']
    for i, (u, v) in enumerate(rows):
        text += f"{medals[i] if i < 3 else str(i + 1) + '.'} {SubscriptionSystem.display_name(u)} — {v}\n"
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("⭐ " + ("النقاط" if lang == 'ar' else "Points"), callback_data="top_points"),
        InlineKeyboardButton("👥 " + ("الإحالات" if lang == 'ar' else "Referrals"), callback_data="top_refs"),
    ]])
    if edit:
        await _safe_edit(msg, text, reply_markup=kb)
    else:
        await _safe_reply(msg, text, reply_markup=kb)


# ══════════════════════════════════════════════════════════════════════
# سجل الإشارات
# ══════════════════════════════════════════════════════════════════════
async def show_history(msg, uid, lang):
    rows = SignalStore.recent(uid, 10)
    if not rows:
        await _safe_reply(msg, tr('history_empty', lang))
        return
    icon = {'win': '✅', 'loss': '❌', 'draw': '➖', None: '⏳'}
    text = tr('history_title', lang)
    for sid, sym, dec, conf, res, created, knd in rows:
        dec_label = DEC_LABEL.get(dec, DEC_LABEL['wait'])[1 if lang == 'en' else 0]
        text += (
            f"#{sid} {'📈' if knd == 'rec' else '📊'} "
            f"{format_symbol(sym, lang)} {dec_label} | "
            f"{conf if conf is not None else '—'}% | {icon.get(res, '⏳')} | {str(created)[:16]}\n"
        )
    sg = SignalStore.stats(uid)
    text += f"\n🎯 ✅ {sg['win']} | ❌ {sg['loss']} | ➖ {sg['draw']} | {sg['winrate']}"
    await _safe_reply(msg, text)


# ══════════════════════════════════════════════════════════════════════
# الإعدادات
# ══════════════════════════════════════════════════════════════════════
async def show_settings_hub(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    st = get_user_setting(uid)
    mode = K['mode_caution' if st['analysis_mode'] == 'caution' else 'mode_normal'][1 if lang == 'en' else 0]
    kb = ReplyKeyboardMarkup([
        [kl('set_candle', lang), kl('set_mode', lang)],
        [kl('set_tz', lang), kl('set_lang', lang)],
        [kl('home', lang)],
    ], resize_keyboard=True)
    await _safe_reply(
        update.effective_message,
        tr(
            'settings_hub', lang, candle=st['candle'], tt=st['trade_time'],
            mode=mode, tz=st['country_timezone'],
            lng='العربية' if lang == 'ar' else 'English',
        ),
        reply_markup=kb,
    )
    return SETTINGS_HUB


async def handle_settings_hub(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'set_candle'):
        kb = grid([[s] for s in CANDLE_SPEEDS], 3) + [[kl('home', lang)]]
        await _safe_reply(msg, tr('candle_prompt', lang), reply_markup=ReplyKeyboardMarkup(
            [[s for s in CANDLE_SPEEDS[i:i + 3]] for i in range(0, len(CANDLE_SPEEDS), 3)] + [[kl('home', lang)]],
            resize_keyboard=True,
        ))
        return SETTINGS_CANDLE
    if is_btn(text, 'set_mode'):
        await _safe_reply(msg, tr('mode_prompt', lang), reply_markup=ReplyKeyboardMarkup(
            [[kl('mode_normal', lang), kl('mode_caution', lang)], [kl('home', lang)]],
            resize_keyboard=True,
        ))
        return SETTINGS_MODE
    if is_btn(text, 'set_tz'):
        kb = grid([[t] for t in TIMEZONES], 2) + [[kl('home', lang)]]
        await _safe_reply(
            msg, tr('tz_prompt', lang, cur=get_user_timezone(uid)),
            reply_markup=ReplyKeyboardMarkup(
                [[t for t in TIMEZONES[i:i + 2]] for i in range(0, len(TIMEZONES), 2)] + [[kl('home', lang)]],
                resize_keyboard=True,
            ),
        )
        return SETTINGS_TZ
    if is_btn(text, 'set_lang'):
        await _safe_reply(msg, tr('lang_prompt', lang), reply_markup=ReplyKeyboardMarkup(
            [["🇸🇦 العربية", "🇬🇧 English"], [kl('home', lang)]], resize_keyboard=True,
        ))
        return SETTINGS_LANG
    return SETTINGS_HUB


async def handle_settings_candle(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if text in CANDLE_SPEEDS:
        save_user_setting(uid, 'candle', text)
        kb = grid([[t] for t in TRADE_TIMES], 2) + [[kl('home', lang)]]
        await _safe_reply(
            msg, tr('time_prompt', lang, c=text),
            reply_markup=ReplyKeyboardMarkup(
                [[t for t in TRADE_TIMES[i:i + 2]] for i in range(0, len(TRADE_TIMES), 2)] + [[kl('home', lang)]],
                resize_keyboard=True,
            ),
        )
        return SETTINGS_TIME
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_CANDLE


async def handle_settings_time(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if text in TRADE_TIMES:
        save_user_setting(uid, 'trade_time', text)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_TIME


async def handle_settings_mode(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'mode_normal') or is_btn(text, 'mode_caution'):
        save_user_setting(uid, 'analysis_mode', 'caution' if is_btn(text, 'mode_caution') else 'normal')
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', lang))
    return SETTINGS_MODE


async def handle_settings_tz(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    try:
        tzname = next((t for t in pytz.all_timezones if t.lower() == text.lower()), None)
    except Exception:
        tzname = None
    if tzname:
        save_user_setting(uid, 'country_timezone', tzname)
        await _safe_reply(msg, tr('saved', lang))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('tz_bad', lang))
    return SETTINGS_TZ


async def handle_settings_lang(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if 'English' in text or 'العربية' in text:
        save_user_setting(uid, 'lang', 'en' if 'English' in text else 'ar')
        await _safe_reply(msg, tr('saved', get_lang(uid)))
        return await show_settings_hub(update, context)
    await _safe_reply(msg, tr('bad_choice', get_lang(uid)))
    return SETTINGS_LANG
    
# ══════════════════════════════════════════════════════════════════════
# التفعيل
# ══════════════════════════════════════════════════════════════════════
async def activate_command(update, context):
    lang = get_lang(update.effective_user.id)
    await _safe_reply(update.effective_message, tr('act_prompt', lang), reply_markup=kb_simple(lang, 'cancel'))
    return ACTIVATE_CODE_MODE


def _end_text(end_iso, lang):
    if not end_iso:
        return 'مدى الحياة' if lang == 'ar' else 'Lifetime'
    return end_iso[:16].replace('T', ' ')


async def handle_activate_code(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    from database import ActivationGuard
    mins = ActivationGuard.locked_minutes(uid)
    if mins:
        await _safe_reply(msg, tr('act_locked', lang, m=mins))
        return ACTIVATE_CODE_MODE
    code = text.upper().replace(' ', '')
    if code.startswith('OBEIDA-'):
        ok, m, data = ActivationCodes.validate_and_use(code, uid)
        if not ok:
            ActivationGuard.record_fail(uid)
            await _safe_reply(msg, tr('act_retry', lang, msg=m))
            return ACTIVATE_CODE_MODE
        sub_ok, sub = SubscriptionSystem.add_subscription(
            uid, data['sub_type'], added_by=ADMIN_ID,
            duration_seconds=data['duration'], plan=data['plan'],
        )
        if not sub_ok:
            await _safe_reply(msg, tr('err_unknown', lang))
            return ACTIVATE_CODE_MODE
        ActivationGuard.reset(uid)
        await _safe_reply(
            msg,
            tr('act_ok', lang, plan=plan_name(sub['plan'], lang), name=sub['name'],
               end=_end_text(sub['end'], lang), code=code),
            reply_markup=kb_main(uid, lang),
        )
        await notify_admins(
            context.bot,
            f"🎫 **اشتراك جديد بكود**\n👤 @{user.username or uid} (`{uid}`)\n🔑 `{code}`\n💎 {plan_name(sub['plan'])} — {sub['name']}",
            perm='stats',
        )
        return MAIN_MENU
    ok, kind, val = Promo.redeem(code, uid)
    if not ok:
        ActivationGuard.record_fail(uid)
        await _safe_reply(msg, tr('promo_bad', lang))
        return ACTIVATE_CODE_MODE
    ActivationGuard.reset(uid)
    if kind == 'days':
        _, _, det = SubscriptionSystem.check_subscription(uid)
        await _safe_reply(
            msg, tr('promo_days', lang, n=val, end=_end_text((det or {}).get('end'), lang)),
            reply_markup=kb_for(uid, lang),
        )
    elif kind == 'points':
        await _safe_reply(msg, tr('promo_points', lang, n=val), reply_markup=kb_for(uid, lang))
    else:
        await _safe_reply(msg, tr('promo_percent', lang, n=val), reply_markup=kb_for(uid, lang))
    return MAIN_MENU


async def promo_command(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    if not context.args:
        await _safe_reply(update.effective_message, tr('act_prompt', lang))
        return
    ok, kind, val = Promo.redeem(context.args[0], uid)
    if not ok:
        await _safe_reply(update.effective_message, tr('promo_bad', lang))
        return
    key = {'days': 'promo_days', 'points': 'promo_points', 'percent': 'promo_percent'}[kind]
    _, _, det = SubscriptionSystem.check_subscription(uid)
    await _safe_reply(update.effective_message, tr(key, lang, n=val, end=_end_text((det or {}).get('end'), lang)))


# ══════════════════════════════════════════════════════════════════════
# تحليل الصورة — مباشرة بدون اختيار عملة
# ══════════════════════════════════════════════════════════════════════
async def handle_analyze_cat(update, context):
    """لم يُستخدم بعد الآن — الاحتفاظ للتوافق."""
    return await return_to_main(update, context)


async def handle_analyze_asset(update, context):
    """لم يُستخدم بعد الآن — الاحتفاظ للتوافق."""
    return await return_to_main(update, context)


async def handle_analyze_mode(update, context):
    """يستقبل الصورة — ⚙️ مع زر "رجوع" بدل "تغيير الأصل"."""
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'back'):
        return await return_to_main(update, context)
    # أي نص آخر → إرشاد
    await _safe_reply(msg, tr('send_image', lang), reply_markup=kb_simple(lang, 'home'))
    return ANALYZE_MODE


async def _download_image(update, uid):
    """ينزّل الصورة من تيليجرام."""
    m = update.effective_message
    f = None
    if m.photo:
        f = await m.photo[-1].get_file()
    elif m.document and (m.document.mime_type or '').startswith('image/'):
        f = await m.document.get_file()
    if not f:
        return None
    from config import IMAGE_CACHE_DIR
    path = os.path.join(IMAGE_CACHE_DIR, f"img_{uid}_{int(time.time() * 1000)}.jpg")
    await f.download_to_drive(path)
    return path


async def handle_image_analysis(update, context):
    """⚙️ معالج تحليل الصورة الرئيسي."""
    uid = update.effective_user.id
    msg = update.effective_message
    lang = get_lang(uid)
    ok, reason, info = analysis_access(uid)
    if not ok:
        await deny_access(msg, lang, reason, info)
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return ANALYZE_MODE
    path = await _download_image(update, uid)
    if not path:
        await _safe_reply(msg, tr('img_fail', lang))
        return ANALYZE_MODE
    st = get_user_setting(uid)
    symbol = context.user_data.get('asset', 'CHART')
    try:
        await run_analysis(update, context, [path], symbol, [st['candle']], st['trade_time'])
    finally:
        safe_remove(path)
    await _safe_reply(msg, tr('another_chart', lang), reply_markup=kb_simple(lang, 'back', 'home'))
    return ANALYZE_MODE


# ══════════════════════════════════════════════════════════════════════
# التحليل الرئيسي (run_analysis) — ⚙️ معدّل
# ══════════════════════════════════════════════════════════════════════
ANALYSIS_FEATURE = 'chart_analysis'


async def run_analysis(update, context, image_paths, symbol, frames, trade_time, wait_msg=None, kind='analysis'):
    """⚙️ التحليل الرئيسي — محذوف اسم النماذج + اتفاق النماذج."""
    uid = update.effective_user.id
    message = update.effective_message
    lang = get_lang(uid)
    i = 1 if lang == 'en' else 0
    ok, reason, info = analysis_access(uid, kind)
    if wait_msg is None:
        wait_msg = await _safe_reply(message, tr('analyzing' if kind == 'analysis' else 'analyzing_rec', lang))
    if not ok:
        await _deliver(message, wait_msg, tr(reason, lang, limit=info.get('limit'),
                                             plan=plan_name(info.get('plan'), lang),
                                             what=WHAT_LABEL[kind][i]))
        return None
    plan = info['plan']
    compressed = []
    try:
        loop = asyncio.get_running_loop()
        for pth in image_paths:
            compressed.append(await loop.run_in_executor(None, compress_image, pth))
        b64s = [encode_image(c) for c in compressed]
        if not b64s or not all(b64s):
            await _deliver(message, wait_msg, tr('img_fail', lang))
            return None

        st = get_user_setting(uid)
        mode, tz = st['analysis_mode'], st['country_timezone']
        session = get_market_session(uid, lang)
        from database import Flags
        f_news = Flags.is_on('news_alerts', uid, plan)
        f_mkt = Flags.is_on('market_data', uid, plan)
        f_nt = Flags.is_on('no_trade_filter', uid, plan)

        news = []
        if f_news or f_nt:
            news = await loop.run_in_executor(
                None, upcoming_high_impact, symbol,
                SystemSettings.get('news_warning_minutes', 45),
            )
        ctx = None
        if f_mkt and symbol != 'CHART':
            ctx = market_context(await loop.run_in_executor(None, fetch_candles, symbol, frames[0]))

        prompt = build_prompt(symbol, frames, trade_time, session, lang, mode, len(b64s), tz, kind, market=ctx)
        results = await asyncio.gather(*[_call_model(m, prompt, b64s) for m in ANALYSIS_MODELS])

        recs = []
        for r in results:
            rec = {'model': r['model'], 'ok': bool(r.get('ok')), 'kind': r.get('error_kind'),
                   'error': r.get('error'), 'latency_ms': r.get('latency_ms')}
            if r.get('ok'):
                raw = tidy_model_text(clean_model_text(r['content']))
                if is_invalid_image(raw):
                    rec.update(ok=False, invalid=True)
                else:
                    rec.update(parse_signal(raw))
                    rec['raw'] = raw
            recs.append(rec)

        cons = compute_consensus(recs)
        if cons is None:
            if any(r.get('invalid') for r in recs):
                await _deliver(message, wait_msg, tr('img_invalid', lang))
                return None
            ekind = next((r['kind'] for r in recs if r.get('kind')), 'unknown')
            detail = next((r['error'] for r in recs if r.get('error')), '')
            _error_times.append(time.time())
            log.error("analysis failed kind=%s %s", ekind, detail)
            await _deliver(message, wait_msg, tr('err_' + ekind if ('err_' + ekind) in M else 'err_unknown', lang))
            await _alert_admin_provider(context, ekind, detail)
            return None

        primary = recs[cons['primary']]
        p = {k: primary.get(k) for k in ('decision', 'decision_raw', 'confidence', 'entry', 'sl', 'tp1', 'tp2', 'tp3', 'levels_valid')}
        decision = 'wait' if cons['tie'] else p['decision']
        if mode == 'caution' and decision in ('buy', 'sell') and (p['confidence'] or 0) < 75:
            decision = 'wait'

        market_lines, mismatch = [], False
        chk = price_check(primary.get('price'), ctx)
        if chk:
            if chk['ok']:
                market_lines.append(f"📡 {'السعر الفعلي' if lang == 'ar' else 'Live price'}: {fmt_price(chk['last'])} ✓")
            else:
                mismatch = True
                market_lines.append(
                    ("📡 ⚠️ السعر في الصورة %s يبعد %.2f%% عن السعر الفعلي %s — تأكد من الأصل والفريم."
                     if lang == 'ar' else
                     "📡 ⚠️ Chart price %s is %.2f%% away from live %s — check asset/timeframe.")
                    % (fmt_price(primary.get('price')), chk['dev_pct'], fmt_price(chk['last']))
                )
        if decision in ('buy', 'sell') and entry_far(p['entry'], ctx):
            market_lines.append("⚠️ " + ("الدخول بعيد عن السعر الفعلي — قد تكون الإشارة قديمة." if lang == 'ar'
                                          else "Entry is far from live price — signal may be stale."))

        nt, blocked = [], False
        nt_mode = SystemSettings.get('no_trade_filter', 2)
        if f_nt and nt_mode > 0 and decision in ('buy', 'sell'):
            nt = no_trade_reasons(symbol, news, ctx, mismatch, False,
                                  dead_pct=SystemSettings.get('dead_market_ratio_pct', 50))
            if nt_mode == 2 and any(r in NT_HARD for r in nt):
                blocked, decision = True, 'wait'
        p['decision'] = decision
        if decision == 'wait':
            p['levels_valid'] = False

        seen = None
        if symbol == 'CHART':
            from services import _field as _fld, _strip_md as _sm
            seen = _fld(_sm(primary['raw']), 'asset_seen')
            if seen:
                seen = seen.strip(' []*')[:40]
                if seen in ('—', '-', ''):
                    seen = None

        from config import H
        h = H[lang]
        dl = DEC_LABEL[decision][i]

        # ⚙️ بناء النص — محذوف "النماذج" و "اتفاق النماذج"
        parts = [
            build_header(lang, decision, symbol, frames, trade_time, session, tz, mode, kind, seen),
        ]
        if blocked:
            parts.append(
                ("🚫 **تم تحويل القرار إلى انتظار — فلتر عدم التداول:**" if lang == 'ar'
                 else "🚫 **Decision switched to wait — no-trade filter:**")
                + "\n" + "\n".join(nt_lines(nt, lang))
            )
        parts += ["", primary['raw']]

        # إضافة R:R
        extras = []
        if decision in ('buy', 'sell') and p['levels_valid']:
            from services import compute_rr
            rr = compute_rr(p['entry'], p['sl'], [p['tp1'], p['tp2'], p['tp3']])
            if rr:
                rr_text = "📐 **R:R** — " + " | ".join(f"TP{i} 1:{r:.2f}" for i, r in rr)
                extras.append(rr_text)

        extras += market_lines
        extras += news_lines(news, lang) if f_news else []
        extras += session_warnings(lang, symbol=symbol)
        if nt and not blocked:
            extras += nt_lines(nt, lang)
        extras = [e for e in extras if e]
        if extras:
            parts += ["", "━━━━━━━━━━━━━━━━━━"] + extras

        # ⚙️ footer — محذوف "النماذج" و "اتفاق النماذج"
        footer = [
            "━━━━━━━━━━━━━━━━━━",
            f"📢 **{h['channel']}:** `{ChannelSettings.get('main')}`",
            h['disclaimer'],
        ]
        text_core = "\n".join(parts)

        counted = decision in ('buy', 'sell')
        notes = []
        if counted:
            if info.get('trial'):
                consume_trial(uid)
                left = trial_left(uid)
                notes.append(tr('trial_line' if left > 0 else 'trial_over', lang, n=left))
        else:
            notes.append(h['counted_no'])
        final = text_core + "\n" + "\n".join(footer) + ("\n" + "\n".join(notes) if notes else '')

        slim = [{k: v for k, v in r.items() if k != 'raw'} for r in recs]
        sid = SignalStore.add(
            uid, symbol if symbol != 'CHART' else (seen or 'CHART'),
            frames, trade_time, p, f"{cons['agree']}/{cons['total']}", slim,
            text_core, plan, lang, kind,
        )
        SignalStore.tag(sid, prompt_ver=f"{PROMPT_VERSION}-{kind}",
                        session_key=session.get('key'), mode=mode)
        for idx, cpath in enumerate(compressed):
            try:
                shutil.copy2(cpath, keep_path(sid, idx))
            except Exception:
                pass
        await _deliver(message, wait_msg, final, signal_kb(sid, lang, plan, p, uid))

        if counted:
            Usage.inc(uid, 'analysis' if kind == 'analysis' else 'rec')
            SubscriptionSystem.increment_usage(uid, ANALYSIS_FEATURE if kind == 'analysis' else 'recommendation')
            ReferralSystem.add_points(uid, SystemSettings.get('analysis_points', 1), kind)

        if kind == 'rec' and decision in ('buy', 'sell'):
            await publish_or_queue(
                context, sid, text_core + "\n" + "\n".join(footer),
                p, cons['agree'], cons['total'], symbol,
            )
        return final
    except Exception as e:
        log.error("analysis exception: %s", e)
        traceback.print_exc()
        _error_times.append(time.time())
        await _deliver(message, wait_msg, tr('err_unknown', lang))
        return None
    finally:
        for c in compressed:
            if c not in image_paths:
                safe_remove(c)


# ══════════════════════════════════════════════════════════════════════
# الدردشة
# ══════════════════════════════════════════════════════════════════════
async def handle_chat_message(update, context):
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'stopchat') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    ok, reason, info = chat_access(uid)
    if not ok:
        await _safe_reply(msg, tr(reason, lang, limit=info.get('limit')))
        return await return_to_main(update, context)
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return CHAT_MODE

    wait = await _safe_reply(msg, tr('thinking', lang))
    hist = context.user_data.setdefault('chat_hist', [])
    system = (
        "أنت Obeida Trading مساعد ذكي شامل. أجب بالعربية بوضوح وتنظيم." if lang == 'ar'
        else "You are Obeida Trading, a helpful assistant. Answer clearly in English."
    )
    res = None
    for model in dict.fromkeys([MODEL_CHAT] + ANALYSIS_MODELS):
        body = {
            "model": model, "max_tokens": 2000, "temperature": 0.3,
            "messages": [{"role": "system", "content": system}] + hist[-6:] + [{"role": "user", "content": text}],
        }
        res = await _chat_call(body, timeout=60)
        if res['ok']:
            break
    if res and res['ok']:
        hist += [{"role": "user", "content": text}, {"role": "assistant", "content": res['content'][:2000]}]
        del hist[:-8]
        extra = ''
        if info.get('free'):
            extra = "\n\n" + tr('chat_free_note', lang, n=max(0, info['limit'] - Usage.today(uid, 'chat') - 1))
        await _deliver(msg, wait, res['content'] + extra)
        Usage.inc(uid, 'chat')
        SubscriptionSystem.increment_usage(uid, 'chat')
        ReferralSystem.add_points(uid, SystemSettings.get('chat_points', 1), 'chat')
    else:
        ek = (res or {}).get('error_kind', 'unknown')
        _error_times.append(time.time())
        log.error("chat failed kind=%s %s", ek, (res or {}).get('error'))
        txt = tr('err_' + ek if ('err_' + ek) in M else 'chat_err', lang)
        if Admins.is_admin(uid):
            txt += f"\n🔍 {ek}: {(res or {}).get('error', '')}"
        await _deliver(msg, wait, txt)
        await _alert_admin_provider(context, ek, (res or {}).get('error', ''))
    return CHAT_MODE


# ══════════════════════════════════════════════════════════════════════
# التوصيات (سحب الشارت)
# ══════════════════════════════════════════════════════════════════════
async def handle_recommendation(update, context):
    """⚙️ التوصية — فريم واحد فقط (mtf=1)."""
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text, 'home') or is_btn(text, 'cancel'):
        return await return_to_main(update, context)
    if is_btn(text, 'back'):
        kb = [[c] for c in CATEGORIES] + [[kl('home', lang)]]
        await _safe_reply(msg, tr('rec_menu', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return RECOMMENDATION_MODE
    if text in CATEGORIES:
        kb = [[format_symbol(a, lang)] for a in CATEGORIES[text]] + [[kl('back', lang), kl('home', lang)]]
        context.user_data['rec_cat'] = text
        await _safe_reply(msg, tr('rec_pick', lang, cat=text), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
        return CATEGORY_SELECTION
    # ابحث عن الأصل
    symbol = next((s for lst in CATEGORIES.values() for s in lst if text == format_symbol(s, lang) or text == s), None)
    if not symbol:
        await _safe_reply(msg, tr('unknown', lang))
        return RECOMMENDATION_MODE

    ok, reason, info = analysis_access(uid, 'rec')
    if not ok:
        await deny_access(msg, lang, reason, info, 'rec')
        return MAIN_MENU
    if not rate_limiter.is_allowed(uid):
        await _safe_reply(msg, tr('rate_limited', lang))
        return RECOMMENDATION_MODE

    st = get_user_setting(uid)
    # ⚙️ فريم واحد فقط
    frames = [st['candle']]
    wait = await _safe_reply(msg, tr('rec_fetch', lang, symbol=format_symbol(symbol, lang), frames=st['candle']))
    loop = asyncio.get_running_loop()
    chart = await loop.run_in_executor(None, download_chart, symbol, st['candle'])
    try:
        if not chart or not os.path.exists(chart):
            await _safe_edit(wait, tr('rec_fail', lang))
        else:
            await run_analysis(
                update, context, [chart], symbol, frames, st['trade_time'],
                wait_msg=wait, kind='rec',
            )
    finally:
        safe_remove(chart)
    kb = [[c] for c in CATEGORIES] + [[kl('home', lang)]]
    await _safe_reply(msg, tr('rec_next', lang), reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True))
    return RECOMMENDATION_MODE


# ══════════════════════════════════════════════════════════════════════
# الدعم
# ══════════════════════════════════════════════════════════════════════
async def handle_support(update, context):
    msg, text, user = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user
    uid = user.id
    lang = get_lang(uid)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    tid = SupportSystem.create_ticket(uid, user.username or str(uid), "دعم", text)
    await notify_admins(
        context.bot,
        f"🆘 **دعم #{tid}**\n\n👤 @{user.username or uid} | ID: `{uid}`\n💬 {text[:800]}\n\nللرد: /reply {tid} ردك",
        perm='tickets',
    )
    await _safe_reply(msg, tr('support_sent', lang, tid=tid))
    return await return_to_main(update, context)


# ══════════════════════════════════════════════════════════════════════
# حاسبة الحجم
# ══════════════════════════════════════════════════════════════════════
def _parse_num(text):
    v = to_float(text)
    return v if v is not None and v > 0 else None


async def _calc_ask_capital(msg, lang):
    await _safe_reply(msg, tr('calc_cap', lang), reply_markup=kb_simple(lang, 'cancel'))
    return CALC_CAPITAL


async def calc_start_text(update, context):
    """يبدأ الحاسبة التلقائية (بدون بيانات تحليل)."""
    uid = update.effective_user.id
    lang = get_lang(uid)
    sig = SignalStore.last(uid)
    data = {}
    if sig and sig['entry'] and sig['sl'] and sig['created_at']:
        try:
            age = datetime.utcnow() - datetime.strptime(sig['created_at'][:19], '%Y-%m-%d %H:%M:%S')
            if age < timedelta(hours=6):
                data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
        except ValueError:
            pass
    context.user_data['calc'] = data
    return await _calc_ask_capital(update.effective_message, lang)


async def calc_from_signal(update, context):
    """⚙️ حاسبة تلقائية من إشارة سابقة."""
    q = update.callback_query
    await q.answer()
    uid = update.effective_user.id
    lang = get_lang(uid)
    sig = SignalStore.get(int(q.data.split('_')[1]))
    data = {}
    if sig and sig['user_id'] == uid and sig['entry'] and sig['sl']:
        data = {'entry': sig['entry'], 'sl': sig['sl'], 'tps': [sig['tp1'], sig['tp2'], sig['tp3']]}
    context.user_data['calc'] = data
    return await _calc_ask_capital(q.message, lang)


async def calc_capital(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_CAPITAL
    context.user_data['calc']['capital'] = v
    await _safe_reply(msg, tr('calc_risk', lang), reply_markup=ReplyKeyboardMarkup(
        [["0.5", "1", "2"], ["3", "5"], [kl('cancel', lang)]], resize_keyboard=True,
    ))
    return CALC_RISK


async def _calc_finish(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    d = context.user_data.get('calc', {})
    r = position_size(d['capital'], d['risk'], d['entry'], d['sl'])
    if not r:
        await _safe_reply(update.effective_message, tr('calc_bad', lang))
        return CALC_ENTRY
    tps = ''
    for i, tp in enumerate(d.get('tps') or [], 1):
        if tp:
            tps += f"🎯 TP{i}: {fmt_price(tp)} → +{r['units'] * abs(tp - d['entry']):,.2f}\n"
    await _safe_reply(
        update.effective_message,
        tr('calc_result', lang, cap=f"{d['capital']:,.2f}", risk=d['risk'], amt=f"{r['amount']:,.2f}",
           entry=fmt_price(d['entry']), sl=fmt_price(d['sl']), dist=fmt_price(r['distance']),
           units=f"{r['units']:,.2f}", lots=f"{r['lots']:.3f}", tps=tps),
        reply_markup=kb_for(uid, lang),
    )
    context.user_data.pop('calc', None)
    return MAIN_MENU


async def calc_risk(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None or v > 100:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_RISK
    d = context.user_data['calc']
    d['risk'] = v
    if d.get('entry') and d.get('sl'):
        return await _calc_finish(update, context)
    await _safe_reply(msg, tr('calc_entry', lang), reply_markup=kb_simple(lang, 'cancel'))
    return CALC_ENTRY


async def calc_entry(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_ENTRY
    context.user_data['calc']['entry'] = v
    await _safe_reply(msg, tr('calc_sl', lang))
    return CALC_SL


async def calc_sl(update, context):
    msg, text, uid = update.effective_message, update.effective_message.text or '', update.effective_user.id
    lang = get_lang(uid)
    if is_btn(text.strip(), 'cancel') or is_btn(text.strip(), 'home'):
        return await return_to_main(update, context)
    v = _parse_num(text)
    if v is None:
        await _safe_reply(msg, tr('calc_bad', lang))
        return CALC_SL
    context.user_data['calc']['sl'] = v
    return await _calc_finish(update, context)

# ══════════════════════════════════════════════════════════════════════
# 🆕 المتجر
# ══════════════════════════════════════════════════════════════════════
async def store_menu(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    st = get_user_setting(uid)
    plan = st.get('_plan', 'basic')  # نحتفظ بالباقة الحالية
    rows = []
    for sub_type, info in SUBSCRIPTION_TYPES.items():
        prices = StorePrices.get(sub_type, 'basic')
        if not prices or not prices.get('active'):
            continue
        if prices.get('price_usdt'):
            label = f"{info['name']} — {prices['price_usdt']}$"
            rows.append([InlineKeyboardButton(label, callback_data=f"store_buy_{sub_type}")])
    rows.append([InlineKeyboardButton("💬 تواصل مع الإدارة", url=f"https://t.me/{ChannelSettings.get('support').lstrip('@')}")])
    rows.append([InlineKeyboardButton(kl('home', lang), callback_data="home")])
    await _safe_reply(update.effective_message, tr('store_intro', lang), reply_markup=InlineKeyboardMarkup(rows))
    return STORE_MENU


# ══════════════════════════════════════════════════════════════════════
# 🆕 التوصية الآلية
# ══════════════════════════════════════════════════════════════════════
async def auto_signal_menu(update, context):
    uid = update.effective_user.id
    lang = get_lang(uid)
    prefs = UserSignalPrefs.get_or_create(uid)
    status = "✅ مفعّلة" if prefs['enabled'] else "⏸ متوقفة"
    text = (
        f"📈 **التوصية الآلية** — {status}\n\n"
        f"⏱ الفاصل: {prefs['interval_min']} دقيقة\n"
        f"📊 الفريم: {prefs['candle']}\n"
        f"🎯 حد الثقة: {prefs['min_confidence']}%\n"
        f"💎 الأصول: {prefs['symbols'] or 'كل الأصول'}\n"
    )
    rows = [
        [InlineKeyboardButton("⏸ إيقاف" if prefs['enabled'] else "▶️ بدء",
                              callback_data=f"auto_toggle_{'off' if prefs['enabled'] else 'on'}")],
        [InlineKeyboardButton("⏱ الفاصل", callback_data="auto_set_interval"),
         InlineKeyboardButton("📊 الفريم", callback_data="auto_set_candle")],
        [InlineKeyboardButton("💎 الأصول", callback_data="auto_set_symbols"),
         InlineKeyboardButton("🎯 الثقة", callback_data="auto_set_conf")],
        [InlineKeyboardButton(kl('back', lang), callback_data="home")],
    ]
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(rows))
    return AUTO_SIGNAL_MENU


# ══════════════════════════════════════════════════════════════════════
# 🆕 المسابقات
# ══════════════════════════════════════════════════════════════════════
async def contest_register(update, context):
    """تسجيل مستخدم في مسابقة."""
    q = update.callback_query
    await q.answer()
    uid = update.effective_user.id
    lang = get_lang(uid)
    cid = int(q.data.split('_')[2])
    contest = Contests.get(cid)
    if not contest or contest['status'] != 'active':
        await q.answer(tr('contest_ended', lang), show_alert=True)
        return
    if ContestEntries.user_has_entry(cid, uid):
        await q.answer(tr('contest_already', lang), show_alert=True)
        return
    # نطلب الاسم
    context.user_data['contest_register'] = cid
    await _safe_reply(q.message, "📝 أرسل اسمك للمشاركة:", reply_markup=kb_simple(lang, 'cancel'))
    return CONTEST_MENU


async def contest_handle_register_name(update, context):
    """يستقبل اسم المشارك."""
    msg, text, uid = update.effective_message, (update.effective_message.text or '').strip(), update.effective_user.id
    lang = get_lang(uid)
    cid = context.user_data.pop('contest_register', None)
    if not cid:
        return await return_to_main(update, context)
    if is_btn(text, 'cancel') or is_btn(text, 'home'):
        return await return_to_main(update, context)
    eid = ContestEntries.add(cid, uid, text)
    if not eid:
        await _safe_reply(msg, tr('contest_already', lang))
        return MAIN_MENU
    await _safe_reply(msg, tr('contest_registered', lang, name=text), reply_markup=kb_for(uid, lang))
    # نشر بالقناة
    contest = Contests.get(cid)
    chat_id = contest.get('chat_id') or ChannelSettings.get('main')
    if chat_id:
        emoji = contest.get('vote_emoji') or '❤️'
        try:
            sent = await _send(
                context.bot, chat_id,
                f"🎯 **مشارك جديد**\n📛 {text}\n\n{emoji} 0",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton(f"{emoji} 0", callback_data=f"vote_{cid}_{eid}"),
                ]]),
            )
            if sent:
                ContestEntries.set_message_id(eid, sent.message_id)
        except Exception:
            pass
    return MAIN_MENU


async def contest_vote(update, context):
    """تصويت في مسابقة."""
    q = update.callback_query
    uid = update.effective_user.id
    parts = q.data.split('_')
    cid, eid = int(parts[1]), int(parts[2])
    contest = Contests.get(cid)
    if not contest or contest['status'] != 'active':
        await q.answer("انتهت المسابقة", show_alert=True)
        return
    if not ContestVotes.vote(cid, uid, eid):
        await q.answer("صوّت مسبقاً", show_alert=True)
        return
    ContestEntries.inc_votes(eid)
    await q.answer("✅ تم تصويتك")
    # تحديث زر
    try:
        from database import ContestVotes as CV
        entries = ContestEntries.list_for(cid)
        for e in entries:
            if e[0] == eid:
                votes = e[3]
                await q.edit_message_reply_markup(
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton(f"{contest.get('vote_emoji', '❤️')} {votes}", callback_data=f"vote_{cid}_{eid}"),
                    ]])
                )
                break
    except Exception:
        pass


# ══════════════════════════════════════════════════════════════════════
# /help
# ══════════════════════════════════════════════════════════════════════
async def help_command(update, context):
    lang = get_lang(update.effective_user.id)
    rows = [
        [InlineKeyboardButton("📊 شرح تحليل الشارت", callback_data="help_chart")],
        [InlineKeyboardButton("📈 شرح التوصيات", callback_data="help_signals")],
        [InlineKeyboardButton("🎛️ شرح الأزرار", callback_data="help_buttons")],
    ]
    await _safe_reply(update.effective_message, tr('help_menu', lang), reply_markup=InlineKeyboardMarkup(rows))


# ══════════════════════════════════════════════════════════════════════
# /clear
# ══════════════════════════════════════════════════════════════════════
async def clear_command(update, context):
    """يحذف الرسائل."""
    uid = update.effective_user.id
    lang = get_lang(uid)
    if not Admins.is_admin(uid):
        await _safe_reply(update.effective_message, "✅ تم تنظيف المحادثة. استخدم /start للبدء.")
        return
    rows = [
        [InlineKeyboardButton("🗑 حذف رسائل البوت", callback_data="clear_user")],
        [InlineKeyboardButton("📢 حذف إشارات القناة", callback_data="clear_channel")],
        [InlineKeyboardButton("📰 حذف أخبار المجموعة", callback_data="clear_news")],
    ]
    await _safe_reply(update.effective_message, "🧹 **ماذا تريد أن تحذف؟**", reply_markup=InlineKeyboardMarkup(rows))


# ══════════════════════════════════════════════════════════════════════
# Callbacks المستخدم
# ══════════════════════════════════════════════════════════════════════
async def user_callback(update, context, data):
    """يرجع True إن عولج."""
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)

    # نسخ الحساب
    if data == "copy_acc":
        t = context.user_data.get('copy_acc')
        await _safe_reply(q.message, tr('copy_hdr', lang, t=t) if t else tr('unknown', lang))
        return True

    # زر "رجوع" (رجوع للقائمة)
    if data == "home":
        await _safe_reply(q.message, tr('main_menu', lang), reply_markup=kb_for(uid, lang))
        return True

    # /help
    if data.startswith("help_"):
        key = f"help_{data.split('_')[1]}"
        text = tr(key, lang)
        back = InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع", callback_data="help_back")]])
        await _safe_edit(q.message, text, reply_markup=back)
        return True
    if data == "help_back":
        rows = [
            [InlineKeyboardButton("📊 شرح تحليل الشارت", callback_data="help_chart")],
            [InlineKeyboardButton("📈 شرح التوصيات", callback_data="help_signals")],
            [InlineKeyboardButton("🎛️ شرح الأزرار", callback_data="help_buttons")],
        ]
        await _safe_edit(q.message, tr('help_menu', lang), reply_markup=InlineKeyboardMarkup(rows))
        return True

    # المتصدرون
    if data.startswith("top_"):
        await show_leaderboard(q.message, lang, data[4:], edit=True)
        return True

    # الاستبدال
    if data.startswith("redeem_"):
        if data == "redeem_trial3h":
            cost = 5
            if not ReferralSystem.spend_points(uid, cost):
                await _safe_reply(q.message, tr('redeem_fail', lang))
                return True
            ok, sub = SubscriptionSystem.add_subscription(uid, 'trial3h', plan=None)
            if not ok:
                ReferralSystem.add_points(uid, cost, 'refund')
                await _safe_reply(q.message, tr('err_unknown', lang))
                return True
            await _safe_reply(q.message, tr('redeem_ok', lang, cost=cost, hours=3, end=_end_text(sub['end'], lang)),
                              reply_markup=kb_main(uid, lang))
            return True
        hours = int(data.split('_')[1])
        cost = hours * SystemSettings.get('redeem_hour_cost', 20)
        if hours not in (1, 6, 24, 72) or not ReferralSystem.spend_points(uid, cost):
            await _safe_reply(q.message, tr('redeem_fail', lang))
            return True
        ok, sub = SubscriptionSystem.add_subscription(uid, 'hourly', duration_seconds=hours * 3600, plan=None)
        if not ok:
            ReferralSystem.add_points(uid, cost, 'refund')
            await _safe_reply(q.message, tr('err_unknown', lang))
            return True
        await _safe_reply(q.message, tr('redeem_ok', lang, cost=cost, hours=hours, end=_end_text(sub['end'], lang)),
                          reply_markup=kb_main(uid, lang))
        await notify_admins(context.bot, f"⭐ **استبدال نقاط**\n👤 `{uid}` — {hours}h مقابل {cost} نقطة", perm='stats')
        return True

    # نتيجة الإشارة
    if data.startswith("res_"):
        _, sid, res = data.split('_')
        done = SignalStore.set_result(int(sid), uid, res)
        sg = SignalStore.stats(uid)
        icon = {'win': '✅', 'loss': '❌', 'draw': '➖'}[res]
        await q.answer((f"{icon} " if done else "⛔ ") +
                       f"✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} | {sg['winrate']}", show_alert=False)
        return True

    # رسم المستويات
    if data.startswith("draw_"):
        sig = SignalStore.get(int(data.split('_')[1]))
        if not sig or sig['user_id'] != uid:
            return True
        src = keep_path(sig['id'], 0)
        if not os.path.exists(src):
            await _safe_reply(q.message, "⌛ " + ("انتهت صلاحية الصورة المحفوظة." if lang == 'ar' else "Saved image expired."))
            return True
        wait = await _safe_reply(q.message, "🖼 ...")
        b64 = encode_image(src)
        calib = await request_calibration(b64) if b64 else None
        from config import IMAGE_CACHE_DIR
        out = os.path.join(IMAGE_CACHE_DIR, f"lv_{sig['id']}_{int(time.time())}.png")
        levels = {'ENTRY': sig['entry'], 'SL': sig['sl'], 'TP1': sig['tp1'], 'TP2': sig['tp2'], 'TP3': sig['tp3']}
        mode = await asyncio.get_running_loop().run_in_executor(None, draw_levels, src, levels, calib, out)
        cap = ("📍 مواضع تقريبية — تحقق بصرياً." if lang == 'ar' else "📍 Approximate positions.") \
            if mode == 'precise' else ("📋 لوحة المستويات." if lang == 'ar' else "📋 Levels panel.")
        try:
            with open(out, 'rb') as fh:
                await q.message.reply_photo(fh, caption=cap)
            await wait.delete()
        finally:
            safe_remove(out)
        return True

    # إعادة التحليل
    if data.startswith("redo_"):
        sig = SignalStore.get(int(data.split('_')[1]))
        if not sig or sig['user_id'] != uid:
            return True
        frames = sig['candle'].split(',')
        paths = [keep_path(sig['id'], i) for i in range(len(frames))]
        if not all(os.path.exists(p) for p in paths):
            await _safe_reply(q.message, "⌛ " + ("انتهت صلاحية الصور، أرسل الشارت من جديد." if lang == 'ar' else "Images expired, send chart again."))
            return True
        if not rate_limiter.is_allowed(uid):
            await _safe_reply(q.message, tr('rate_limited', lang))
            return True
        await run_analysis(update, context, paths, sig['symbol'], frames, sig['trade_time'], kind=sig.get('kind') or 'analysis')
        return True

    # المتجر
    if data.startswith("store_buy_"):
        sub_type = data[len("store_buy_"):]
        plan = 'basic'
        result, err = await create_store_order(uid, plan, sub_type)
        if err:
            await _safe_reply(q.message, f"❌ {err}")
            return True
        await _safe_reply(
            q.message,
            tr('store_pending', lang, amount=result['amount'], address=result['address']),
        )
        return True

    # التوصية الآلية
    if data.startswith("auto_"):
        await auto_signal_callback(update, context, data)
        return True

    # /clear
    if data.startswith("clear_"):
        await clear_callback(update, context, data)
        return True

    return False


async def auto_signal_callback(update, context, data):
    """معالج إعدادات التوصية الآلية."""
    q = update.callback_query
    uid = update.effective_user.id
    lang = get_lang(uid)
    if data == "auto_toggle_on":
        UserSignalPrefs.update(uid, enabled=1)
        await q.answer("✅ فُعّلت التوصية الآلية")
    elif data == "auto_toggle_off":
        UserSignalPrefs.update(uid, enabled=0)
        await q.answer("⏸ أُوقفت التوصية الآلية")
    elif data == "auto_set_interval":
        context.user_data['auto_await'] = 'interval'
        await _safe_reply(q.message, "⏱ أرسل الفاصل بالدقائق (5-240):", reply_markup=kb_simple(lang, 'cancel'))
        return
    elif data == "auto_set_candle":
        context.user_data['auto_await'] = 'candle'
        kb = grid([["S5", "S15", "M1", "M5", "M15", "H1", "H4", "D1"]], 4) + [[kl('cancel', lang)]]
        await _safe_reply(q.message, "📊 اختر الفريم:",
                          reply_markup=ReplyKeyboardMarkup([[s for s in ["S5", "S15", "M1", "M5", "M15", "H1", "H4", "D1"]]] + [[kl('cancel', lang)]],
                                                            resize_keyboard=True))
        return
    elif data == "auto_set_symbols":
        context.user_data['auto_await'] = 'symbols'
        await _safe_reply(q.message, "💎 أرسل الأصول مفصولة بفاصلة أو اترك فارغاً للكل:", reply_markup=kb_simple(lang, 'cancel'))
        return
    elif data == "auto_set_conf":
        context.user_data['auto_await'] = 'conf'
        await _safe_reply(q.message, "🎯 أرسل حد الثقة (50-100):", reply_markup=kb_simple(lang, 'cancel'))
        return
    await auto_signal_menu(update, context)


async def clear_callback(update, context, data):
    """معالج /clear."""
    q = update.callback_query
    uid = update.effective_user.id
    if data == "clear_user":
        await q.answer("✅")
        await q.message.delete()
    elif data == "clear_channel":
        from database import BotMessages
        channel = ChannelSettings.get('main')
        deleted = 0
        for (mid,) in BotMessages.list_for_clear(channel, 'signal'):
            try:
                await context.bot.delete_message(chat_id=channel, message_id=mid)
                deleted += 1
            except Exception:
                pass
        await q.answer(f"🗑 حُذفت {deleted} إشارة", show_alert=True)
    elif data == "clear_news":
        from database import BotMessages
        group = ChannelSettings.get('group')
        deleted = 0
        for (mid,) in BotMessages.list_for_clear(group, 'news'):
            try:
                await context.bot.delete_message(chat_id=group, message_id=mid)
                deleted += 1
            except Exception:
                pass
        await q.answer(f"🗑 حُذفت {deleted} خبر", show_alert=True)


# ══════════════════════════════════════════════════════════════════════
# Callback الرئيسي
# ══════════════════════════════════════════════════════════════════════
async def main_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    if not data.startswith('res_'):
        try:
            await q.answer()
        except Exception:
            pass
    if await user_callback(update, context, data):
        return
    if data.startswith(('admin_', 'bc_', 'pub_')):
        await admin_callback(update, context, data)
    if data.startswith("contest_"):
        await contest_register(update, context)
    if data.startswith("vote_"):
        await contest_vote(update, context)


# ══════════════════════════════════════════════════════════════════════
# أوامر مساعدة
# ══════════════════════════════════════════════════════════════════════
async def stop_command(update, context):
    return await return_to_main(update, context)


async def cancel_command(update, context):
    context.user_data.pop('awaiting', None)
    context.user_data.pop('awaiting_target', None)
    return await return_to_main(update, context)


async def account_command(update, context):
    await show_my_account(update, context)
    return MAIN_MENU


async def top_command(update, context):
    await show_leaderboard(update.effective_message, get_lang(update.effective_user.id), 'points')


# ══════════════════════════════════════════════════════════════════════
# بوابة الصيانة/الحظر
# ══════════════════════════════════════════════════════════════════════
async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or Admins.is_admin(user.id):
        return
    text = None
    if SystemSettings.get('maintenance', 0) == 1:
        text = SystemSettings.get('maintenance_message')
    elif SubscriptionSystem.is_blocked(user.id):
        text = tr('blocked', get_lang(user.id))
    if text:
        try:
            if update.callback_query:
                await update.callback_query.answer(text[:190], show_alert=True)
            elif update.effective_message:
                await _safe_reply(update.effective_message, text)
        except Exception:
            pass
        raise ApplicationHandlerStop

# ══════════════════════════════════════════════════════════════════════
# Admin — لوحة الإدارة
# ══════════════════════════════════════════════════════════════════════
async def start_admin(update, context):
    await _safe_reply(update.effective_message, "👑 **لوحة الأدمن**\n\nاختر القسم:",
                      reply_markup=admin_main_keyboard())
    return ADMIN_MAIN


def build_report(days=1):
    """يبني تقرير الإحصائيات."""
    s = SubscriptionSystem.get_stats()
    cs = ActivationCodes.get_stats()
    nu = SubscriptionSystem.new_users_by_day(7)
    sg_d = SignalStore.stats(since_days=days)
    sg_w = SignalStore.stats(since_days=7)
    sg_all = SignalStore.stats()
    plans = SubscriptionSystem.plan_counts()
    with db_conn() as c:
        refs = c.execute("SELECT COUNT(*) FROM referrals").fetchone()[0]
        pts = c.execute("SELECT COALESCE(SUM(points),0) FROM user_points").fetchone()[0]
        tickets = c.execute("SELECT COUNT(*) FROM support_tickets WHERE status='open'").fetchone()[0]
    with db_conn(SUB_DB) as c:
        expiring = c.execute(
            "SELECT COUNT(*) FROM active_subscriptions WHERE is_active=1 AND end_date IS NOT NULL "
            "AND end_date BETWEEN ? AND ?",
            (now_iso(), (datetime.now() + timedelta(days=1)).isoformat()),
        ).fetchone()[0]
    return (
        f"📊 **إحصائيات النظام** (V{VERSION})\n━━━━━━━━━━━━━━━━━━\n"
        f"👥 **المستخدمون:** {s['total_users']} | نشطون: {s['active_users']} | محظورون: {s['blocked_users']}\n"
        f"🆕 جدد آخر 7 أيام: {sum(v for _, v in nu)}  {sparkline([v for _, v in nu])}\n"
        f"💎 الباقات: " + " | ".join(f"{plan_name(p)}: {n}" for p, n in plans.items() or {'—': 0}.items()) + "\n\n"
        f"📈 **التحليلات:** {days} يوم: {sg_d['total']} | 7 أيام: {sg_w['total']} | الكل: {sg_all['total']}\n"
        f"🎯 نتائج: ✅ {sg_all['win']} ❌ {sg_all['loss']} ➖ {sg_all['draw']} — نجاح {sg_all['winrate']}\n\n"
        f"🎫 الأكواد: {cs['total']} (مستخدمة {cs['used']} / متاحة {cs['available']} / معطلة {cs['disabled']})\n"
        f"⏳ اشتراكات تنتهي خلال 24س: {expiring}\n"
        f"👥 إحالات: {refs} | ⭐ نقاط متداولة: {pts}\n"
        f"🆘 تذاكر مفتوحة: {tickets}"
    )


async def admin_stats(update, context):
    if not await _guard(update, 'stats'):
        return
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔄 تحديث", callback_data="admin_refresh_stats")]])
    await _safe_reply(update.effective_message, build_report(), reply_markup=kb)


def _users_list(users, title):
    text = f"{title}\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for u in users:
        uid, uname, fname, _c, _l, blocked, sub, _e, plan = u
        st = "🚫" if blocked else "✅"
        text += f"{st} `{uid}` @{uname or '—'} | {plan_name(plan) + ' ' if plan else ''}{sub or 'بدون'}\n"
        kb.append([InlineKeyboardButton(f"{st} {uname or fname or uid}", callback_data=f"admin_user_{uid}")])
    kb.append([InlineKeyboardButton("🔍 بحث عن مستخدم", callback_data="admin_search")])
    return text, InlineKeyboardMarkup(kb[:16] + kb[-1:] if len(kb) > 16 else kb)


async def admin_users(update, context):
    if not await _guard(update, 'users'):
        return
    users = SubscriptionSystem.get_all_users(limit=15)
    text, kb = _users_list(users, "👥 **آخر المستخدمين:**") if users else (
        "لا يوجد مستخدمون.",
        InlineKeyboardMarkup([[InlineKeyboardButton("🔍 بحث", callback_data="admin_search")]]),
    )
    await _safe_reply(update.effective_message, text, reply_markup=kb)


def render_user_card(uid):
    info = SubscriptionSystem.get_user_row(uid)
    if not info:
        return None
    ok, name, det = SubscriptionSystem.check_subscription(uid)
    stats = SubscriptionSystem.get_user_stats(uid)
    sg = SignalStore.stats(uid)
    text = (
        f"👤 **تفاصيل المستخدم**\n━━━━━━━━━━━━━━━━━━\n🆔 `{uid}`\n📛 {info[2] or '—'} | @{info[1] or '—'}\n"
        f"📅 انضم: {info[3]}\n⏰ آخر نشاط: {info[4]}\n🚫 محظور: {'نعم' if info[5] else 'لا'}\n━━━━━━━━━━━━━━━━━━\n"
        f"💎 الاشتراك: {(plan_name(det.get('plan')) + ' — ' + name) if ok else '❌ لا يوجد'}\n"
    )
    if ok and det.get('end'):
        text += f"📅 ينتهي: {det['end'][:16]}\n"
    disc = Promo.get_discount(uid)
    text += (
        f"━━━━━━━━━━━━━━━━━━\n📊 تحليلات: {stats.get('chart_analysis', 0)} | دردشات: {stats.get('chat', 0)}\n"
        f"🎯 ✅{sg['win']} ❌{sg['loss']} ➖{sg['draw']} ({sg['winrate']})\n"
        f"⭐ النقاط: {ReferralSystem.get_points(uid)} | 👥 الإحالات: {ReferralSystem.get_referral_count(uid)}\n"
        f"🎁 تجربة: {get_user_setting(uid)['trial_used']}\n" + (f"🎟 خصم: {disc}%\n" if disc else '')
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ إضافة/تمديد اشتراك", callback_data=f"admin_addsub_{uid}"),
         InlineKeyboardButton("❌ إلغاء الاشتراك", callback_data=f"admin_revokesub_{uid}")],
        [InlineKeyboardButton("🔓 فك الحظر" if info[5] else "🚫 حظر", callback_data=f"admin_block_{uid}"),
         InlineKeyboardButton("💬 رسالة", callback_data=f"admin_msg_{uid}")],
        [InlineKeyboardButton("⭐ نقاط (+/−)", callback_data=f"admin_points_{uid}")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="admin_back_users")],
    ])
    return text, kb


async def admin_codes_menu(update, context):
    if not await _guard(update, 'codes'):
        return
    st = ActivationCodes.get_stats()
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ كود", callback_data="admin_gcount_1"),
         InlineKeyboardButton("📦 10", callback_data="admin_gcount_10")],
        [InlineKeyboardButton("📦 50 (ملف)", callback_data="admin_gcount_50"),
         InlineKeyboardButton("📦 100 (ملف)", callback_data="admin_gcount_100")],
        [InlineKeyboardButton("🎛 كود مخصص", callback_data="admin_gcustom")],
        [InlineKeyboardButton("📋 المتاحة", callback_data="admin_list_codes"),
         InlineKeyboardButton("🗑 تعطيل كود", callback_data="admin_disable_code")],
    ])
    await _safe_reply(
        update.effective_message,
        f"🎫 **أكواد التفعيل**\n━━━━━━━━━━━━━━━━━━\n"
        f"• الإجمالي: {st['total']}\n• المستخدمة: {st['used']}\n"
        f"• المتاحة: {st['available']}\n• المعطّلة: {st['disabled']}\n\nاختر الإجراء:",
        reply_markup=kb,
    )


def _plan_buttons(prefix):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(plan_name(p), callback_data=f"{prefix}{p}") for p in ('basic', 'pro', 'vip')
    ]])


def _type_buttons(prefix):
    return InlineKeyboardMarkup(grid(
        [InlineKeyboardButton(lbl, callback_data=f"{prefix}{t}") for t, lbl in SUB_BUTTONS], 2,
    ))


async def generate_codes(update, context, count, plan, sub_type, **opts):
    uid = update.effective_user.id
    codes = [r['code'] for r in (
        ActivationCodes.generate_code(sub_type, uid, plan=plan, **opts) for _ in range(count)
    ) if r]
    if not codes:
        await _safe_reply(update.effective_message, "❌ فشل التوليد.")
        return
    audit(uid, 'gen_codes', f"{count}x{plan}/{sub_type}", str(opts))
    head = f"🎫 تم توليد {len(codes)} كود\n💎 {plan_name(plan)} — {SUBSCRIPTION_TYPES[sub_type]['name']}\n"
    if len(codes) > 10:
        buf = io.BytesIO(("\n".join(codes)).encode())
        await update.effective_message.reply_document(
            document=buf, filename=f"codes_{plan}_{sub_type}_{len(codes)}.txt", caption=head,
        )
    else:
        await _safe_reply(
            update.effective_message,
            f"{head}━━━━━━━━━━━━━━━━━━\n" + "\n".join(f"`{c}`" for c in codes) + "\n\n⚠️ احفظها الآن",
        )


def settings_page(page):
    keys = list(SETTINGS_META)
    per = 8
    pages = (len(keys) + per - 1) // per
    page = max(0, min(page, pages - 1))
    rows = []
    for k in keys[page * per:(page + 1) * per]:
        typ, label = SETTINGS_META[k][:2]
        val = SystemSettings.get(k)
        disp = ('✅' if val == 1 else '❌') if typ == 'bool' else str(val)[:18]
        rows.append([InlineKeyboardButton(f"{label}: {disp}", callback_data=f"admin_cfg_{k}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data=f"admin_cfgpage_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data=f"admin_cfgpage_{page + 1}"))
    if nav:
        rows.append(nav)
    return f"⚙️ **إعدادات النظام** ({page + 1}/{pages})\nاضغط على إعداد لتعديله.", InlineKeyboardMarkup(rows)


async def admin_settings(update, context):
    if not await _guard(update, 'settings'):
        return
    text, kb = settings_page(0)
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def admin_channels(update, context):
    if not await _guard(update, 'settings'):
        return
    names = {'main': 'القناة الرئيسية (النشر)', 'support': 'الدعم',
             'group': 'المجموعة (أخبار)', 'backup': 'قناة النسخ الاحتياطي'}
    text = "📢 **إدارة القنوات**\n━━━━━━━━━━━━━━━━━━\n" + "\n".join(
        f"• {n}: `{ChannelSettings.get(k) or 'لم تحدد'}`" for k, n in names.items()
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"✏️ {n}", callback_data=f"admin_ch_set_{k}")] for k, n in names.items()
    ])
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def admin_ch_receive(update, context, text):
    ch_type = context.user_data.pop('editing_channel', 'main')
    try:
        chat = await context.bot.get_chat(text)
        test = await context.bot.send_message(chat_id=chat.id, text="✅ تم ربط القناة بنجاح!")
        await test.delete()
        ChannelSettings.set(ch_type, text)
        audit(update.effective_user.id, 'set_channel', ch_type, text)
        await _safe_reply(
            update.effective_message,
            f"✅ تم التحديث\n\n📢 {chat.title}\n🆔 `{chat.id}`\n🔗 {ch_type}",
            reply_markup=admin_main_keyboard(),
        )
    except Exception as e:
        await _safe_reply(
            update.effective_message,
            f"❌ فشل التحديث\n{str(e)[:200]}\n\nتأكد أن البوت Admin في القناة.",
            reply_markup=admin_main_keyboard(),
        )


BC_AUD = [('all', '👥 الكل'), ('subscribed', '✅ المشتركون'),
          ('expired', '⌛ المنتهية'), ('none', '🆕 غير المشتركين')]
BC_TPL = {
    'renew': ("🔁 تجديد", "⏰ **تذكير بالتجديد**\n\nاشتراكك قد ينتهي قريباً. جدّد الآن عبر /activate."),
    'offer': ("🔥 عرض", "🔥 **عرض خاص!**\n\nخصم لفترة محدودة على الاشتراكات."),
    'maint': ("🛠 صيانة", "🛠 **إشعار صيانة**\n\nسيتم إجراء صيانة قصيرة للبوت."),
}


def _bc(context):
    return context.user_data.setdefault('bc', {'aud': 'all', 'text': None, 'photo': None, 'buttons': []})


async def bc_show(update, context, edit=False):
    bc = _bc(context)
    n = len(SubscriptionSystem.audience_ids(bc['aud']))
    prev = (bc['text'] or '— لا يوجد نص —')[:500]
    text = (
        f"📨 **إذاعة**\n━━━━━━━━━━━━━━━━━━\n🎯 الفئة: {dict(BC_AUD)[bc['aud']]} ({n} مستخدم)\n"
        f"🖼 صورة: {'نعم' if bc['photo'] else 'لا'} | 🔘 أزرار: {len(bc['buttons'])}\n\n"
        f"📝 المعاينة:\n{prev}\n\n💡 للأزرار: [النص|https://رابط]"
    )
    rows = [
        [InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[:2]],
        [InlineKeyboardButton(("✅ " if a == bc['aud'] else "") + lbl, callback_data=f"bc_aud_{a}") for a, lbl in BC_AUD[2:]],
    ]
    rows += grid([InlineKeyboardButton(t, callback_data=f"bc_tpl_{k}") for k, t, _b in list(BC_TPL.items())[:6]], 3)
    rows.append([InlineKeyboardButton("✍️ كتابة", callback_data="bc_write"),
                 InlineKeyboardButton("🧩 القوالب", callback_data="bc_tpls"),
                 InlineKeyboardButton("📋 المجدولة", callback_data="bc_list")])
    if bc['text'] or bc['photo']:
        rows.append([InlineKeyboardButton("📤 إرسال الآن", callback_data="bc_send"),
                     InlineKeyboardButton("⏰ جدولة", callback_data="bc_sched"),
                     InlineKeyboardButton("🗑 مسح", callback_data="bc_clear")])
    kb = InlineKeyboardMarkup(rows)
    if edit and update.callback_query:
        if await _safe_edit(update.callback_query.message, text, reply_markup=kb):
            return
    await _safe_reply(update.effective_message, text, reply_markup=kb)


async def bc_start(update, context):
    if await _guard(update, 'broadcast'):
        await bc_show(update, context)


async def admin_tickets(update, context):
    if not await _guard(update, 'tickets'):
        return
    tickets = SupportSystem.get_open()
    if not tickets:
        await _safe_reply(update.effective_message, "لا توجد تذاكر مفتوحة.")
        return
    text = "🆘 **التذاكر المفتوحة:**\n━━━━━━━━━━━━━━━━━━\n"
    kb = []
    for tid, uid, uname, _s, _c, status in tickets[:10]:
        text += f"#{tid} — @{uname or uid} — {status}\n"
        kb.append([InlineKeyboardButton(f"#{tid} @{uname or uid}", callback_data=f"admin_ticket_{tid}")])
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(kb))


async def admin_audit_view(update, context):
    if not await _guard(update, 'system'):
        return
    with db_conn() as c:
        rows = c.execute("SELECT ts, admin_id, action, target, details FROM admin_audit ORDER BY id DESC LIMIT 30").fetchall()
    text = "📜 **سجل عمليات الأدمن**\n━━━━━━━━━━━━━━━━━━\n" + (
        "\n".join(f"{str(t)[5:16]} | `{a}` | {act} {tg} {d[:40]}" for t, a, act, tg, d in rows) or "فارغ"
    )
    await _safe_reply(update.effective_message, text)


async def admin_system(update, context):
    if not await _guard(update, 'system'):
        return
    m = SystemSettings.get('maintenance', 0)
    rows = [
        [InlineKeyboardButton(f"🛠 الصيانة: {'✅ مفعّلة' if m else '❌ متوقفة'}", callback_data="admin_sys_maint")],
        [InlineKeyboardButton("💾 نسخة احتياطية", callback_data="admin_sys_backup"),
         InlineKeyboardButton("🩺 فحص الصحة", callback_data="admin_sys_health")],
        [InlineKeyboardButton("📤 تصدير CSV", callback_data="admin_sys_export"),
         InlineKeyboardButton("📈 تقرير اليوم", callback_data="admin_sys_report")],
        [InlineKeyboardButton("🚩 أعلام الميزات", callback_data="admin_sys_flags")],
        [InlineKeyboardButton("📝 بانتظار الاعتماد", callback_data="admin_sys_pending"),
         InlineKeyboardButton("📊 تقرير القناة", callback_data="admin_sys_chreport")],
        [InlineKeyboardButton("👮 الأدمن المساعدون", callback_data="admin_sys_admins")],
    ]
    await _safe_reply(update.effective_message, "🛠 **النظام**", reply_markup=InlineKeyboardMarkup(rows))


async def admin_contest_menu(update, context):
    """إدارة المسابقات."""
    if not await _guard(update, 'system'):
        return
    active = Contests.active()
    text = "🏆 **المسابقات**\n━━━━━━━━━━━━━━━━━━\n"
    if active:
        for cid, title, ends in active:
            text += f"• #{cid} — {title} (ينتهي {ends[:16]})\n"
    else:
        text += "لا مسابقات نشطة.\n"
    rows = [
        [InlineKeyboardButton("➕ مسابقة جديدة", callback_data="admin_contest_new")],
        [InlineKeyboardButton("🏆 النشطة", callback_data="admin_contest_active")],
    ]
    await _safe_reply(update.effective_message, text, reply_markup=InlineKeyboardMarkup(rows))


# ══════════════════════════════════════════════════════════════════════
# معالج نصوص الأدمن
# ══════════════════════════════════════════════════════════════════════
async def admin_awaiting_router(update, context):
    aw = context.user_data.get('awaiting')
    uid = update.effective_user.id if update.effective_user else 0
    if not aw or not Admins.is_admin(uid):
        return
    msg = update.effective_message
    text = (msg.text or msg.caption or '').strip()
    if is_btn(text, 'cancel'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        await _safe_reply(msg, "تم الإلغاء.", reply_markup=admin_main_keyboard())
        raise ApplicationHandlerStop
    target = context.user_data.get('awaiting_target')
    reply = lambda t, **k: _safe_reply(msg, t, **{'reply_markup': admin_main_keyboard(), **k})

    if aw == 'broadcast' and Admins.has_perm(uid, 'broadcast'):
        bc = _bc(context)
        body, btns = parse_buttons(text)
        bc['text'], bc['buttons'] = body or None, btns
        bc['photo'] = msg.photo[-1].file_id if msg.photo else bc['photo']
        context.user_data.pop('awaiting', None)
        await bc_show(update, context)
    elif aw == 'channel' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        await admin_ch_receive(update, context, text)
    elif aw == 'ticket_reply' and Admins.has_perm(uid, 'tickets'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        tuid = SupportSystem.add_reply(target, text)
        if tuid:
            try:
                await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{target})\n\n{text}")
                audit(uid, 'ticket_reply', target)
                await reply("✅ تم إرسال الرد.")
            except Exception as e:
                await reply(f"⚠️ {e}")
        else:
            await reply("❌ التذكرة غير موجودة.")
    elif aw == 'msg_user' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            await _send(context.bot, target, f"📩 **رسالة من الإدارة:**\n\n{text}")
            audit(uid, 'msg_user', target)
            await reply("✅ تم الإرسال.")
        except Exception as e:
            await reply(f"⚠️ تعذر الإرسال: {e}")
    elif aw == 'search_user' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        users = SubscriptionSystem.find_users(text)
        if not users:
            await reply("❌ لا نتائج.")
        else:
            t, kb = _users_list(users, f"🔍 نتائج «{text}»")
            await _safe_reply(msg, t, reply_markup=kb)
    elif aw == 'points' and Admins.has_perm(uid, 'users'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        try:
            delta = int(text.replace('+', '').strip())
        except ValueError:
            await reply("❌ أرسل رقماً صحيحاً.")
            return
        ReferralSystem.add_points(target, delta, f"admin {uid}")
        audit(uid, 'points', target, delta)
        await reply(f"✅ الرصيد: {ReferralSystem.get_points(target)}")
        try:
            await _send(context.bot, target, f"⭐ تم تعديل نقاطك: {delta:+d}. رصيدك: {ReferralSystem.get_points(target)}")
        except Exception:
            pass
    elif aw == 'setting' and Admins.has_perm(uid, 'settings'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        typ, label, mn, mx, _d = SETTINGS_META[target]
        if typ == 'int':
            try:
                v = int(text)
            except ValueError:
                await reply("❌ أرسل رقماً صحيحاً.")
                return
            if not mn <= v <= mx:
                await reply(f"❌ القيمة بين {mn} و {mx}.")
                return
        else:
            v = text
        SystemSettings.set(target, v, uid)
        audit(uid, 'setting', target, v)
        await reply(f"✅ {label} = {v}")
    elif aw == 'gen_custom' and Admins.has_perm(uid, 'codes'):
        context.user_data.pop('awaiting', None)
        context.user_data.pop('awaiting_target', None)
        plan, sub_type = target.split(':')
        parts = text.split(None, 3)
        try:
            count = max(1, min(200, int(parts[0])))
            days = int(parts[1]) if len(parts) > 1 and parts[1] not in ('-', '0') else None
            assigned = int(parts[2]) if len(parts) > 2 and parts[2] not in ('-', '0') else None
        except (ValueError, IndexError):
            await reply("❌ الصيغة: `عدد أيام_الصلاحية user_id ملاحظة`")
            return
        notes = parts[3] if len(parts) > 3 else ''
        await generate_codes(update, context, count, plan, sub_type,
                             expires_days=days, assigned_to=assigned, notes=notes)
    elif aw == 'disable_code' and Admins.has_perm(uid, 'codes'):
        context.user_data.pop('awaiting', None)
        ok = ActivationCodes.disable_code(text.upper().strip())
        audit(uid, 'disable_code', text.upper())
        await reply("✅ تم التعطيل." if ok else "❌ غير موجود.")
    elif aw == 'bc_schedule' and Admins.has_perm(uid, 'broadcast'):
        from config import parse_when
        when = parse_when(text, get_user_timezone(uid))
        if when is None or when <= datetime.now(timezone.utc).replace(tzinfo=None):
            await reply("❌ وقت غير صالح. مثال: `+30m` أو `21:30` أو `2026-12-01 18:00`")
        else:
            bc = _bc(context)
            bid = Broadcasts.schedule(when, bc['aud'], bc['text'], bc['photo'], bc['buttons'], uid)
            audit(uid, 'bc_schedule', bid, when.isoformat())
            context.user_data.pop('awaiting', None)
            context.user_data.pop('bc', None)
            await reply(f"✅ جُدولت الإذاعة #{bid} على {when.strftime('%Y-%m-%d %H:%M')} UTC.")
    # 🆕 التوصية الآلية
    elif aw == 'auto_set' and Admins.has_perm(uid, 'users'):
        field = context.user_data.pop('auto_field', None)
        context.user_data.pop('awaiting', None)
        try:
            if field == 'interval':
                v = max(5, min(240, int(text)))
                UserSignalPrefs.update(uid, interval_min=v)
            elif field == 'candle':
                if text in CANDLE_SPEEDS:
                    UserSignalPrefs.update(uid, candle=text)
            elif field == 'conf':
                v = max(50, min(100, int(text)))
                UserSignalPrefs.update(uid, min_confidence=v)
            elif field == 'symbols':
                UserSignalPrefs.update(uid, symbols=text)
            await reply("✅ تم الحفظ.")
        except (ValueError, TypeError):
            await reply("❌ قيمة غير صالحة.")
    else:
        context.user_data.pop('awaiting', None)
        return
    raise ApplicationHandlerStop


# ══════════════════════════════════════════════════════════════════════
# معالج أزرار الأدمن
# ══════════════════════════════════════════════════════════════════════
async def handle_admin_main(update, context):
    uid = update.effective_user.id
    if not Admins.is_admin(uid):
        return await return_to_main(update, context)
    text = (update.effective_message.text or '').strip()
    if is_btn(text, 'home'):
        return await return_to_main(update, context)
    routes = {
        "📊 الإحصائيات": admin_stats, "👥 المستخدمين": admin_users,
        "🎫 أكواد التفعيل": admin_codes_menu, "⚙️ إعدادات النظام": admin_settings,
        "📢 القنوات": admin_channels, "📨 إذاعة": bc_start,
        "🆘 التذاكر": admin_tickets, "📜 سجل العمليات": admin_audit_view,
        "🛠 النظام": admin_system, "🏆 المسابقات": admin_contest_menu,
    }
    if text in routes:
        await routes[text](update, context)
    else:
        await start_admin(update, context)
    return ADMIN_MAIN


def _perm_for(d):
    if d.startswith('pub_'):
        return 'approve'
    if d.startswith(('admin_ch_', 'admin_cfg', 'admin_flag')) or d == 'admin_back_settings':
        return 'settings'
    if d.startswith(('admin_user_', 'admin_addsub_', 'admin_plan_', 'admin_apply_', 'admin_revokesub_',
                     'admin_block_', 'admin_msg_', 'admin_points_', 'admin_search', 'admin_back_users')):
        return 'users'
    if d.startswith(('admin_codes', 'admin_gcount_', 'admin_gplan_', 'admin_gtype_', 'admin_gcustom',
                     'admin_cplan_', 'admin_ctype_', 'admin_list_codes', 'admin_disable_code', 'admin_back_codes')):
        return 'codes'
    if d.startswith(('admin_ticket_', 'admin_reply_', 'admin_back_tickets')):
        return 'tickets'
    if d.startswith('bc_'):
        return 'broadcast'
    if d == 'admin_refresh_stats':
        return 'stats'
    if d.startswith('admin_contest_'):
        return 'system'
    return 'system'


async def admin_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    msg = q.message
    if not Admins.is_admin(uid):
        return
    if data == 'admin_back_main':
        await _safe_reply(msg, "🏠", reply_markup=admin_main_keyboard())
        return
    perm = _perm_for(data)
    if not Admins.has_perm(uid, perm):
        await q.answer("⛔ لا صلاحية", show_alert=True)
        return
    ud = context.user_data
    last = lambda: data.split('_')[-1]

    if data == 'admin_refresh_stats':
        await _safe_edit(msg, build_report(), reply_markup=msg.reply_markup)
    elif data == 'admin_back_users':
        await admin_users(update, context)
    elif data == 'admin_back_codes' or data == 'admin_codes':
        await admin_codes_menu(update, context)
    elif data == 'admin_back_settings':
        t, kb = settings_page(0)
        await _safe_reply(msg, t, reply_markup=kb)
    elif data == 'admin_back_tickets':
        await admin_tickets(update, context)
    elif data == 'admin_search':
        ud['awaiting'] = 'search_user'
        await _safe_reply(msg, "🔍 أرسل ID أو يوزرنيم:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_user_'):
        card = render_user_card(int(last()))
        if card:
            await _safe_reply(msg, card[0], reply_markup=card[1])
        else:
            await _safe_reply(msg, "❌ المستخدم غير موجود.")
    elif data.startswith('admin_addsub_'):
        await _safe_reply(msg, f"➕ **اشتراك للمستخدم** `{last()}`\nاختر الباقة:",
                          reply_markup=_plan_buttons(f"admin_plan_{last()}_"))
    elif data.startswith('admin_plan_'):
        _, _, tuid, plan = data.split('_')
        await _safe_reply(msg, f"اختر المدة ({plan_name(plan)}):",
                          reply_markup=_type_buttons(f"admin_apply_{tuid}_{plan}_"))
    elif data.startswith('admin_apply_'):
        _, _, tuid, plan, stype = data.split('_')
        tuid = int(tuid)
        ok, res = SubscriptionSystem.add_subscription(tuid, stype, added_by=uid, plan=plan)
        if ok:
            end_txt = res['end'][:16] if res['end'] else 'مدى الحياة'
            audit(uid, 'add_sub', tuid, f"{plan}/{stype}")
            await _safe_reply(
                msg,
                f"✅ **تمت الإضافة**\n👤 `{tuid}`\n💎 {plan_name(plan)} — {res['name']}\n📅 ينتهي: {end_txt}",
            )
            try:
                await _send(context.bot, tuid,
                            f"🎉 **تم تفعيل اشتراكك!**\n💎 {plan_name(res['plan'])} — {res['name']}\n📅 ينتهي: {end_txt}",
                            reply_markup=kb_main(tuid, get_lang(tuid)))
            except Exception:
                pass
        else:
            await _safe_reply(msg, f"❌ {res}")
    elif data.startswith('admin_revokesub_'):
        tuid = int(last())
        SubscriptionSystem.revoke_subscription(tuid)
        audit(uid, 'revoke_sub', tuid)
        await _safe_reply(msg, f"✅ تم إلغاء اشتراك `{tuid}`.")
        try:
            await _send(context.bot, tuid, "⚠️ تم إلغاء اشتراكك.")
        except Exception:
            pass
    elif data.startswith('admin_block_'):
        tuid = int(last())
        if tuid == ADMIN_ID:
            await _safe_reply(msg, "⛔ لا يمكن حظر المالك.")
            return
        if SubscriptionSystem.is_blocked(tuid):
            SubscriptionSystem.unblock_user(tuid)
            audit(uid, 'unblock', tuid)
            await _safe_reply(msg, f"✅ تم فك حظر `{tuid}`.")
        else:
            SubscriptionSystem.block_user(tuid, f"admin {uid}")
            audit(uid, 'block', tuid)
            await _safe_reply(msg, f"✅ تم حظر `{tuid}`.")
    elif data.startswith('admin_msg_'):
        ud['awaiting'], ud['awaiting_target'] = 'msg_user', int(last())
        await _safe_reply(msg, f"💬 أرسل الرسالة للمستخدم {last()}:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_points_'):
        ud['awaiting'], ud['awaiting_target'] = 'points', int(last())
        await _safe_reply(msg, "⭐ أرسل المقدار (مثال: 50 أو -20):", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_gcount_'):
        await _safe_reply(msg, f"📦 توليد {last()} كود — اختر الباقة:",
                          reply_markup=_plan_buttons(f"admin_gplan_{last()}_"))
    elif data.startswith('admin_gplan_'):
        _, _, n, plan = data.split('_')
        await _safe_reply(msg, "اختر النوع:", reply_markup=_type_buttons(f"admin_gtype_{n}_{plan}_"))
    elif data.startswith('admin_gtype_'):
        _, _, n, plan, stype = data.split('_')
        await generate_codes(update, context, int(n), plan, stype)
    elif data == 'admin_gcustom':
        await _safe_reply(msg, "🎛 كود مخصص — اختر الباقة:", reply_markup=_plan_buttons("admin_cplan_"))
    elif data.startswith('admin_cplan_'):
        await _safe_reply(msg, "اختر النوع:", reply_markup=_type_buttons(f"admin_ctype_{last()}_"))
    elif data.startswith('admin_ctype_'):
        _, _, plan, stype = data.split('_')
        ud['awaiting'], ud['awaiting_target'] = 'gen_custom', f"{plan}:{stype}"
        await _safe_reply(
            msg,
            "🎛 أرسل: `عدد أيام_الصلاحية user_id ملاحظة`\nمثال: `1 7 - عرض` أو `1 - 123456789`",
            reply_markup=kb_simple('ar', 'cancel'),
        )
    elif data == 'admin_list_codes':
        codes = ActivationCodes.list_codes(limit=20)
        text = "🎫 **الأكواد المتاحة:**\n" + (
            "\n".join(f"`{c}` — {plan_name(p)} {SUBSCRIPTION_TYPES.get(t, {}).get('name', t)}"
                      for c, t, _u, _cr, _e, p in codes) or "لا توجد"
        )
        await _safe_reply(msg, text)
    elif data == 'admin_disable_code':
        ud['awaiting'] = 'disable_code'
        await _safe_reply(msg, "🗑 أرسل الكود:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_cfgpage_'):
        t, kb = settings_page(int(last()))
        if not await _safe_edit(msg, t, reply_markup=kb):
            await _safe_reply(msg, t, reply_markup=kb)
    elif data.startswith('admin_cfg_'):
        key = data[len('admin_cfg_'):]
        if key not in SETTINGS_META:
            return
        typ, label = SETTINGS_META[key][:2]
        if typ == 'bool':
            new = 0 if SystemSettings.get(key) == 1 else 1
            SystemSettings.set(key, new, uid)
            audit(uid, 'setting', key, new)
            t, kb = settings_page(list(SETTINGS_META).index(key) // 8)
            if not await _safe_edit(msg, t, reply_markup=kb):
                await _safe_reply(msg, t, reply_markup=kb)
        else:
            ud['awaiting'], ud['awaiting_target'] = 'setting', key
            rng = f"({SETTINGS_META[key][2]} إلى {SETTINGS_META[key][3]})" if typ == 'int' else ''
            await _safe_reply(
                msg,
                f"✏️ **{label}**\nالحالي: `{SystemSettings.get(key)}` {rng}\nأرسل القيمة الجديدة:",
                reply_markup=kb_simple('ar', 'cancel'),
            )
    elif data.startswith('admin_ch_set_'):
        ud['editing_channel'] = data[len('admin_ch_set_'):]
        ud['awaiting'] = 'channel'
        await _safe_reply(msg, f"📢 أرسل المعرف للقناة ({ud['editing_channel']}):\nمثال: `@Channel` أو `-100123`",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('admin_ticket_'):
        tid = int(last())
        with db_conn() as c:
            t = c.execute("SELECT user_id, username, subject, created_at, status, admin_reply FROM support_tickets WHERE id = ?", (tid,)).fetchone()
        if not t:
            await _safe_reply(msg, "❌ غير موجودة.")
            return
        text = (
            f"🆘 **تذكرة #{tid}**\n👤 @{t[1] or t[0]} (`{t[0]}`)\n📅 {t[3]} | 📌 {t[4]}\n"
            f"━━━━━━━━━━━━━━━━━━\n💬 {t[2]}\n" + (f"━━━━━━━━━━━━━━━━━━\n✅ ردك: {t[5]}" if t[5] else '')
        )
        await _safe_reply(msg, text, reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💬 رد", callback_data=f"admin_reply_{tid}")],
            [InlineKeyboardButton("🔙", callback_data="admin_back_tickets")],
        ]))
    elif data.startswith('admin_reply_'):
        ud['awaiting'], ud['awaiting_target'] = 'ticket_reply', int(last())
        await _safe_reply(msg, f"💬 أرسل الرد على التذكرة #{last()}:", reply_markup=kb_simple('ar', 'cancel'))
    elif data.startswith('bc_aud_'):
        _bc(context)['aud'] = data[len('bc_aud_'):]
        await bc_show(update, context, edit=True)
    elif data.startswith('bc_tpl_'):
        bc = _bc(context)
        key = data[len('bc_tpl_'):]
        bc['text'], bc['buttons'] = BC_TPL.get(key, ("", ""))[1], []
        await bc_show(update, context, edit=True)
    elif data == 'bc_write':
        ud['awaiting'] = 'broadcast'
        await _safe_reply(msg, "✍️ أرسل نص الإذاعة:", reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'bc_clear':
        ud.pop('bc', None)
        await bc_show(update, context, edit=True)
    elif data == 'bc_send':
        bc = dict(_bc(context))
        if not (bc['text'] or bc['photo']):
            return
        ud.pop('bc', None)
        t = asyncio.create_task(_bc_run(context.bot, uid, bc))
        await _safe_reply(msg, "🚀 بدأت الإذاعة في الخلفية.")
    elif data == 'bc_sched':
        bc = _bc(context)
        if not (bc['text'] or bc['photo']):
            await _safe_reply(msg, "✍️ اكتب نص الإذاعة أولاً.")
            return
        ud['awaiting'] = 'bc_schedule'
        await _safe_reply(msg, f"⏰ **متى؟** (بتوقيتك {get_user_timezone(uid)})\n`+30m` أو `21:30`",
                          reply_markup=kb_simple('ar', 'cancel'))
    elif data == 'bc_list':
        rows = Broadcasts.list_pending()
        if not rows:
            await _safe_reply(msg, "لا توجد إذاعات مجدولة.")
        else:
            for bid, run_at, aud, text, photo, _b, _by in rows[:10]:
                kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 إلغاء", callback_data=f"bc_cancel_{bid}")]])
                await _safe_reply(msg, f"⏰ #{bid} — {run_at[:16]} UTC — {dict(BC_AUD).get(aud, aud)}",
                                  reply_markup=kb)
    elif data.startswith('bc_cancel_'):
        ok = Broadcasts.cancel(int(last()))
        audit(uid, 'bc_cancel', last())
        await _safe_reply(msg, "✅ أُلغيت." if ok else "❌ غير موجودة.")
    elif data == 'bc_tpls':
        text = "🧩 **القوالب**\n" + "\n".join(f"• `{k}` — {t}" for k, t, _b in BC_TPL.items())
        await _safe_reply(msg, text)
    elif data.startswith('pub_'):
        await pub_callback(update, context, data)
    elif data.startswith('admin_sys_'):
        await admin_system_action(update, context, data)
    elif data.startswith('admin_contest_'):
        await admin_contest_action(update, context, data)
    # التوصية الآلية
    elif data.startswith('auto_set_'):
        field = data[len('auto_set_'):]
        context.user_data['auto_await'] = field
        context.user_data['awaiting'] = 'auto_set'
        context.user_data['auto_field'] = field
        await _safe_reply(msg, f"📝 أرسل القيمة ({field}):", reply_markup=kb_simple('ar', 'cancel'))


async def admin_system_action(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    msg = q.message
    if data == 'admin_sys_maint':
        new = 0 if SystemSettings.get('maintenance', 0) == 1 else 1
        SystemSettings.set('maintenance', new, uid)
        audit(uid, 'maintenance', new)
        await _safe_reply(msg, f"🛠 الصيانة: {'✅ مفعّلة' if new else '❌ متوقفة'}")
    elif data == 'admin_sys_backup':
        from services import backup_databases, encrypt_bytes, make_backup_zip
        backup_databases()
        enc = encrypt_bytes(make_backup_zip())
        if enc:
            await _safe_reply(msg, "✅ تم إنشاء نسخة مشفّرة.")
        else:
            await _safe_reply(msg, "⚠️ اضبط BACKUP_PASSPHRASE للتشفير.")
    elif data == 'admin_sys_health':
        await _safe_reply(msg, "🩺 جاري الفحص...")
        await _safe_reply(msg, "🩺 **حالة النظام**\n" + await system_health())
    elif data == 'admin_sys_export':
        cols, rows = SignalStore.export_rows()
        sio = io.StringIO()
        w = csv.writer(sio)
        w.writerow(cols)
        w.writerows(rows)
        await msg.reply_document(document=io.BytesIO(sio.getvalue().encode('utf-8-sig')),
                                 filename="signals.csv", caption=f"📤 {len(rows)} إشارة")
    elif data == 'admin_sys_report':
        await _safe_reply(msg, build_report())
    elif data == 'admin_sys_flags':
        from database import Flags
        rows = Flags.list()
        text = "🚩 **أعلام الميزات**\n" + "\n".join(
            f"{'✅' if f['enabled'] else '❌'} {f['label']} — {f['plans']} — {f['rollout']}%"
            for f in rows
        )
        await _safe_reply(msg, text)
    elif data == 'admin_sys_pending':
        rows = PendingPosts.list_pending()
        if not rows:
            await _safe_reply(msg, "لا توجد منشورات.")
        else:
            for pid, sid, text, created in rows[:5]:
                kb = InlineKeyboardMarkup([[
                    InlineKeyboardButton("✅ نشر", callback_data=f"pub_ok_{pid}"),
                    InlineKeyboardButton("❌ رفض", callback_data=f"pub_no_{pid}"),
                ]])
                await _safe_reply(msg, f"📝 #{pid}\n{text[:600]}", reply_markup=kb)
    elif data == 'admin_sys_chreport':
        rep = build_channel_report(24)
        if rep:
            await _safe_reply(msg, rep)
        else:
            await _safe_reply(msg, "لا توجد إشارات منشورة خلال 24 ساعة.")
    elif data == 'admin_sys_admins':
        rows = Admins.list()
        text = "👮 **الأدمن**\n" + ("\n".join(f"`{u}` — {p}" for u, p, _b, _a in rows) or "لا يوجد")
        await _safe_reply(msg, text)


async def admin_contest_action(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    msg = q.message
    if data == 'admin_contest_new':
        context.user_data['awaiting'] = 'contest_new'
        await _safe_reply(
            msg,
            "🏆 **مسابقة جديدة**\nأرسل:\n`العنوان | نوع_الجائزة | قيمة_الجائزة | مدة_بالساعات`\n"
            "مثال: `أفضل محلل | pro | weekly | 10`",
            reply_markup=kb_simple('ar', 'cancel'),
        )
    elif data == 'admin_contest_active':
        rows = Contests.active()
        if not rows:
            await _safe_reply(msg, "لا مسابقات نشطة.")
        else:
            text = "🏆 **المسابقات النشطة**\n" + "\n".join(f"#{cid} — {t} (ينتهي {e[:16]})" for cid, t, e in rows)
            await _safe_reply(msg, text)


async def pub_callback(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    _, act_, pid = data.split('_')
    pid = int(pid)
    post = PendingPosts.get(pid)
    if not post:
        await q.answer("غير موجود", show_alert=True)
        return
    if act_ == 'ok':
        if not PendingPosts.decide(pid, uid, 'approved'):
            await q.answer("سبق البتّ فيها", show_alert=True)
            return
        ok = False
        try:
            ok = await post_to_channel(context.bot, post['signal_id'], post['text'])
        except Exception as e:
            log.warning("approved post failed: %s", e)
        audit(uid, 'approve_post', pid)
        await _safe_edit(q.message, f"{'✅ نُشرت' if ok else '⚠️ فشل النشر'} — #{pid}")
    else:
        if PendingPosts.decide(pid, uid, 'rejected'):
            audit(uid, 'reject_post', pid)
            await _safe_edit(q.message, f"❌ رُفضت #{pid}")
        else:
            await q.answer("سبق البتّ فيها", show_alert=True)


# ══════════════════════════════════════════════════════════════════════
# أوامر الأدمن
# ══════════════════════════════════════════════════════════════════════
async def reply_command(update, context):
    if not await _guard(update, 'tickets'):
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await _safe_reply(update.effective_message, "الاستخدام: `/reply <tid> <الرد>`")
        return
    tid, text = int(context.args[0]), " ".join(context.args[1:])
    tuid = SupportSystem.add_reply(tid, text)
    if not tuid:
        await _safe_reply(update.effective_message, "❌ التذكرة غير موجودة")
        return
    try:
        await _send(context.bot, tuid, f"📬 **رد الإدارة** (#{tid})\n\n{text}")
        audit(update.effective_user.id, 'ticket_reply', tid)
        await _safe_reply(update.effective_message, "✅ تم الإرسال")
    except Exception as e:
        await _safe_reply(update.effective_message, f"⚠️ {e}")


@admin_cmd('users')
async def add_sub_command(update, context):
    try:
        target, stype = int(context.args[0]), context.args[1]
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert plan in ('basic', 'pro', 'vip')
    except (ValueError, IndexError, AssertionError):
        await _safe_reply(update.effective_message, "الاستخدام: `/add_sub <uid> <type> [plan]`")
        return
    ok, data = SubscriptionSystem.add_subscription(target, stype, update.effective_user.id, plan=plan)
    if ok:
        audit(update.effective_user.id, 'add_sub', target, f"{plan}/{stype}")
    await _safe_reply(update.effective_message,
                      f"✅ {plan_name(plan)} — {data['name']} حتى {data['end'] or 'مدى الحياة'}" if ok else f"❌ {data}")


@admin_cmd('codes')
async def gen_code_command(update, context):
    try:
        stype = context.args[0]
        count = max(1, min(200, int(context.args[1]))) if len(context.args) > 1 else 1
        plan = context.args[2] if len(context.args) > 2 else DEFAULT_PLAN
        assert stype in SUBSCRIPTION_TYPES and plan in ('basic', 'pro', 'vip')
    except (ValueError, IndexError, AssertionError):
        await _safe_reply(update.effective_message, "الاستخدام: `/gen_code <type> [count] [plan]`")
        return
    await generate_codes(update, context, count, plan, stype)


@admin_cmd('system')
async def health_command(update, context):
    await _safe_reply(update.effective_message, "🩺 **حالة النظام**\n" + await system_health())


@admin_cmd('stats')
async def report_command(update, context):
    await _safe_reply(update.effective_message, build_report())


async def add_admin_command(update, context):
    if not Admins.is_owner(update.effective_user.id):
        return
    try:
        target = int(context.args[0])
        perms = context.args[1] if len(context.args) > 1 else 'all'
    except (ValueError, IndexError):
        await _safe_reply(update.effective_message, "الاستخدام: `/add_admin <id> <all|perm,perm>`")
        return
    ok = Admins.add(target, perms, update.effective_user.id)
    audit(update.effective_user.id, 'add_admin', target, perms)
    await _safe_reply(update.effective_message, "✅ تمت الإضافة." if ok else "❌ صلاحيات غير صالحة.")


async def del_admin_command(update, context):
    if not Admins.is_owner(update.effective_user.id):
        return
    try:
        ok = Admins.remove(int(context.args[0]))
    except (ValueError, IndexError):
        ok = False
    audit(update.effective_user.id, 'del_admin', context.args[0] if context.args else '')
    await _safe_reply(update.effective_message, "✅ تم الحذف." if ok else "❌ غير موجود.")


# ══════════════════════════════════════════════════════════════════════
# المهام المجدولة
# ══════════════════════════════════════════════════════════════════════
async def daily_backup_job(context: ContextTypes.DEFAULT_TYPE):
    from services import backup_databases
    backup_databases()


async def hourly_job(context: ContextTypes.DEFAULT_TYPE):
    from services import evaluate_pending_signals
    try:
        await evaluate_pending_signals()
    except Exception as e:
        log.error("expiry job: %s", e)
    cleanup_old_images()
    rate_limiter.cleanup()
    now = datetime.now(timezone.utc)
    if now.hour == SystemSettings.get('daily_report_hour_utc', 18) \
            and SystemSettings.get('last_report_day') != utc_day():
        SystemSettings.set('last_report_day', utc_day())
        await notify_admins(context.bot, "🗓 **التقرير اليومي**\n\n" + build_report(), perm='stats')


async def housekeeping_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        PendingPosts.expire_old()
        await evaluate_pending_signals()
    except Exception as e:
        log.error("housekeeping: %s", e)


async def scheduled_bc_job(context: ContextTypes.DEFAULT_TYPE):
    try:
        await run_scheduled_broadcasts(context.bot)
    except Exception as e:
        log.error("scheduled broadcast job: %s", e)


async def keep_alive_job(context: ContextTypes.DEFAULT_TYPE):
    """⚙️ ping الذاتي لمنع النوم على Render."""
    url = os.environ.get('RENDER_EXTERNAL_URL') or os.environ.get('SELF_URL')
    if not url:
        return
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: requests.get(f"{url.rstrip('/')}/healthz", timeout=10))
    except Exception as e:
        log.debug("keep_alive: %s", e)


async def auto_signal_job(context: ContextTypes.DEFAULT_TYPE):
    """⚙️ دورة التوصية الآلية."""
    try:
        await run_auto_signals(context.bot)
    except Exception as e:
        log.error("auto_signal_job: %s", e)


async def contest_job(context: ContextTypes.DEFAULT_TYPE):
    """⚙️ فحص المسابقات المنتهية."""
    try:
        await run_contest_tick(context.bot)
    except Exception as e:
        log.error("contest_job: %s", e)


async def news_job(context: ContextTypes.DEFAULT_TYPE):
    """⚙️ نشر الأخبار التلقائي."""
    try:
        await run_news_job(context.bot)
    except Exception as e:
        log.error("news_job: %s", e)


async def version_notify_job(context: ContextTypes.DEFAULT_TYPE):
    """⚙️ إشعار المستخدمين عند تحديث البوت."""
    if not VersionHistory.check_and_mark(VERSION):
        return
    try:
        ids = SubscriptionSystem.audience_ids('all')
        sent = 0
        for uid in ids[:1000]:
            try:
                await _send(
                    context.bot, uid,
                    f"🚀 **تحديث جديد — V{VERSION}**\n\n"
                    f"تم تحديث البوت بميزات جديدة:\n"
                    f"• 🛒 متجر USDT\n• 📈 توصية آلية\n• 🏆 مسابقات\n• 📖 /help جديد\n\n"
                    f"اضغط /start للبدء"
                )
                sent += 1
                await asyncio.sleep(0.05)
            except Exception:
                pass
        VersionHistory.mark_notified(VERSION)
        log.info("version_notify: sent to %s users", sent)
    except Exception as e:
        log.error("version_notify: %s", e)


async def on_error(update, context):
    err = context.error
    if isinstance(err, (NetworkError, TimedOut)):
        log.warning("network error: %s", err)
        return
    log.error("Unhandled error: %s", err, exc_info=err)
    now = time.time()
    _error_times.append(now)
    del _error_times[:-200]
    uid = update.effective_user.id if isinstance(update, Update) and update.effective_user else 0
    log_change('error', uid, repr(err)[:300])


# ══════════════════════════════════════════════════════════════════════
# Flask (اختياري)
# ══════════════════════════════════════════════════════════════════════
app = Flask(__name__)
app.secret_key = SECRET_KEY


@app.route('/healthz')
def healthz():
    """⚙️ endpoint للـ cron-job.org و Render health check."""
    return "OK", 200


def run_flask():
    port = int(os.environ.get('PORT', 5000))
    log.info("🌐 Flask على المنفذ %s", port)
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False, threaded=True)


# ══════════════════════════════════════════════════════════════════════
# post_init — تسجيل المهام
# ══════════════════════════════════════════════════════════════════════
async def post_init(application: Application):
    jq = application.job_queue
    if jq:
        jq.run_daily(daily_backup_job,
                     time=datetime.strptime("03:00", "%H:%M").time().replace(tzinfo=timezone.utc))
        jq.run_repeating(hourly_job, interval=3600, first=90)
        jq.run_repeating(housekeeping_job, interval=600, first=120)
        jq.run_repeating(scheduled_bc_job, interval=60, first=30)
        jq.run_repeating(keep_alive_job, interval=600, first=60)  # ⚙️ ping كل 10 د
        jq.run_repeating(auto_signal_job, interval=60, first=180)   # ⚙️ توصية آلية
        jq.run_repeating(contest_job, interval=300, first=300)      # ═ 5 د
        jq.run_repeating(news_job, interval=1800, first=300)        # 30 د
        jq.run_repeating(version_notify_job, interval=3600, first=60)  # ساعة
        log.info("✅ Job queue ready (8 jobs)")
    else:
        log.warning("JobQueue غير متاح")


# ══════════════════════════════════════════════════════════════════════
# بناء التطبيق
# ══════════════════════════════════════════════════════════════════════
async def start_admin_cmd(update, context):
    if Admins.is_admin(update.effective_user.id):
        await start_admin(update, context)


def build_application():
    application = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(True)
        .post_init(post_init)
        .build()
    )
    text = filters.TEXT & ~filters.COMMAND
    imgs = filters.PHOTO | filters.Document.IMAGE
    calc_cb = CallbackQueryHandler(calc_from_signal, pattern=r'^calc_\d+$')

    conv = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CommandHandler("activate", activate_command),
            calc_cb,
            MessageHandler(imgs, handle_image_analysis),
            MessageHandler(text, handle_main_menu),
        ],
        states={
            MAIN_MENU: [MessageHandler(imgs, handle_image_analysis),
                        MessageHandler(text, handle_main_menu)],
            SETTINGS_HUB: [MessageHandler(text, handle_settings_hub)],
            SETTINGS_CANDLE: [MessageHandler(text, handle_settings_candle)],
            SETTINGS_TIME: [MessageHandler(text, handle_settings_time)],
            SETTINGS_MODE: [MessageHandler(text, handle_settings_mode)],
            SETTINGS_TZ: [MessageHandler(text, handle_settings_tz)],
            SETTINGS_LANG: [MessageHandler(text, handle_settings_lang)],
            ANALYZE_CAT: [MessageHandler(text, handle_analyze_cat)],
            ANALYZE_ASSET: [MessageHandler(text, handle_analyze_asset)],
            ANALYZE_MODE: [MessageHandler(imgs, handle_image_analysis),
                           MessageHandler(text, handle_analyze_mode)],
            CHAT_MODE: [MessageHandler(text, handle_chat_message)],
            RECOMMENDATION_MODE: [MessageHandler(text, handle_recommendation)],
            CATEGORY_SELECTION: [MessageHandler(text, handle_recommendation)],
            SUPPORT_MODE: [MessageHandler(text, handle_support)],
            ACTIVATE_CODE_MODE: [MessageHandler(text, handle_activate_code)],
            CALC_CAPITAL: [MessageHandler(text, calc_capital)],
            CALC_RISK: [MessageHandler(text, calc_risk)],
            CALC_ENTRY: [MessageHandler(text, calc_entry)],
            CALC_SL: [MessageHandler(text, calc_sl)],
            ADMIN_MAIN: [MessageHandler(text, handle_admin_main)],
            STORE_MENU: [MessageHandler(text, handle_main_menu)],
            AUTO_SIGNAL_MENU: [MessageHandler(text, handle_main_menu)],
            CONTEST_MENU: [MessageHandler(text, contest_handle_register_name)],
            HELP_MENU: [MessageHandler(text, handle_main_menu)],
        },
        fallbacks=[
            CommandHandler("start", start),
            CommandHandler("cancel", cancel_command),
            CommandHandler("stop", stop_command),
            CommandHandler("activate", activate_command),
            calc_cb,
        ],
    )

    application.add_handler(TypeHandler(Update, gate), group=-2)
    application.add_handler(
        MessageHandler((filters.TEXT | filters.PHOTO) & ~filters.COMMAND, admin_awaiting_router),
        group=-1,
    )
    application.add_handler(conv)
    application.add_handler(CallbackQueryHandler(main_callback))

    cmds = [
        ("admin", start_admin_cmd), ("reply", reply_command),
        ("add_sub", add_sub_command), ("gen_code", gen_code_command),
        ("add_admin", add_admin_command), ("del_admin", del_admin_command),
        ("health", health_command), ("report", report_command),
        ("help", help_command), ("clear", clear_command),
        ("account", account_command), ("promo", promo_command),
        ("top", top_command), ("start_admin", start_admin_cmd),
    ]
    for name, fn in cmds:
        application.add_handler(CommandHandler(name, fn))
    application.add_error_handler(on_error)
    return application


# ══════════════════════════════════════════════════════════════════════
# main
# ══════════════════════════════════════════════════════════════════════
def main():
    log.info("🚀 Obeida Trading Bot V%s starting...", VERSION)
    init_all_dbs()
    application = build_application()
    threading.Thread(target=run_flask, daemon=True).start()
    log.info("🚀 Bot + Flask started V%s", VERSION)
    # ✅ إصلاح Python 3.12+ : إنشاء event loop قبل run_polling
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    application.run_polling(drop_pending_updates=True)


if __name__ == '__main__':
    main()
