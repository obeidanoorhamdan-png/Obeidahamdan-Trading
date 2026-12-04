-- ═══ إضافات V9.2 ═══
INSERT INTO obeida.store_prices (sub_type, plan, price_usdt, points_cost) VALUES
    ('trial3h', 'basic', NULL, 5), ('trial3h', 'pro', NULL, 5), ('trial3h', 'vip', NULL, 5),
    ('daily', 'basic', 3, NULL), ('daily', 'pro', 3, NULL), ('daily', 'vip', 3, NULL),
    ('weekly', 'basic', 10, NULL), ('weekly', 'pro', 10, NULL), ('weekly', 'vip', 10, NULL),
    ('biweekly', 'basic', 18, NULL), ('biweekly', 'pro', 18, NULL), ('biweekly', 'vip', 18, NULL),
    ('monthly', 'basic', 30, NULL), ('monthly', 'pro', 30, NULL), ('monthly', 'vip', 30, NULL)
ON CONFLICT (sub_type, plan) DO UPDATE SET
    price_usdt = EXCLUDED.price_usdt, points_cost = EXCLUDED.points_cost;

INSERT INTO obeida.bc_templates (key, title, body) VALUES
    ('renew', '🔁 تجديد', '⏰ تذكير: جدّد اشتراكك عبر /activate'),
    ('offer', '🔥 عرض', '🔥 عرض خاص — تواصل معنا'),
    ('maint', '🛠 صيانة', '🛠 إشعار صيانة قصيرة')
ON CONFLICT (key) DO NOTHING;

INSERT INTO obeida.feature_flags (key, enabled, plans, rollout) VALUES
    ('chat', 1, 'all', 100), ('calc', 1, 'all', 100), ('redeem', 1, 'all', 100),
    ('leaderboard', 1, 'all', 100), ('draw_levels', 1, 'pro,vip', 100),
    ('multi_timeframe', 1, 'all', 100), ('models_detail', 0, 'vip', 100),
    ('news_alerts', 1, 'all', 100), ('market_data', 1, 'all', 100),
    ('no_trade_filter', 1, 'all', 100), ('store', 1, 'all', 100),
    ('auto_signals', 1, 'all', 100), ('contests', 1, 'all', 100)
ON CONFLICT (key) DO NOTHING;
