#!/usr/bin/env python3
"""Automated regression & end-to-end checks for 《秋招10天》 gameplay + analytics."""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analytics"))

import server as analytics_server  # noqa: E402


def check_gameplay_html() -> None:
    html_text = (ROOT / "index.html").read_text(encoding="utf-8")

    # 1. Version metadata & dynamic version reading
    assert '<meta name="game-build" content="gameplay-rc21">' in html_text, "Missing gameplay-rc21 meta"
    assert "game_version:'gameplay-rc1'" not in html_text, "Hardcoded gameplay-rc1 still present"
    assert "document.querySelector('meta[name=\"game-build\"]')" in html_text, "Analytics not reading meta game-build"

    # 2. Zero leftover old '精力' copy
    stamina_hits = re.findall(r".{0,20}精力.{0,20}", html_text)
    assert not stamina_hits, f"Stale '精力' references found: {stamina_hits}"

    # 3. Zero legacy item.cost checks in screening or interview
    assert ".cost" not in html_text, "Legacy .cost reference still in index.html"
    assert "cost:" not in html_text, "Legacy cost: field still in index.html"

    # 4. Meter ticks not duplicated in HTML
    assert '<div id="meter" class="meter" aria-hidden="true"></div>' in html_text, "Duplicate meter ticks in HTML"

    # 5. Focus limit aligned to 1 application/day
    assert "const focusLimit = 1;" in html_text, "focusLimit should be 1"

    # 6. Audio scene fallback guard & proof tiers
    assert "(scores[scene] || scores.queue).levels" in html_text, "Missing audio mix() guard"
    assert "scores[scene] || scores.queue;" in html_text, "Missing audio schedule() guard"
    assert "proof:'showcase'" in html_text and "proof:'evidence'" in html_text, "Missing material proof tiers"

    # 7. Event 0-point button guard & deep-dive status classes
    assert "speak.disabled = state.points < 1;" in html_text, "Queue event speak button missing 0-point disable"
    assert "req-item req-${req.status}" in html_text, "Deep-dive green/yellow/red requirement badges missing"
    assert "analytics.action(state.day, 'scout_job', job.id);" in html_text, "Missing scout_job telemetry"

    # 8. New rc4/rc5/rc6/rc7 mechanics: direct apply, tracker table, card battle, tug-of-war, compliance & bug fixes
    assert "const normalBatchLimit = 3;" in html_text, "Missing normalBatchLimit"
    assert "function quickApply(" in html_text, "Missing direct quickApply"
    assert "function renderTrackerTable(" in html_text, "Missing left-side tracker table renderer"
    assert 'id="tracker-panel"' in html_text and 'class="tracker-table"' in html_text, "Missing left tracker table HTML"
    assert "function initInterviewBattle(" in html_text, "Missing interview card battle"
    assert "function playInterviewCard(" in html_text, "Missing playInterviewCard"
    assert "谈薪拉锯开始" in html_text and "negotiation_collapsed" in html_text, "Missing smartphone salary negotiation"
    assert 'class="end-day-btn"' in html_text, "Missing enlarged end-day button"
    assert "确认今天去招聘" not in html_text, "Redundant recruit confirm button should be removed"

    # 9. Privacy compliance, fictional company names, and dynamic day transition copy
    assert 'id="privacy-dialog"' in html_text and "qiuzhao-analytics-consent-v1" in html_text, "Missing privacy consent gate"
    assert "if (!hasConsent()) return;" in html_text, "Analytics must gate recording behind explicit consent"
    assert "nextDay('第二天'" not in html_text, "Hardcoded '第二天' in requestEndDay still present"
    forbidden_brands = [
        "拼夕夕", "丑团", "京西", "大米", "小绿书", "腾鹅", "巴巴",
        "databance", "百读", "格里", "山姆姆", "东方甄挑", "米花游戏", "幻方盒",
    ]
    server_text = (ROOT / "analytics" / "server.py").read_text(encoding="utf-8")
    for b in forbidden_brands:
        assert b not in html_text, f"Brand-adjacent name {b!r} still in index.html"
        assert b not in server_text, f"Brand-adjacent name {b!r} still in analytics/server.py"

    # 10. RC8/RC9/RC10 UI polish, Designer Sandbox & Dialogue 3+1 Interview
    assert ".secondary { background: var(--cream); color: var(--ink);" in html_text, "Secondary button missing explicit ink color"
    assert 'class="utility-dock"' in html_text, "Missing non-overlapping utility-dock"
    assert "dialog.arena-modal" in html_text and ".arena-footer" in html_text, "Missing 2-column sticky arena modal"
    assert "station-entry.is-muted" in html_text and "有效 Offer" in html_text, "Missing muted upgrade style or active offer count"
    assert "const isDesignerMode =" in html_text and 'id="designer-dialog"' in html_text, "Missing designer sandbox mode"
    assert (ROOT / "designer.html").is_file(), "Missing designer.html redirect entry"
    assert "const companyInterviewStyle =" in html_text and 'id="interview-stage"' in html_text, "Missing VN interview stage & company style system"
    assert "function paintInterviewScene(" in html_text and "function renderVnStage(" in html_text, "Missing pixel portrait or VN stage renderer"
    assert "function vnAdvanceBeat(" in html_text and "function getBestTrumpCard(" in html_text, "Missing VN beat advancer or single trump card"

    # 11. RC12/RC13: 8 interviewers (incl. naiwa & jianguo), 5 scenes incl. video_call, gallery screening, scarce mianjing risk hints
    for cid in ["tech_bro", "hr_sister", "veteran", "art_lead", "naiwa", "jianguo", "cat_boss", "pixel_ai"]:
        assert f"id:'{cid}'" in html_text, f"Missing interviewer character {cid}"
    for bid in ["office_sun", "video_call", "glass_cbd", "cafe_chat", "night_overtime"]:
        assert f"id:'{bid}'" in html_text, f"Missing interview background {bid}"
    assert "vn-mianjing" in html_text and "gallery-grid" in html_text, "Missing mianjing risk styling or gallery grid"
    assert 'id="vn-scout"' not in html_text, "Top bar vn-scout pill should be completely removed"
    assert 'id="vn-outcome-pop"' in html_text and "vn-outcome-pop" in html_text, "Missing prominent outcome popup below satisfaction meter"
    assert "drawAngerMark" in html_text and "charMoodFlavor" in html_text, "Missing per-interviewer good/bad reaction expressions & flavor"
    assert "function interviewStageKind(" in html_text and "第一幕 · 动机摸底" in html_text, "Missing dedicated pure HR interview stage bank"
    assert "终面谈薪" not in html_text, "Legacy '终面谈薪' stage name should be replaced by pure 'HR 终面'"
    assert "HR 终面" in html_text and 'id="offer-call-dock"' in html_text and 'id="phone-stage"' in html_text, "Missing HR 终面, left-side call dock, or first-person smartphone stage"
    assert "id:'salary-negotiation'" in html_text and "function negotiationRangeFor(" in html_text, "Missing salary-negotiation upgrade skill or fuzzy collapse threshold"
    assert 'id="phone-tutorial"' in html_text and "qiuzhao-phone-tut-v1" in html_text, "Missing first-time tap-to-skip phone tutorial"
    assert "压迫值" not in html_text, "Cluttered '压迫值' copy should be removed from phone UI"
    assert "第一幕 · 作品拆招" in html_text and "第一幕 · 烧卡救火" in html_text and "第一幕 · 开发扯皮" in html_text, "Missing company/stage-specific interview content"
    for old_spoiler in ["狼性激进派", "情报：他吃这套", "情报：慎选/易扣分", "奶龙"]:
        assert old_spoiler not in html_text, f"Deprecated spoiler/trademark label {old_spoiler!r} still in index.html"

    # 12. RC18: 24-achievement system, queued toast popup, end-screen showcase, cross-run codex & Designer isolation
    assert "const achievementCodexKey = 'qiuzhao-achievements-v1';" in html_text, "Missing achievement codex storage key"
    assert 'id="ach-toast-wrap"' in html_text and 'id="ach-dialog"' in html_text and 'id="ach-toggle"' in html_text, "Missing achievement toast or codex UI elements"
    assert "function unlockAchievement(" in html_text and "function openAchievementCodex(" in html_text, "Missing achievement engine functions"
    expected_ach_ids = [
        "first_apply", "scout_3", "upgrade_3", "three_round_clear",
        "interview_perfect", "interview_comeback", "trump_play", "fast_track", "meme_vibe",
        "coffee_money", "razor_edge", "budget_ceiling", "anti_pie", "walk_away_cool",
        "offer_harvester", "leverage_play", "renege_upgrade", "underdog_win", "grand_result",
        "one_shot", "day10_buzzer", "first_lesson", "high_standards", "resume_108",
    ]
    for aid in expected_ach_ids:
        assert f"id:'{aid}'" in html_text, f"Missing achievement definition {aid}"
    assert "achievements:runAchList.map(" in html_text, "Missing achievements telemetry field in run_finished"

    # 13. RC19: Guided 3-step daily rhythm, greyed-out locked routes, focused intel card, and mobile portrait/notch safe-area support
    assert "viewport-fit=cover" in html_text, "Missing viewport-fit=cover for mobile notch/Dynamic Island"
    assert "env(safe-area-inset-top" in html_text and "env(safe-area-inset-bottom" in html_text, "Missing safe-area-inset CSS variables"
    assert 'class="day-stepper"' in html_text and 'id="today-intel-card"' in html_text, "Missing 3-step daily stepper or focused intel card"
    assert "is-ready-next" in html_text and "route-groups" in html_text, "Missing ready-for-next-day CTA or 2-route grouped layout"

    # 14. RC20: AP-driven selectable normal apply (1 AP/company) & focused apply (3 AP/company) with insufficient-AP alerts
    assert "const normalApplyUnitCost = 1;" in html_text and "const focusedApplyCost = 3;" in html_text, "Missing 1 AP normal / 3 AP focused cost constants"
    assert "function openApplyPicker(" in html_text and "function showApShortage(" in html_text, "Missing selectable apply picker or insufficient-AP alert"
    assert 'id="ap-warn-banner"' in html_text and "market-ap-warn" in html_text, "Missing insufficient-AP warning banners"

    # 15. RC21: Redesigned Resume creation sheet, gacha wheel stage, and arcade major lever UI
    assert 'id="paper-progress-fill"' in html_text and 'id="rand-name"' in html_text, "Missing resume progress bar or random name button"
    assert "function drawTierBadge(" in html_text and "major-marquee" in html_text, "Missing rarity tier badges or arcade major marquee"

    print("[PASS] Gameplay HTML static & logic checks passed.")


def http_req(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def check_analytics_e2e() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = str(Path(tmpdir) / "test.sqlite3")
        store = analytics_server.AnalyticsStore(db_path)
        srv = analytics_server.AnalyticsServer(
            ("127.0.0.1", 0),
            store,
            admin_user="admin",
            admin_password="secret-test-password",
            serve_static=True,
            static_root=ROOT,
        )
        port = srv.server_address[1]
        base = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()

        try:
            # 1. Static game page & designer redirect served
            status, body = http_req(f"{base}/")
            assert status == 200 and b"gameplay-rc21" in body, "Static index.html failed"
            d_status, d_body = http_req(f"{base}/designer.html")
            assert d_status == 200 and b"mode=designer" in d_body, "Static designer.html failed"

            # 2. Health endpoint
            status, body = http_req(f"{base}/analytics/health")
            assert status == 200 and json.loads(body)["ok"] is True

            # 3. Admin auth enforcement
            status, _ = http_req(f"{base}/analytics/admin/")
            assert status == 401, f"Expected 401 without auth, got {status}"

            bad_auth = "Basic " + base64.b64encode(b"admin:wrong").decode()
            status, _ = http_req(f"{base}/analytics/admin/", headers={"Authorization": bad_auth})
            assert status == 401, f"Expected 401 with wrong password, got {status}"

            good_auth = "Basic " + base64.b64encode(b"admin:secret-test-password").decode()

            # 4. Ingest full realistic run + client +6min clock skew + privacy strip
            now = dt.datetime.now(dt.timezone.utc)
            future_6m = (now + dt.timedelta(minutes=6)).isoformat().replace("+00:00", "Z")
            now_iso = now.isoformat().replace("+00:00", "Z")

            p1 = "a" * 32
            r1 = "1" * 32
            r_qa = "2" * 32

            events = [
                {
                    "event_id": "e" + "0" * 31,
                    "player_id": p1,
                    "run_id": None,
                    "event_type": "page_view",
                    "day_number": None,
                    "run_sequence": None,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {},
                },
                {
                    "event_id": "e" + "1" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "run_started",
                    "day_number": 1,
                    "run_sequence": 1,
                    "occurred_at": future_6m,  # +6 min fast clock
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"start_mode": "standard", "major_code": "major-1", "name": "SHOULD_BE_STRIPPED"},
                },
                {
                    "event_id": "e" + "2" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "action_taken",
                    "day_number": 1,
                    "run_sequence": 2,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"action_code": "scout_job", "target_code": "staralgo"},
                },
                {
                    "event_id": "e" + "3" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "application_submitted",
                    "day_number": 1,
                    "run_sequence": 3,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"job_ids": ["haijing"]},
                },
                {
                    "event_id": "e" + "4" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "day_reached",
                    "day_number": 10,
                    "run_sequence": 4,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {},
                },
                {
                    "event_id": "e" + "5" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "offer_received",
                    "day_number": 10,
                    "run_sequence": 5,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"job_id": "haijing", "offer_id": "haijing"},
                },
                {
                    "event_id": "e" + "6" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "offer_accepted",
                    "day_number": 10,
                    "run_sequence": 6,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"job_id": "haijing", "offer_id": "haijing"},
                },
                {
                    "event_id": "e" + "7" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "run_finished",
                    "day_number": 10,
                    "run_sequence": 7,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {
                        "ending_code": "top",
                        "offers_received_count": 1,
                        "offers_accepted_count": 1,
                        "job_id": "haijing",
                    },
                },
                # QA channel run to test exclude_qa filter
                {
                    "event_id": "e" + "8" * 31,
                    "player_id": "b" * 32,
                    "run_id": r_qa,
                    "event_type": "run_started",
                    "day_number": 1,
                    "run_sequence": 1,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "qa",
                    "data": {"start_mode": "fast"},
                },
            ]

            status, body = http_req(
                f"{base}/analytics/events",
                method="POST",
                body=json.dumps(events).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert status == 200
            ack = json.loads(body)["acknowledged"]
            assert len(ack) == len(events), f"Expected {len(events)} acks, got {len(ack)}"

            # 5. Offline replay dedup + duplicate settlement with new event_id
            replay = [
                events[2],  # exact duplicate event_id
                {
                    "event_id": "e" + "9" * 31,
                    "player_id": p1,
                    "run_id": r1,
                    "event_type": "run_finished",
                    "day_number": 10,
                    "run_sequence": 8,
                    "occurred_at": now_iso,
                    "game_version": "gameplay-rc3",
                    "channel": "direct",
                    "data": {"ending_code": "no_offer", "offers_received_count": 0, "offers_accepted_count": 0},
                },
            ]
            status, body = http_req(
                f"{base}/analytics/events",
                method="POST",
                body=json.dumps(replay).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            assert status == 200 and len(json.loads(body)["acknowledged"]) == 2

            # 6. Verify admin summary JSON (all channels vs exclude_qa=1)
            status, body = http_req(
                f"{base}/analytics/admin/api/summary?exclude_qa=1",
                headers={"Authorization": good_auth},
            )
            assert status == 200
            summary = json.loads(body)
            assert summary["kpis"]["uv"] == 1
            assert summary["kpis"]["runs"] == 1, f"QA run not excluded: {summary['kpis']}"
            assert summary["kpis"]["finished_24h"] == 1
            assert summary["kpis"]["runs_signed"] == 1
            assert summary["endings"][0]["code"] == "top", "Duplicate settlement overwrote ending!"
            assert summary["jobs"][0]["name"] == "海鲸互动" and summary["jobs"][0]["accepted"] == 1

            # 7. Verify timeline: clock skew adjusted & name stripped
            status, body = http_req(
                f"{base}/analytics/admin/api/run/{r1}",
                headers={"Authorization": good_auth},
            )
            assert status == 200
            tl = json.loads(body)
            ev0 = tl["timeline"][0]
            assert ev0["clock_adjusted"] is True, "+6m clock skew was not adjusted"
            assert "name" not in ev0["data"], "Privacy field 'name' was not stripped!"

            # 8. Verify Admin HTML renders cleanly
            status, body = http_req(
                f"{base}/analytics/admin/",
                headers={"Authorization": good_auth},
            )
            assert status == 200 and "《秋招10天》玩家统计后台".encode("utf-8") in body

            print("[PASS] Analytics E2E (ingest, dedup, clock skew, privacy, Basic Auth, dashboard) passed.")
        finally:
            srv.shutdown()
            srv.server_close()
            store.close()


if __name__ == "__main__":
    check_gameplay_html()
    check_analytics_e2e()
    print("\nALL CHECKS PASSED.")
