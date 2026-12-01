# RL Final Project Showcase (ECE 414 / ECE 517)

A small website where students register their final project, browse every
project during the poster session, and cast **one vote**.

## Run locally

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
ADMIN_PASSWORD='choose-a-password' .venv/bin/python app.py            # port 8000
```

The program prints two addresses: `http://localhost:8000` for this computer and
`http://<your-ip>:8000` for phones on the same Wi-Fi. The TA page is `/admin`.

All data (the database and uploaded files) lives in `data/`, which is **not** committed to git.
Back up that folder after class.

## Run for class (public link from this laptop)

Needs [`cloudflared`](https://github.com/cloudflare/cloudflared/releases) (free, no account).

```bash
./start_class.sh
```

It starts the site, opens a public `https://….trycloudflare.com` link through Cloudflare,
keeps the laptop from going to sleep, and prints the student link, admin link, admin password
and a QR page (`/admin/qr`) to show on the projector. Keep the window open and the laptop plugged in;
press Ctrl+C to stop. The link changes each time the script is restarted, but the data in `data/` stays.
Uploads are limited to 95 MB per form submission because of Cloudflare's 100 MB limit.

**Staying online for a long time:** `./keepalive.sh 48` watches the site for 48 hours. If the website stops
answering it is restarted (same link), and the laptop is kept awake even with the lid closed. It never restarts
the Cloudflare quick tunnel, because that would change the link; if the tunnel ends, it shows a desktop
notification. `./stop_class.sh` stops the watchdog too. `./show_info.sh` prints the status and current links.

## How it works

**Students**
1. On their first visit, students register. Required: name, email, course (414/517), project name
   (≤ 20 words), and their poster (PNG/JPG/PDF, ≤ 30 MB). The card picture on the main page is a crop of the
   poster, adjustable right in the form (for a PDF: the top of page 1, rendered with poppler's `pdftoppm`). Optional: preferred group (random by default), a short comment
   (≤ 30 words), a project intro (≤ 120 words), and an intro video (≤ 50 MB).
   The main page has a **Tutorial** button (All / How to vote / How to edit / My login code).
   Right after registering, a 5-step tour shows where their login code is, how to edit, and how to vote.
   Older entries without a poster get a friendly "One new thing" reminder when they visit.
2. On the main page, projects are listed by presentation group, with the group presenting now
   at the top. Students can search by number (`7`, `#07`), name, or project name.
3. To vote, a student opens a project, scrolls down, and taps **Vote**. Each student has **8 votes**,
   at most one per project (their own project is allowed). The site keeps reminding them to use all 8.
   Each vote asks "Are you sure?" first; once confirmed, a vote is final and can't be taken back.
4. The browser remembers each student after registering. To log in on another phone or browser, a student
   uses their email plus a 2-character code (one number + one letter, e.g. `7K`) shown on their own page.
   If they forget it, the TA can look it up on the admin page.
5. Special voters: a student row can have its own quota, e.g. 3 votes worth 2 points each.
   The ranking is by points. Their picks are listed on the admin page and the results page. Set it with
   `sqlite3 data/showcase.db "UPDATE students SET max_votes=3, vote_points=2 WHERE id=5"`.

**TA (`/admin`)**
- **Student view**: browse, vote and edit as the hidden test account `#00` (students never see it; its votes
  don't count; "Reset my test votes" clears them).
- Now presenting: None / Group 1–4 (students' main page updates within ~15 s).
- Voting: Open / Closed.
- Final results for students: Hidden / **Show results**. Showing them also closes voting, and students
  then see a results page with a podium reveal and a bar chart ranking every project by points (`/results`; the TA can preview it anytime).
- One combined ranking for ECE 414 and ECE 517 together, with CSV export, plus how many students
  have used all 8 votes, partly voted, or not started.
- Group sizes, moving a student to another group (Students list), deleting a student,
  and login codes (for students who lost theirs).

**Group balancing:** a student's preferred group is granted while it has fewer than 6 students. From 6 on,
groups stay balanced (at most 1 apart): the preference is granted only if that group is one of the smallest;
otherwise the student is placed in another group and told so right after registering. "Random" students always
go to a smallest group (414 and 517 mixed evenly). Nobody is moved automatically after registering; the TA can
move someone in the admin Students list.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `ADMIN_PASSWORD` | random | TA page password. If not set, a random one is generated on first start, printed in the terminal, and saved in `data/admin_password`. |
| `MAX_VIDEO_MB` | `50` | Max intro video size in MB |
| `VOTES_PER_STUDENT` | `8` | Votes each student must give out |
| `EXPECTED_STUDENTS` | `36` | Used to cap preferred groups |
| `NUM_GROUPS` | `4` | Number of presentation groups |
| `SHOWCASE_DATA` | `./data` | Where the database and uploads are stored |

## Hosting note

GitHub Pages only serves static files, so it can't run this site. Use `start_class.sh` on a laptop
(above), or deploy `app.py` to a Python host (Render, Railway, PythonAnywhere) with a persistent disk
for `data/`.
