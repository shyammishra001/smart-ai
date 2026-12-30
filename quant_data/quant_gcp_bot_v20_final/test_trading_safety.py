import datetime
import shutil
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

from broker_indmoney import INDmoneyBroker
from quant_brain import QuantBrain, compute_same_time_intraday_rvol
from ranking_engine import StockSignal
from risk_engine import calculate_safe_quantity
from signal_validator import validate_signal

IST = ZoneInfo("Asia/Kolkata")


class TestRiskEngine(unittest.TestCase):
    def setUp(self):
        self.params = {
            "capital": 25000,
            "available_cash": 25000,
            "entry": 100,
            "stop_loss": 95,
            "target": 115,
            "lot_size": 50,
            "max_risk_amount": 600,
            "max_investment": 15000,
            "remaining_daily_risk": 1000,
            "estimated_round_trip_cost_per_lot": 20,
            "slippage_per_unit": 0.20,
            "minimum_rr": 2.0,
        }

    def test_valid_trade(self):
        result = calculate_safe_quantity(**self.params)
        self.assertTrue(result.approved)
        self.assertEqual(result.quantity, 100)
        self.assertEqual(result.lots, 2)
        self.assertEqual(result.planned_loss, 560)

    def test_insufficient_cash(self):
        self.params["available_cash"] = 500
        self.assertFalse(calculate_safe_quantity(**self.params).approved)

    def test_invalid_stop_loss(self):
        self.params["stop_loss"] = 105
        self.assertFalse(calculate_safe_quantity(**self.params).approved)

    def test_daily_loss_limit(self):
        self.params["remaining_daily_risk"] = 0
        self.assertFalse(calculate_safe_quantity(**self.params).approved)

    def test_one_lot_too_risky(self):
        self.params["max_risk_amount"] = 100
        self.assertFalse(calculate_safe_quantity(**self.params).approved)

    def test_invalid_lot(self):
        self.params["lot_size"] = 0
        self.assertFalse(calculate_safe_quantity(**self.params).approved)

    def test_nan_price(self):
        self.params["entry"] = float("nan")
        self.assertFalse(calculate_safe_quantity(**self.params).approved)


class TestSignalValidator(unittest.TestCase):
    def setUp(self):
        self.signal = {
            "generated_at": 990,
            "quote_timestamp": 999,
            "expires_at": 1050,
            "entry_low": 99,
            "entry_high": 101,
            "ask": 100,
            "bid": 99.95,
            "sl": 95,
            "target": 115,
            "market_open": True,
            "data_healthy": True,
            "broker_verified": True,
            "scan_success": True,
            "pipeline_decision": "EXECUTE",
            "quote_status": "LIVE_VERIFIED",
            "segment": "FO",
            "security_id": "TEST-CONTRACT",
            "instrument_verified": True,
            "direction_call": "CE",
            "option_side": "CE",
            "expiry_verified": True,
            "lot_size_verified": True,
            "existing_position": False,
            "pending_order": False,
            "risk_approved": True,
        }

    def check_signal(self):
        return validate_signal(self.signal, max_signal_age_seconds=60, max_quote_age_seconds=5, now=1000)

    def test_valid_signal(self):
        self.assertTrue(self.check_signal().approved)

    def test_old_signal(self):
        self.signal["generated_at"] = 800
        self.assertFalse(self.check_signal().approved)

    def test_old_quote(self):
        self.signal["quote_timestamp"] = 900
        self.assertFalse(self.check_signal().approved)

    def test_estimated_quote(self):
        self.signal["quote_status"] = "ESTIMATED"
        self.assertFalse(self.check_signal().approved)

    def test_duplicate_position(self):
        self.signal["existing_position"] = True
        self.assertFalse(self.check_signal().approved)

    def test_pending_order(self):
        self.signal["pending_order"] = True
        self.assertFalse(self.check_signal().approved)

    def test_direction_mismatch(self):
        self.signal["option_side"] = "PE"
        self.assertFalse(self.check_signal().approved)

    def test_entry_missed(self):
        self.signal["ask"] = 105
        self.assertFalse(self.check_signal().approved)

    def test_pipeline_fail(self):
        self.signal["pipeline_decision"] = "SKIP"
        self.assertFalse(self.check_signal().approved)


class TestV22BrokerExitAndSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v22_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exit_blocked_on_positions_network_error(self):
        """AUDIT #2: Network error fetching positions MUST NEVER send SELL using local qty!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (False, [], "Connection timeout")
        res = br.exit_live_position({"symbol": "RELIANCE", "segment": "EQ", "security_id": "2885", "qty": 10})
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "EXIT_BLOCKED_NETWORK_ERROR")

    def test_exit_blocked_when_position_missing_on_broker(self):
        """AUDIT #2: Position missing from broker list MUST NOT fall back to local expected_qty!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (True, [], "OK")
        br.get_order_book_checked = lambda: (True, [], "OK")
        res = br.exit_live_position({"symbol": "RELIANCE", "segment": "FO", "security_id": "51011", "qty": 500})
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "POSITION_NOT_FOUND_ON_BROKER")

    def test_exit_blocked_when_protective_sl_cancel_fails(self):
        """AUDIT #3: Failed cancellation of linked GTT SL/TP MUST abort manual SELL!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (
            True, [{"security_id": "51011", "symbol": "RELIANCE", "net_qty": 500, "product": "MARGIN"}], "OK"
        )
        br.get_order_book_checked = lambda: (True, [], "OK")
        br.verify_order_cancelled = lambda oid, segment="EQUITY", timeout_sec=5.0: (False, "STILL_ACTIVE")
        res = br.exit_live_position({"symbol": "RELIANCE", "segment": "FO", "security_id": "51011", "qty": 500, "child_order_id": "GTT-999"})
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "PROTECTIVE_CANCEL_FAILED")

    def test_exit_blocks_duplicate_pending_sell(self):
        """AUDIT #2: Pending SELL in order book blocks duplicate exit order!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (
            True, [{"security_id": "2885", "symbol": "RELIANCE", "net_qty": 10, "product": "INTRADAY"}], "OK"
        )
        br.get_order_book_checked = lambda: (
            True, [{"id": "EQ-777", "security_id": "2885", "txn_type": "SELL", "status": "PENDING"}], "OK"
        )
        res = br.exit_live_position({"symbol": "RELIANCE", "segment": "EQ", "security_id": "2885", "qty": 10})
        self.assertFalse(res["ok"])
        self.assertEqual(res["status"], "EXIT_ALREADY_PENDING")

    def test_wait_for_fill_flags_missing_traded_price(self):
        """AUDIT #5: NEVER fabricate avg_price from requested_price if traded_price is blank!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_order_details = lambda oid, seg="EQUITY": {
            "status": "SUCCESS",
            "requested_qty": 50,
            "traded_qty": 50,
            "requested_price": "100.00",
            "traded_price": "",
            "product": "MARGIN",
        }
        fill = br.wait_for_order_fill("DRV-123", segment="DERIVATIVE", timeout_sec=1.0)
        self.assertEqual(fill["status"], "FILLED")
        self.assertEqual(fill["avg_price"], 0.0)
        self.assertTrue(fill["fill_data_incomplete"])
        self.assertTrue(fill["reconciliation_required"])

    def test_fo_default_product_consistent(self):
        """AUDIT #7: Default product for FO is MARGIN for both entry and exit!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        self.assertEqual(br.default_product_for_segment("FO"), "MARGIN")
        self.assertEqual(br.default_product_for_segment("EQ"), "INTRADAY")

    def test_same_time_intraday_rvol(self):
        """AUDIT #10: Compares today's 10:15 AM volume directly against past days' 10:15 AM cumulative volume!"""
        now_mon = datetime.datetime(2026, 12, 28, 10, 15, tzinfo=IST)
        bars_15m = []
        for d_off in range(1, 6):  # 5 prior days, each had 120,000 volume by 10:15 AM
            day = datetime.date(2026, 12, 28) - datetime.timedelta(days=d_off + 2)
            for hh, mm, vv in [(9, 15, 50000), (9, 30, 30000), (9, 45, 20000), (10, 0, 20000), (14, 0, 500000)]:
                dt = datetime.datetime(day.year, day.month, day.day, hh, mm, tzinfo=IST)
                bars_15m.append({"t": int(dt.timestamp()), "o": 100, "h": 101, "l": 99, "c": 100.5, "v": vv})
        rvol = compute_same_time_intraday_rvol(360_000, [620_000] * 14, intraday_bars=bars_15m, now_dt=now_mon)
        self.assertAlmostEqual(rvol, 3.0, places=1)

    def test_unified_prescreen_matches_pipeline_strictness(self):
        """AUDIT #9: _check_tech_and_score blocks NO_TRADE consistently."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        sig = StockSignal(symbol="TCS", score=88.0, volume_ratio=2.0, rsi_14=62.0, direction_call="NO_TRADE", option_side="CE")
        chk = qb._check_tech_and_score(sig, paper_mode=False)
        self.assertFalse(chk["stage1_ok"])




class TestV23SignalsFiltersAndCharges(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v23_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_eq_sizing_approved_on_10k_capital(self):
        """V23 FIX: Rs 10,000 capital EQ stock at Rs 200 MUST approve (no fake Rs 2/share brokerage bug!)."""
        from quant_brain import build_unified_trade_plan
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        plan = build_unified_trade_plan(200.0, atr_pct=2.0, segment="EQ", symbol="SWIGGY")
        rr = qb.evaluate_risk_sizing(10000, 10000, plan["entry"], plan["sl"], plan["target"], segment="EQ", paper_mode=True)
        self.assertTrue(rr.approved, f"Expected EQ 10k approval, got {rr}")
        self.assertGreaterEqual(rr.quantity, 10)
        self.assertGreaterEqual(rr.risk_reward, 1.75)

    def test_fo_sizing_approved_on_10k_capital(self):
        """V23 FIX: Rs 10,000 capital FO option at Rs 40 (lot 50 = Rs 2000) MUST approve in Paper Flexible mode."""
        from quant_brain import build_unified_trade_plan
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        plan = build_unified_trade_plan(40.0, atr_pct=2.0, segment="FO", symbol="SWIGGY")
        rr = qb.evaluate_risk_sizing(10000, 10000, plan["entry"], plan["sl"], plan["target"], segment="FO", paper_mode=True, lot_size=50)
        self.assertTrue(rr.approved, f"Expected FO 10k approval, got {rr}")
        self.assertGreaterEqual(rr.quantity, 50)

    def test_flexible_pipeline_executes_real_setup(self):
        """V23 FIX: Genuine bullish setup passes Flexible 4-Stage Pipeline with EXECUTE!"""
        from quant_brain import build_unified_trade_plan, determine_direction_call
        import quant_brain as qb_mod
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        orig_news = qb_mod.fetch_stock_news
        qb_mod.fetch_stock_news = lambda *a, **kw: []
        try:
            dc, side = determine_direction_call(ltp=520, day_high=524, day_low=505, change_pct=1.8, rsi_14=60, vol_ratio=1.3, ml_up_prob=58.0, strict=False)
            self.assertEqual(dc, "CE")
            plan = build_unified_trade_plan(520.0, atr_pct=2.0, segment="EQ", symbol="SBIN")
            sig = StockSignal(symbol="SBIN", ltp=520, day_high=524, day_low=505, change_pct=1.8, rsi_14=60, volume_ratio=1.3, score=48.0, ml_up_prob=58.0, direction_call=dc, option_side=side, segment="EQ", entry=plan["entry"], sl=plan["sl"], target=plan["target"])
            rep = qb.evaluate_4stage_pipeline(sig, capital=10000, paper_mode=True)
            self.assertEqual(rep["decision"], "EXECUTE", f"Expected EXECUTE, got {rep}")
        finally:
            qb_mod.fetch_stock_news = orig_news

    def test_scanner_multi_filters_and_sorting(self):
        """V23 NEW: Scanner filters by ML, Direction, Change%, RVOL, Status and sorts properly."""
        from ranking_engine import query_ranked_table
        rows = [
            StockSignal(symbol="AAA", score=60, ml_up_prob=72, change_pct=3.5, volume_ratio=2.2, direction_call="CE", pipeline_status="BUY_READY", oi_label="Vol Buying (OI: N/A)"),
            StockSignal(symbol="BBB", score=80, ml_up_prob=35, change_pct=-2.8, volume_ratio=1.9, direction_call="PE", pipeline_status="PRE_SCREEN_PASS", oi_label="Vol Selling (OI: N/A)"),
            StockSignal(symbol="CCC", score=30, ml_up_prob=50, change_pct=0.2, volume_ratio=0.7, direction_call="NO_TRADE", pipeline_status="NO_TRADE", oi_label="Flat (OI: N/A)"),
        ]
        # Sort by ML High -> AAA first
        r_ml = query_ranked_table(rows, sort_by="ml_high")
        self.assertEqual(r_ml["items"][0]["symbol"], "AAA")
        # Filter PE only -> BBB only
        r_pe = query_ranked_table(rows, dir_filter="PE")
        self.assertEqual([x["symbol"] for x in r_pe["items"]], ["BBB"])
        # Filter ML Bullish + Gainers -> AAA only
        r_mg = query_ranked_table(rows, ml_filter="BULL", chg_filter="GAINERS")
        self.assertEqual([x["symbol"] for x in r_mg["items"]], ["AAA"])
        # Filter High RVOL -> AAA & BBB
        r_rv = query_ranked_table(rows, vol_filter="HIGH_RVOL")
        self.assertEqual(set(x["symbol"] for x in r_rv["items"]), {"AAA", "BBB"})

    def test_net_of_charges_calculation(self):
        """V23 NEW: Charges accurately deducted from Gross P&L."""
        from quant_brain import estimate_trade_charges
        ch_fo = estimate_trade_charges(100.0, 120.0, 50, segment="FO")
        self.assertGreater(ch_fo, 20.0)
        self.assertLess(ch_fo, 50.0)
        ch_eq = estimate_trade_charges(500.0, 520.0, 10, segment="EQ")
        self.assertGreater(ch_eq, 3.0)
        self.assertLess(ch_eq, 25.0)




class TestV24IndmoneyOrdersHub(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v24_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_manual_buy_auto_calculates_sl_tp_and_detects_origin(self):
        """V24 NEW: Manually bought position on INDmoney shows MANUAL_BUY + calculated SL/T1/T2 + GTT detection."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.verified = True
        br.user_name = "Kumar Shyam"
        br.get_funds = lambda: {"available_cash": 12500.0, "used_margin": 4200.0}
        br.get_positions_checked = lambda segment="", product="": (
            (True, [{"security_id": "2885", "trading_symbol": "RELIANCE", "net_qty": 3, "buy_avg": 1300.0, "ltp": 1315.0, "product": "INTRADAY"}], "OK")
            if segment == "EQUITY"
            else (True, [], "OK")
        )
        br.get_order_book_checked = lambda: (
            True,
            [{"id": "GTT-555", "security_id": "2885", "trading_symbol": "RELIANCE", "txn_type": "SELL", "status": "PENDING", "sl_trigger_price": 1275.0, "tgt_trigger_price": 1360.0, "segment": "EQUITY", "product": "INTRADAY"}],
            "OK",
        )
        br.get_quotes_ltp = lambda codes: {"NSE_2885": 1315.0}

        qb = QuantBrain(br, data_folder=self.tmp)
        snap = qb.get_indmoney_orders_snapshot()
        self.assertTrue(snap["ok"])
        self.assertEqual(len(snap["open_positions"]), 1)
        p = snap["open_positions"][0]
        self.assertEqual(p["origin"], "MANUAL_BUY")
        self.assertLess(p["rec_sl"], p["buy_avg"])
        self.assertGreater(p["rec_target1"], p["buy_avg"])
        self.assertGreater(p["rec_target2"], p["rec_target1"])
        self.assertTrue(p["protection"]["has_protection"])
        self.assertEqual(p["protection"]["gtt_id"], "GTT-555")

    def test_apply_sl_tp_blocks_invalid_levels_relative_to_ltp(self):
        """V24 NEW: apply_sl_target_on_position rejects SL >= LTP or Target <= LTP."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        r1 = br.apply_sl_target_on_position("2885", "RELIANCE", "EQ", sl_price=1320.0, target_price=1380.0, ltp=1310.0)
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["status"], "INVALID_SL_ABOVE_LTP")

        r2 = br.apply_sl_target_on_position("2885", "RELIANCE", "EQ", sl_price=1280.0, target_price=1305.0, ltp=1310.0)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["status"], "INVALID_TP_BELOW_LTP")

    def test_apply_sl_tp_modifies_existing_gtt_atomically(self):
        """V24 NEW: When an active GTT exists on INDmoney, Apply SL & TP modifies it instead of duplicating."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (
            True, [{"security_id": "2885", "symbol": "RELIANCE", "net_qty": 3, "product": "INTRADAY"}], "OK"
        )
        br.get_order_book_checked = lambda: (
            True, [{"id": "GTT-888", "security_id": "2885", "txn_type": "SELL", "status": "PENDING"}], "OK"
        )
        called = {}
        def fake_mod(oid, seg, sl_t, sl_l, tp_t, tp_l):
            called["oid"] = oid
            called["sl"] = sl_t
            called["tp"] = tp_t
            return {"ok": True, "data": {}}
        br.modify_smart_order = fake_mod

        res = br.apply_sl_target_on_position("2885", "RELIANCE", "EQ", sl_price=1280.0, target_price=1360.0, ltp=1310.0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "GTT_MODIFIED")
        self.assertEqual(called["oid"], "GTT-888")
        self.assertEqual(called["sl"], 1280.0)
        self.assertEqual(called["tp"], 1360.0)


    def test_refresh_universe_end_to_end_populates_stocks(self):
        """V24.1 REGRESSION FIX: Full refresh_universe() must populate universe_rows & stock_map without NameError!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.load_universe = lambda: ["RELIANCE", "SBIN", "SWIGGY"]
        orig_fetch = qb_mod.fetch_one_yahoo_chart
        orig_news = qb_mod.fetch_stock_news
        orig_spot = qb_mod.fetch_live_spot_quote
        qb_mod.fetch_stock_news = lambda *a, **kw: []
        qb_mod.fetch_live_spot_quote = lambda sym: {"ltp": 500.0, "prev_close": 490.0, "change_pct": 2.04, "eq_tick": 0.05}
        qb_mod.fetch_one_yahoo_chart = lambda sym, w, seg="EQ": StockSignal(
            symbol=sym, ltp=500.0, prev_close=490.0, change_pct=2.04,
            day_high=504.0, day_low=488.0, volume=200000, avg_volume=100000,
            volume_ratio=1.8, rsi_14=62.0, segment=seg,
            entry=500.0, sl=492.0, target=520.0, target2=530.0, score=65.0,
        )
        try:
            rows = qb.refresh_universe(capital=10000, auto_trade=False, paper_mode=True)
            self.assertEqual(len(rows), 3, f"Expected 3 scanned stocks, got {len(rows)}; last_error={qb.last_error}")
            self.assertEqual(qb.last_error, "")
            self.assertTrue(qb.data_healthy)
            self.assertIn("RELIANCE", qb.stock_map)
            self.assertGreater(qb.stock_map["RELIANCE"].generated_at, 0)
        finally:
            qb_mod.fetch_one_yahoo_chart = orig_fetch
            qb_mod.fetch_stock_news = orig_news
            qb_mod.fetch_live_spot_quote = orig_spot

    def test_manual_sl_tp_calculator_endpoint_logic(self):
        """V24 NEW: calculate_manual_sl_tp works for both EQ and F&O option names."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        c_fo = qb.calculate_manual_sl_tp("SWIGGY 220 CE", 45.0, segment="FO")
        self.assertEqual(c_fo["segment"], "FO")
        self.assertLess(c_fo["sl"], 45.0)
        self.assertGreater(c_fo["target"], 45.0)
        self.assertGreater(c_fo["target2"], c_fo["target"])




class TestV25AdaptiveDeltaOISyncAndNewsFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v25_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_news_sentiment_no_false_substring_match(self):
        """V25 FIX: Words like 'group', 'update', 'support', 'showing' must NOT falsely block PE trades as BULLISH!"""
        from ai_research import quick_news_sentiment
        items = [
            {"raw_title": "Voltas group shares update following quarterly showing at support level", "snippet": "Regular market update"},
        ]
        code, _ = quick_news_sentiment(items)
        self.assertEqual(code, "NEUTRAL")

    def test_expiry_adaptive_delta_scales_by_dte(self):
        """V25 NEW: Near expiry requires higher delta (>=0.35), while 1-2 month far expiry allows lower delta (>=0.15-0.20)."""
        from broker_indmoney import compute_adaptive_delta_bounds
        base = datetime.date(2026, 12, 26)
        near = compute_adaptive_delta_bounds("2026-12-31", now_date=base)
        mid = compute_adaptive_delta_bounds("2027-01-10", now_date=base)
        far = compute_adaptive_delta_bounds("2027-01-28", now_date=base)
        vfar = compute_adaptive_delta_bounds("2027-02-25", now_date=base)
        self.assertEqual(near["min_delta"], 0.35)
        self.assertEqual(mid["min_delta"], 0.28)
        self.assertEqual(far["min_delta"], 0.20)
        self.assertEqual(vfar["min_delta"], 0.15)
        # Custom override honored
        cust = compute_adaptive_delta_bounds("2027-01-28", custom_min_delta=0.30, now_date=base)
        self.assertEqual(cust["min_delta"], 0.30)

    def test_option_chain_works_when_weekend_greeks_zero(self):
        """V25 FIX: Even when broker sends greeks={} on weekends, analyze_option_chain computes BS approx delta & returns CE/PE + PCR!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_option_chain = lambda sym, expiry="", strike_count=10, allow_nse_fallback=True: {
            "expiry": "2027-01-28",
            "underlying_ltp": 1125.0,
            "source": "INDSTOCKS_OPTION_CHAIN",
            "strikes": {
                "1100": {
                    "ce": {"security_id": "9001", "trading_symbol": "VOLTAS 1100 CE", "last_price": 58.0, "oi": 120000, "previous_oi": 100000, "volume": 5000, "iv": 28.0, "greeks": {}},
                    "pe": {"security_id": "9002", "trading_symbol": "VOLTAS 1100 PE", "last_price": 24.5, "oi": 180000, "previous_oi": 150000, "volume": 6000, "iv": 29.0, "greeks": {}},
                },
                "1150": {
                    "ce": {"security_id": "9003", "trading_symbol": "VOLTAS 1150 CE", "last_price": 31.0, "oi": 240000, "previous_oi": 210000, "volume": 8000, "iv": 27.0, "greeks": {}},
                    "pe": {"security_id": "9004", "trading_symbol": "VOLTAS 1150 PE", "last_price": 52.0, "oi": 90000, "previous_oi": 85000, "volume": 4000, "iv": 28.0, "greeks": {}},
                },
            },
        }
        res = br.analyze_option_chain("VOLTAS", spot_ltp=1125.0)
        self.assertIsNotNone(res)
        self.assertIsNotNone(res["best_ce"])
        self.assertIsNotNone(res["best_pe"])
        self.assertGreater(res["best_ce"]["delta"], 0.20)
        self.assertGreater(res["best_pe"]["delta"], 0.20)
        self.assertEqual(res["resistance_strike"], "1150")
        self.assertEqual(res["support_strike"], "1100")
        self.assertAlmostEqual(res["pcr"], round(270000 / 360000, 2), places=2)

    def test_persistent_stock_universe_and_oi_priority_queue(self):
        """V25 NEW: Stock universe persists to stock_universe.json & OI priority queue processes requested symbol first."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.analyze_option_chain = lambda sym, spot_ltp=0.0, expiry="", custom_min_delta=None, allow_nse_fallback=True: {
            "symbol": sym, "expiry": "2027-01-28", "dte": 33, "pcr": 1.15,
            "total_ce_oi": 100000, "total_pe_oi": 115000, "total_ce_oi_chg": 5000, "total_pe_oi_chg": 12000,
            "resistance_strike": "1200", "support_strike": "1100", "updated_ts": 9999999999,
            "source": "INDSTOCKS_OPTION_CHAIN",
            "best_ce": {"trading_symbol": f"{sym} 1150 CE", "last_price": 32.0, "delta": 0.42, "source": "INDSTOCKS_OPTION_CHAIN"},
            "best_pe": {"trading_symbol": f"{sym} 1100 PE", "last_price": 26.0, "delta": 0.36, "source": "INDSTOCKS_OPTION_CHAIN"},
        }
        qb = QuantBrain(br, data_folder=self.tmp)
        self.assertTrue((Path(self.tmp) / "stock_universe.json").exists())
        qb.request_priority_oi("VOLTAS")
        cnt = qb.sync_oi_priority_batch(max_stocks=2, sync_github=False)
        self.assertGreaterEqual(cnt, 1)
        self.assertIn("VOLTAS", qb.oi_cache)
        self.assertTrue((Path(self.tmp) / "oi_option_chain_cache.json").exists())

    def test_broker_rate_limit_under_5_rps(self):
        """V25 NEW: Global INDstocks rate limit stays strictly under 5 req/sec."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        self.assertLess(br.max_req_per_sec, 5.0)

    def test_voltas_pe_strong_drop_passes_flexible_pipeline(self):
        """V25 FIX: Strong -4.4% drop with RSI 35 & neutral news passes Flexible PE pipeline (not CHECK FAILED!)."""
        from quant_brain import build_unified_trade_plan
        import quant_brain as qb_mod
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        orig_news = qb_mod.fetch_stock_news
        qb_mod.fetch_stock_news = lambda *a, **kw: [{"raw_title": "Voltas group update at support", "snippet": ""}]
        try:
            plan = build_unified_trade_plan(28.15, atr_pct=3.13, segment="FO", symbol="VOLTAS")
            qb.set_custom_lot_size("VOLTAS", 300, sync_github=False)
            sig = StockSignal(
                symbol="VOLTAS", ltp=1125.5, change_pct=-4.4, rsi_14=35.0, volume_ratio=0.65,
                score=57.5, direction_call="PE", option_side="PE", segment="FO",
                quote_status="LIVE_VERIFIED", lot_size=300,
                strike="VOLTAS 1150 PE", entry=plan["entry"], sl=plan["sl"], target=plan["target"],
            )
            rep = qb.evaluate_4stage_pipeline(sig, capital=100000, paper_mode=True)
            self.assertEqual(rep["decision"], "EXECUTE", f"Expected VOLTAS PE EXECUTE, got {rep}")
        finally:
            qb_mod.fetch_stock_news = orig_news




class TestV26AuditFixesUnifiedMLSquareOffAndRadar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v26_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_zero_train_serve_skew_ml_features(self):
        """V26 FIX: extract_latest_features() and extract_features_at_index() produce identical vectors (zero skew!)."""
        import numpy as np
        from ml_engine import compute_ema, compute_rsi, extract_features_at_index, extract_latest_features, feature_vector
        bars = []
        p = 100.0
        for i in range(40):
            o = p
            c = p * (1.0 + (0.01 if i % 2 == 0 else -0.005))
            bars.append({"t": 1700000000 + i * 86400, "o": o, "h": max(o, c) * 1.01, "l": min(o, c) * 0.99, "c": c, "v": 100000 + i * 1000})
            p = c
        # Passing dummy 1h bars MUST NOT create train-serve skew!
        f_live = extract_latest_features(bars, bars_1h=[{"o": 100, "h": 120, "l": 90, "c": 119}, {"o": 119, "h": 125, "l": 118, "c": 124}])
        opens = np.array([b["o"] for b in bars])
        highs = np.array([b["h"] for b in bars])
        lows = np.array([b["l"] for b in bars])
        closes = np.array([b["c"] for b in bars])
        vols = np.array([b["v"] for b in bars])
        f_train = extract_features_at_index(opens, highs, lows, closes, vols, compute_ema(closes, 9), compute_ema(closes, 21), compute_rsi(closes, 14), len(bars) - 1)
        self.assertEqual(feature_vector(f_live), feature_vector(f_train))

    def test_low_edge_ml_gives_zero_score_bonus(self):
        """V26 FIX: When OOS accuracy < 52%, ML must give 0 score bonus so coin-flip ML never corrupts rankings."""
        from persistent_store import PersistentStore
        from ml_engine import VerifiedMLEngine
        store = PersistentStore(Path(self.tmp))
        store.save_json("best_formula_config.json", {
            "feature_schema": "v26_unified",
            "oos_accuracy_pct": 49.5,
            "has_real_edge": False,
            "ml_weights": {"w": [0.5]*12, "b": 0.5, "mu": [0.0]*12, "sd": [1.0]*12},
        }, sync_github=False)
        eng = VerifiedMLEngine(store)
        self.assertFalse(eng.has_verified_edge())
        bars = [{"t": i, "o": 100+i, "h": 102+i, "l": 99+i, "c": 101+i, "v": 100000} for i in range(30)]
        res = eng.evaluate_confluence(bars, 0.55)
        self.assertEqual(res["score_bonus"], 0.0)
        self.assertFalse(res["ml_has_edge"])

    def test_flexible_tech_gate_no_solo_ml_bypass(self):
        """V26 FIX: Flexible Tech Gate must NOT pass purely on ml_strong when volume & RSI are weak!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.candle_ai.ml_engine.meta["has_real_edge"] = True
        qb.candle_ai.ml_engine.meta["oos_accuracy_pct"] = 58.0
        sig = StockSignal(
            symbol="TCS", ltp=4000.0, change_pct=0.4, rsi_14=40.0, volume_ratio=0.40,
            score=50.0, ml_up_prob=70.0, direction_call="CE", option_side="CE", segment="EQ",
        )
        chk = qb._check_tech_and_score(sig, paper_mode=True)
        self.assertFalse(chk["tech_ok"], "Tech gate must reject weak RVOL 0.40x & RSI 40 even with high ML!")

    def test_realistic_intraday_eq_target_and_rr_approval(self):
        """V26 FIX: 2% ATR stock gets realistic ~2.0% intraday Target 1 (not 4.8%) AND still passes Risk Engine!"""
        from quant_brain import build_unified_trade_plan
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        plan = build_unified_trade_plan(500.0, atr_pct=2.0, segment="EQ", symbol="SBIN")
        self.assertLessEqual(plan["tp1_pct"], 2.5, f"Target1 too far for intraday: {plan}")
        self.assertGreaterEqual(plan["tp1_pct"], 1.8)
        rr_flex = qb.evaluate_risk_sizing(10000, 10000, plan["entry"], plan["sl"], plan["target"], segment="EQ", paper_mode=True)
        self.assertTrue(rr_flex.approved, f"Expected Flex EQ approval, got {rr_flex}")
        rr_strict = qb.evaluate_risk_sizing(10000, 10000, plan["entry"], plan["sl"], plan["target"], segment="EQ", paper_mode=False)
        self.assertTrue(rr_strict.approved, f"Expected Strict EQ approval, got {rr_strict}")

    def test_auto_square_off_closes_intraday_and_preserves_live_cnc(self):
        """V26 NEW: At 15:12 IST weekday, Auto Square-Off closes Paper & Live Intraday, preserves Live CNC!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions = {
            "SBIN": {"symbol": "SBIN", "strike": "SBIN EQ", "mode": "PAPER", "product": "INTRADAY", "segment": "EQ", "entry": 800.0, "current_price": 808.0, "sl": 792.0, "target": 818.0, "qty": 5, "pnl": 40.0, "pnl_pct": 1.0, "score": 60.0, "tick_size": 0.05},
            "ITC": {"symbol": "ITC", "strike": "ITC EQ", "mode": "LIVE", "product": "CNC", "segment": "EQ", "entry": 450.0, "current_price": 455.0, "sl": 440.0, "target": 470.0, "qty": 10, "pnl": 50.0, "pnl_pct": 1.1, "score": 65.0, "tick_size": 0.05},
        }
        # Before 15:10 IST -> should NOT trigger
        dt_early = datetime.datetime(2026, 12, 28, 14, 55, tzinfo=IST)
        self.assertTrue(qb.is_past_entry_cutoff(dt_early))
        self.assertFalse(qb.should_square_off_now(dt_early))

        # At 15:12 IST -> triggers square-off!
        dt_eod = datetime.datetime(2026, 12, 28, 15, 12, tzinfo=IST)
        sq = qb.auto_square_off_intraday(total_capital=10000, now_dt=dt_eod)
        self.assertTrue(sq["triggered"])
        self.assertEqual(sq["closed_symbols"], ["SBIN"])
        self.assertEqual(sq["skipped_cnc"], ["ITC"])
        self.assertNotIn("SBIN", qb.active_positions)
        self.assertIn("ITC", qb.active_positions)

    def test_mover_radar_rvol_x_atr_watchlist_sort(self):
        """V26 NEW: RVOL x ATR Mover Radar sorts highest volatility-volume movers first."""
        from ranking_engine import query_ranked_table
        rows = [
            StockSignal(symbol="SLOW", score=70, volume_ratio=1.0, atr_pct=1.2),
            StockSignal(symbol="MOVER", score=55, volume_ratio=2.8, atr_pct=3.5),
            StockSignal(symbol="MID", score=60, volume_ratio=1.5, atr_pct=2.0),
        ]
        res = query_ranked_table(rows, sort_by="mover_radar")
        self.assertEqual(res["items"][0]["symbol"], "MOVER")
        self.assertAlmostEqual(res["items"][0]["mover_radar"], 9.8, places=2)




class TestV27AutoTpSlPaperPurgeAndSmartSRCalc(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v27_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_paper_opt_est_auto_triggers_tp_and_sl(self):
        """V27 FIX: Paper mode MUST auto-close BOSCHLTD at TP & ADANIGREEN at SL even when quote_status is ESTIMATED!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions = {
            "BOSCHLTD": {
                "trade_id": "T-BOSCH", "symbol": "BOSCHLTD", "strike": "BOSCHLTD 2900 PE",
                "mode": "PAPER", "segment": "FO", "entry": 72.5, "current_price": 72.5,
                "underlying_entry_ltp": 2900.0, "delta": 0.50,
                "sl": 59.45, "target": 103.85, "qty": 100, "tick_size": 0.05, "score": 85.0,
            },
            "ADANIGREEN": {
                "trade_id": "T-ADANI", "symbol": "ADANIGREEN", "strike": "ADANIGREEN 1050 PE",
                "mode": "PAPER", "segment": "FO", "entry": 26.1, "current_price": 26.1,
                "underlying_entry_ltp": 1050.0, "delta": 0.50,
                "sl": 22.9, "target": 33.6, "qty": 100, "tick_size": 0.05, "score": 60.0,
            },
        }
        orig_spot = qb_mod.fetch_live_spot_quote
        # BOSCHLTD spot crashes -100 pts -> PE gains +50 (72.5 + 50 = 122.5 >= 103.85 TP_HIT!)
        # ADANIGREEN spot rallies +20 pts -> PE drops -10 (26.1 - 10 = 16.1 <= 22.9 SL_HIT!)
        qb_mod.fetch_live_spot_quote = lambda s: (
            {"ltp": 2800.0, "prev_close": 2900.0, "change_pct": -3.45} if s == "BOSCHLTD"
            else {"ltp": 1070.0, "prev_close": 1050.0, "change_pct": 1.90}
        )
        try:
            qb.refresh_active_positions_live(total_capital=100000)
            self.assertNotIn("BOSCHLTD", qb.active_positions, "BOSCHLTD must auto-sell on TP_HIT!")
            self.assertNotIn("ADANIGREEN", qb.active_positions, "ADANIGREEN must auto-sell on SL_HIT!")
            statuses = {r["symbol"]: (r["status"], r["closed_by"]) for r in qb.trade_history}
            self.assertEqual(statuses["BOSCHLTD"], ("TP_HIT", "AUTO_TP"))
            self.assertEqual(statuses["ADANIGREEN"], ("SL_HIT", "AUTO_SL"))
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot

    def test_smart_calc_deep_profit_buy_4_running_8_locks_trailing_sl_and_targets_above_8(self):
        """V27 FIX: Bought at Rs 4, currently trading at Rs 8.20 -> Trailing SL MUST be > Rs 4 & < Rs 8.20, Targets > Rs 8.20!"""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        # Seed realistic underlying candles around Rs 200 with clear S/R
        bars = [{"t": 1700000000 + i * 86400, "o": 195 + (i % 6), "h": 205 + (i % 7), "l": 188 + (i % 5), "c": 200.0, "v": 200000} for i in range(25)]
        qb.candle_ai.save_stock_bundle("SWIGGY", {"symbol": "SWIGGY", "tfs": {"1d": [[b["t"], b["o"], b["h"], b["l"], b["c"], b["v"]] for b in bars]}}, sync_github=False)
        qb.stock_map["SWIGGY"] = StockSignal(symbol="SWIGGY", ltp=200.0, atr_pct=2.5)

        res = qb.calculate_manual_sl_tp("SWIGGY 220 CE", buy_price=4.0, segment="FO", current_ltp=8.20)
        self.assertEqual(res["position_status"], "IN_PROFIT_TRAIL")
        self.assertGreater(res["sl"], 4.0, f"Trailing SL must protect profit above Buy Rs 4, got {res}")
        self.assertLess(res["sl"], 8.20, f"Trailing SL must be below current LTP Rs 8.20, got {res}")
        self.assertGreater(res["target"], 8.20, f"Target 1 must be strictly above current LTP Rs 8.20 (NOT Rs 5.35!), got {res}")
        self.assertGreater(res["target2"], res["target"])

    def test_smart_calc_eq_traces_nearest_support_and_resistance(self):
        """V27 NEW: Equity calculator traces real nearest Support & Resistance from chart candles."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        # Build clear swing low at 485 and swing high at 525, live LTP at 500
        bars = []
        pattern = [500, 495, 485, 492, 505, 515, 525, 512, 502, 496, 490, 498, 508, 518, 510, 500]
        for i, c in enumerate(pattern):
            bars.append([1700000000 + i * 86400, c - 1, c + 4, c - 4, c, 300000])
        qb.candle_ai.save_stock_bundle("SBIN", {"symbol": "SBIN", "tfs": {"1d": bars}}, sync_github=False)
        qb.stock_map["SBIN"] = StockSignal(symbol="SBIN", ltp=500.0, atr_pct=2.0)

        res = qb.calculate_manual_sl_tp("SBIN", buy_price=498.0, segment="EQ", current_ltp=500.0)
        self.assertTrue(len(res["supports"]) >= 1)
        self.assertTrue(len(res["resistances"]) >= 1)
        self.assertLess(res["sl"], 500.0)
        self.assertGreater(res["target"], 500.0)

    def test_purge_closed_market_and_delete_single_trade_row(self):
        """V27 NEW: Purges Saturday 23:34 IST test orders + paired Monday EOD close rows while keeping real market-hour trades!"""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        # Write 3 rows: Sat night open, Mon close of Sat trade_id, and a genuine Monday 10:15 AM trade
        qb._rewrite_signals_csv([
            {"trade_id": "20261226-233415-BOSCHLTD", "date_ist": "2026-12-26", "time_ist": "23:34:15 IST", "symbol": "BOSCHLTD", "strike": "BOSCHLTD 2900 PE", "status": "PAPER_EXECUTED", "mode": "PAPER"},
            {"trade_id": "20261226-233415-BOSCHLTD", "date_ist": "2026-12-28", "time_ist": "15:10:15 IST", "symbol": "BOSCHLTD", "strike": "BOSCHLTD 2900 PE", "status": "CLOSED", "mode": "PAPER"},
            {"trade_id": "20261228-101500-SBIN", "date_ist": "2026-12-28", "time_ist": "10:15:00 IST", "symbol": "SBIN", "strike": "SBIN EQ", "status": "TP_HIT", "mode": "PAPER"},
        ], "test")
        # Safe default: deletes ONLY the Sat 23:34 closed-market row and PRESERVES weekday market-hour rows!
        res = qb.purge_closed_market_trades()
        self.assertEqual(res["deleted"], 1)
        self.assertEqual(res["remaining"], 2)
        # With include_linked_market_closes=True -> removes paired Monday close too!
        qb.undo_last_trade_history_change()
        res2 = qb.purge_closed_market_trades(include_linked_market_closes=True)
        self.assertEqual(res2["deleted"], 2)
        self.assertEqual(res2["remaining"], 1)
        self.assertEqual(qb.trade_history[0]["symbol"], "SBIN")

        # Now delete remaining SBIN row individually
        d_res = qb.delete_trade_history_entry(trade_id="20261228-101500-SBIN", time_ist="10:15:00 IST", symbol="SBIN")
        self.assertTrue(d_res["ok"])
        self.assertEqual(len(qb.trade_history), 0)

    def test_clear_paper_preserves_live_history(self):
        """V27 NEW: Clear Paper History deletes PAPER rows only and preserves LIVE rows."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb._rewrite_signals_csv([
            {"trade_id": "P1", "date_ist": "2026-12-28", "time_ist": "10:15:00 IST", "symbol": "VOLTAS", "strike": "VOLTAS EQ", "status": "CLOSED", "mode": "PAPER"},
            {"trade_id": "L1", "date_ist": "2026-12-28", "time_ist": "11:00:00 IST", "symbol": "RELIANCE", "strike": "RELIANCE EQ", "status": "TP_HIT", "mode": "LIVE"},
        ], "test")
        res = qb.clear_paper_trade_history()
        self.assertEqual(res["deleted"], 1)
        self.assertEqual(res["remaining"], 1)
        self.assertEqual(qb.trade_history[0]["symbol"], "RELIANCE")

    def test_live_mode_still_blocks_estimated_auto_exit(self):
        """V27 SAFETY: Live mode MUST NEVER trigger auto TP/SL on ESTIMATED quotes!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions = {
            "VOLTAS": {
                "trade_id": "LIVE-1", "symbol": "VOLTAS", "strike": "VOLTAS 1150 PE",
                "mode": "LIVE", "segment": "FO", "entry": 28.0, "current_price": 28.0,
                "underlying_entry_ltp": 1150.0, "delta": 0.50,
                "sl": 24.0, "target": 35.0, "qty": 100, "tick_size": 0.05, "score": 80.0,
            }
        }
        orig_spot = qb_mod.fetch_live_spot_quote
        qb_mod.fetch_live_spot_quote = lambda s: {"ltp": 1100.0, "prev_close": 1150.0, "change_pct": -4.3}
        try:
            qb.refresh_active_positions_live(total_capital=100000)
            self.assertIn("VOLTAS", qb.active_positions, "Live mode must NOT auto-exit on ESTIMATED option quote!")
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot




class TestV28LotSizeEditorActiveEditAndSafeUndoPurge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v28_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_custom_lot_size_persists_and_overrides_broker_default(self):
        """V28 NEW: Custom lot size per stock saves to custom_lot_sizes.json and overrides default 50."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        r = qb.set_custom_lot_size("VOLTAS", 300, sync_github=False)
        self.assertTrue(r["ok"])
        self.assertEqual(qb.get_effective_lot_size("VOLTAS", "FO"), 300)
        self.assertEqual(br.get_lot_size("VOLTAS"), 300)
        # Reload in fresh instance -> persists!
        br2 = INDmoneyBroker("", data_dir=self.tmp)
        qb2 = QuantBrain(br2, data_folder=self.tmp)
        self.assertEqual(qb2.get_effective_lot_size("VOLTAS", "FO"), 300)

    def test_bulk_lot_sizes_update_and_reset(self):
        """V28 NEW: Bulk editing multiple stocks' lot sizes works and reset restores default."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        res = qb.bulk_set_lot_sizes({"SWIGGY": 1250, "BOSCHLTD": 25}, sync_github=False)
        self.assertEqual(res["updated"], 2)
        self.assertEqual(qb.get_effective_lot_size("SWIGGY", "FO"), 1250)
        self.assertEqual(qb.get_effective_lot_size("BOSCHLTD", "FO"), 25)
        qb.reset_custom_lot_size("SWIGGY", sync_github=False)
        self.assertEqual(qb.get_effective_lot_size("SWIGGY", "FO"), 50)
        self.assertEqual(qb.get_effective_lot_size("BOSCHLTD", "FO"), 25)

    def test_open_trade_honors_custom_lots_and_lot_size(self):
        """V28 NEW: User buying with custom_lots=2 & custom_lot_size=300 buys exact 600 qty!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp, trade_segment="FO")
        orig_spot = qb_mod.fetch_live_spot_quote
        orig_nse = qb_mod.try_fetch_nse_option_ltp
        qb_mod.fetch_live_spot_quote = lambda s: {"ltp": 1125.0, "prev_close": 1100.0, "change_pct": 2.27}
        qb_mod.try_fetch_nse_option_ltp = lambda *a: 25.0
        try:
            sig = StockSignal(symbol="VOLTAS", ltp=1125.0, segment="FO", option_side="CE", direction_call="CE", score=70.0)
            pos, msg = qb.open_trade(sig, capital=100000, paper_mode=True, custom_lots=2, custom_lot_size=300)
            self.assertIsNotNone(pos, msg)
            self.assertEqual(pos["lot_size"], 300)
            self.assertEqual(pos["lots"], 2)
            self.assertEqual(pos["qty"], 600)
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot
            qb_mod.try_fetch_nse_option_ltp = orig_nse

    def test_edit_active_paper_position_lots_and_sl_tp(self):
        """V28 NEW: Editing active paper position updates lot_size, lots, qty, invested_amount, PnL & CSV!"""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions["ADANIGREEN"] = {
            "trade_id": "20261228-094025-ADANIGREEN", "symbol": "ADANIGREEN", "strike": "ADANIGREEN 1050 PE",
            "mode": "PAPER", "segment": "FO", "entry": 26.0, "current_price": 30.0,
            "sl": 22.0, "target": 34.0, "qty": 282300, "lot_size": 50, "lots": 5646, "tick_size": 0.05, "score": 60.0,
        }
        pos, msg = qb.edit_active_position("ADANIGREEN", lot_size=600, lots=1, sl=23.0, target=36.0)
        self.assertIsNotNone(pos, msg)
        self.assertEqual(pos["lot_size"], 600)
        self.assertEqual(pos["lots"], 1)
        self.assertEqual(pos["qty"], 600)
        self.assertEqual(pos["invested_amount"], 15600.0)
        self.assertEqual(pos["pnl"], 2400.0)
        self.assertEqual(pos["sl"], 23.0)
        self.assertEqual(pos["target"], 36.0)

    def test_edit_recorded_paper_history_row_recalculates_pnl(self):
        """V28 NEW: Editing qty/lots on a recorded Paper Trade Book row recalculates Amt, Gross P&L & Net P&L."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb._rewrite_signals_csv([
            {
                "trade_id": "T-1", "date_ist": "2026-12-28", "time_ist": "15:10:00 IST",
                "symbol": "VOLTAS", "segment": "FO", "strike": "VOLTAS 1150 PE",
                "entry": "28.0", "current_price": "32.0", "qty": "26200", "status": "CLOSED", "mode": "PAPER",
            }
        ], "seed", backup_first=False)
        res = qb.edit_trade_history_entry(trade_id="T-1", time_ist="15:10:00 IST", symbol="VOLTAS", lots=1, lot_size=300)
        self.assertTrue(res["ok"], res)
        self.assertEqual(qb.trade_history[0]["qty"], "300")
        self.assertEqual(float(qb.trade_history[0]["pnl"]), 1200.0)

    def test_safe_purge_keeps_today_market_hour_rows_and_undo_restores(self):
        """V28 FIX: Purge removes ONLY Saturday/off-hour rows (preserves Monday market-hour rows) + Undo restores deleted!"""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb._rewrite_signals_csv([
            {"trade_id": "20261226-233415-INDIGO", "date_ist": "2026-12-26", "time_ist": "23:34:15 IST", "symbol": "INDIGO", "strike": "INDIGO 5300 PE", "status": "PAPER_EXECUTED", "mode": "PAPER"},
            {"trade_id": "20261226-233415-INDIGO", "date_ist": "2026-12-28", "time_ist": "15:10:33 IST", "symbol": "INDIGO", "strike": "INDIGO 5300 PE", "status": "CLOSED", "mode": "PAPER"},
            {"trade_id": "20261228-094025-ADANIGREEN", "date_ist": "2026-12-28", "time_ist": "09:40:25 IST", "symbol": "ADANIGREEN", "strike": "ADANIGREEN 1050 PE", "status": "PAPER_EXECUTED", "mode": "PAPER"},
        ], "seed", backup_first=False)
        res = qb.purge_closed_market_trades()
        self.assertEqual(res["deleted"], 1)  # Only Saturday 23:34 row deleted!
        self.assertEqual(res["remaining"], 2)  # Both Monday 2026-12-28 rows preserved!
        # Undo restores the Saturday row back to 3 rows!
        u = qb.undo_last_trade_history_change()
        self.assertTrue(u["ok"])
        self.assertEqual(len(qb.trade_history), 3)

    def test_live_position_qty_cannot_be_fabricated_locally(self):
        """V28 SAFETY: edit_active_position blocks local qty override on LIVE real-money positions."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions["SBIN"] = {"symbol": "SBIN", "strike": "SBIN EQ", "mode": "LIVE", "segment": "EQ", "entry": 800.0, "sl": 790.0, "target": 825.0, "qty": 5}
        pos, err = qb.edit_active_position("SBIN", qty=50)
        self.assertIsNone(pos)
        self.assertIn("LIVE", err)




class TestV29RealIndstocksFOPricesAndLotSizes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v29_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_boschltd_real_lot_size_500_via_contracts_search(self):
        """V29 FIX: When fno_meta CSV is empty, get_broker_lot_size fetches real BOSCHLTD lot_size=500 via /market/instruments/search!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.search_fno_contracts = lambda underlying, **kw: [
            {"security_id": "77889", "trading_symbol": "BOSCHLTD-Dec2026-2850-CE", "expiry": "2026-12-29", "strike_price": 2850, "option_type": "CE", "lot_size": 500}
        ]
        ls = br.get_broker_lot_size("BOSCHLTD", default=0, fetch_live=True)
        self.assertEqual(ls, 500)

    def test_route2_contracts_plus_quotes_builds_real_option_chain_17_45(self):
        """V29 FIX: Even if /market/option-chain fails, Route 2 (contracts/search + quotes/full) gets real BOSCHLTD 2850 CE @ Rs 17.45 & lot 500!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.search_fno_contracts = lambda underlying, **kw: [
            {"security_id": "77889", "trading_symbol": "BOSCHLTD-Dec2026-2850-CE", "expiry": "2026-12-29", "strike_price": 2850, "option_type": "CE", "lot_size": 500},
            {"security_id": "77890", "trading_symbol": "BOSCHLTD-Dec2026-2850-PE", "expiry": "2026-12-29", "strike_price": 2850, "option_type": "PE", "lot_size": 500},
        ]
        br.get_quotes_full = lambda codes: {
            "NFO_77889": {"live_price": 17.45, "prev_close": 3.15, "open_interest": 45000, "volume": 12000},
            "NFO_77890": {"live_price": 14.20, "prev_close": 22.10, "open_interest": 52000, "volume": 9500},
        }
        chain = br._build_chain_from_contracts_and_quotes("BOSCHLTD", expiry="2026-12-29", spot_ltp=2855.0)
        self.assertIsNotNone(chain)
        self.assertEqual(chain["lot_size"], 500)
        self.assertEqual(chain["source"], "INDSTOCKS_CONTRACTS_QUOTES")
        self.assertEqual(chain["strikes"]["2850"]["ce"]["last_price"], 17.45)

        # Full analyze_option_chain returns real Rs 17.45 & real lot_size 500!
        br.get_option_chain = lambda *a, **kw: chain
        summary = br.analyze_option_chain("BOSCHLTD", spot_ltp=2855.0)
        self.assertEqual(summary["lot_size"], 500)
        self.assertEqual(summary["best_ce"]["last_price"], 17.45)
        self.assertEqual(summary["best_ce"]["lot_size"], 500)
        self.assertEqual(summary["best_ce"]["scrip_code"], "NFO_77889")

    def test_fo_open_trade_blocks_fake_opt_est_and_fake_50_lot_even_in_paper_mode(self):
        """V29 CRITICAL FIX: Paper F&O mode MUST NOT buy fake 50 x Rs 71.15 OPT EST when real option chain is unavailable!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.pick_best_option_contract = lambda *a, **kw: None
        br.get_broker_lot_size = lambda *a, **kw: 0
        qb = QuantBrain(br, data_folder=self.tmp, trade_segment="FO")
        orig_spot = qb_mod.fetch_live_spot_quote
        orig_nse = qb_mod.try_fetch_nse_option_ltp
        qb_mod.fetch_live_spot_quote = lambda s: {"ltp": 2846.0, "prev_close": 2800.0, "change_pct": 1.64}
        qb_mod.try_fetch_nse_option_ltp = lambda *a: None
        try:
            sig = StockSignal(symbol="BOSCHLTD", ltp=2846.0, segment="FO", option_side="CE", direction_call="CE", score=80.0)
            pos, err = qb.open_trade(sig, capital=25000, paper_mode=True)
            self.assertIsNone(pos, "Must NEVER open fake OPT EST 50x71.15 paper F&O trade!")
            self.assertIn("OPT EST", err)
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot
            qb_mod.try_fetch_nse_option_ltp = orig_nse

    def test_fo_open_trade_buys_exact_real_boschltd_500_qty_at_17_45(self):
        """V29 NEW: With real INDstocks contract, BOSCHLTD buys 1 lot = 500 qty @ Rs 17.45 (Amt Rs 8,725), NOT 50 x 71.15!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.pick_best_option_contract = lambda sym, side="CE", **kw: {
            "security_id": "77889", "scrip_code": "NFO_77889", "trading_symbol": "BOSCHLTD-Dec2026-2850-CE",
            "expiry": "2027-01-28", "last_price": 17.45, "delta": 0.48, "oi": 45000, "oi_change": 5000,
            "lot_size": 500, "source": "INDSTOCKS_OPTION_CHAIN",
        }
        qb = QuantBrain(br, data_folder=self.tmp, trade_segment="FO")
        qb.paper_risk_pct = 10.0
        orig_spot = qb_mod.fetch_live_spot_quote
        qb_mod.fetch_live_spot_quote = lambda s: {"ltp": 2855.0, "prev_close": 2800.0, "change_pct": 1.96}
        try:
            sig = StockSignal(symbol="BOSCHLTD", ltp=2855.0, segment="FO", option_side="CE", direction_call="CE", score=85.0)
            pos, msg = qb.open_trade(sig, capital=25000, paper_mode=True)
            self.assertIsNotNone(pos, msg)
            self.assertEqual(pos["lot_size"], 500)
            self.assertEqual(pos["lots"], 1)
            self.assertEqual(pos["qty"], 500)
            self.assertEqual(pos["entry"], 17.45)
            self.assertEqual(pos["invested_amount"], 8725.0)
            self.assertEqual(pos["scrip_code"], "NFO_77889")
            self.assertEqual(pos["quote_status"], "LIVE_VERIFIED")
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot

    def test_fo_pipeline_blocks_unverified_opt_est_and_zero_lot(self):
        """V29 FIX: 4-Stage Pipeline in F&O mode blocks OPT EST instead of marking BUY_READY!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp, trade_segment="FO")
        qb.get_option_chain_for_symbol = lambda *a, **kw: {"ok": False}
        orig_news = qb_mod.fetch_stock_news
        qb_mod.fetch_stock_news = lambda *a, **kw: []
        try:
            sig = StockSignal(
                symbol="TVSMOTOR", ltp=4300.0, change_pct=2.5, rsi_14=64.0, volume_ratio=1.8,
                score=78.0, direction_call="CE", option_side="CE", segment="FO",
                quote_status="ESTIMATED", entry=107.5, sl=92.0, target=142.0,
            )
            rep = qb.evaluate_4stage_pipeline(sig, capital=25000, paper_mode=True)
            self.assertEqual(rep["decision"], "SKIP")
            self.assertIn("NO_REAL_OPT_CHAIN", rep["stage4_risk"])
        finally:
            qb_mod.fetch_stock_news = orig_news

    def test_option_chain_reads_official_previous_close_price(self):
        """V29 FIX: analyze_option_chain reads official INDstocks `previous_close_price` when `last_price` is 0."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.fno_meta["BOSCHLTD"] = {"lot_size": 500, "freeze_qty": 10000, "tick_size": 0.05}
        br.get_option_chain = lambda *a, **kw: {
            "expiry": "2026-12-29", "underlying_ltp": 2850.0, "source": "INDSTOCKS_OPTION_CHAIN",
            "strikes": {
                "2850": {
                    "ce": {"security_id": "77889", "trading_symbol": "BOSCHLTD-Dec2026-2850-CE", "last_price": 0, "previous_close_price": 17.45, "oi": 10000, "previous_oi": 9000, "volume": 100, "iv": 25.0, "greeks": {"delta": 0.49}},
                    "pe": {"security_id": "77890", "trading_symbol": "BOSCHLTD-Dec2026-2850-PE", "last_price": 0, "previous_close_price": 15.10, "oi": 12000, "previous_oi": 11000, "volume": 100, "iv": 25.0, "greeks": {"delta": -0.51}},
                }
            },
        }
        res = br.analyze_option_chain("BOSCHLTD", spot_ltp=2850.0)
        self.assertIsNotNone(res)
        self.assertEqual(res["best_ce"]["last_price"], 17.45)
        self.assertEqual(res["best_ce"]["lot_size"], 500)




class TestV30LiveCandleCalibrationAndDataHygiene(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v30_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sanitize_drops_1530_flat_zero_vol_closing_tick(self):
        """V30 FIX: Yahoo's 15:30 IST post-close flat tick (O=H=L=C=10385, V=0) MUST be dropped on intraday TFs!"""
        from candle_ai import sanitize_candles
        t1 = int(datetime.datetime(2026, 12, 24, 15, 20, tzinfo=IST).timestamp())
        t2 = int(datetime.datetime(2026, 12, 24, 15, 25, tzinfo=IST).timestamp())
        t_bad = int(datetime.datetime(2026, 12, 24, 15, 30, tzinfo=IST).timestamp())
        cleaned = sanitize_candles([
            {"t": t1, "o": 10386, "h": 10399, "l": 10386, "c": 10394, "v": 1200},
            {"t": t2, "o": 10395, "h": 10396, "l": 10372, "c": 10385, "v": 1500},
            {"t": t_bad, "o": 10385, "h": 10385, "l": 10385, "c": 10385, "v": 0},
        ], symbol="BAJAJ-AUTO", tf="5m")
        self.assertEqual(len(cleaned), 2)
        self.assertEqual(cleaned[-1]["t"], t2)

    def test_live_market_locks_actual_open_and_recalibrates_on_gap(self):
        """V30 NEW: When market is OPEN & actual open gaps away from prev close, AI locks Actual Open & re-calibrates Close/High/Low!"""
        from candle_ai import CandleAIEngine
        from persistent_store import PersistentStore
        store = PersistentStore(Path(self.tmp))
        eng = CandleAIEngine(store)
        now_open = datetime.datetime(2026, 12, 29, 11, 50, tzinfo=IST)
        bars = []
        base_dt = datetime.datetime(2026, 12, 29, 9, 40, tzinfo=IST)
        p = 10350.0
        for i in range(25):
            dt_i = base_dt + datetime.timedelta(minutes=5 * i)
            o = p
            c = p + (3.0 if i % 2 == 0 else -1.5)
            bars.append({"t": int(dt_i.timestamp()), "o": o, "h": max(o, c) + 6.0, "l": min(o, c) - 5.0, "c": c, "v": 5000 + i * 100})
            p = c
        bars[-1]["c"] = 10385.0
        bars[-1]["h"] = max(bars[-1]["h"], 10396.0)
        bars[-1]["l"] = min(bars[-1]["l"], 10372.0)
        live_ts = int(datetime.datetime(2026, 12, 29, 11, 48, tzinfo=IST).timestamp())
        bars.append({"t": live_ts, "o": 10440.0, "h": 10465.0, "l": 10432.0, "c": 10458.0, "v": 2800})

        pred = eng.predict_next_candle("BAJAJ-AUTO", tf="5m", bars=bars, now_dt=now_open)
        self.assertTrue(pred["ok"])
        self.assertTrue(pred["live_anchored"])
        lc = pred["live_calibration"]
        self.assertTrue(lc["open_was_adjusted"])
        self.assertEqual(pred["predicted_candle"]["open"], 10440.0)
        self.assertEqual(lc["orig_predicted_open"], 10385.0)
        self.assertGreaterEqual(pred["predicted_candle"]["high"], 10465.0)
        self.assertLessEqual(pred["predicted_candle"]["low"], 10432.0)
        self.assertGreater(pred["current_meta"]["vol_ratio"], 0.0)
        self.assertGreater(pred["up_prob"], 55.0)

    def test_stale_5m_cache_not_tricked_by_fresh_1d_save(self):
        """V30 CRITICAL FIX: Touching BAJAJ-AUTO.json for 1d MUST NOT prevent stale Dec 24 5m candles from refreshing!"""
        from candle_ai import CandleAIEngine, pack_bars
        from persistent_store import PersistentStore
        store = PersistentStore(Path(self.tmp))
        eng = CandleAIEngine(store)
        old_bars = []
        base_dt = datetime.datetime(2026, 12, 24, 14, 0, tzinfo=IST)
        for i in range(18):
            dt_i = base_dt + datetime.timedelta(minutes=5 * i)
            old_bars.append({"t": int(dt_i.timestamp()), "o": 10380, "h": 10395, "l": 10375, "c": 10385, "v": 1000})
        eng.save_stock_bundle("BAJAJ-AUTO", {
            "symbol": "BAJAJ-AUTO",
            "source": "YAHOO NSE",
            "tfs": {"5m": pack_bars(old_bars)},
            "tf_synced_at": {"5m": int(base_dt.timestamp()), "1d": int(datetime.datetime.now(IST).timestamp())},
        }, sync_github=False)

        called = {"n": 0}
        new_ts = int(datetime.datetime(2026, 12, 29, 11, 45, tzinfo=IST).timestamp())
        def fake_ind(syms, tf="5m", stage="1y", start_ts_override=0):
            called["n"] += 1
            return {"BAJAJ-AUTO": [{"t": new_ts, "o": 10440, "h": 10455, "l": 10435, "c": 10450, "v": 3000}]}
        eng._fetch_indstocks_batch_paged = fake_ind

        bars_out, src = eng.fetch_historical_candles("BAJAJ-AUTO", tf="5m", stage="1y", use_cache_if_fresh_sec=600)
        self.assertEqual(called["n"], 1, "5m MUST refresh instead of trusting shared file mtime!")
        self.assertEqual(bars_out[-1]["t"], new_ts)

    def test_anomaly_lessons_strip_markdown_and_clean_text(self):
        """V30 FIX: Legacy anomalies with raw '**Lesson for traders:**' markdown are cleaned cleanly."""
        from candle_ai import CandleAIEngine
        from persistent_store import PersistentStore
        store = PersistentStore(Path(self.tmp))
        eng = CandleAIEngine(store)
        eng.anomaly_lessons["BAJAJ-AUTO"] = [{
            "date": "2026-04-30", "change_pct": 4.72, "prev_day_pct": 0.51, "close": 9994.0,
            "reason_hi": "बजाज ऑटो में तेज़ी रही। **Lesson for traders:** मजबूत फंडामेंटल।",
        }]
        cleaned = eng._clean_anomalies_hindi("BAJAJ-AUTO")
        self.assertNotIn("**", cleaned[0]["reason_hi"])
        self.assertIn("बजाज ऑटो", cleaned[0]["reason_hi"])




class TestV31OrderFlowOiAndVolumeChange(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v31_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_order_flow_reads_live_indstocks_depth_volume_and_oi_change(self):
        """V31 NEW: get_stock_order_flow returns real INDstocks Bid/Ask depth, Buy/Sell %, Volume vs Avg % & OI Change %!"""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.equity_map["BAJAJ-AUTO"] = {"security_id": "16669", "scrip_code": "NSE_16669", "tick_size": 0.05}
        br.get_quotes_full = lambda codes: {
            "NSE_16669": {
                "live_price": 10450.0, "prev_close": 10300.0, "day_change_percentage": 1.46, "volume": 450000,
                "total_buy_qty": 82000, "total_sell_qty": 38000,
                "depth": {
                    "buy": [{"price": 10449.5, "quantity": 500, "orders": 4}],
                    "sell": [{"price": 10450.5, "quantity": 300, "orders": 2}],
                },
            }
        }
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.stock_map["BAJAJ-AUTO"] = StockSignal(symbol="BAJAJ-AUTO", ltp=10450.0, prev_close=10300.0, change_pct=1.46, volume=450000, avg_volume=300000, volume_ratio=1.5)
        qb.oi_cache["BAJAJ-AUTO"] = {
            "ok": True, "updated_ts": 9999999999, "pcr": 1.25, "support_strike": "10300", "resistance_strike": "10600",
            "total_ce_oi": 100000, "total_ce_oi_chg": 10000, "total_pe_oi": 125000, "total_pe_oi_chg": 25000,
        }
        res = qb.get_stock_order_flow("BAJAJ-AUTO")
        self.assertTrue(res["ok"])
        self.assertEqual(res["order_flow"]["source"], "LIVE INDSTOCKS DEPTH")
        self.assertEqual(res["order_flow"]["buy_qty"], 82000)
        self.assertEqual(res["order_flow"]["sell_qty"], 38000)
        self.assertGreater(res["order_flow"]["buy_pct"], 65.0)
        self.assertEqual(len(res["order_flow"]["bids"]), 1)
        self.assertEqual(res["volume"]["today"], 450000)
        self.assertEqual(res["volume"]["vs_avg_pct"], 50.0)
        self.assertTrue(res["oi"]["available"])
        self.assertEqual(res["oi"]["total_oi"], 225000)
        self.assertEqual(res["oi"]["total_oi_chg"], 35000)
        self.assertGreater(res["oi"]["oi_chg_pct"], 15.0)




class TestV32SecurityHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v32_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_password_vault_path_in_same_folder_as_token_and_pbkdf2_verify(self):
        """V32 SEC: App password saves in same vault/ folder as token.enc, hashed with PBKDF2 (never plaintext!)."""
        from token_vault import get_vault_password_path, save_app_password_to_vault, load_app_password_from_vault, verify_app_password
        self.assertEqual(get_vault_password_path("vault/token.enc"), "vault/app_password.json")
        rec = save_app_password_to_vault("MySecret@2026", "", "vault/token.enc", "", local_dir=self.tmp)
        self.assertNotIn("MySecret@2026", str(rec))
        loaded = load_app_password_from_vault("", "vault/token.enc", "", local_dir=self.tmp)
        self.assertTrue(verify_app_password("MySecret@2026", loaded))
        self.assertFalse(verify_app_password("WrongPass", loaded))

    def test_signed_session_cookie_verifies_and_rejects_tampering(self):
        """V32 SEC: HMAC-SHA256 session cookie verifies validly and rejects tampered values."""
        from token_vault import create_session_cookie, verify_session_cookie
        c = create_session_cookie("master-secret-key", ttl_seconds=3600)
        self.assertTrue(verify_session_cookie(c, "master-secret-key"))
        self.assertFalse(verify_session_cookie(c + "x", "master-secret-key"))
        self.assertFalse(verify_session_cookie(c, "other-key"))

    def test_symbol_path_traversal_blocked(self):
        """V32 SEC: Symbols with ../ or script tags are rejected strictly."""
        from candle_ai import CandleAIEngine
        self.assertEqual(CandleAIEngine.sanitize_symbol("BAJAJ-AUTO"), "BAJAJ-AUTO")
        self.assertEqual(CandleAIEngine.sanitize_symbol("M&M"), "M&M")
        for bad in ("../etc/passwd", "TCS/../../x", "<script>alert(1)</script>", "RELIANCE;rm"):
            with self.assertRaises(ValueError):
                CandleAIEngine.sanitize_symbol(bad)




class TestV33ProSafetySuite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v33_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_fno_ban_list_blocks_banned_stock_entry(self):
        """V33 NEW: Banned F&O stock is strictly blocked in both 4-Stage Pipeline and open_trade."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp, trade_segment="FO")
        qb.fno_ban_list = {"RBLBANK", "SAIL"}
        sig = StockSignal(symbol="RBLBANK", ltp=200.0, segment="FO", direction_call="CE", option_side="CE", score=85.0)
        rep = qb.evaluate_4stage_pipeline(sig, capital=25000, paper_mode=True)
        self.assertEqual(rep["decision"], "SKIP")
        self.assertIn("BAN", rep["stage4_risk"])
        pos, err = qb.open_trade(sig, capital=25000, paper_mode=True)
        self.assertIsNone(pos)
        self.assertIn("Ban", err)

    def test_bid_ask_spread_filter_blocks_illiquid_option(self):
        """V33 NEW: Option with >1.5% bid-ask spread is rejected by check_bid_ask_spread."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_quotes_full = lambda codes: {
            "NFO_999": {"depth": {"buy": [{"price": 95.0, "quantity": 50}], "sell": [{"price": 100.0, "quantity": 50}]}}
        }
        chk = br.check_bid_ask_spread("NFO_999", max_spread_pct=1.5)
        self.assertFalse(chk["ok"])
        self.assertEqual(chk["spread_pct"], 5.0)

    def test_physical_settlement_blocks_dte_1_option(self):
        """V33 NEW: Expiry-week DTE <= 1 stock option is blocked to avoid physical delivery penalty."""
        blocked, dte = QuantBrain.is_physical_settlement_restricted("2026-12-31", now_date=datetime.date(2026, 12, 30))
        self.assertTrue(blocked)
        self.assertEqual(dte, 1)
        ok_blocked, dte2 = QuantBrain.is_physical_settlement_restricted("2027-01-28", now_date=datetime.date(2026, 12, 30))
        self.assertFalse(ok_blocked)
        self.assertGreater(dte2, 20)

    def test_hard_daily_kill_switch_closes_all_and_locks_day(self):
        """V33 NEW: When net daily loss hits limit, Kill-Switch closes all positions and locks new trades."""
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.paper_daily_loss_pct = 10.0  # Rs 1,000 limit on Rs 10,000 capital
        qb.active_positions["SBIN"] = {
            "trade_id": "T-KS", "symbol": "SBIN", "strike": "SBIN EQ", "mode": "PAPER", "segment": "EQ",
            "entry": 800.0, "current_price": 740.0, "sl": 730.0, "target": 850.0, "qty": 20,
            "pnl": -1200.0, "pnl_pct": -7.5, "score": 60.0, "tick_size": 0.05,
        }
        res = qb.check_and_trigger_kill_switch(total_capital=10000, paper_mode=True)
        self.assertTrue(res["triggered"])
        self.assertEqual(len(qb.active_positions), 0)
        self.assertTrue(qb.is_kill_switch_active())

    def test_auto_trail_sl_to_cost_at_1_to_1_profit(self):
        """V33 NEW: Once price reaches 1:1 profit (Entry + Risk), SL automatically trails to Entry (Cost)!"""
        import quant_brain as qb_mod
        br = INDmoneyBroker("", data_dir=self.tmp)
        qb = QuantBrain(br, data_folder=self.tmp)
        qb.active_positions["SBIN"] = {
            "trade_id": "T-TRL", "symbol": "SBIN", "strike": "SBIN EQ", "mode": "PAPER", "segment": "EQ",
            "entry": 500.0, "planned_sl": 490.0, "sl": 490.0, "target": 525.0, "current_price": 500.0,
            "qty": 10, "tick_size": 0.05, "score": 70.0,
        }
        orig_spot = qb_mod.fetch_live_spot_quote
        qb_mod.fetch_live_spot_quote = lambda s: {"ltp": 511.0, "prev_close": 500.0, "change_pct": 2.2}
        try:
            qb.refresh_active_positions_live(total_capital=25000)
            self.assertIn("SBIN", qb.active_positions)
            self.assertTrue(qb.active_positions["SBIN"]["trailed_to_cost"])
            self.assertEqual(qb.active_positions["SBIN"]["sl"], 500.0)
        finally:
            qb_mod.fetch_live_spot_quote = orig_spot

    def test_exit_live_position_uses_buffered_limit_never_raw_market(self):
        """V33 NEW: exit_live_position sends buffered LIMIT SELL (not limit_price=None MARKET order)."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.get_positions_checked = lambda segment="", product="": (
            True, [{"security_id": "2885", "symbol": "RELIANCE", "net_qty": 10, "ltp": 1300.0, "product": "INTRADAY"}], "OK"
        )
        br.get_order_book_checked = lambda: (True, [], "OK")
        captured = {}
        def fake_place(symbol, strike, qty, side="BUY", paper_mode=True, **kw):
            captured["limit_price"] = kw.get("limit_price")
            return {"status": "FILLED", "order_id": "EQ-EX1", "avg_price": 1298.0, "filled_qty": qty}
        br.place_order = fake_place
        # Post-exit check shows 0 qty
        calls = {"n": 0}
        def pos_seq(segment="", product=""):
            calls["n"] += 1
            if calls["n"] == 1:
                return True, [{"security_id": "2885", "symbol": "RELIANCE", "net_qty": 10, "ltp": 1300.0, "product": "INTRADAY"}], "OK"
            return True, [{"security_id": "2885", "symbol": "RELIANCE", "net_qty": 0, "product": "INTRADAY"}], "OK"
        br.get_positions_checked = pos_seq
        res = br.exit_live_position({"symbol": "RELIANCE", "segment": "EQ", "security_id": "2885", "qty": 10})
        self.assertTrue(res["ok"])
        self.assertIsNotNone(captured["limit_price"])
        self.assertLess(captured["limit_price"], 1300.0)




class TestV34MtfThreeClassVwapAndAutoVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qp_v34_test_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mtf_ema20_weighted_alignment_score(self):
        """V34 NEW: Weighted 1d/1h/15m/5m 20-EMA score returns +1.0 STRONG BULL on uptrend."""
        from candle_ai import CandleAIEngine, pack_bars
        from persistent_store import PersistentStore
        store = PersistentStore(Path(self.tmp))
        eng = CandleAIEngine(store)
        up_bars = [{"t": 1700000000 + i * 300, "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i, "v": 10000} for i in range(25)]
        eng.save_stock_bundle("SBIN", {"symbol": "SBIN", "tfs": {"1d": pack_bars(up_bars), "1h": pack_bars(up_bars), "15m": pack_bars(up_bars), "5m": pack_bars(up_bars)}}, sync_github=False)
        mtf = eng.compute_mtf_ema20_score("SBIN")
        self.assertEqual(mtf["score"], 1.0)
        self.assertEqual(mtf["label"], "STRONG BULL")

    def test_three_class_probs_vwap_and_auto_verify_grading(self):
        """V34 NEW: predict_next_candle outputs 3-class probs summing to 100%, VWAP dist %, and grades past predictions."""
        from candle_ai import CandleAIEngine
        from persistent_store import PersistentStore
        store = PersistentStore(Path(self.tmp))
        eng = CandleAIEngine(store)
        base_dt = datetime.datetime(2026, 12, 29, 9, 15, tzinfo=IST)
        bars = [{"t": int((base_dt + datetime.timedelta(minutes=5 * i)).timestamp()), "o": 500 + i, "h": 503 + i, "l": 499 + i, "c": 502 + i, "v": 5000} for i in range(20)]
        pred1 = eng.predict_next_candle("SBIN", tf="5m", bars=bars, now_dt=datetime.datetime(2026, 12, 29, 16, 0, tzinfo=IST))
        self.assertTrue(pred1["ok"])
        tc = pred1["three_class"]
        self.assertAlmostEqual(tc["green_pct"] + tc["red_pct"] + tc["sideways_pct"], 100.0, places=0)
        self.assertGreater(pred1["vwap_dist_pct"], 0.0)
        # Now append the next closed candle -> auto_verify grades pred1!
        next_t = bars[-1]["t"] + 300
        bars.append({"t": next_t, "o": 521.0, "h": 526.0, "l": 520.0, "c": 525.0, "v": 6000})
        pred2 = eng.predict_next_candle("SBIN", tf="5m", bars=bars, now_dt=datetime.datetime(2026, 12, 29, 16, 5, tzinfo=IST))
        self.assertEqual(pred2["auto_verify"]["verified_count"], 1)

    def test_order_flow_includes_obi_score(self):
        """V34 NEW: get_stock_order_flow returns OBI in [-1.0, +1.0]."""
        br = INDmoneyBroker("tok1234567890", data_dir=self.tmp)
        br.equity_map["SBIN"] = {"security_id": "3045", "scrip_code": "NSE_3045", "tick_size": 0.05}
        br.get_quotes_full = lambda codes: {"NSE_3045": {"live_price": 800.0, "prev_close": 790.0, "volume": 100000, "total_buy_qty": 80000, "total_sell_qty": 20000}}
        qb = QuantBrain(br, data_folder=self.tmp)
        res = qb.get_stock_order_flow("SBIN")
        self.assertAlmostEqual(res["order_flow"]["obi"], 0.60, places=2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
