#!/usr/bin/env python3
"""Lightweight zero-dependency analytics collector & admin dashboard for 秋招10天.

Endpoints (both with and without /analytics prefix for local dev and Nginx proxy):
  POST /analytics/events | /events          - Ingest batched anonymous gameplay events
  GET  /analytics/health | /health          - Health check
  GET  /analytics/admin/ | /admin/          - Password-protected HTML dashboard (CST / UTC+8)
  GET  /analytics/admin/api/summary         - Password-protected JSON summary API
  GET  /analytics/admin/api/run/<run_id>    - Password-protected anonymous run timeline JSON
  GET  /                                    - Serves ../index.html when ANALYTICS_SERVE_STATIC=1

Environment variables:
  ANALYTICS_HOST            Bind host (default: 127.0.0.1)
  ANALYTICS_PORT            Bind port (default: 8070)
  ANALYTICS_DB              SQLite database path (default: ./analytics.sqlite3)
  ANALYTICS_ADMIN_USER      Basic Auth username (default: admin)
  ANALYTICS_ADMIN_PASSWORD  Basic Auth password (required to access /admin/)
  ANALYTICS_SERVE_STATIC    Set to "0" in production if Nginx serves static files (default: 1)
  ANALYTICS_STATIC_ROOT     Directory containing index.html (default: repo root)
"""

from __future__ import annotations

import base64
import datetime as dt
import hmac
import html
import json
import os
import re
import sqlite3
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

if __package__:
    from .tap_auth import AuthError, TapAuth
else:
    from tap_auth import AuthError, TapAuth

CST = dt.timezone(dt.timedelta(hours=8))
UTC = dt.timezone.utc

HEX32_RE = re.compile(r"^[a-f0-9]{32}$")
VALID_EVENTS = {
    "page_view",
    "run_started",
    "day_reached",
    "action_taken",
    "application_submitted",
    "offer_received",
    "offer_accepted",
    "run_finished",
}

JOB_NAMES = {
    "lingquan": "灵泉电商",
    "beihe": "北河智造",
    "tang": "棠下生活",
    "zhang": "纸鸢社区",
    "moshi": "墨石科技",
    "yunqi": "云栖数科",
    "haijing": "海鲸互动",
    "mingtu": "明途商贸",
    "wutong": "梧桐信息",
    "localbook": "青石县文化中心",
    "qinghe": "青禾出版社",
    "southculture": "南窗文化",
    "cityexpo": "城南会展",
    "geli": "青岭电气",
    "ninghai": "宁海动力",
    "yuegang": "粤港轨道",
    "shanmum": "山禾连锁零售",
    "eastpick": "晨星优选",
    "october": "十月动画",
    "puffedrice": "松果互娱",
    "yueinfo": "粤讯信息",
    "riverdata": "珠江数研",
    "deeppicture": "深图智能",
    "staralgo": "星算研究院",
}

ENDING_LABELS = {
    "top": "大结果（顶薪大厂）",
    "strong": "拿到好 Offer",
    "steady": "顺利入职",
    "intern": "转正落空（实习坑）",
    "bait": "薪资承诺缩水（综合收入坑）",
    "unsigned": "手里有牌，最后没签",
    "no_offer": "这一轮零 Offer",
}

QA_CHANNELS = {"qa", "test", "dev", "local", "debug"}


def parse_iso_utc(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value:
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_timestamp(client_iso: Any, server_now: dt.datetime) -> tuple[str, str, int]:
    """Clamp client clock skew (>2 min ahead or >7 days behind) to server UTC time."""
    parsed = parse_iso_utc(client_iso)
    received_str = server_now.isoformat().replace("+00:00", "Z")
    if parsed is None:
        return received_str, received_str, 1
    skew = (parsed - server_now).total_seconds()
    if skew > 120 or skew < -7 * 86400:
        return received_str, received_str, 1
    return parsed.isoformat().replace("+00:00", "Z"), received_str, 0


def sanitize_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    cleaned = {}
    for k, v in data.items():
        if str(k).lower() in {"name", "player_name", "resume_name", "real_name"}:
            continue
        cleaned[str(k)[:64]] = v
    return cleaned


class AnalyticsStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                player_id TEXT NOT NULL,
                run_id TEXT,
                event_type TEXT NOT NULL,
                day_number INTEGER,
                run_sequence INTEGER,
                occurred_at TEXT NOT NULL,
                client_occurred_at TEXT,
                received_at TEXT NOT NULL,
                clock_adjusted INTEGER NOT NULL DEFAULT 0,
                game_version TEXT NOT NULL,
                channel TEXT NOT NULL,
                data_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_occurred ON events(occurred_at);
            CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, run_sequence);
            CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type, occurred_at);

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                player_id TEXT NOT NULL,
                game_version TEXT NOT NULL,
                channel TEXT NOT NULL,
                start_mode TEXT,
                major_code TEXT,
                target_role_code TEXT,
                started_at TEXT NOT NULL,
                last_event_at TEXT NOT NULL,
                max_day INTEGER NOT NULL DEFAULT 1,
                applications_count INTEGER NOT NULL DEFAULT 0,
                offers_received_count INTEGER NOT NULL DEFAULT 0,
                offers_accepted_count INTEGER NOT NULL DEFAULT 0,
                finished_at TEXT,
                ending_code TEXT,
                final_job_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_at);
            CREATE INDEX IF NOT EXISTS idx_runs_channel ON runs(channel, game_version);
            """
        )
        self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def ingest_batch(self, items: list[Any], now: dt.datetime | None = None) -> list[str]:
        server_now = (now or dt.datetime.now(UTC)).astimezone(UTC)
        acknowledged: list[str] = []
        with self._lock:
            cur = self.conn.cursor()
            for raw in items[:100]:
                if not isinstance(raw, dict):
                    continue
                event_id = raw.get("event_id")
                player_id = raw.get("player_id")
                event_type = raw.get("event_type")
                run_id = raw.get("run_id")
                if not (isinstance(event_id, str) and HEX32_RE.match(event_id)):
                    continue
                if not (isinstance(player_id, str) and HEX32_RE.match(player_id)):
                    continue
                if event_type not in VALID_EVENTS:
                    continue
                if event_type != "page_view":
                    if not (isinstance(run_id, str) and HEX32_RE.match(run_id)):
                        continue
                else:
                    run_id = None

                day_number = raw.get("day_number")
                if day_number is not None:
                    if not isinstance(day_number, int) or day_number < 1 or day_number > 30:
                        day_number = None
                run_seq = raw.get("run_sequence")
                if run_seq is not None and (not isinstance(run_seq, int) or run_seq < 0):
                    run_seq = None

                game_version = str(raw.get("game_version") or "unknown")[:64]
                channel = str(raw.get("channel") or "direct").strip()[:64] or "direct"
                data = sanitize_data(raw.get("data"))
                data_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                client_at = str(raw.get("occurred_at") or "")[:64]
                occurred_at, received_at, adjusted = normalize_timestamp(client_at, server_now)

                cur.execute(
                    """
                    INSERT OR IGNORE INTO events (
                        event_id, player_id, run_id, event_type, day_number, run_sequence,
                        occurred_at, client_occurred_at, received_at, clock_adjusted,
                        game_version, channel, data_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        player_id,
                        run_id,
                        event_type,
                        day_number,
                        run_seq,
                        occurred_at,
                        client_at,
                        received_at,
                        adjusted,
                        game_version,
                        channel,
                        data_json,
                    ),
                )
                acknowledged.append(event_id)
                if cur.rowcount == 0 or not run_id:
                    continue

                self._apply_run_update(
                    cur,
                    run_id=run_id,
                    player_id=player_id,
                    event_type=event_type,
                    day_number=day_number,
                    occurred_at=occurred_at,
                    game_version=game_version,
                    channel=channel,
                    data=data,
                )
            self.conn.commit()
        return acknowledged

    def _apply_run_update(
        self,
        cur: sqlite3.Cursor,
        *,
        run_id: str,
        player_id: str,
        event_type: str,
        day_number: int | None,
        occurred_at: str,
        game_version: str,
        channel: str,
        data: dict[str, Any],
    ) -> None:
        cur.execute(
            """
            INSERT OR IGNORE INTO runs (
                run_id, player_id, game_version, channel, started_at, last_event_at, max_day
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, player_id, game_version, channel, occurred_at, occurred_at, day_number or 1),
        )
        cur.execute(
            """
            UPDATE runs
            SET last_event_at = CASE WHEN ? > last_event_at THEN ? ELSE last_event_at END,
                max_day = CASE WHEN ? IS NOT NULL AND ? > max_day THEN ? ELSE max_day END
            WHERE run_id = ?
            """,
            (occurred_at, occurred_at, day_number, day_number, day_number, run_id),
        )
        if event_type == "run_started":
            cur.execute(
                """
                UPDATE runs
                SET started_at = CASE WHEN ? < started_at THEN ? ELSE started_at END,
                    start_mode = COALESCE(start_mode, ?),
                    major_code = COALESCE(major_code, ?),
                    target_role_code = COALESCE(target_role_code, ?)
                WHERE run_id = ?
                """,
                (
                    occurred_at,
                    occurred_at,
                    data.get("start_mode"),
                    data.get("major_code"),
                    data.get("target_role_code"),
                    run_id,
                ),
            )
        elif event_type == "application_submitted":
            job_ids = data.get("job_ids")
            inc = len(job_ids) if isinstance(job_ids, list) else 1
            cur.execute(
                "UPDATE runs SET applications_count = applications_count + ? WHERE run_id = ?",
                (inc, run_id),
            )
        elif event_type == "offer_received":
            cur.execute(
                "UPDATE runs SET offers_received_count = offers_received_count + 1 WHERE run_id = ?",
                (run_id,),
            )
        elif event_type == "offer_accepted":
            cur.execute(
                "UPDATE runs SET offers_accepted_count = offers_accepted_count + 1 WHERE run_id = ?",
                (run_id,),
            )
        elif event_type == "run_finished":
            # Only accept the first settlement for a run_id (dedup duplicate settlements).
            cur.execute(
                """
                UPDATE runs
                SET finished_at = COALESCE(finished_at, ?),
                    ending_code = COALESCE(ending_code, ?),
                    final_job_id = COALESCE(final_job_id, ?),
                    offers_received_count = CASE
                        WHEN finished_at IS NULL AND typeof(?) = 'integer' AND ? > offers_received_count
                        THEN ? ELSE offers_received_count END,
                    offers_accepted_count = CASE
                        WHEN finished_at IS NULL AND typeof(?) = 'integer' AND ? > offers_accepted_count
                        THEN ? ELSE offers_accepted_count END
                WHERE run_id = ?
                """,
                (
                    occurred_at,
                    data.get("ending_code"),
                    data.get("job_id"),
                    data.get("offers_received_count"),
                    data.get("offers_received_count"),
                    data.get("offers_received_count"),
                    data.get("offers_accepted_count"),
                    data.get("offers_accepted_count"),
                    data.get("offers_accepted_count"),
                    run_id,
                ),
            )

    def health(self) -> dict[str, Any]:
        with self._lock:
            row = self.conn.execute("SELECT COUNT(*) AS cnt FROM events").fetchone()
            runs_row = self.conn.execute("SELECT COUNT(*) AS cnt FROM runs").fetchone()
        return {
            "ok": True,
            "db": "ready",
            "events_count": int(row["cnt"]),
            "runs_count": int(runs_row["cnt"]),
        }

    def _date_bounds_utc(self, date_from: str | None, date_to: str | None) -> tuple[str, str, str, str]:
        today_cst = dt.datetime.now(CST).date()
        try:
            start_d = dt.date.fromisoformat(date_from) if date_from else today_cst - dt.timedelta(days=6)
        except ValueError:
            start_d = today_cst - dt.timedelta(days=6)
        try:
            end_d = dt.date.fromisoformat(date_to) if date_to else today_cst
        except ValueError:
            end_d = today_cst
        if end_d < start_d:
            end_d = start_d
        start_utc = dt.datetime(start_d.year, start_d.month, start_d.day, tzinfo=CST).astimezone(UTC)
        end_utc = dt.datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59, 999999, tzinfo=CST).astimezone(UTC)
        return (
            start_d.isoformat(),
            end_d.isoformat(),
            start_utc.isoformat().replace("+00:00", "Z"),
            end_utc.isoformat().replace("+00:00", "Z"),
        )

    def summary(
        self,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        channel: str | None = None,
        version: str | None = None,
        exclude_qa: bool = False,
    ) -> dict[str, Any]:
        d_from, d_to, start_iso, end_iso = self._date_bounds_utc(date_from, date_to)
        ev_where = ["occurred_at >= ?", "occurred_at <= ?"]
        ev_params: list[Any] = [start_iso, end_iso]
        run_where = ["started_at >= ?", "started_at <= ?"]
        run_params: list[Any] = [start_iso, end_iso]

        if channel:
            ev_where.append("channel = ?")
            ev_params.append(channel)
            run_where.append("channel = ?")
            run_params.append(channel)
        if version:
            ev_where.append("game_version = ?")
            ev_params.append(version)
            run_where.append("game_version = ?")
            run_params.append(version)
        if exclude_qa:
            placeholders = ",".join("?" for _ in QA_CHANNELS)
            qa_list = sorted(QA_CHANNELS)
            ev_where.append(f"LOWER(channel) NOT IN ({placeholders})")
            ev_params.extend(qa_list)
            run_where.append(f"LOWER(channel) NOT IN ({placeholders})")
            run_params.extend(qa_list)

        ev_sql = " AND ".join(ev_where)
        run_sql = " AND ".join(run_where)

        with self._lock:
            channels = [
                r["channel"]
                for r in self.conn.execute("SELECT DISTINCT channel FROM events ORDER BY channel").fetchall()
            ]
            versions = [
                r["game_version"]
                for r in self.conn.execute("SELECT DISTINCT game_version FROM events ORDER BY game_version DESC").fetchall()
            ]

            pv_row = self.conn.execute(
                f"""
                SELECT COUNT(*) AS pv, COUNT(DISTINCT player_id) AS uv
                FROM events
                WHERE event_type = 'page_view' AND {ev_sql}
                """,
                ev_params,
            ).fetchone()

            runs = self.conn.execute(
                f"SELECT * FROM runs WHERE {run_sql} ORDER BY started_at DESC",
                run_params,
            ).fetchall()

            ev_rows = self.conn.execute(
                f"""
                SELECT event_type, day_number, data_json, run_id
                FROM events
                WHERE {ev_sql}
                """,
                ev_params,
            ).fetchall()

        total_runs = len(runs)
        finished_runs = [r for r in runs if r["finished_at"]]
        finished_24h = 0
        for r in finished_runs:
            t0 = parse_iso_utc(r["started_at"])
            t1 = parse_iso_utc(r["finished_at"])
            if t0 and t1 and (t1 - t0).total_seconds() <= 86400:
                finished_24h += 1
        runs_with_offer = sum(1 for r in runs if r["offers_received_count"] > 0)
        runs_signed = sum(
            1 for r in finished_runs if r["ending_code"] not in (None, "unsigned", "no_offer")
        )

        # Day funnel (Day 1..10)
        day_funnel = []
        for d in range(1, 11):
            reached = sum(1 for r in runs if r["max_day"] >= d)
            day_funnel.append({"day": d, "runs": reached})

        # Endings distribution
        endings_map: dict[str, int] = {}
        for r in finished_runs:
            code = r["ending_code"] or "unknown"
            endings_map[code] = endings_map.get(code, 0) + 1
        endings = [
            {
                "code": code,
                "label": ENDING_LABELS.get(code, code),
                "count": cnt,
            }
            for code, cnt in sorted(endings_map.items(), key=lambda kv: -kv[1])
        ]

        # Job metrics & action breakdown
        job_stats: dict[str, dict[str, int]] = {}
        action_counts: dict[str, int] = {}
        upgrade_counts: dict[str, int] = {}

        def ensure_job(jid: str) -> dict[str, int]:
            if jid not in job_stats:
                job_stats[jid] = {"applied": 0, "scouted": 0, "offered": 0, "accepted": 0}
            return job_stats[jid]

        for row in ev_rows:
            etype = row["event_type"]
            try:
                payload = json.loads(row["data_json"])
            except json.JSONDecodeError:
                payload = {}
            if etype == "application_submitted":
                for jid in payload.get("job_ids") or []:
                    if isinstance(jid, str):
                        ensure_job(jid)["applied"] += 1
            elif etype == "offer_received":
                jid = payload.get("job_id")
                if isinstance(jid, str):
                    ensure_job(jid)["offered"] += 1
            elif etype == "offer_accepted":
                jid = payload.get("job_id")
                if isinstance(jid, str):
                    ensure_job(jid)["accepted"] += 1
            elif etype == "action_taken":
                acode = str(payload.get("action_code") or "unknown")
                tcode = payload.get("target_code")
                action_counts[acode] = action_counts.get(acode, 0) + 1
                if acode == "scout_job" and isinstance(tcode, str):
                    ensure_job(tcode)["scouted"] += 1
                elif acode == "background_upgrade" and isinstance(tcode, str):
                    upgrade_counts[tcode] = upgrade_counts.get(tcode, 0) + 1

        jobs_list = [
            {"id": jid, "name": JOB_NAMES.get(jid, jid), **stats}
            for jid, stats in sorted(
                job_stats.items(),
                key=lambda kv: (-kv[1]["applied"], -kv[1]["scouted"], kv[0]),
            )
        ]

        recent_runs = []
        for r in runs[:50]:
            t0 = parse_iso_utc(r["started_at"])
            started_cst = t0.astimezone(CST).strftime("%Y-%m-%d %H:%M:%S") if t0 else r["started_at"]
            recent_runs.append(
                {
                    "run_id": r["run_id"],
                    "player_short": r["player_id"][:8],
                    "channel": r["channel"],
                    "version": r["game_version"],
                    "started_cst": started_cst,
                    "max_day": r["max_day"],
                    "applications": r["applications_count"],
                    "offers": r["offers_received_count"],
                    "ending_code": r["ending_code"] or "in_progress",
                    "ending_label": ENDING_LABELS.get(r["ending_code"], "进行中 / 未结算")
                    if r["finished_at"]
                    else "进行中 / 未结算",
                    "final_job": JOB_NAMES.get(r["final_job_id"], r["final_job_id"] or "-"),
                }
            )

        return {
            "filters": {
                "from": d_from,
                "to": d_to,
                "channel": channel or "",
                "version": version or "",
                "exclude_qa": exclude_qa,
            },
            "options": {"channels": channels, "versions": versions},
            "kpis": {
                "pv": int(pv_row["pv"]),
                "uv": int(pv_row["uv"]),
                "runs": total_runs,
                "finished": len(finished_runs),
                "finished_24h": finished_24h,
                "runs_with_offer": runs_with_offer,
                "runs_signed": runs_signed,
            },
            "day_funnel": day_funnel,
            "endings": endings,
            "jobs": jobs_list,
            "actions": sorted(action_counts.items(), key=lambda kv: -kv[1])[:20],
            "upgrades": sorted(upgrade_counts.items(), key=lambda kv: -kv[1])[:20],
            "recent_runs": recent_runs,
        }

    def run_timeline(self, run_id: str) -> dict[str, Any] | None:
        if not HEX32_RE.match(run_id):
            return None
        with self._lock:
            run = self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not run:
                return None
            events = self.conn.execute(
                """
                SELECT event_id, event_type, day_number, run_sequence, occurred_at, clock_adjusted, data_json
                FROM events
                WHERE run_id = ?
                ORDER BY COALESCE(run_sequence, 0), occurred_at
                """,
                (run_id,),
            ).fetchall()
        timeline = []
        for e in events:
            t = parse_iso_utc(e["occurred_at"])
            timeline.append(
                {
                    "seq": e["run_sequence"],
                    "day": e["day_number"],
                    "time_cst": t.astimezone(CST).strftime("%H:%M:%S") if t else e["occurred_at"],
                    "type": e["event_type"],
                    "clock_adjusted": bool(e["clock_adjusted"]),
                    "data": json.loads(e["data_json"]),
                }
            )
        return {
            "run_id": run["run_id"],
            "channel": run["channel"],
            "version": run["game_version"],
            "max_day": run["max_day"],
            "ending_code": run["ending_code"],
            "timeline": timeline,
        }


def pct(num: int, den: int) -> str:
    if den <= 0:
        return "0.0%"
    return f"{num * 100.0 / den:.1f}%"


def render_admin_html(summary: dict[str, Any], base_prefix: str) -> str:
    f = summary["filters"]
    k = summary["kpis"]
    opts = summary["options"]
    day1 = summary["day_funnel"][0]["runs"] if summary["day_funnel"] else 0

    def esc(val: Any) -> str:
        return html.escape(str(val), quote=True)

    channel_opts = ['<option value="">全部渠道</option>'] + [
        f'<option value="{esc(c)}"{" selected" if c == f["channel"] else ""}>{esc(c)}</option>'
        for c in opts["channels"]
    ]
    version_opts = ['<option value="">全部版本</option>'] + [
        f'<option value="{esc(v)}"{" selected" if v == f["version"] else ""}>{esc(v)}</option>'
        for v in opts["versions"]
    ]

    funnel_rows = []
    for item in summary["day_funnel"]:
        width = (item["runs"] * 100.0 / day1) if day1 > 0 else 0.0
        funnel_rows.append(
            f'<tr><td>第 {item["day"]} 天</td><td>{item["runs"]}</td>'
            f'<td><div class="bar"><span style="width:{width:.1f}%"></span></div> {pct(item["runs"], day1)}</td></tr>'
        )
    fin_width = (k["finished"] * 100.0 / day1) if day1 > 0 else 0.0
    funnel_rows.append(
        f'<tr><td><strong>完成结算</strong></td><td><strong>{k["finished"]}</strong></td>'
        f'<td><div class="bar finish"><span style="width:{fin_width:.1f}%"></span></div> {pct(k["finished"], day1)}</td></tr>'
    )

    ending_rows = [
        f'<tr><td>{esc(e["label"])}</td><td><code>{esc(e["code"])}</code></td>'
        f'<td>{e["count"]}</td><td>{pct(e["count"], k["finished"])}</td></tr>'
        for e in summary["endings"]
    ] or ['<tr><td colspan="4" class="muted">暂无结算数据</td></tr>']

    job_rows = [
        f'<tr><td>{esc(j["name"])} <small class="muted">{esc(j["id"])}</small></td>'
        f'<td>{j["scouted"]}</td><td>{j["applied"]}</td><td>{j["offered"]}</td><td>{j["accepted"]}</td></tr>'
        for j in summary["jobs"]
    ] or ['<tr><td colspan="5" class="muted">暂无岗位行为</td></tr>']

    action_rows = [
        f'<tr><td><code>{esc(a)}</code></td><td>{c}</td></tr>' for a, c in summary["actions"]
    ] or ['<tr><td colspan="2" class="muted">暂无动作记录</td></tr>']

    run_rows = [
        f'<tr>'
        f'<td><button class="link-btn" onclick="loadRun(\'{esc(r["run_id"])}\')">{esc(r["run_id"][:10])}</button></td>'
        f'<td>{esc(r["started_cst"])}</td>'
        f'<td>{esc(r["channel"])}</td>'
        f'<td>{esc(r["version"])}</td>'
        f'<td>D{r["max_day"]}</td>'
        f'<td>{r["applications"]} / {r["offers"]}</td>'
        f'<td>{esc(r["ending_label"])}</td>'
        f'<td>{esc(r["final_job"])}</td>'
        f'</tr>'
        for r in summary["recent_runs"]
    ] or ['<tr><td colspan="8" class="muted">暂无对局记录</td></tr>']

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>《秋招10天》玩家统计后台</title>
<style>
  :root {{ --bg:#f5f1e3; --card:#fffaf0; --ink:#222c23; --muted:#666454; --accent:#3e6939; --line:#d8cfb4; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:20px; font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; background:var(--bg); color:var(--ink); }}
  .wrap {{ max-width:1180px; margin:0 auto; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:16px; }}
  h1 {{ margin:0; font-size:22px; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; background:var(--card); padding:12px; border:1px solid var(--line); border-radius:8px; margin-bottom:16px; }}
  .filters label {{ display:flex; align-items:center; gap:6px; font-size:13px; }}
  .filters input, .filters select {{ padding:5px 8px; border:1px solid var(--line); border-radius:4px; background:#fff; }}
  .filters button {{ padding:6px 14px; background:var(--accent); color:#fff; border:0; border-radius:4px; cursor:pointer; }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:16px; }}
  .kpi {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:12px 14px; }}
  .kpi span {{ display:block; color:var(--muted); font-size:12px; }}
  .kpi b {{ display:block; font-size:24px; margin-top:4px; color:var(--accent); }}
  .kpi small {{ color:var(--muted); font-size:12px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(360px,1fr)); gap:16px; margin-bottom:16px; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:14px; overflow:auto; }}
  .card h2 {{ margin:0 0 10px; font-size:16px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:6px 8px; border-bottom:1px solid #ebe3cc; }}
  th {{ color:var(--muted); font-weight:600; }}
  .bar {{ display:inline-block; width:110px; height:10px; background:#e5dec7; border-radius:4px; overflow:hidden; vertical-align:middle; margin-right:6px; }}
  .bar span {{ display:block; height:100%; background:#5f8f4e; }}
  .bar.finish span {{ background:#2f6b3a; }}
  .muted {{ color:var(--muted); }}
  .link-btn {{ background:none; border:0; padding:0; color:var(--accent); text-decoration:underline; cursor:pointer; font:inherit; }}
  dialog {{ max-width:680px; width:92vw; border:1px solid var(--line); border-radius:8px; padding:16px; background:var(--card); }}
  pre {{ white-space:pre-wrap; word-break:break-word; font-size:12px; background:#f2ebd8; padding:8px; border-radius:4px; max-height:60vh; overflow:auto; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>《秋招10天》玩家统计后台</h1>
      <div class="muted">按北京时间（UTC+8）统计 · 匿名追踪（不上报简历姓名）</div>
    </div>
    <div class="muted">口径：{esc(f["from"])} 至 {esc(f["to"])}</div>
  </header>

  <form class="filters" method="get">
    <label>开始 <input type="date" name="from" value="{esc(f["from"])}"></label>
    <label>结束 <input type="date" name="to" value="{esc(f["to"])}"></label>
    <label>渠道 <select name="channel">{"".join(channel_opts)}</select></label>
    <label>版本 <select name="version">{"".join(version_opts)}</select></label>
    <label><input type="checkbox" name="exclude_qa" value="1"{" checked" if f["exclude_qa"] else ""}> 排除 QA/测试渠道</label>
    <button type="submit">筛选</button>
  </form>

  <section class="kpis">
    <div class="kpi"><span>独立访客 (UV)</span><b>{k["uv"]}</b><small>页面访问 PV：{k["pv"]}</small></div>
    <div class="kpi"><span>开局数（进第 1 天）</span><b>{k["runs"]}</b><small>访客开局率：{pct(k["runs"], k["uv"])}</small></div>
    <div class="kpi"><span>24h 完局数</span><b>{k["finished_24h"]}</b><small>24h 完局率：{pct(k["finished_24h"], k["runs"])}（总完局 {k["finished"]}）</small></div>
    <div class="kpi"><span>拿到 Offer 对局</span><b>{k["runs_with_offer"]}</b><small>占开局：{pct(k["runs_with_offer"], k["runs"])}</small></div>
    <div class="kpi"><span>最终签约对局</span><b>{k["runs_signed"]}</b><small>占完局：{pct(k["runs_signed"], k["finished"])}</small></div>
  </section>

  <div class="grid">
    <section class="card">
      <h2>到天留存漏斗</h2>
      <table><thead><tr><th>进度</th><th>对局数</th><th>相对第 1 天留存</th></tr></thead><tbody>{"".join(funnel_rows)}</tbody></table>
    </section>
    <section class="card">
      <h2>结局分布</h2>
      <table><thead><tr><th>结局</th><th>代码</th><th>对局数</th><th>占比</th></tr></thead><tbody>{"".join(ending_rows)}</tbody></table>
    </section>
  </div>

  <div class="grid">
    <section class="card">
      <h2>岗位漏斗（深挖 / 投递 / Offer / 签约）</h2>
      <table><thead><tr><th>岗位</th><th>深挖</th><th>投递</th><th>Offer</th><th>签约</th></tr></thead><tbody>{"".join(job_rows)}</tbody></table>
    </section>
    <section class="card">
      <h2>高频行为 Top 20</h2>
      <table><thead><tr><th>动作代码</th><th>次数</th></tr></thead><tbody>{"".join(action_rows)}</tbody></table>
    </section>
  </div>

  <section class="card">
    <h2>最近 50 局匿名对局（点击局 ID 查看时间线）</h2>
    <table>
      <thead><tr><th>局 ID</th><th>开局时间（北京时间）</th><th>渠道</th><th>版本</th><th>最高天数</th><th>投递/Offer</th><th>结局</th><th>签约岗位</th></tr></thead>
      <tbody>{"".join(run_rows)}</tbody>
    </table>
  </section>
</div>

<dialog id="timeline-modal">
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
    <strong id="tl-title">对局时间线</strong>
    <button onclick="document.getElementById('timeline-modal').close()">关闭</button>
  </div>
  <pre id="tl-body">加载中…</pre>
</dialog>
<script>
async function loadRun(runId) {{
  const dlg = document.getElementById('timeline-modal');
  const title = document.getElementById('tl-title');
  const body = document.getElementById('tl-body');
  title.textContent = '对局时间线 · ' + runId.slice(0, 12);
  body.textContent = '加载中…';
  dlg.showModal();
  try {{
    const res = await fetch('{esc(base_prefix)}api/run/' + encodeURIComponent(runId));
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    body.textContent = data.timeline.map(e =>
      `#${{e.seq ?? '-'}} [D${{e.day ?? '-'}} ${{e.time_cst}}${{e.clock_adjusted ? ' *时钟已校准' : ''}}] ${{e.type}} ${{JSON.stringify(e.data)}}`
    ).join('\\n') || '无事件';
  }} catch (err) {{
    body.textContent = '读取失败：' + err.message;
  }}
}}
</script>
</body>
</html>"""


class AnalyticsServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        store: AnalyticsStore,
        *,
        admin_user: str,
        admin_password: str,
        serve_static: bool,
        static_root: Path,
    ) -> None:
        super().__init__(server_address, AnalyticsHandler)
        self.tap = TapAuth()
        self.store = store
        self.admin_user = admin_user
        self.admin_password = admin_password
        self.serve_static = serve_static
        self.static_root = static_root


class AnalyticsHandler(BaseHTTPRequestHandler):
    server: AnalyticsServer  # type: ignore[assignment]

    def log_message(self, format: str, *args: Any) -> None:
        if os.environ.get("ANALYTICS_QUIET") == "1":
            return
        super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        origin = self.headers.get("Origin")
        if self.command == "POST" and origin and self._allow_origin():
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, content: str, status: int = 200) -> None:
        body = content.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _check_admin_auth(self) -> bool:
        expected_pwd = self.server.admin_password
        if not expected_pwd:
            self._send_json(
                {"error": "Admin password not configured (set ANALYTICS_ADMIN_PASSWORD)."},
                status=HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return False
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:].strip()).decode("utf-8")
                user, pwd = decoded.split(":", 1)
                if hmac.compare_digest(user, self.server.admin_user) and hmac.compare_digest(pwd, expected_pwd):
                    return True
            except Exception:
                pass
        self.send_response(HTTPStatus.UNAUTHORIZED)
        self.send_header("WWW-Authenticate", 'Basic realm="Qiuzhao10 Analytics Admin", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        body = b"Authentication required."
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return False

    def _norm_path(self, path: str) -> str:
        # Accept /analytics/... or /qiuzhao-30/analytics/... or direct /...
        for prefix in ("/qiuzhao-30/analytics", "/analytics"):
            if path == prefix:
                return "/"
            if path.startswith(prefix + "/"):
                return path[len(prefix):]
        return path

    def _allow_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True  # non-browser clients still need a valid TapTap code
        return origin in self.server.tap.origins

    def do_OPTIONS(self) -> None:
        path = self._norm_path(urllib.parse.urlsplit(self.path).path)
        if path not in ("/tap/login", "/tap/check", "/events") or not self._allow_origin():
            self._send_json({"error": "forbidden"}, 403)
            return
        self.send_response(204)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", ""))
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def _tap_request(self, path: str) -> None:
        if not self._allow_origin():
            self._send_json({"error": "origin_forbidden"}, 403)
            return
        if self.headers.get_content_type() != "application/json":
            self._send_json({"error": "json_required"}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 2048:
                raise ValueError
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            self._send_json({"error": "invalid_body"}, 400)
            return
        auth = self.server.tap
        if not auth.capacity.acquire(blocking=False):
            self._send_json({"error": "busy"}, 429)
            return
        try:
            if path == "/tap/login":
                result = auth.login(data.get("code"))
            else:
                header = self.headers.get("Authorization", "")
                if not header.startswith("Bearer "):
                    raise AuthError(401, "login_required")
                result = auth.check(header[7:])
            self._send_json(result)
        except AuthError as exc:
            self._send_json({"error": exc.reason}, exc.status)
        finally:
            auth.capacity.release()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        norm = self._norm_path(parsed.path)
        if norm in ("/tap/login", "/tap/check"):
            self._tap_request(norm)
            return
        if norm != "/events":
            self._send_json({"error": "Not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json({"error": "Invalid Content-Length"}, status=400)
            return
        if length <= 0 or length > 512 * 1024:
            self._send_json({"error": "Payload size out of range"}, status=400)
            return
        try:
            raw_body = self.rfile.read(length)
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_json({"error": "Invalid JSON"}, status=400)
            return
        if not isinstance(payload, list):
            self._send_json({"error": "Expected a JSON array of events"}, status=400)
            return
        acknowledged = self.server.store.ingest_batch(payload)
        self._send_json({"acknowledged": acknowledged}, status=200)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path
        norm = self._norm_path(raw_path)

        if norm == "/health":
            self._send_json(self.server.store.health())
            return

        if norm in ("/admin", "/admin/"):
            if raw_path.endswith("/admin"):
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                self.send_header("Location", raw_path + "/")
                self.end_headers()
                return
            if not self._check_admin_auth():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            summary = self.server.store.summary(
                date_from=qs.get("from", [None])[0],
                date_to=qs.get("to", [None])[0],
                channel=qs.get("channel", [None])[0] or None,
                version=qs.get("version", [None])[0] or None,
                exclude_qa=qs.get("exclude_qa", ["0"])[0] == "1",
            )
            base_prefix = raw_path if raw_path.endswith("/") else raw_path + "/"
            self._send_html(render_admin_html(summary, base_prefix))
            return

        if norm == "/admin/api/summary":
            if not self._check_admin_auth():
                return
            qs = urllib.parse.parse_qs(parsed.query)
            summary = self.server.store.summary(
                date_from=qs.get("from", [None])[0],
                date_to=qs.get("to", [None])[0],
                channel=qs.get("channel", [None])[0] or None,
                version=qs.get("version", [None])[0] or None,
                exclude_qa=qs.get("exclude_qa", ["0"])[0] == "1",
            )
            self._send_json(summary)
            return

        if norm.startswith("/admin/api/run/"):
            if not self._check_admin_auth():
                return
            run_id = norm[len("/admin/api/run/"):].strip("/")
            timeline = self.server.store.run_timeline(run_id)
            if not timeline:
                self._send_json({"error": "Run not found"}, status=404)
                return
            self._send_json(timeline)
            return

        if self.server.serve_static and raw_path in ("/", "/index.html"):
            index_file = self.server.static_root / "index.html"
            if index_file.is_file():
                data = index_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

        self._send_json({"error": "Not found"}, status=404)


def main() -> None:
    host = os.environ.get("ANALYTICS_HOST", "127.0.0.1")
    port = int(os.environ.get("ANALYTICS_PORT", "8070"))
    db_path = os.environ.get("ANALYTICS_DB", str(Path(__file__).resolve().parent / "analytics.sqlite3"))
    admin_user = os.environ.get("ANALYTICS_ADMIN_USER", "admin")
    admin_password = os.environ.get("ANALYTICS_ADMIN_PASSWORD", "")
    serve_static = os.environ.get("ANALYTICS_SERVE_STATIC", "1") != "0"
    static_root = Path(os.environ.get("ANALYTICS_STATIC_ROOT", str(Path(__file__).resolve().parent.parent)))

    store = AnalyticsStore(db_path)
    srv = AnalyticsServer(
        (host, port),
        store,
        admin_user=admin_user,
        admin_password=admin_password,
        serve_static=serve_static,
        static_root=static_root,
    )
    print(f"Qiuzhao10 analytics server listening on http://{host}:{port}/")
    if serve_static:
        print(f"  Play locally : http://{host}:{port}/?source=qa")
    print(f"  Admin panel  : http://{host}:{port}/admin/ (user={admin_user})")
    print(f"  SQLite DB    : {db_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        store.close()


if __name__ == "__main__":
    main()
