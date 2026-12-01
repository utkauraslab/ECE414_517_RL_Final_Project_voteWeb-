#!/usr/bin/env bash
# Print the current links, admin password and special login codes (for the TA only; reads data/).
cd "$(dirname "$0")"
if [ -f logs/showcase.pid ] && kill -0 "$(cat logs/showcase.pid)" 2>/dev/null; then
  echo "Status:        RUNNING"
else
  echo "Status:        NOT running  ->  start it with ./start_class.sh"
fi
if [ -f logs/keepalive.pid ] && kill -0 "$(cat logs/keepalive.pid)" 2>/dev/null; then
  echo "Keepalive:     ON (restarts the website if it stops, same link; laptop stays awake; logs/keepalive.log)"
else
  echo "Keepalive:     off  ->  ./keepalive.sh 48"
fi
URL=$(cat data/public_url.txt 2>/dev/null)
echo "Student link:  ${URL:-unknown (start the site first)}"
echo "Admin link:    ${URL:+$URL/admin}"
echo "Admin password: ${ADMIN_PASSWORD:-$(cat data/admin_password 2>/dev/null)}"
.venv/bin/python - <<'PY'
import sqlite3
con = sqlite3.connect("data/showcase.db")
for r in con.execute("SELECT id, name, email, login_key, judge, hidden FROM students WHERE judge = 1 OR hidden = 1 ORDER BY id"):
    who = "TA test account" if r[5] else "Judge"
    print(f"{who:14} #{r[0]:02d} {r[1]}: email {r[2]}  code {r[3]}")
PY
