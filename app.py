#!/usr/bin/env python3
"""RL Final Project Showcase: registration, browsing and voting for ECE 414 / ECE 517."""
import argparse
import csv
import io
import math
import os
import random
import re
import secrets
import socket
import sqlite3
import threading
import time
import uuid
from datetime import timedelta
from functools import wraps

from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, send_from_directory, session, url_for)

# ---------------------------------------------------------------- config
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.environ.get("SHOWCASE_DATA", os.path.join(BASE_DIR, "data")))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "showcase.db")

NUM_GROUPS = int(os.environ.get("NUM_GROUPS", "4"))
EXPECTED_STUDENTS = int(os.environ.get("EXPECTED_STUDENTS", "36"))
MAX_VIDEO_MB = int(os.environ.get("MAX_VIDEO_MB", "50"))
VOTES_PER_STUDENT = int(os.environ.get("VOTES_PER_STUDENT", "8"))
MAX_TITLE_WORDS = 20
MAX_CAPTION_WORDS = 30
MAX_INTRO_WORDS = 120
MAX_UPLOAD_MB = 95  # Cloudflare's free tunnel accepts at most 100 MB per request

COURSES = {
    "414": {"code": "ECE 414", "name": "Intro to Reinforcement Learning", "level": "Undergraduate"},
    "517": {"code": "ECE 517", "name": "Reinforcement Learning", "level": "Graduate"},
}
ALLOWED = {
    "cover": {"png", "jpg", "jpeg", "webp"},
    "video": {"mp4", "webm", "mov", "m4v"},
    "poster": {"pdf", "png", "jpg", "jpeg"},
}
# login = registered name + a 2-character code: one number and one letter, e.g. "7K"
CODE_DIGITS = "23456789"
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
MAX_LOGIN_FAILS, LOCK_SECONDS = 5, 600
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

os.makedirs(UPLOAD_DIR, exist_ok=True)


def _load_admin_password():
    """ADMIN_PASSWORD from the environment, else a random one generated once and kept in data/."""
    if os.environ.get("ADMIN_PASSWORD"):
        return os.environ["ADMIN_PASSWORD"]
    path = os.path.join(DATA_DIR, "admin_password")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_urlsafe(9))
        os.chmod(path, 0o600)
    with open(path) as f:
        return f.read().strip()


ADMIN_PASSWORD = _load_admin_password()  # creates data/admin_password on first start


def _load_secret():
    path = os.path.join(DATA_DIR, "secret_key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_load_secret(),
    MAX_CONTENT_LENGTH=MAX_UPLOAD_MB * 1024 * 1024,
    PERMANENT_SESSION_LIFETIME=timedelta(days=180),
    SESSION_COOKIE_SAMESITE="Lax",
)
assign_lock = threading.Lock()

# ---------------------------------------------------------------- database
SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    course      TEXT NOT NULL,
    title       TEXT NOT NULL,
    group_no    INTEGER NOT NULL,
    group_pref  INTEGER NOT NULL DEFAULT 0,
    cover       TEXT NOT NULL,
    caption     TEXT NOT NULL DEFAULT '',
    intro       TEXT NOT NULL DEFAULT '',
    video       TEXT,
    poster      TEXT,
    poster_caption TEXT NOT NULL DEFAULT '',
    login_key   TEXT NOT NULL,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS votes (
    voter_id    INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    target_id   INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (voter_id, target_id)
);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
"""


def init_db():
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    # upgrade databases created by earlier versions
    have = {r[1] for r in con.execute("PRAGMA table_info(students)")}
    for col in ("caption", "intro", "poster_caption"):
        if col not in have:
            con.execute(f"ALTER TABLE students ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    for k, v in {"current_group": "0", "voting_open": "1", "results_public": "0"}.items():
        con.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (k, v))
    con.commit()
    con.close()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH, timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


@app.teardown_appcontext
def _close_db(_exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def get_state():
    rows = dict(db().execute("SELECT k, v FROM settings").fetchall())
    return {"current_group": int(rows.get("current_group", 0)),
            "voting_open": rows.get("voting_open", "1") == "1",
            "results_public": rows.get("results_public", "0") == "1"}


def set_setting(k, v):
    db().execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v)))
    db().commit()


# ---------------------------------------------------------------- groups
def group_counts(con):
    counts = {n: {"total": 0, "414": 0, "517": 0} for n in range(1, NUM_GROUPS + 1)}
    for r in con.execute("SELECT group_no, course, COUNT(*) AS c FROM students GROUP BY group_no, course"):
        if r["group_no"] in counts:
            counts[r["group_no"]]["total"] += r["c"]
            counts[r["group_no"]][r["course"]] = r["c"]
    return counts


def pick_group(con, course, pref):
    """Honor a preference while that group is under its fair share; otherwise
    put the student in the smallest group, mixing 414/517 as evenly as possible."""
    counts = group_counts(con)
    n_after = sum(c["total"] for c in counts.values()) + 1
    cap = math.ceil(max(EXPECTED_STUDENTS, n_after) / NUM_GROUPS)
    if pref in counts and counts[pref]["total"] < cap:
        return pref
    low = min(c["total"] for c in counts.values())
    cands = [n for n, c in counts.items() if c["total"] == low]
    low_course = min(counts[n][course] for n in cands)
    cands = [n for n in cands if counts[n][course] == low_course]
    return random.choice(cands)


def rebalance(con):
    """Move students from the largest to the smallest group until sizes differ by <= 1.
    Students who were randomly assigned are moved before those who chose their group."""
    moved = 0
    while True:
        counts = group_counts(con)
        big = max(counts, key=lambda n: counts[n]["total"])
        small = min(counts, key=lambda n: counts[n]["total"])
        if counts[big]["total"] - counts[small]["total"] <= 1:
            break
        row = con.execute(
            "SELECT id FROM students WHERE group_no = ? ORDER BY (group_pref = group_no), RANDOM() LIMIT 1",
            (big,)).fetchone()
        con.execute("UPDATE students SET group_no = ? WHERE id = ?", (small, row["id"]))
        moved += 1
    con.commit()
    return moved


# ---------------------------------------------------------------- uploads
class UploadError(Exception):
    pass


def save_upload(fs, kind):
    if fs is None or not fs.filename:
        return None
    ext = fs.filename.rsplit(".", 1)[-1].lower() if "." in fs.filename else ""
    if ext not in ALLOWED[kind]:
        nice = {"cover": "Cover image", "video": "Video", "poster": "Poster"}[kind]
        raise UploadError(f"{nice} must be one of: {', '.join(sorted(ALLOWED[kind]))}.")
    name = f"{kind}_{uuid.uuid4().hex[:16]}.{ext}"
    path = os.path.join(UPLOAD_DIR, name)
    fs.save(path)
    if kind == "video":
        size_mb = os.path.getsize(path) / (1024 * 1024)
        if size_mb > MAX_VIDEO_MB:
            os.remove(path)
            raise UploadError(f"Your video is {size_mb:.0f} MB. The limit is {MAX_VIDEO_MB} MB; "
                              "please export it at a lower resolution or compress it.")
    return name


def remove_file(name):
    if name:
        try:
            os.remove(os.path.join(UPLOAD_DIR, name))
        except OSError:
            pass


# ---------------------------------------------------------------- auth helpers
def current_user():
    if "me" not in g:
        g.me = None
        sid = session.get("sid")
        if sid:
            g.me = db().execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
            if g.me is None:
                session.pop("sid", None)
    return g.me


def norm_name(name):
    return " ".join(name.lower().split())


def norm_code(code):
    code = "".join(code.split()).upper()
    if len(code) == 2 and code[0].isalpha() and code[1].isdigit():  # accept "K7" for "7K"
        code = code[1] + code[0]
    return code


def new_login_code(con, name):
    """A number+letter code that no other student with the same name has."""
    taken = {r[0] for r in con.execute("SELECT login_key FROM students WHERE lower(name) = ?", (norm_name(name),))}
    while True:
        code = secrets.choice(CODE_DIGITS) + secrets.choice(CODE_LETTERS)
        if code not in taken:
            return code


login_fails = {}  # normalized name -> timestamps of recent failed logins (in memory)


def is_admin():
    return bool(session.get("admin"))


def viewer_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not current_user() and not is_admin():
            return redirect(url_for("register"))
        return fn(*a, **kw)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not is_admin():
            return redirect(url_for("admin"))
        return fn(*a, **kw)
    return wrapper


def my_votes():
    """Set of project ids the logged-in student has voted for."""
    me = current_user()
    if not me:
        return set()
    if "my_votes" not in g:
        g.my_votes = {r[0] for r in db().execute("SELECT target_id FROM votes WHERE voter_id = ?", (me["id"],))}
    return g.my_votes


@app.context_processor
def _inject():
    return {"me": current_user(), "is_admin": is_admin(), "state": get_state(),
            "courses": COURSES, "num_groups": NUM_GROUPS, "votes_total": VOTES_PER_STUDENT,
            "my_votes": my_votes(), "max_words": MAX_TITLE_WORDS,
            "max_caption": MAX_CAPTION_WORDS, "max_intro": MAX_INTRO_WORDS, "max_video_mb": MAX_VIDEO_MB}


@app.template_filter("num")
def _num(sid):
    return f"#{int(sid):02d}"


@app.template_filter("is_pdf")
def _is_pdf(name):
    return bool(name) and name.lower().endswith(".pdf")


@app.after_request
def _headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.errorhandler(413)
def _too_large(_e):
    flash(f"Upload too large (limit {MAX_UPLOAD_MB} MB in total). Please compress your video.", "error")
    return redirect(request.referrer or url_for("index"))


# ---------------------------------------------------------------- form parsing
def parse_common(form):
    name = " ".join(form.get("name", "").split())
    title = " ".join(form.get("title", "").split())
    errors = []
    if not name or len(name) > 80:
        errors.append("Please enter your name.")
    if not title:
        errors.append("Please enter a project name.")
    elif len(title.split()) > MAX_TITLE_WORDS:
        errors.append(f"Project name must be {MAX_TITLE_WORDS} words or fewer.")
    elif len(title) > 200:
        errors.append("Project name is too long.")
    extra = {
        "caption": " ".join(form.get("caption", "").split()),
        "poster_caption": " ".join(form.get("poster_caption", "").split()),
        # keep the student's line breaks in the intro, drop extra blank lines
        "intro": re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(l.split()) for l in form.get("intro", "").splitlines())).strip(),
    }
    if len(extra["caption"].split()) > MAX_CAPTION_WORDS or len(extra["caption"]) > 300:
        errors.append(f"The comment under the cover must be {MAX_CAPTION_WORDS} words or fewer.")
    if len(extra["poster_caption"].split()) > MAX_CAPTION_WORDS or len(extra["poster_caption"]) > 300:
        errors.append(f"The comment under the poster must be {MAX_CAPTION_WORDS} words or fewer.")
    if not extra["intro"]:
        errors.append("Please write a short intro for your project.")
    elif len(extra["intro"].split()) > MAX_INTRO_WORDS or len(extra["intro"]) > 1500:
        errors.append(f"The intro must be {MAX_INTRO_WORDS} words or fewer.")
    return name, title, extra, errors


# ---------------------------------------------------------------- student pages
@app.route("/")
@viewer_required
def index():
    con = db()
    st = get_state()
    rows = con.execute("SELECT * FROM students ORDER BY id").fetchall()
    order = list(range(1, NUM_GROUPS + 1))
    if st["current_group"] in order:
        order.remove(st["current_group"])
        order.insert(0, st["current_group"])
    groups = [{"no": n, "live": n == st["current_group"],
               "items": [r for r in rows if r["group_no"] == n]} for n in order]
    return render_template("index.html", groups=groups, total=len(rows))


@app.route("/p/<int:sid>")
@viewer_required
def project(sid):
    s = db().execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    celebrate = session.pop("celebrate", None) == sid
    me = current_user()
    show_code = bool(me and me["id"] == sid and session.pop("show_code", False))
    return render_template("project.html", s=s, celebrate=celebrate, show_code=show_code)


@app.post("/p/<int:sid>/vote")
def vote(sid):
    """Each student has VOTES_PER_STUDENT tickets, at most one per project (own project allowed).
    Votes are final: there is no way to take one back."""
    me = current_user()
    if not me:
        return redirect(url_for("register"))
    con = db()
    if con.execute("SELECT 1 FROM students WHERE id = ?", (sid,)).fetchone() is None:
        abort(404)
    if not get_state()["voting_open"]:
        flash("Voting is closed.", "error")
        return redirect(url_for("project", sid=sid) + "#vote")
    with assign_lock:
        used = my_votes()
        if sid in used:
            flash(f"You already voted for {_num(sid)}.", "error")
        elif len(used) >= VOTES_PER_STUDENT:
            flash(f"You've used all {VOTES_PER_STUDENT} votes.", "error")
        else:
            con.execute("INSERT OR IGNORE INTO votes (voter_id, target_id) VALUES (?, ?)", (me["id"], sid))
            con.commit()
            session["celebrate"] = sid  # fireworks on the next page load
            left = VOTES_PER_STUDENT - len(used) - 1
            flash(f"Voted for {_num(sid)}! " + (f"{left} vote(s) left. Please use all {VOTES_PER_STUDENT}."
                                                if left else "All votes used. Thank you!"), "ok")
    g.pop("my_votes", None)
    return redirect(url_for("project", sid=sid) + "#vote")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("index"))
    form = request.form if request.method == "POST" else {}
    if request.method == "POST":
        name, title, extra, errors = parse_common(form)
        email = form.get("email", "").strip().lower()
        course = form.get("course", "")
        try:
            pref = int(form.get("group_pref") or 0)
        except ValueError:
            pref = 0
        if not 0 <= pref <= NUM_GROUPS:
            pref = 0
        if not EMAIL_RE.match(email) or len(email) > 120:
            errors.append("Please enter a valid email.")
        if course not in COURSES:
            errors.append("Please choose ECE 414 or ECE 517.")
        cover_fs = request.files.get("cover")
        if cover_fs is None or not cover_fs.filename:
            errors.append("Please upload a cover image.")
        if not errors and db().execute("SELECT 1 FROM students WHERE email = ?", (email,)).fetchone():
            errors.append("This email is already registered. Use “Log in” instead.")

        files = {}
        if not errors:
            try:
                for kind in ("cover", "video", "poster"):
                    files[kind] = save_upload(request.files.get(kind), kind)
            except UploadError as e:
                errors.append(str(e))
                for n in files.values():
                    remove_file(n)

        if not errors:
            con = db()
            with assign_lock:
                grp = pick_group(con, course, pref)
                key = new_login_code(con, name)
                try:
                    cur = con.execute(
                        "INSERT INTO students (name, email, course, title, group_no, group_pref, "
                        "cover, caption, intro, video, poster, poster_caption, login_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (name, email, course, title, grp, pref, files["cover"], extra["caption"], extra["intro"],
                         files["video"], files["poster"], extra["poster_caption"], key))
                    con.commit()
                except sqlite3.IntegrityError:
                    for n in files.values():
                        remove_file(n)
                    errors.append("This email is already registered. Use “Log in” instead.")
            if not errors:
                session.clear()
                session.permanent = True
                session["sid"] = cur.lastrowid
                flash(f"Welcome! You are {_num(cur.lastrowid)} in Group {grp}.", "ok")
                session["show_code"] = True
                return redirect(url_for("project", sid=cur.lastrowid))
        for e in errors:
            flash(e, "error")
    return render_template("form.html", mode="register", form=form)


@app.route("/edit", methods=["GET", "POST"])
def edit():
    me = current_user()
    if not me:
        return redirect(url_for("register"))
    form = request.form if request.method == "POST" else dict(me)
    if request.method == "POST":
        name, title, extra, errors = parse_common(request.form)
        if not errors and norm_name(name) != norm_name(me["name"]) and db().execute(
                "SELECT 1 FROM students WHERE lower(name) = ? AND login_key = ? AND id != ?",
                (norm_name(name), me["login_key"], me["id"])).fetchone():
            errors.append("Another student with this name has the same login code. Ask the TA to change your name.")
        new = {}
        if not errors:
            try:
                for kind in ("cover", "video", "poster"):
                    new[kind] = save_upload(request.files.get(kind), kind)
            except UploadError as e:
                errors.append(str(e))
                for n in new.values():
                    remove_file(n)
        if not errors:
            vals = {"name": name, "title": title, **extra}
            old_files = []
            for kind in ("cover", "video", "poster"):
                if new.get(kind):
                    vals[kind] = new[kind]
                    old_files.append(me[kind])
                elif kind != "cover" and request.form.get(f"remove_{kind}"):
                    vals[kind] = None
                    old_files.append(me[kind])
            sets = ", ".join(f"{k} = ?" for k in vals)
            db().execute(f"UPDATE students SET {sets} WHERE id = ?", (*vals.values(), me["id"]))
            db().commit()
            for n in old_files:
                remove_file(n)
            flash("Saved.", "ok")
            return redirect(url_for("project", sid=me["id"]))
        for e in errors:
            flash(e, "error")
    return render_template("form.html", mode="edit", form=form, s=me)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = norm_name(request.form.get("name", ""))
        code = norm_code(request.form.get("code", ""))
        now = time.time()
        fails = [t for t in login_fails.get(name, []) if now - t < LOCK_SECONDS]
        if len(fails) >= MAX_LOGIN_FAILS:
            flash("Too many wrong tries for this name. Wait 10 minutes or ask the TA for your code.", "error")
            return render_template("login.html", name=request.form.get("name", ""))
        for row in db().execute("SELECT id, login_key FROM students WHERE lower(name) = ?", (name,)):
            if secrets.compare_digest(row["login_key"].encode(), code.encode()):
                login_fails.pop(name, None)
                session.clear()
                session.permanent = True
                session["sid"] = row["id"]
                return redirect(url_for("index"))
        login_fails[name] = fails + [now]
        flash("Name and code don't match. Use the name you registered with; ask the TA if you lost your code.", "error")
        return render_template("login.html", name=request.form.get("name", ""))
    return render_template("login.html", name="")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("register"))


@app.route("/uploads/<path:fname>")
@viewer_required
def uploads(fname):
    return send_from_directory(UPLOAD_DIR, fname, max_age=3600)


@app.route("/results")
@viewer_required
def results():
    st = get_state()
    if not st["results_public"] and not is_admin():
        flash("Results will appear here after voting ends.", "error")
        return redirect(url_for("index"))
    con = db()
    rows = con.execute(
        "SELECT s.id, s.name, s.title, s.course, COUNT(v.voter_id) AS votes FROM students s "
        "LEFT JOIN votes v ON v.target_id = s.id GROUP BY s.id ORDER BY votes DESC, s.id").fetchall()
    # one ranking for everyone (414 and 517 together)
    top = max([r["votes"] for r in rows] + [1])
    items, rank, prev = [], 0, None
    for i, r in enumerate(rows):
        if r["votes"] != prev:  # ties share a rank
            rank, prev = i + 1, r["votes"]
        items.append({**dict(r), "rank": rank, "pct": 100 * r["votes"] / top})
    voters = con.execute("SELECT COUNT(DISTINCT voter_id) FROM votes").fetchone()[0]
    total = con.execute("SELECT COUNT(*) FROM votes").fetchone()[0]
    return render_template("results.html", items=items, voters=voters, total=total, preview=not st["results_public"])


@app.route("/api/state")
def api_state():
    return jsonify(get_state())


# ---------------------------------------------------------------- admin
@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST" and not is_admin():
        # re-read each time, so editing data/admin_password takes effect without a restart
        if secrets.compare_digest(request.form.get("password", "").encode(), _load_admin_password().encode()):
            session["admin"] = True
            session.permanent = True
            return redirect(url_for("admin"))
        flash("Wrong password.", "error")
    if not is_admin():
        return render_template("admin_login.html")

    con = db()
    results = con.execute(
        "SELECT s.*, COUNT(v.voter_id) AS votes FROM students s "
        "LEFT JOIN votes v ON v.target_id = s.id GROUP BY s.id ORDER BY votes DESC, s.id").fetchall()
    roster = con.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM votes WHERE voter_id = s.id) AS used "
        "FROM students s ORDER BY s.group_no, s.id").fetchall()
    done = sum(1 for r in roster if r["used"] >= VOTES_PER_STUDENT)
    started = sum(1 for r in roster if 0 < r["used"] < VOTES_PER_STUDENT)
    return render_template("admin.html", results=results, roster=roster,
                           counts=group_counts(con), done=done, started=started)


@app.post("/admin/state")
@admin_required
def admin_state():
    if "current_group" in request.form:
        n = int(request.form["current_group"])
        if 0 <= n <= NUM_GROUPS:
            set_setting("current_group", n)
    if "voting_open" in request.form:
        set_setting("voting_open", "1" if request.form["voting_open"] == "1" else "0")
    if "results_public" in request.form:
        public = request.form["results_public"] == "1"
        set_setting("results_public", "1" if public else "0")
        if public:  # results are final: stop voting at the same moment
            set_setting("voting_open", "0")
            flash("Results are now visible to students, and voting is closed.", "ok")
    return redirect(url_for("admin"))


@app.post("/admin/move")
@admin_required
def admin_move():
    sid, grp = int(request.form["sid"]), int(request.form["group_no"])
    if 1 <= grp <= NUM_GROUPS:
        db().execute("UPDATE students SET group_no = ? WHERE id = ?", (grp, sid))
        db().commit()
    return redirect(url_for("admin") + "#roster")


@app.post("/admin/rebalance")
@admin_required
def admin_rebalance():
    moved = rebalance(db())
    flash(f"Rebalanced: moved {moved} student(s)." if moved else "Groups are already balanced.", "ok")
    return redirect(url_for("admin") + "#groups")


@app.post("/admin/delete")
@admin_required
def admin_delete():
    sid = int(request.form["sid"])
    con = db()
    row = con.execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
    if row:
        con.execute("DELETE FROM students WHERE id = ?", (sid,))
        con.commit()
        for kind in ("cover", "video", "poster"):
            remove_file(row[kind])
        flash(f"Deleted {_num(sid)} {row['name']}.", "ok")
    return redirect(url_for("admin") + "#roster")


@app.route("/admin/export.csv")
@admin_required
def admin_export():
    con = db()
    rows = con.execute(
        "SELECT s.id, s.name, s.email, s.course, s.group_no, s.title, "
        "(SELECT COUNT(*) FROM votes WHERE target_id = s.id) AS votes_received, "
        "(SELECT COUNT(*) FROM votes WHERE voter_id = s.id) AS votes_used, "
        "(SELECT GROUP_CONCAT(target_id, ' ') FROM votes WHERE voter_id = s.id) AS voted_for "
        "FROM students s ORDER BY votes_received DESC, s.id").fetchall()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["number", "name", "email", "course", "group", "project",
                "votes_received", f"votes_used_of_{VOTES_PER_STUDENT}", "voted_for"])
    for r in rows:
        w.writerow(list(r))
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=rl_showcase_results.csv"})


@app.route("/admin/qr")
@admin_required
def admin_qr():
    """Big QR code of the public student link, to put on the projector."""
    path = os.path.join(DATA_DIR, "public_url.txt")
    url = open(path).read().strip() if os.path.exists(path) else request.host_url.rstrip("/")
    svg = ""
    try:
        import qrcode
        import qrcode.image.svg
        img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, border=2)
        svg = img.to_string(encoding="unicode")
    except ImportError:
        pass
    return render_template("qr.html", url=url, svg=svg)


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("admin"))


init_db()


def _lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="RL Final Project Showcase")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    print(f"\n  Showcase running:  http://localhost:{args.port}   (same Wi-Fi: http://{_lan_ip()}:{args.port})")
    print(f"  Admin page:        http://localhost:{args.port}/admin")
    if not os.environ.get("ADMIN_PASSWORD"):
        print(f"  Admin password:    {ADMIN_PASSWORD}   (saved in {os.path.join(DATA_DIR, 'admin_password')};"
              " set ADMIN_PASSWORD to choose your own)")
    print(f"  Data folder:       {DATA_DIR}\n")
    app.run(host=args.host, port=args.port, threaded=True, debug=False)
