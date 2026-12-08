"""
Quiz Show System
Flask app serving participant display and quizmaster control panel.
"""

import os
import re
import uuid
import json
import csv
import io
import socket
import sqlite3
import threading
import urllib.error
import urllib.request
from flask import Flask, render_template, request, jsonify, redirect, url_for
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.urandom(24)
app.config['UPLOAD_FOLDER'] = os.path.join('static', 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 32 * 1024 * 1024  # 32MB

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'avif', 'svg'}

# ── Persistent rounds/teams (SQLite) + in-memory live show state ─────────────
# Rounds, questions, teams, and scores are stored in SQLite so they survive restarts.
# Live show position and display flags stay in memory.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("QUIZ_DB_PATH") or os.path.join(BASE_DIR, "quiz.db")
CONFIG_PATH = os.environ.get("QUIZ_CONFIG_PATH") or os.path.join(BASE_DIR, "config.json")
_db_lock = threading.Lock()

# ── Home Assistant integration config ──────────────────────────────────────────
# All Home Assistant settings and script entity ids live in config.json so the
# quiz never needs to be edited to point at a different HA instance/show.
# No calls are made until both a url and a token are supplied in that file.

DEFAULT_CONFIG = {
    "home_assistant": {"url": "", "token": "", "timeout_seconds": 2},
    "scripts": {
        "new_round": "script.christmas_quiz_new_round",
        "green": "script.christmas_quiz_green",
        "red": "script.christmas_quiz_red",
    },
    "events": {"round_title": "new_round"},
}


def load_config():
    """Load config.json, falling back to defaults section by section."""
    loaded = {
        "home_assistant": dict(DEFAULT_CONFIG["home_assistant"]),
        "scripts": dict(DEFAULT_CONFIG["scripts"]),
        "events": dict(DEFAULT_CONFIG["events"]),
    }
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            stored = json.load(fh)
    except FileNotFoundError:
        return loaded
    except (OSError, ValueError) as exc:
        app.logger.warning("Could not read config at %s: %s", CONFIG_PATH, exc)
        return loaded

    if isinstance(stored, dict):
        for section in ("home_assistant", "scripts", "events"):
            values = stored.get(section)
            if isinstance(values, dict):
                for key, value in values.items():
                    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                        loaded[section][key] = value
    return loaded


ha_config = load_config()
_ENTITY_ID_RE = re.compile(r"^[a-z][a-z0-9_]*\.[A-Za-z0-9_]+$")


def home_assistant_configured():
    """True once both the HA URL and long-lived token have been supplied."""
    ha = ha_config.get("home_assistant", {})
    return bool(
        str(ha.get("url") or "").strip()
        and str(ha.get("token") or "").strip()
    )


def resolve_script(name):
    """Resolve a script key from config.json, or accept an entity id directly."""
    if not isinstance(name, str) or not name.strip():
        return ""
    value = name.strip()
    configured = ha_config.get("scripts", {}).get(value)
    if isinstance(configured, str) and configured.strip():
        return configured.strip()
    return value if _ENTITY_ID_RE.match(value) else ""


def call_home_assistant_script(name):
    """Call a configured Home Assistant script. Returns True on success, never raises."""
    entity_id = resolve_script(name)
    if not entity_id or not _ENTITY_ID_RE.match(entity_id) or not home_assistant_configured():
        return False

    ha = ha_config.get("home_assistant", {})
    base_url = str(ha.get("url") or "").strip().rstrip("/")
    token = str(ha.get("token") or "").strip()
    domain = entity_id.split(".", 1)[0]
    endpoint = f"{base_url}/api/services/{domain}/turn_on"
    payload = json.dumps({"entity_id": entity_id}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        timeout = float(ha.get("timeout_seconds", 2))
    except (TypeError, ValueError):
        timeout = 2.0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return 200 <= response.status < 300
    except urllib.error.HTTPError as exc:
        app.logger.warning("Home Assistant rejected script call %s: %s", entity_id, exc)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        app.logger.warning("Home Assistant script call failed for %s: %s", entity_id, exc)
    return False


def trigger_event(event_name):
    """Call whichever HA script config.json maps to this event name."""
    script = ha_config.get("events", {}).get(event_name)
    if script is None:
        return False
    return call_home_assistant_script(script)

DEFAULT_ROUNDS = [
    {
        "id": "round-science-1",
        "name": "Cosmos & Science",
        "bg_color": "#0d1b2a",
        "accent_color": "#00f2fe",
        "text_color": "#ffffff",
        "background_image": "",
        "logo_image": "/static/defaults/science_logo.svg",
        "questions": [
            {
                "id": "q1-1",
                "question": "Which planet in our solar system has the most prominent and extensive ring system?",
                "answer": "Saturn"
            },
            {
                "id": "q1-2",
                "question": "What is the powerhouse organelle of eukaryotic cells responsible for producing ATP?",
                "answer": "Mitochondria"
            },
            {
                "id": "q1-3",
                "question": "What is the speed of light in a vacuum, rounded to the nearest thousand km/s?",
                "answer": "300,000 km/s (approx. 299,792 km/s)"
            }
        ]
    },
    {
        "id": "round-cinema-2",
        "name": "Blockbuster Cinema",
        "bg_color": "#21092e",
        "accent_color": "#ffd700",
        "text_color": "#ffffff",
        "background_image": "",
        "logo_image": "/static/defaults/cinema_logo.svg",
        "questions": [
            {
                "id": "q2-1",
                "question": "Who directed the 2010 mind-bending sci-fi heist movie 'Inception'?",
                "answer": "Christopher Nolan"
            },
            {
                "id": "q2-2",
                "question": "Which fictional African kingdom is ruled by King T'Challa in the Marvel Cinematic Universe?",
                "answer": "Wakanda"
            },
            {
                "id": "q2-3",
                "question": "What 1994 film starring Tom Hanks won 6 Oscars including Best Picture and Best Actor?",
                "answer": "Forrest Gump"
            }
        ]
    }
]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rounds (
    id TEXT PRIMARY KEY,
    position INTEGER NOT NULL,
    name TEXT NOT NULL,
    bg_color TEXT NOT NULL,
    accent_color TEXT NOT NULL,
    text_color TEXT NOT NULL,
    background_image TEXT NOT NULL DEFAULT '',
    logo_image TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    round_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'standard',
    image_url TEXT NOT NULL DEFAULT '',
    price TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (round_id) REFERENCES rounds(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_questions_round_position
    ON questions (round_id, position);

CREATE TABLE IF NOT EXISTS app_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_STANDBY_SETTINGS = {
    "title": "Ultimate Quiz Show",
    "subtitle": "Get ready — the quiz is about to begin!",
    "logo_image": "/static/defaults/quiz_master_logo.svg",
    "background_image": "",
}

STANDBY_META_KEY = "standby_settings"
TEAMS_META_KEY = "teams"

DEFAULT_TEAM_COLORS = [
    "#ef4444", "#3b82f6", "#10b981", "#f59e0b", "#ec4899",
    "#8b5cf6", "#06b6d4", "#f97316", "#14b8a6", "#84cc16"
]

DEFAULT_TEAMS = [
    {"id": "team-1", "name": "Team Red", "score": 0, "color": "#ef4444"},
    {"id": "team-2", "name": "Team Blue", "score": 0, "color": "#3b82f6"},
    {"id": "team-3", "name": "Team Green", "score": 0, "color": "#10b981"},
    {"id": "team-4", "name": "Team Gold", "score": 0, "color": "#f59e0b"},
]

quiz_state = {
    "current_round_index": 0,
    "current_question_index": 0,
    "answer_revealed": False,
    "show_question": False,   # whether participant screen shows a question at all
    "show_round_title": False, # whether participant screen shows round title slide
    "show_selfie_qr": False,  # show QR code slide for /submitselfie
    "show_results": False,    # whether participant screen shows the final results/scoreboard
    "christmas_mode": False,
    "reveal_mode": False,
    "sound_test": {"id": 0, "sound": ""},
    "standby_settings": dict(DEFAULT_STANDBY_SETTINGS),
    "teams": [dict(team) for team in DEFAULT_TEAMS],
    "last_score_action": None,  # {team_id, delta, round_index}
    "rounds": [],
}

# ── Helpers ───────────────────────────────────────────────────────────────────

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def save_file(file):
    """Save an uploaded file and return its static URL path."""
    if file and allowed_file(file.filename):
        ext = file.filename.rsplit('.', 1)[1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        path = os.path.join(app.config['UPLOAD_FOLDER'], fname)
        file.save(path)
        return f"/static/uploads/{fname}"
    return None


QUESTION_TYPES = {"standard", "price_is_right"}


def normalize_question_type(value):
    value = str(value or "standard").strip()
    return value if value in QUESTION_TYPES else "standard"


def new_question_record(question, answer, qtype="standard", image_url="", price="", description=""):
    return {
        "id": uuid.uuid4().hex,
        "type": normalize_question_type(qtype),
        "question": str(question or "").strip(),
        "answer": str(answer or "").strip(),
        "image_url": str(image_url or "").strip(),
        "price": str(price or "").strip(),
        "description": str(description or "").strip(),
    }


def _connect():
    # isolation_level=None is autocommit; writes below open their own transactions.
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _replace_rounds(conn, rounds):
    """Replace every stored round and question. Caller owns the transaction."""
    conn.execute("DELETE FROM questions")
    conn.execute("DELETE FROM rounds")
    for position, rnd in enumerate(rounds):
        conn.execute(
            """
            INSERT INTO rounds (
                id, position, name, bg_color, accent_color, text_color,
                background_image, logo_image
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rnd["id"],
                position,
                rnd.get("name") or "",
                rnd.get("bg_color") or "#1a1a2e",
                rnd.get("accent_color") or "#e94560",
                rnd.get("text_color") or "#ffffff",
                rnd.get("background_image") or "",
                rnd.get("logo_image") or "",
            ),
        )
        for q_position, question in enumerate(rnd.get("questions") or []):
            conn.execute(
                """
                INSERT INTO questions (
                    id, round_id, position, question, answer,
                    type, image_url, price, description
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    question["id"],
                    rnd["id"],
                    q_position,
                    question.get("question") or "",
                    question.get("answer") or "",
                    normalize_question_type(question.get("type")),
                    question.get("image_url") or "",
                    question.get("price") or "",
                    question.get("description") or "",
                ),
            )


def init_db():
    """Create the quiz database and seed the built-in rounds once."""
    parent = os.path.dirname(os.path.abspath(DB_PATH))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with _db_lock:
        conn = _connect()
        try:
            conn.executescript(_SCHEMA)
            existing_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(questions)").fetchall()
            }
            for column, definition in (
                ("type", "TEXT NOT NULL DEFAULT 'standard'"),
                ("image_url", "TEXT NOT NULL DEFAULT ''"),
                ("price", "TEXT NOT NULL DEFAULT ''"),
                ("description", "TEXT NOT NULL DEFAULT ''"),
            ):
                if column not in existing_columns:
                    conn.execute(f"ALTER TABLE questions ADD COLUMN {column} {definition}")
            conn.execute("BEGIN IMMEDIATE")
            try:
                seeded = conn.execute(
                    "SELECT value FROM app_meta WHERE key = ?",
                    ("rounds_seeded",),
                ).fetchone()
                if seeded is None:
                    _replace_rounds(conn, DEFAULT_ROUNDS)
                    conn.execute(
                        "INSERT INTO app_meta (key, value) VALUES (?, ?)",
                        ("rounds_seeded", "1"),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()


def load_rounds():
    """Read rounds and their questions from SQLite, in display order."""
    with _db_lock:
        conn = _connect()
        try:
            round_rows = conn.execute(
                "SELECT * FROM rounds ORDER BY position ASC, rowid ASC"
            ).fetchall()
            rounds = []
            for row in round_rows:
                question_rows = conn.execute(
                    """
                    SELECT * FROM questions
                    WHERE round_id = ?
                    ORDER BY position ASC, rowid ASC
                    """,
                    (row["id"],),
                ).fetchall()
                rounds.append({
                    "id": row["id"],
                    "name": row["name"],
                    "bg_color": row["bg_color"],
                    "accent_color": row["accent_color"],
                    "text_color": row["text_color"],
                    "background_image": row["background_image"] or "",
                    "logo_image": row["logo_image"] or "",
                    "questions": [
                        {
                            "id": question["id"],
                            "type": normalize_question_type(question["type"]),
                            "question": question["question"],
                            "answer": question["answer"],
                            "image_url": question["image_url"] or "",
                            "price": question["price"] or "",
                            "description": question["description"] or "",
                        }
                        for question in question_rows
                    ],
                })
            return rounds
        finally:
            conn.close()


def reload_rounds_from_db():
    """Replace the in-memory round list with the database contents."""
    quiz_state["rounds"] = load_rounds()


def persist_rounds():
    """Write the in-memory rounds and questions to SQLite."""
    with _db_lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                _replace_rounds(conn, quiz_state["rounds"])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()


def load_standby_settings():
    """Read the standby screen config from app_meta, falling back to defaults."""
    with _db_lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (STANDBY_META_KEY,),
            ).fetchone()
        finally:
            conn.close()

    settings = dict(DEFAULT_STANDBY_SETTINGS)
    if row is not None:
        try:
            stored = json.loads(row["value"])
        except (ValueError, TypeError):
            stored = {}
        if isinstance(stored, dict):
            for key in DEFAULT_STANDBY_SETTINGS:
                value = stored.get(key)
                if isinstance(value, str):
                    settings[key] = value
    return settings


def persist_standby_settings():
    """Write the in-memory standby screen config to app_meta."""
    payload = json.dumps(quiz_state.get("standby_settings", DEFAULT_STANDBY_SETTINGS))
    with _db_lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO app_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (STANDBY_META_KEY, payload),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()


def load_teams():
    """Read teams and scores from app_meta, falling back to the defaults."""
    with _db_lock:
        conn = _connect()
        try:
            row = conn.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (TEAMS_META_KEY,),
            ).fetchone()
        finally:
            conn.close()

    def default_teams():
        return [dict(team) for team in DEFAULT_TEAMS]

    if row is None:
        return default_teams()
    try:
        stored = json.loads(row["value"])
    except (ValueError, TypeError):
        return default_teams()
    if not isinstance(stored, list):
        return default_teams()

    teams = []
    for entry in stored:
        if not isinstance(entry, dict):
            continue
        team_id = entry.get("id")
        if not isinstance(team_id, str) or not team_id:
            continue
        try:
            score = max(0, int(entry.get("score", 0)))
        except (ValueError, TypeError):
            score = 0
        stored_round_scores = entry.get("round_scores")
        round_scores = {}
        if isinstance(stored_round_scores, dict):
            for key, value in stored_round_scores.items():
                try:
                    round_scores[str(key)] = max(0, int(value))
                except (ValueError, TypeError):
                    pass
        teams.append({
            "id": team_id,
            "name": str(entry.get("name") or f"Team {len(teams) + 1}"),
            "color": str(entry.get("color") or DEFAULT_TEAM_COLORS[len(teams) % len(DEFAULT_TEAM_COLORS)]),
            "score": score,
            "round_scores": round_scores,
            "selfie_image": str(entry.get("selfie_image") or ""),
        })
    return teams


def persist_teams():
    """Write the in-memory teams and scores to app_meta."""
    payload = json.dumps(quiz_state.get("teams", []))
    with _db_lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    INSERT INTO app_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (TEAMS_META_KEY, payload),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()


init_db()
reload_rounds_from_db()
quiz_state["standby_settings"] = load_standby_settings()
quiz_state["teams"] = load_teams()



def _preferred_lan_ip():
    """Best-effort local LAN IP for QR links (avoid 0.0.0.0/127.0.0.1)."""
    # UDP connect trick (no packets sent) gives the interface IP used for outbound traffic.
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 80))
            ip = (s.getsockname()[0] or '').strip()
        finally:
            s.close()
        if ip and not ip.startswith('127.') and ip != '0.0.0.0':
            return ip
    except Exception:
        pass

    candidates = []
    try:
        host_name = socket.gethostname()
        _name, _aliases, ips = socket.gethostbyname_ex(host_name)
        candidates.extend([ip for ip in ips if ip and not ip.startswith('127.') and ip != '0.0.0.0'])
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith('127.') and ip != '0.0.0.0' and ip not in candidates:
                candidates.append(ip)
    except Exception:
        pass
    # Prefer common private LAN ranges.
    for ip in candidates:
        if ip.startswith(('192.168.', '10.', '172.16.', '172.17.', '172.18.', '172.19.', '172.2', '172.30.', '172.31.')):
            return ip
    return candidates[0] if candidates else '127.0.0.1'


def _selfie_submit_url():
    """Build /submitselfie URL using the device's actual LAN IP (never 0.0.0.0/localhost)."""
    host = (request.host or '').strip()
    port = host.rsplit(':', 1)[1] if ':' in host else str(request.environ.get('SERVER_PORT') or '5000')
    if not port or not port.isdigit():
        port = '5000'
    ip = _preferred_lan_ip()
    return f"http://{ip}:{port}/submitselfie"

def _compute_results(rounds, teams):
    """Compute final quiz statistics for the results screen."""
    total_rounds = len(rounds)
    total_questions = sum(len(r.get("questions", [])) for r in rounds)
    sorted_teams = sorted(teams, key=lambda t: (t.get("score", 0)), reverse=True)

    # Determine winner(s)
    if sorted_teams:
        top_score = sorted_teams[0].get("score", 0)
        winners = [t["name"] for t in sorted_teams if t.get("score", 0) == top_score and top_score > 0]
    else:
        winners = []

    # Best round per team
    best_rounds = []
    round_totals = {i: 0 for i in range(total_rounds)}

    for team in sorted_teams:
        t_round_scores = team.get("round_scores", {})
        best_r_name = None
        best_r_pts = 0
        for r_idx_str, pts in t_round_scores.items():
            try:
                r_idx = int(r_idx_str)
                if r_idx < total_rounds:
                    round_totals[r_idx] = round_totals.get(r_idx, 0) + pts
                    if pts > best_r_pts:
                        best_r_pts = pts
                        best_r_name = rounds[r_idx].get("name", f"Round {r_idx + 1}")
            except (ValueError, TypeError):
                pass

        # Fallback if points were awarded but not per-round
        if not best_r_name and team.get("score", 0) > 0 and total_rounds > 0:
            best_r_pts = team["score"]
            best_r_name = rounds[0].get("name", "Round 1")

        best_rounds.append({
            "team_id": team.get("id"),
            "team_name": team.get("name", "Unknown"),
            "team_color": team.get("color", "#3b82f6"),
            "best_round_name": best_r_name,
            "best_round_score": best_r_pts,
            "total_score": team.get("score", 0)
        })

    # Highest scoring round across all teams
    highest_round_name = None
    highest_round_pts = -1
    for r_idx, r_pts in round_totals.items():
        if r_pts > highest_round_pts and r_pts > 0:
            highest_round_pts = r_pts
            highest_round_name = rounds[r_idx].get("name", f"Round {r_idx + 1}")

    # Build per-round statistics
    round_stats = []
    for idx, r in enumerate(rounds):
        round_stats.append({
            "index": idx,
            "name": r.get("name", ""),
            "question_count": len(r.get("questions", [])),
            "accent_color": r.get("accent_color", "#e94560"),
            "logo_image": r.get("logo_image", ""),
            "total_points": round_totals.get(idx, 0)
        })

    winner_teams = [t for t in sorted_teams if t.get("name") in winners] if winners else []
    return {
        "teams_ranked": sorted_teams,
        "winners": winners,
        "winner_teams": winner_teams,
        "total_rounds": total_rounds,
        "total_questions": total_questions,
        "round_stats": round_stats,
        "best_rounds": best_rounds,
        "highest_scoring_round": {
            "name": highest_round_name,
            "score": highest_round_pts
        } if highest_round_name else None
    }


def get_current_state():
    """Return a dict summarising what the participant screen should show."""
    rounds = quiz_state["rounds"]
    ri = quiz_state["current_round_index"]
    qi = quiz_state["current_question_index"]
    standby = quiz_state.get("standby_settings", {
        "title": "Ultimate Quiz Show",
        "subtitle": "Get ready — the quiz is about to begin!",
    "logo_image": "/static/defaults/quiz_master_logo.svg",
        "background_image": "",
    })
    christmas_mode = quiz_state.get("christmas_mode", False)
    teams = quiz_state.get("teams", [])

    base = {
        "standby": standby,
        "christmas_mode": christmas_mode,
        "reveal_mode": quiz_state.get("reveal_mode", False),
        "show_selfie_qr": quiz_state.get("show_selfie_qr", False),
        "selfie_url": _selfie_submit_url(),
        "sound_test": quiz_state.get("sound_test", {"id": 0, "sound": ""}),
        "teams": teams,
    }

    # Results screen takes priority over all other modes
    if quiz_state.get("show_results", False):
        results = _compute_results(rounds, teams)
        return {
            **base,
            "mode": "results",
            "results": results,
        }

    if quiz_state.get("show_selfie_qr", False):
        return {
            **base,
            "mode": "selfie_qr",
            "selfie_url": _selfie_submit_url(),
        }

    if not rounds or ri >= len(rounds):
        return {**base, "mode": "idle"}

    if not quiz_state.get("show_question", False) and not quiz_state.get("show_round_title", False):
        return {**base, "mode": "idle"}

    rnd = rounds[ri]
    questions = rnd.get("questions", [])

    if quiz_state.get("show_round_title", False):
        return {
            **base,
            "mode": "round_title",
            "round_index": ri,
            "round_number": ri + 1,
            "total_rounds": len(rounds),
            "round_name": rnd.get("name", f"Round {ri + 1}"),
            "total_questions": len(questions),
            "round_theme": {
                "bg_color": rnd.get("bg_color", "#1a1a2e"),
                "accent_color": rnd.get("accent_color", "#e94560"),
                "text_color": rnd.get("text_color", "#ffffff"),
                "background_image": rnd.get("background_image", ""),
                "logo_image": rnd.get("logo_image", ""),
            }
        }

    if qi >= len(questions):
        return {**base, "mode": "idle"}

    q = questions[qi]
    return {
        **base,
        "mode": "question",
        "answer_revealed": quiz_state["answer_revealed"],
        "round_index": ri,
        "question_index": qi,
        "question_number": qi + 1,
        "total_questions": len(questions),
        "round_name": rnd.get("name", ""),
        "question_type": normalize_question_type(q.get("type")),
        "question_text": q.get("question", ""),
        "question_image": q.get("image_url", ""),
        "question_price": q.get("price", ""),
        "question_description": q.get("description", ""),
        "answer_text": q.get("answer", "") if quiz_state["answer_revealed"] else "",
        "last_score_action": quiz_state.get("last_score_action"),
        "round_theme": {
            "bg_color": rnd.get("bg_color", "#1a1a2e"),
            "accent_color": rnd.get("accent_color", "#e94560"),
            "text_color": rnd.get("text_color", "#ffffff"),
            "background_image": rnd.get("background_image", ""),
            "logo_image": rnd.get("logo_image", ""),
        }
    }


# ── Routes: Participant display ───────────────────────────────────────────────

@app.route("/")
def participant():
    return render_template("participant.html")


@app.route("/api/state")
def api_state():
    return jsonify(get_current_state())


# ── Routes: Quizmaster ───────────────────────────────────────────────────────

@app.route("/quizmaster")
def quizmaster():
    return render_template("quizmaster.html", state=quiz_state)


@app.route("/api/quiz_state")
def api_quiz_state():
    """Full state for quizmaster panel."""
    return jsonify(quiz_state)


@app.route("/api/ha/script/<name>", methods=["POST"])
def ha_script_api(name):
    """Call a configured Home Assistant script (used by the quizmaster buttons)."""
    entity_id = resolve_script(name)
    if not entity_id:
        return jsonify({"ok": False, "error": f"Unknown script '{name}'"}), 404

    if call_home_assistant_script(name):
        return jsonify({"ok": True, "script": entity_id})

    if not home_assistant_configured():
        return jsonify({
            "ok": False,
            "script": entity_id,
            "error": "Home Assistant is not configured (set url and token in config.json)",
        })
    return jsonify({
        "ok": False,
        "script": entity_id,
        "error": "Home Assistant script call failed",
    })


@app.route("/api/advance", methods=["POST"])
def advance():
    """Advance to the next question or round title slide."""
    rounds = quiz_state["rounds"]
    if not rounds:
        return jsonify({"ok": False, "error": "No rounds configured"})

    ri = quiz_state["current_round_index"]
    qi = quiz_state["current_question_index"]

    # If results screen is showing, stay on it (use /api/reset to exit)
    if quiz_state.get("show_results", False):
        return jsonify({"ok": True, "state": get_current_state()})

    # If currently showing the selfie QR slide -> show first round title slide
    if quiz_state.get("show_selfie_qr", False):
        quiz_state["show_selfie_qr"] = False
        quiz_state["show_round_title"] = True
        quiz_state["show_question"] = False
        quiz_state["current_round_index"] = 0
        quiz_state["current_question_index"] = 0
        quiz_state["answer_revealed"] = False
        trigger_event("round_title")
        return jsonify({"ok": True, "state": get_current_state()})

    if ri >= len(rounds):
        return jsonify({"ok": False, "error": "No more rounds"})

    rnd = rounds[ri]
    questions = rnd.get("questions", [])

    # If currently in standby/idle -> show selfie QR slide (before first round title)
    if not quiz_state["show_question"] and not quiz_state.get("show_round_title", False):
        quiz_state["show_selfie_qr"] = True
        quiz_state["show_round_title"] = False
        quiz_state["show_question"] = False
        quiz_state["current_round_index"] = 0
        quiz_state["current_question_index"] = 0
        quiz_state["answer_revealed"] = False
        return jsonify({"ok": True, "state": get_current_state()})

    # If currently showing a round title slide -> stop title slide and show Q1 of the round
    if quiz_state.get("show_round_title", False):
        quiz_state["show_round_title"] = False
        quiz_state["show_question"] = True
        quiz_state["current_question_index"] = 0
        quiz_state["answer_revealed"] = False
        return jsonify({"ok": True, "state": get_current_state()})

    # Currently showing a question -> advance to next question or next round title slide
    next_qi = qi + 1
    if next_qi < len(questions):
        quiz_state["current_question_index"] = next_qi
        quiz_state["answer_revealed"] = False
    else:
        # End of questions in this round -> advance to next round title slide (between rounds!)
        next_ri = ri + 1
        if next_ri < len(rounds):
            quiz_state["current_round_index"] = next_ri
            quiz_state["current_question_index"] = 0
            quiz_state["show_round_title"] = True
            quiz_state["show_question"] = False
            quiz_state["answer_revealed"] = False
            trigger_event("round_title")
        else:
            # Final round complete -> show results screen
            quiz_state["show_results"] = True
            quiz_state["show_question"] = False
            quiz_state["show_round_title"] = False
            quiz_state["answer_revealed"] = False

    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/previous", methods=["POST"])
def previous():
    """Go to the previous question, round title slide, or previous round."""
    rounds = quiz_state["rounds"]
    if not rounds:
        return jsonify({"ok": False, "error": "No rounds configured"})

    # If results screen is showing -> go back to last question of final round
    if quiz_state.get("show_results", False):
        last_ri = len(rounds) - 1
        last_questions = rounds[last_ri].get("questions", [])
        quiz_state["show_results"] = False
        quiz_state["current_round_index"] = last_ri
        quiz_state["current_question_index"] = max(0, len(last_questions) - 1)
        quiz_state["show_question"] = True
        quiz_state["show_round_title"] = False
        quiz_state["answer_revealed"] = False
        return jsonify({"ok": True, "state": get_current_state()})

    # If selfie QR screen is showing -> back to standby
    if quiz_state.get("show_selfie_qr", False):
        quiz_state["show_selfie_qr"] = False
        quiz_state["show_question"] = False
        quiz_state["show_round_title"] = False
        quiz_state["answer_revealed"] = False
        return jsonify({"ok": True, "state": get_current_state()})

    if not quiz_state["show_question"] and not quiz_state.get("show_round_title", False):
        return jsonify({"ok": False, "error": "Quiz not started"})

    ri = quiz_state["current_round_index"]
    qi = quiz_state["current_question_index"]

    if quiz_state.get("show_round_title", False):
        if ri > 0:
            # Go back to last question of previous round
            prev_ri = ri - 1
            prev_questions = rounds[prev_ri].get("questions", [])
            quiz_state["current_round_index"] = prev_ri
            quiz_state["current_question_index"] = max(0, len(prev_questions) - 1)
            quiz_state["show_round_title"] = False
            quiz_state["show_question"] = True
            quiz_state["answer_revealed"] = False
        else:
            # On Round 0 title slide -> Return to selfie QR slide
            quiz_state["show_round_title"] = False
            quiz_state["show_selfie_qr"] = True
            quiz_state["show_question"] = False
            quiz_state["answer_revealed"] = False
        return jsonify({"ok": True, "state": get_current_state()})

    if qi > 0:
        quiz_state["current_question_index"] = qi - 1
        quiz_state["answer_revealed"] = False
    else:
        # At first question of current round -> Return to current round's title slide!
        quiz_state["show_round_title"] = True
        quiz_state["show_question"] = False
        quiz_state["answer_revealed"] = False
        trigger_event("round_title")

    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/reveal_answer", methods=["POST"])
def reveal_answer():
    quiz_state["answer_revealed"] = True
    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/hide_answer", methods=["POST"])
def hide_answer():
    quiz_state["answer_revealed"] = False
    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/go_to", methods=["POST"])
def go_to():
    """Jump to a specific round/question or round title slide."""
    data = request.json or {}
    ri = int(data.get("round_index", 0))
    qi = int(data.get("question_index", 0))
    show_title = bool(data.get("round_title", False))
    rounds = quiz_state["rounds"]
    if ri < len(rounds):
        quiz_state["current_round_index"] = ri
        quiz_state["answer_revealed"] = False
        if show_title or qi < 0:
            quiz_state["show_round_title"] = True
            quiz_state["show_question"] = False
            quiz_state["show_selfie_qr"] = False
            quiz_state["current_question_index"] = 0
            trigger_event("round_title")
        elif qi < len(rounds[ri].get("questions", [])):
            quiz_state["current_question_index"] = qi
            quiz_state["show_question"] = True
            quiz_state["show_round_title"] = False
            quiz_state["show_selfie_qr"] = False
    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/reset", methods=["POST"])
def reset():
    quiz_state["current_round_index"] = 0
    quiz_state["current_question_index"] = 0
    quiz_state["answer_revealed"] = False
    quiz_state["show_question"] = False
    quiz_state["show_round_title"] = False
    quiz_state["show_selfie_qr"] = False
    quiz_state["show_results"] = False
    return jsonify({"ok": True})


@app.route("/api/show_selfie_qr", methods=["POST"])
def show_selfie_qr_api():
    """Toggle or force-show the selfie QR code slide."""
    data = request.get_json(silent=True) or {}
    if "enabled" in data:
        quiz_state["show_selfie_qr"] = bool(data["enabled"])
    else:
        quiz_state["show_selfie_qr"] = not quiz_state.get("show_selfie_qr", False)
    if quiz_state["show_selfie_qr"]:
        quiz_state["show_question"] = False
        quiz_state["show_round_title"] = False
        quiz_state["show_results"] = False
        quiz_state["answer_revealed"] = False
    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/show_results", methods=["POST"])
def show_results_api():
    """Toggle or force-show the final results screen."""
    data = request.get_json(silent=True) or {}
    if "enabled" in data:
        quiz_state["show_results"] = bool(data["enabled"])
    else:
        quiz_state["show_results"] = not quiz_state.get("show_results", False)
    if quiz_state["show_results"]:
        quiz_state["show_question"] = False
        quiz_state["show_round_title"] = False
        quiz_state["show_selfie_qr"] = False
        quiz_state["answer_revealed"] = False
    return jsonify({"ok": True, "state": get_current_state()})


@app.route("/api/christmas", methods=["GET", "POST"])
def toggle_christmas():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        if "enabled" in data:
            quiz_state["christmas_mode"] = bool(data["enabled"])
        else:
            quiz_state["christmas_mode"] = not quiz_state.get("christmas_mode", False)
    return jsonify({"ok": True, "christmas_mode": quiz_state.get("christmas_mode", False)})


@app.route("/api/settings/standby", methods=["GET", "POST"])
def standby_settings_api():
    if request.method == "POST":
        title = request.form.get("title")
        subtitle = request.form.get("subtitle")
        remove_logo = request.form.get("remove_logo") == "true"
        remove_background = request.form.get("remove_background") == "true"

        if title is not None and title.strip():
            quiz_state["standby_settings"]["title"] = title.strip()
        if subtitle is not None:
            quiz_state["standby_settings"]["subtitle"] = subtitle.strip()
        if remove_logo:
            quiz_state["standby_settings"]["logo_image"] = ""
        elif "logo_image" in request.files:
            file = request.files["logo_image"]
            url = save_file(file)
            if url:
                quiz_state["standby_settings"]["logo_image"] = url
        if remove_background:
            quiz_state["standby_settings"]["background_image"] = ""
        elif "background_image" in request.files:
            file = request.files["background_image"]
            url = save_file(file)
            if url:
                quiz_state["standby_settings"]["background_image"] = url

        persist_standby_settings()
        return jsonify({"ok": True, "standby": quiz_state["standby_settings"]})
    return jsonify(quiz_state.get("standby_settings", {}))


@app.route("/api/reveal_mode", methods=["GET", "POST"])
def toggle_reveal_mode():
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        if "enabled" in data:
            quiz_state["reveal_mode"] = bool(data["enabled"])
        else:
            quiz_state["reveal_mode"] = not quiz_state.get("reveal_mode", False)
    return jsonify({"ok": True, "reveal_mode": quiz_state.get("reveal_mode", False), "state": get_current_state()})


@app.route("/api/sound_test", methods=["POST"])
def sound_test_api():
    data = request.get_json(silent=True) or {}
    sound = str(data.get("sound", "")).strip()
    if sound not in {"jingle", "drumroll", "coin"}:
        return jsonify({"ok": False, "error": "Unknown test sound"}), 400
    current = quiz_state.get("sound_test") or {"id": 0, "sound": ""}
    quiz_state["sound_test"] = {"id": int(current.get("id", 0)) + 1, "sound": sound}
    return jsonify({"ok": True, "sound_test": quiz_state["sound_test"]})


# ── Routes: Teams management ──────────────────────────────────────────────────

@app.route("/api/teams", methods=["GET", "POST"])
def teams_api():
    if request.method == "POST":
        data = request.get_json(silent=True) or request.form.to_dict() or {}
        name = data.get("name", "").strip() or f"Team {len(quiz_state.get('teams', [])) + 1}"
        color = data.get("color", "").strip()
        if not color:
            color = DEFAULT_TEAM_COLORS[len(quiz_state.get("teams", [])) % len(DEFAULT_TEAM_COLORS)]
        try:
            score = int(data.get("score", 0))
        except (ValueError, TypeError):
            score = 0

        new_team = {
            "id": uuid.uuid4().hex,
            "name": name,
            "score": score,
            "color": color,
            "round_scores": {},
            "selfie_image": "",
        }
        quiz_state["teams"].append(new_team)
        persist_teams()
        return jsonify({"ok": True, "team": new_team, "teams": quiz_state["teams"]})
    return jsonify(quiz_state.get("teams", []))


@app.route("/api/teams/<team_id>", methods=["PUT", "DELETE"])
def team_detail_api(team_id):
    if request.method == "DELETE":
        quiz_state["teams"] = [t for t in quiz_state["teams"] if t["id"] != team_id]
        persist_teams()
        return jsonify({"ok": True, "teams": quiz_state["teams"]})

    # PUT
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    for team in quiz_state["teams"]:
        if team["id"] == team_id:
            if "name" in data and data["name"].strip():
                team["name"] = data["name"].strip()
            if "color" in data and data["color"].strip():
                team["color"] = data["color"].strip()
            if "selfie_image" in data:
                team["selfie_image"] = str(data.get("selfie_image") or "").strip()
            if "score" in data:
                try:
                    new_score = max(0, int(data["score"]))
                    diff = new_score - team.get("score", 0)
                    team["score"] = new_score
                    round_scores = team.setdefault("round_scores", {})
                    cur_ri = str(quiz_state.get("current_round_index", 0))
                    round_scores[cur_ri] = max(0, round_scores.get(cur_ri, 0) + diff)
                except (ValueError, TypeError):
                    pass
            persist_teams()
            return jsonify({"ok": True, "team": team, "teams": quiz_state["teams"]})
    return jsonify({"ok": False, "error": "Team not found"}), 404


@app.route("/api/teams/<team_id>/score", methods=["POST"])
def team_score_api(team_id):
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    for team in quiz_state["teams"]:
        if team["id"] == team_id:
            cur_ri = str(quiz_state.get("current_round_index", 0))
            round_scores = team.setdefault("round_scores", {})
            applied_delta = 0
            if "delta" in data:
                try:
                    delta = int(data["delta"])
                except (ValueError, TypeError):
                    delta = 0
                if delta != 0:
                    before = team.get("score", 0)
                    team["score"] = max(0, before + delta)
                    applied_delta = team["score"] - before
                    round_scores[cur_ri] = max(0, round_scores.get(cur_ri, 0) + applied_delta)
                    quiz_state["last_score_action"] = {
                        "team_id": team_id,
                        "delta": applied_delta,
                        "round_index": cur_ri,
                    }
            elif "score" in data:
                try:
                    new_score = max(0, int(data["score"]))
                except (ValueError, TypeError):
                    new_score = team.get("score", 0)
                diff = new_score - team.get("score", 0)
                team["score"] = new_score
                round_scores[cur_ri] = max(0, round_scores.get(cur_ri, 0) + diff)
                quiz_state["last_score_action"] = None
            persist_teams()
            return jsonify({
                "ok": True,
                "team": team,
                "teams": quiz_state["teams"],
                "last_score_action": quiz_state.get("last_score_action"),
            })
    return jsonify({"ok": False, "error": "Team not found"}), 404


@app.route("/api/teams/undo_score", methods=["POST"])
def undo_last_score():
    action = quiz_state.get("last_score_action")
    if not action:
        return jsonify({"ok": False, "error": "No score action to undo"}), 400

    team_id = action.get("team_id")
    delta = int(action.get("delta", 0) or 0)
    round_index = str(action.get("round_index", quiz_state.get("current_round_index", 0)))
    if delta == 0:
        quiz_state["last_score_action"] = None
        return jsonify({"ok": False, "error": "No score action to undo"}), 400

    for team in quiz_state["teams"]:
        if team["id"] == team_id:
            round_scores = team.setdefault("round_scores", {})
            team["score"] = max(0, team.get("score", 0) - delta)
            round_scores[round_index] = max(0, round_scores.get(round_index, 0) - delta)
            quiz_state["last_score_action"] = None
            persist_teams()
            return jsonify({"ok": True, "team": team, "teams": quiz_state["teams"], "last_score_action": None})
    quiz_state["last_score_action"] = None
    return jsonify({"ok": False, "error": "Team not found"}), 404


@app.route("/api/teams/reset_scores", methods=["POST"])
def reset_team_scores():
    for team in quiz_state["teams"]:
        team["score"] = 0
        team["round_scores"] = {}
    quiz_state["last_score_action"] = None
    persist_teams()
    return jsonify({"ok": True, "teams": quiz_state["teams"], "last_score_action": None})


# ── Routes: Quiz configuration ────────────────────────────────────────────────

@app.route("/api/upload", methods=["POST"])
def upload_file():
    """Upload a standalone media file (used for question images)."""
    file = request.files.get("file") or request.files.get("image")
    url = save_file(file)
    if not url:
        return jsonify({"ok": False, "error": "Unsupported or missing file"}), 400
    return jsonify({"ok": True, "url": url})


@app.route("/submitselfie")
def submit_selfie_page():
    return render_template("submit_selfie.html")


@app.route('/api/selfie_qr.svg')
def selfie_qr_svg():
    import qrcode
    import qrcode.image.svg
    from io import BytesIO
    url = _selfie_submit_url()
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=20, border=2)
    buf = BytesIO()
    img.save(buf)
    return app.response_class(buf.getvalue(), mimetype='image/svg+xml')


@app.route("/api/teams/selfie", methods=["POST"])
def upload_team_selfie():
    data = request.form.to_dict() or {}
    team_id = (data.get("team_id") or "").strip()
    if not team_id:
        return jsonify({"ok": False, "error": "Please select a team"}), 400
    team = next((t for t in quiz_state["teams"] if t["id"] == team_id), None)
    if not team:
        return jsonify({"ok": False, "error": "Team not found"}), 404

    file = request.files.get("file") or request.files.get("image") or request.files.get("selfie")
    url = save_file(file)
    if not url:
        return jsonify({"ok": False, "error": "Unsupported or missing image"}), 400

    team["selfie_image"] = url
    persist_teams()
    return jsonify({"ok": True, "team": team, "teams": quiz_state["teams"]})


@app.route("/api/teams/<team_id>/selfie", methods=["POST"])
def upload_team_selfie_by_id(team_id):
    team = next((t for t in quiz_state["teams"] if t["id"] == team_id), None)
    if not team:
        return jsonify({"ok": False, "error": "Team not found"}), 404
    file = request.files.get("file") or request.files.get("image") or request.files.get("selfie")
    url = save_file(file)
    if not url:
        return jsonify({"ok": False, "error": "Unsupported or missing image"}), 400
    team["selfie_image"] = url
    persist_teams()
    return jsonify({"ok": True, "team": team, "teams": quiz_state["teams"]})


@app.route("/api/teams/<team_id>/selfie", methods=["DELETE"])
def delete_team_selfie(team_id):
    team = next((t for t in quiz_state["teams"] if t["id"] == team_id), None)
    if not team:
        return jsonify({"ok": False, "error": "Team not found"}), 404
    team["selfie_image"] = ""
    persist_teams()
    return jsonify({"ok": True, "team": team, "teams": quiz_state["teams"]})


@app.route("/api/rounds", methods=["GET"])
def get_rounds():
    return jsonify(quiz_state["rounds"])


@app.route("/api/rounds", methods=["POST"])
def create_round():
    data = request.form.to_dict()
    new_round = {
        "id": uuid.uuid4().hex,
        "name": data.get("name", "New Round"),
        "bg_color": data.get("bg_color", "#1a1a2e"),
        "accent_color": data.get("accent_color", "#e94560"),
        "text_color": data.get("text_color", "#ffffff"),
        "background_image": "",
        "logo_image": "",
        "questions": [],
    }
    if "background_image" in request.files:
        url = save_file(request.files["background_image"])
        if url:
            new_round["background_image"] = url
    if "logo_image" in request.files:
        url = save_file(request.files["logo_image"])
        if url:
            new_round["logo_image"] = url

    quiz_state["rounds"].append(new_round)
    persist_rounds()
    return jsonify({"ok": True, "round": new_round})


@app.route("/api/rounds/<round_id>", methods=["PUT"])
def update_round(round_id):
    data = request.form.to_dict()
    for rnd in quiz_state["rounds"]:
        if rnd["id"] == round_id:
            rnd["name"] = data.get("name", rnd["name"])
            rnd["bg_color"] = data.get("bg_color", rnd["bg_color"])
            rnd["accent_color"] = data.get("accent_color", rnd["accent_color"])
            rnd["text_color"] = data.get("text_color", rnd["text_color"])
            if "background_image" in request.files:
                url = save_file(request.files["background_image"])
                if url:
                    rnd["background_image"] = url
            if "logo_image" in request.files:
                url = save_file(request.files["logo_image"])
                if url:
                    rnd["logo_image"] = url
            persist_rounds()
            return jsonify({"ok": True, "round": rnd})
    return jsonify({"ok": False, "error": "Round not found"}), 404


@app.route("/api/rounds/<round_id>", methods=["DELETE"])
def delete_round(round_id):
    quiz_state["rounds"] = [r for r in quiz_state["rounds"] if r["id"] != round_id]
    persist_rounds()
    return jsonify({"ok": True})


@app.route("/api/rounds/<round_id>/questions", methods=["POST"])
def add_question(round_id):
    data = request.json or {}
    for rnd in quiz_state["rounds"]:
        if rnd["id"] == round_id:
            q = new_question_record(
                data.get("question"),
                data.get("answer"),
                qtype=data.get("type", "standard"),
                image_url=data.get("image_url"),
                price=data.get("price"),
                description=data.get("description"),
            )
            if q["type"] == "price_is_right":
                q["answer"] = q["price"]
            rnd["questions"].append(q)
            persist_rounds()
            return jsonify({"ok": True, "question": q})
    return jsonify({"ok": False, "error": "Round not found"}), 404


@app.route("/api/rounds/<round_id>/questions/<question_id>", methods=["PUT"])
def update_question(round_id, question_id):
    data = request.json or {}
    for rnd in quiz_state["rounds"]:
        if rnd["id"] == round_id:
            for q in rnd["questions"]:
                if q["id"] == question_id:
                    if "type" in data:
                        q["type"] = normalize_question_type(data.get("type"))
                    for key in ("question", "answer", "image_url", "price", "description"):
                        if key in data:
                            q[key] = str(data.get(key) or "").strip()
                    if q["type"] == "price_is_right":
                        q["answer"] = q["price"]
                    persist_rounds()
                    return jsonify({"ok": True, "question": q})
    return jsonify({"ok": False, "error": "Not found"}), 404


@app.route("/api/rounds/<round_id>/questions/<question_id>", methods=["DELETE"])
def delete_question(round_id, question_id):
    for rnd in quiz_state["rounds"]:
        if rnd["id"] == round_id:
            rnd["questions"] = [q for q in rnd["questions"] if q["id"] != question_id]
            persist_rounds()
            return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Round not found"}), 404


@app.route("/api/rounds/<round_id>/import_csv", methods=["POST"])
def import_csv(round_id):
    target_round = None
    for rnd in quiz_state["rounds"]:
        if rnd["id"] == round_id:
            target_round = rnd
            break
    if not target_round:
        return jsonify({"ok": False, "error": "Round not found"}), 404

    content_str = ""
    if "file" in request.files:
        file = request.files["file"]
        if file.filename:
            try:
                content_str = file.read().decode("utf-8-sig", errors="replace")
            except Exception as e:
                return jsonify({"ok": False, "error": f"Failed to read file: {str(e)}"}), 400
    elif request.is_json:
        content_str = (request.json or {}).get("csv_text", "")
    else:
        content_str = request.form.get("csv_text", "")

    if not content_str.strip():
        return jsonify({"ok": False, "error": "No CSV content provided"}), 400

    replace_existing = request.form.get("replace") == "true" or (request.is_json and (request.json or {}).get("replace") is True)

    try:
        reader = csv.reader(io.StringIO(content_str))
        rows = [row for row in reader if any(field.strip() for field in row)]
    except Exception as e:
        return jsonify({"ok": False, "error": f"Invalid CSV format: {str(e)}"}), 400

    if not rows:
        return jsonify({"ok": False, "error": "CSV is empty"}), 400

    # Detect header row: check if first row contains "question" or "answer"
    first_row = [col.strip().lower() for col in rows[0]]
    start_idx = 0
    q_col, a_col = 0, 1

    if len(first_row) >= 2:
        if "question" in first_row[0] or "q" == first_row[0]:
            start_idx = 1
            q_col = 0
            for idx, col in enumerate(first_row):
                if "answer" in col or "a" == col or "ans" in col:
                    a_col = idx
                    break
        elif "question" in first_row and "answer" in first_row:
            start_idx = 1
            q_col = first_row.index("question")
            a_col = first_row.index("answer")

    new_questions = []
    for row in rows[start_idx:]:
        if len(row) <= max(q_col, a_col):
            if len(row) > 0 and row[0].strip():
                new_questions.append(new_question_record(
                    row[0].strip(),
                    row[1].strip() if len(row) > 1 else "",
                ))
            continue

        q_val = row[q_col].strip()
        a_val = row[a_col].strip()
        if q_val:
            new_questions.append(new_question_record(q_val, a_val))

    if not new_questions:
        return jsonify({"ok": False, "error": "No valid questions found in CSV"}), 400

    if replace_existing:
        target_round["questions"] = new_questions
    else:
        target_round["questions"].extend(new_questions)

    persist_rounds()
    return jsonify({
        "ok": True,
        "imported_count": len(new_questions),
        "total_questions": len(target_round["questions"]),
        "questions": target_round["questions"]
    })


@app.route("/api/rounds/reorder", methods=["POST"])
def reorder_rounds():
    data = request.get_json(silent=True) or {}
    rounds = quiz_state["rounds"]
    current_round_id = None
    if 0 <= quiz_state.get("current_round_index", 0) < len(rounds):
        current_round_id = rounds[quiz_state["current_round_index"]].get("id")

    order = data.get("order")
    if isinstance(order, list):
        id_map = {r["id"]: r for r in rounds}
        new_rounds = [id_map[i] for i in order if i in id_map]
        # Append any rounds missing from order to avoid accidental loss.
        seen = {r["id"] for r in new_rounds}
        for r in rounds:
            if r["id"] not in seen:
                new_rounds.append(r)
        quiz_state["rounds"] = new_rounds
    else:
        round_id = data.get("round_id")
        direction = str(data.get("direction", "")).lower()
        idx = next((i for i, r in enumerate(rounds) if r["id"] == round_id), None)
        if idx is None or direction not in ("up", "down"):
            return jsonify({"ok": False, "error": "Invalid reorder request"}), 400
        new_idx = idx - 1 if direction == "up" else idx + 1
        if new_idx < 0 or new_idx >= len(rounds):
            return jsonify({"ok": False, "error": "Round cannot move further"}), 400
        rounds[idx], rounds[new_idx] = rounds[new_idx], rounds[idx]
        quiz_state["rounds"] = rounds

    if current_round_id is not None:
        for i, r in enumerate(quiz_state["rounds"]):
            if r.get("id") == current_round_id:
                quiz_state["current_round_index"] = i
                break
    if quiz_state["current_round_index"] >= len(quiz_state["rounds"]):
        quiz_state["current_round_index"] = max(0, len(quiz_state["rounds"]) - 1)
        quiz_state["current_question_index"] = 0

    persist_rounds()
    return jsonify({"ok": True, "rounds": quiz_state["rounds"]})


if __name__ == "__main__":
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    debug = os.environ.get("QUIZ_DEBUG", "").lower() in {"1", "true", "yes"}
    app.run(debug=debug, host="0.0.0.0", port=5000)
