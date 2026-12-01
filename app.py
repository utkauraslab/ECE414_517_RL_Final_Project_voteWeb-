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
import shutil
import socket
import sqlite3
import subprocess
import threading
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
FREE_CHOICE_BELOW = 6  # a preferred group with fewer students than this is always granted
MAX_TITLE_WORDS = 20
MAX_CAPTION_WORDS = 30
MAX_INTRO_WORDS = 120
MAX_POSTER_MB = 30
MAX_UPLOAD_MB = 95  # Cloudflare's free tunnel accepts at most 100 MB per request

COURSES = {
    "414": {"code": "ECE 414", "name": "Intro to Reinforcement Learning", "level": "Undergraduate"},
    "517": {"code": "ECE 517", "name": "Reinforcement Learning", "level": "Graduate"},
}
# The poster (an image) is required. The card picture on the main page ("cover") is a crop of it,
# made in the browser. Older entries may still have a PDF poster; those keep working.
ALLOWED = {
    "cover": {"png", "jpg", "jpeg", "webp"},
    "video": {"mp4", "webm", "mov", "m4v"},
    "poster": {"png", "jpg", "jpeg", "webp", "pdf"},
}
# login = registered email + a 2-character code: one number and one letter, e.g. "7K"
CODE_DIGITS = "23456789"
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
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
    max_votes   INTEGER,                    -- NULL = VOTES_PER_STUDENT
    vote_points INTEGER NOT NULL DEFAULT 1, -- points each of this student's votes is worth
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
    if "max_votes" not in have:
        con.execute("ALTER TABLE students ADD COLUMN max_votes INTEGER")
    if "vote_points" not in have:
        con.execute("ALTER TABLE students ADD COLUMN vote_points INTEGER NOT NULL DEFAULT 1")
    if "poster_preview" not in have:  # page-1 image of a PDF poster
        con.execute("ALTER TABLE students ADD COLUMN poster_preview TEXT")
    for sid, poster in con.execute("SELECT id, poster FROM students WHERE poster LIKE '%.pdf' "
                                   "AND poster_preview IS NULL").fetchall():
        con.execute("UPDATE students SET poster_preview = ? WHERE id = ?", (pdf_render(poster, "preview"), sid))
    if "own_cover" not in have:
        # 1 = a cover picture made separately from the poster (registered before posters were required).
        # At this point that's every entry with a PDF poster; newer cards are crops of the poster.
        con.execute("ALTER TABLE students ADD COLUMN own_cover INTEGER NOT NULL DEFAULT 0")
        con.execute("UPDATE students SET own_cover = 1 WHERE poster LIKE '%.pdf'")
    if "judge" not in have:  # a judge votes (their votes count) but has no project and no group
        con.execute("ALTER TABLE students ADD COLUMN judge INTEGER NOT NULL DEFAULT 0")
    if "hidden" not in have:
        con.execute("ALTER TABLE students ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
    # #00: the TA's own test account. Hidden from students; its votes never count.
    if con.execute("SELECT 1 FROM students WHERE id = 0").fetchone() is None:
        ph = os.path.join(UPLOAD_DIR, TA_PLACEHOLDER)
        if not os.path.exists(ph):
            with open(ph, "w") as f:
                f.write(TA_SVG)
        con.execute(
            "INSERT INTO students (id, name, email, course, title, group_no, group_pref, cover, caption, intro, "
            "poster, login_key, hidden) VALUES (0, ?, ?, '517', ?, 0, 0, ?, '', ?, ?, ?, 1)",
            ("TA (test account)", TA_EMAIL, "TA test project (students can't see this)", TA_PLACEHOLDER,
             "This account lets the TA try the site exactly like a student. Students never see it, "
             "and its votes are not counted.", TA_PLACEHOLDER, new_login_code()))
    # numbers of deleted accounts are reused, so a browser login is tied to the email too. Logins made
    # before this rule have no email in the cookie; they are trusted only for accounts created before it.
    con.execute("INSERT OR IGNORE INTO settings VALUES ('session_email_since', CURRENT_TIMESTAMP)")
    for k, v in {"current_group": "0", "voting_open": "1", "results_public": "0"}.items():
        con.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (k, v))
    con.commit()
    con.close()


TA_ID = 0
TA_EMAIL = "ta@showcase.test"
TA_PLACEHOLDER = "ta_placeholder.svg"
TA_SVG = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1600 1000'><rect width='1600' height='1000' fill='#2f5bea'/>"
          "<text x='800' y='470' font-family='Helvetica,Arial,sans-serif' font-size='150' font-weight='700' fill='#fff' "
          "text-anchor='middle'>TA test #00</text><text x='800' y='620' font-family='Helvetica,Arial,sans-serif' "
          "font-size='60' fill='#dfe6ff' text-anchor='middle'>Hidden from students</text></svg>")
# votes that count: cast by visible students, for visible projects
COUNTED = ("voter_id IN (SELECT id FROM students WHERE hidden = 0) "
           "AND target_id IN (SELECT id FROM students WHERE hidden = 0 AND judge = 0)")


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
    for r in con.execute("SELECT group_no, course, COUNT(*) AS c FROM students WHERE hidden = 0 AND judge = 0 GROUP BY group_no, course"):
        if r["group_no"] in counts:
            counts[r["group_no"]]["total"] += r["c"]
            counts[r["group_no"]][r["course"]] = r["c"]
    return counts


def next_free_number(con):
    """Smallest unused project number (1, 2, 3, ...): numbers of deleted accounts are given out again."""
    used = {r[0] for r in con.execute("SELECT id FROM students WHERE id > 0")}
    n = 1
    while n in used:
        n += 1
    return n


def pick_group(con, course, pref):
    """A preferred group is granted while it has fewer than 6 students. From 6 on, groups are kept
    balanced (never more than 1 apart): the preference is granted only if that group is one of the
    smallest. Otherwise (and for "Random") the student goes to a smallest group, mixing 414/517."""
    counts = group_counts(con)
    n_after = sum(c["total"] for c in counts.values()) + 1
    cap = math.ceil(max(EXPECTED_STUDENTS, n_after) / NUM_GROUPS)
    low = min(c["total"] for c in counts.values())
    if pref in counts and (counts[pref]["total"] < FREE_CHOICE_BELOW or
                           (counts[pref]["total"] < cap and counts[pref]["total"] <= low)):
        return pref
    cands = [n for n, c in counts.items() if c["total"] == low]
    low_course = min(counts[n][course] for n in cands)
    cands = [n for n in cands if counts[n][course] == low_course]
    return random.choice(cands)


# ---------------------------------------------------------------- uploads
class UploadError(Exception):
    pass


def save_upload(fs, kind):
    if fs is None or not fs.filename:
        return None
    ext = fs.filename.rsplit(".", 1)[-1].lower() if "." in fs.filename else ""
    if ext not in ALLOWED[kind]:
        if kind == "poster":
            raise UploadError("Your poster must be a PNG, JPG or PDF file.")
        nice = {"cover": "Card picture", "video": "Video"}[kind]
        raise UploadError(f"{nice} must be one of: {', '.join(sorted(ALLOWED[kind]))}.")
    name = f"{kind}_{uuid.uuid4().hex[:16]}.{ext}"
    path = os.path.join(UPLOAD_DIR, name)
    fs.save(path)
    size_mb = os.path.getsize(path) / (1024 * 1024)
    if kind == "video" and size_mb > MAX_VIDEO_MB:
        os.remove(path)
        raise UploadError(f"Your video is {size_mb:.0f} MB. The limit is {MAX_VIDEO_MB} MB; "
                          "please export it at a lower resolution or compress it.")
    if kind == "poster" and size_mb > MAX_POSTER_MB:
        os.remove(path)
        raise UploadError(f"Your poster is {size_mb:.0f} MB. The limit is {MAX_POSTER_MB} MB; "
                          "please export it as JPG or at a smaller size.")
    return name


def pdf_render(name, kind):
    """Render page 1 of an uploaded PDF to PNG with poppler's pdftoppm.
    kind "preview": the whole page (shown on the project page); kind "cover": the top 16:10 band (the card)."""
    out = f"{kind}_{uuid.uuid4().hex[:16]}"
    size = (["-scale-to", "1800"] if kind == "preview" else
            ["-scale-to-x", "1600", "-scale-to-y", "-1", "-x", "0", "-y", "0", "-W", "1600", "-H", "1000"])
    try:
        subprocess.run(["pdftoppm", "-png", "-f", "1", "-l", "1", "-singlefile", *size,
                        os.path.join(UPLOAD_DIR, name), os.path.join(UPLOAD_DIR, out)],
                       check=True, timeout=60, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out + ".png" if os.path.exists(os.path.join(UPLOAD_DIR, out + ".png")) else None


def poster_extras(files):
    """After saving a new poster: for a PDF make its page-1 preview, and make a card picture if none came."""
    if files["poster"].lower().endswith(".pdf"):
        files["poster_preview"] = pdf_render(files["poster"], "preview")
        if not files["poster_preview"]:
            raise UploadError("We couldn't read that PDF. Please export your poster as PNG or JPG and try again.")
        if not files.get("cover"):
            files["cover"] = pdf_render(files["poster"], "cover") or copy_upload(files["poster_preview"], "cover")
    else:
        files["poster_preview"] = None
        if not files.get("cover"):  # no crop from the browser: use the poster itself on the card
            files["cover"] = copy_upload(files["poster"], "cover")


def copy_upload(name, kind):
    """Copy an uploaded file under a new name (used when no card crop came with the poster)."""
    ext = name.rsplit(".", 1)[-1]
    new = f"{kind}_{uuid.uuid4().hex[:16]}.{ext}"
    shutil.copyfile(os.path.join(UPLOAD_DIR, name), os.path.join(UPLOAD_DIR, new))
    return new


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
        if sid is not None:  # the TA test account is id 0
            row = db().execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
            if row is not None and "email" not in session:
                since = db().execute("SELECT v FROM settings WHERE k = 'session_email_since'").fetchone()
                if since and (row["created_at"] or "") < since[0]:
                    session["email"] = row["email"]
            if row is not None and session.get("email") == row["email"]:
                g.me = row
            else:  # account deleted (its number may now belong to someone else)
                session.pop("sid", None)
                session.pop("email", None)
    return g.me


def norm_code(code):
    code = "".join(code.split()).upper()
    if len(code) == 2 and code[0].isalpha() and code[1].isdigit():  # accept "K7" for "7K"
        code = code[1] + code[0]
    return code


def new_login_code():
    return secrets.choice(CODE_DIGITS) + secrets.choice(CODE_LETTERS)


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


def quota(student):
    """(number of votes, points per vote) for a student. Most students: 8 votes x 1 point."""
    if student is None:
        return VOTES_PER_STUDENT, 1
    return student["max_votes"] or VOTES_PER_STUDENT, student["vote_points"] or 1


def missing_required(student):
    """Required items an older entry doesn't have yet (the poster became required later)."""
    return [] if student is None or student["poster"] else ["poster"]


@app.context_processor
def _inject():
    me = current_user()
    total, points = quota(me)
    return {"me": me, "is_admin": is_admin(), "state": get_state(),
            "courses": COURSES, "num_groups": NUM_GROUPS, "votes_total": total, "vote_points": points,
            "my_votes": my_votes(), "missing": missing_required(me), "max_words": MAX_TITLE_WORDS,
            "max_caption": MAX_CAPTION_WORDS, "max_intro": MAX_INTRO_WORDS, "max_video_mb": MAX_VIDEO_MB,
            "max_poster_mb": MAX_POSTER_MB}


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
        # keep the student's line breaks in the intro, drop extra blank lines
        "intro": re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(l.split()) for l in form.get("intro", "").splitlines())).strip(),
    }
    # the separate poster comment is no longer on the form; it is only shown (and saved)
    # for older entries that already have one, so never wipe it when the field is absent
    if "poster_caption" in form:
        extra["poster_caption"] = " ".join(form.get("poster_caption", "").split())
        if len(extra["poster_caption"].split()) > MAX_CAPTION_WORDS or len(extra["poster_caption"]) > 300:
            errors.append(f"The comment under the poster must be {MAX_CAPTION_WORDS} words or fewer.")
    if len(extra["caption"].split()) > MAX_CAPTION_WORDS or len(extra["caption"]) > 300:
        errors.append(f"The short comment must be {MAX_CAPTION_WORDS} words or fewer.")
    if len(extra["intro"].split()) > MAX_INTRO_WORDS or len(extra["intro"]) > 1500:
        errors.append(f"The intro must be {MAX_INTRO_WORDS} words or fewer.")
    return name, title, extra, errors


# ---------------------------------------------------------------- student pages
@app.route("/")
@viewer_required
def index():
    con = db()
    st = get_state()
    rows = con.execute("SELECT * FROM students WHERE hidden = 0 AND judge = 0 ORDER BY id").fetchall()
    judges = con.execute("SELECT * FROM students WHERE hidden = 0 AND judge = 1 ORDER BY id").fetchall()
    order = list(range(1, NUM_GROUPS + 1))
    if st["current_group"] in order:
        order.remove(st["current_group"])
        order.insert(0, st["current_group"])
    groups = [{"no": n, "live": n == st["current_group"],
               "items": [r for r in rows if r["group_no"] == n]} for n in order]
    return render_template("index.html", groups=groups, judges=judges, total=len(rows))


@app.route("/p/<int:sid>")
@viewer_required
def project(sid):
    s = db().execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
    me = current_user()
    if s is None or (s["hidden"] and not is_admin() and not (me and me["id"] == sid)):
        abort(404)
    celebrate = session.pop("celebrate", None) == sid
    return render_template("project.html", s=s, celebrate=celebrate)


@app.post("/p/<int:sid>/vote")
def vote(sid):
    """Each student has VOTES_PER_STUDENT tickets, at most one per project (own project allowed).
    Votes are final: there is no way to take one back."""
    me = current_user()
    if not me:
        return redirect(url_for("register"))
    con = db()
    target = con.execute("SELECT hidden, judge FROM students WHERE id = ?", (sid,)).fetchone()
    if target is None or target["judge"] or (target["hidden"] and me["id"] != sid):
        abort(404)
    if not get_state()["voting_open"]:
        flash("Voting is closed.", "error")
        return redirect(url_for("project", sid=sid) + "#vote")
    total, _points = quota(me)
    with assign_lock:
        used = my_votes()
        if sid in used:
            flash(f"You already voted for {_num(sid)}.", "error")
        elif len(used) >= total:
            flash(f"You've used all {total} votes.", "error")
        else:
            con.execute("INSERT OR IGNORE INTO votes (voter_id, target_id) VALUES (?, ?)", (me["id"], sid))
            con.commit()
            session["celebrate"] = sid  # fireworks on the next page load
            left = total - len(used) - 1
            flash(f"Voted for {_num(sid)}! " + (f"{left} vote(s) left. Please use all {total}."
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
        poster_fs = request.files.get("poster")
        if poster_fs is None or not poster_fs.filename:
            errors.append("Please upload your poster.")
        if not errors and db().execute("SELECT 1 FROM students WHERE email = ?", (email,)).fetchone():
            errors.append("This email is already registered. Use “Log in” instead.")

        files = {}
        if not errors:
            try:
                for kind in ("poster", "cover", "video"):
                    files[kind] = save_upload(request.files.get(kind), kind)
                poster_extras(files)
            except UploadError as e:
                errors.append(str(e))
                for n in files.values():
                    remove_file(n)

        if not errors:
            con = db()
            with assign_lock:
                grp = pick_group(con, course, pref)
                new_id = next_free_number(con)
                key = new_login_code()
                try:
                    con.execute(
                        "INSERT INTO students (id, name, email, course, title, group_no, group_pref, "
                        "cover, caption, intro, video, poster, poster_preview, poster_caption, login_key) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (new_id, name, email, course, title, grp, pref, files["cover"], extra["caption"], extra["intro"],
                         files["video"], files["poster"], files["poster_preview"], extra.get("poster_caption", ""), key))
                    con.commit()
                except sqlite3.IntegrityError:
                    for n in files.values():
                        remove_file(n)
                    errors.append("This email is already registered. Use “Log in” instead.")
            if not errors:
                session.clear()
                session.permanent = True
                session["sid"] = new_id
                session["email"] = email
                if pref and grp != pref:
                    flash(f"Group {pref} already had too many people, so to keep the groups balanced "
                          f"you're in Group {grp}. Ask the TA if you really need Group {pref}.", "info")
                flash(f"Welcome! You are {_num(new_id)} in Group {grp}.", "ok")
                return redirect(url_for("project", sid=new_id, tour=1))  # short guided tour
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
        has_new_poster = bool(request.files.get("poster") and request.files["poster"].filename)
        if not me["poster"] and not has_new_poster:
            errors.append("Please add your poster. It's now required for every project.")
        new = {}
        if not errors:
            try:
                for kind in ("poster", "cover", "video"):
                    new[kind] = save_upload(request.files.get(kind), kind)
                if new["poster"]:
                    poster_extras(new)
            except UploadError as e:
                errors.append(str(e))
                for n in new.values():
                    remove_file(n)
        if not errors:
            vals = {"name": name, "title": title, **extra}
            old_files = []
            if new.get("poster"):
                vals["poster_preview"] = new["poster_preview"]
                vals["own_cover"] = 0  # the card is now a crop of the new poster
                old_files.append(me["poster_preview"])
            for kind in ("poster", "cover", "video"):
                if new.get(kind):
                    vals[kind] = new[kind]
                    old_files.append(me[kind])
                elif kind == "video" and request.form.get("remove_video"):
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
        email = request.form.get("email", "").strip().lower()
        code = norm_code(request.form.get("code", ""))
        row = db().execute("SELECT id, login_key FROM students WHERE email = ?", (email,)).fetchone()
        if row and secrets.compare_digest(row["login_key"].encode(), code.encode()):
            session.clear()
            session.permanent = True
            session["sid"] = row["id"]
            session["email"] = email
            return redirect(url_for("index"))
        flash("Email and code don't match. Ask the TA if you forgot your code.", "error")
        return render_template("login.html", email=request.form.get("email", ""))
    return render_template("login.html", email="")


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
    rows = tally(con)
    # one ranking for everyone (414 and 517 together), by points
    top = max([r["points"] for r in rows] + [1])
    items, rank, prev = [], 0, None
    for i, r in enumerate(rows):
        if r["points"] != prev:  # ties share a rank
            rank, prev = i + 1, r["points"]
        items.append({**dict(r), "rank": rank, "pct": 100 * r["points"] / top})
    # podium: places 1-3 (ties share a step), shown left-to-right as 2nd, 1st, 3rd
    podium = [{"rank": rk, "items": [it for it in items if it["rank"] == rk]}
              for rk in (2, 1, 3) if any(it["rank"] == rk and it["points"] > 0 for it in items)]
    voters = con.execute(f"SELECT COUNT(DISTINCT voter_id) FROM votes WHERE {COUNTED}").fetchone()[0]
    total = con.execute(f"SELECT COUNT(*) FROM votes WHERE {COUNTED}").fetchone()[0]
    return render_template("results.html", items=items, podium=podium, voters=voters, total=total,
                           picks=special_picks(con), preview=not st["results_public"])


def tally(con):
    """Every project with its vote count and points (a vote is worth its voter's vote_points)."""
    return con.execute(
        "SELECT s.*, COUNT(v.voter_id) AS votes, COALESCE(SUM(vs.vote_points), 0) AS points "
        "FROM students s LEFT JOIN votes v ON v.target_id = s.id AND v.voter_id IN (SELECT id FROM students WHERE hidden = 0) "
        "LEFT JOIN students vs ON vs.id = v.voter_id WHERE s.hidden = 0 AND s.judge = 0 "
        "GROUP BY s.id ORDER BY points DESC, s.id").fetchall()


def special_picks(con):
    """Voters with a special quota (e.g. 3 votes worth 2 points each) and the projects they chose."""
    out = []
    for vr in con.execute("SELECT * FROM students WHERE hidden = 0 AND (max_votes IS NOT NULL OR vote_points > 1) ORDER BY id"):
        chosen = con.execute(
            "SELECT s.id, s.title, s.name FROM votes v JOIN students s ON s.id = v.target_id "
            "WHERE v.voter_id = ? AND s.hidden = 0 AND s.judge = 0 ORDER BY v.created_at, s.id", (vr["id"],)).fetchall()
        total, points = quota(vr)
        out.append({"voter": vr, "total": total, "points": points, "chosen": chosen})
    return out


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
    roster = [dict(r) for r in con.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM votes WHERE voter_id = s.id) AS used "
        "FROM students s WHERE s.hidden = 0 ORDER BY s.group_no, s.id")]
    for r in roster:
        r["quota"], r["points_each"] = quota(r)
    done = sum(1 for r in roster if r["used"] >= r["quota"])
    started = sum(1 for r in roster if 0 < r["used"] < r["quota"])
    ta = con.execute("SELECT s.*, (SELECT COUNT(*) FROM votes WHERE voter_id = s.id) AS used "
                     "FROM students s WHERE s.id = ?", (TA_ID,)).fetchone()
    return render_template("admin.html", results=tally(con), roster=roster, picks=special_picks(con),
                           counts=group_counts(con), done=done, started=started, ta=ta)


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
    if 0 <= grp <= NUM_GROUPS:  # 0 = judge: votes, but no project and no group
        db().execute("UPDATE students SET group_no = ?, judge = ? WHERE id = ? AND hidden = 0", (grp, int(grp == 0), sid))
        db().commit()
    return redirect(url_for("admin") + "#roster")


@app.post("/admin/delete")
@admin_required
def admin_delete():
    sid = int(request.form["sid"])
    con = db()
    row = con.execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
    if row and not row["hidden"]:
        con.execute("DELETE FROM students WHERE id = ?", (sid,))
        con.commit()
        for kind in ("cover", "video", "poster", "poster_preview"):
            remove_file(row[kind])
        flash(f"Deleted {_num(sid)} {row['name']}.", "ok")
    return redirect(url_for("admin") + "#roster")


@app.route("/admin/export.csv")
@admin_required
def admin_export():
    con = db()
    points = {r["id"]: (r["votes"], r["points"]) for r in tally(con)}
    rows = con.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM votes WHERE voter_id = s.id) AS used, "
        "(SELECT GROUP_CONCAT(target_id, ' ') FROM votes WHERE voter_id = s.id) AS voted_for "
        "FROM students s WHERE s.hidden = 0").fetchall()
    for r in rows:  # judges have no project, so nothing in the ranking
        points.setdefault(r["id"], ("", ""))
    rows = sorted(rows, key=lambda r: (r["judge"], -(points[r["id"]][1] or 0), r["id"]))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["number", "name", "email", "course", "group", "project", "points", "votes_received",
                "votes_used", "votes_allowed", "points_per_vote", "voted_for"])
    for r in rows:
        total, each = quota(r)
        w.writerow([r["id"], r["name"], r["email"], r["course"], "judge" if r["judge"] else r["group_no"], r["title"],
                    points[r["id"]][1], points[r["id"]][0], r["used"], total, each, r["voted_for"] or ""])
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


@app.route("/admin/student-view")
@admin_required
def admin_student_view():
    """Browse, vote and edit as the hidden TA account #00 (the admin login is kept)."""
    session["sid"] = TA_ID
    session["email"] = TA_EMAIL
    return redirect(url_for("index"))


@app.route("/admin/exit-student")
def admin_exit_student():
    if session.get("sid") == TA_ID:
        session.pop("sid", None)
    return redirect(url_for("admin"))


@app.post("/admin/reset-ta-votes")
@admin_required
def admin_reset_ta_votes():
    db().execute("DELETE FROM votes WHERE voter_id = ?", (TA_ID,))
    db().commit()
    flash("Your test votes (#00) were cleared.", "ok")
    return redirect(url_for("admin"))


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
