#!/usr/bin/env bash
# Keep the showcase online for the next N hours (default 48). Every 15 s it checks:
#   - website not answering -> restart the website (the public link stays the SAME)
#   - Cloudflare tunnel gone -> NOT restarted (that would make a NEW link); a desktop notification
#                               tells you, and you decide whether to run ./start_class.sh
# It also keeps the laptop awake (no idle sleep, no suspend when the lid is closed).
#
#   ./keepalive.sh [hours]        (stop with ./stop_class.sh)
cd "$(dirname "$0")"
HOURS=${1:-48}
PORT=${PORT:-8080}
EVERY=${KEEPALIVE_EVERY:-15}

if [ -z "${KEEPALIVE_INHIBITED:-}" ] && command -v systemd-inhibit >/dev/null; then
  export KEEPALIVE_INHIBITED=1
  exec systemd-inhibit --what=idle:sleep:handle-lid-switch --who="RL showcase keepalive" \
       --why="Keeping the website online" "$0" "$@"
fi

mkdir -p logs
echo $$ > logs/keepalive.pid
END=$(( $(date +%s) + HOURS * 3600 ))
log() { echo "[$(date '+%F %T')] $*" >> logs/keepalive.log; }
notify() { notify-send -u critical "RL Showcase" "$1" 2>/dev/null || true; }
tunnel_alive() { pgrep -f "cloudflared tunnel --no-autoupdate --url http://127.0.0.1:$PORT" >/dev/null; }
app_ok() { [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "http://127.0.0.1:$PORT/api/state")" = 200 ]; }

restart_app() {
  log "website not answering: restarting it (same link)"
  if [ -f logs/showcase.pid ] && kill -0 "$(cat logs/showcase.pid)" 2>/dev/null && [ -f logs/app.pid ]; then
    kill "$(cat logs/app.pid)" 2>/dev/null          # start_class.sh's loop starts it again
  else
    for p in $(ss -ltnp 2>/dev/null | grep ":$PORT " | grep -o 'pid=[0-9]*' | cut -d= -f2); do kill "$p" 2>/dev/null; done
    nohup .venv/bin/python app.py --host 127.0.0.1 --port "$PORT" >> logs/app.log 2>&1 < /dev/null &
    echo $! > logs/app.pid
  fi
}

log "keepalive started for $HOURS h (port $PORT)"
fails=0; tick=0
while [ "$(date +%s)" -lt "$END" ]; do
  if ! tunnel_alive; then
    # restarting the tunnel would give a NEW link, so only tell the TA (once per outage)
    if [ "${told:-0}" = 0 ]; then
      log "Cloudflare tunnel stopped. Not restarting it (a restart means a new link). Run ./start_class.sh if needed."
      notify "The public link stopped working (Cloudflare tunnel ended). Run ./start_class.sh to get a new link."
      told=1
    fi
    fails=0
  elif app_ok; then
    told=0
    fails=0
  else
    fails=$((fails + 1))
    [ "$fails" -ge 3 ] && { restart_app; fails=0; }
  fi
  # every ~5 min, note whether the public link answers (an internet hiccup heals by itself)
  tick=$((tick + 1))
  if [ $((tick * EVERY)) -ge 300 ]; then
    tick=0
    url=$(cat data/public_url.txt 2>/dev/null)
    code=$(curl -s -o /dev/null -m 15 -w '%{http_code}' "$url/api/state")
    [ "$code" = 200 ] || log "public link did not answer (HTTP $code); the tunnel reconnects by itself"
  fi
  sleep "$EVERY"
done
log "keepalive finished after $HOURS h (the website keeps running)"
rm -f logs/keepalive.pid
