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

## How it works

**Students**
1. On their first visit, students register with: name, email, course (414/517), project name (≤ 20 words),
   group (random by default, or a preferred group), cover image (required) with an optional
   comment under it (≤ 30 words), project intro (required, ≤ 120 words, shown before the video),
   intro video ≤ 50 MB (optional), and poster as PDF or PNG (optional) with an optional comment (≤ 30 words).
2. On the main page, projects are listed by presentation group, with the group presenting now
   at the top. Students can search by number (`7`, `#07`), name, or project name.
3. To vote, a student opens a project, scrolls down, and taps **Vote**. Each student has **8 votes**,
   at most one per project (their own project is allowed). The site keeps reminding them to use all 8.
   Each vote asks "Are you sure?" first; once confirmed, a vote is final and can't be taken back.
4. The browser remembers each student after registering. To log in on another phone or browser, a student
   uses their registered name plus a 2-character code (one number + one letter, e.g. `7K`), shown right after
   registering and on their own page. Five wrong tries for a name lock it for 10 minutes.

**TA (`/admin`)**
- Now presenting: None / Group 1–4 (students' main page updates within ~15 s).
- Voting: Open / Closed.
- Final results for students: Hidden / **Show results**. Showing them also closes voting, and students
  then see a results page with one bar chart ranking every project (`/results`; the TA can preview it anytime).
- One combined ranking for ECE 414 and ECE 517 together, with CSV export, plus how many students
  have used all 8 votes, partly voted, or not started.
- Group sizes, **Rebalance groups**, moving a student to another group, deleting a student,
  and login codes (for students who lost theirs).

**Group balancing:** a student's preferred group is used while that group is below its fair share
(`ceil(max(EXPECTED_STUDENTS, registered) / 4)`). Everyone else goes to the
smallest group, with 414 and 517 students mixed evenly.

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
