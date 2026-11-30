#!/usr/bin/env bash
# Start the showcase on this laptop with a public HTTPS link (Cloudflare quick tunnel).
# Press Ctrl+C to stop everything.
#
#   ./start_class.sh
set -u
cd "$(dirname "$0")"

# keep the laptop from sleeping while the site runs (closing the lid may still suspend it)
if [ -z "${SHOWCASE_INHIBITED:-}" ] && command -v systemd-inhibit >/dev/null; then
  export SHOWCASE_INHIBITED=1
  exec systemd-inhibit --what=idle:sleep --who="RL showcase" --why="Website is running" "$0" "$@"
fi

PORT=${PORT:-8080}
CLOUDFLARED=${CLOUDFLARED:-$(command -v cloudflared || echo "$HOME/.local/bin/cloudflared")}
DATA_DIR=${SHOWCASE_DATA:-$PWD/data}
mkdir -p logs "$DATA_DIR"
echo $$ > logs/showcase.pid

if [ ! -x "$CLOUDFLARED" ]; then
  echo "cloudflared not found. Download it from https://github.com/cloudflare/cloudflared/releases"; exit 1
fi
if ss -ltn 2>/dev/null | grep -q ":$PORT "; then
  echo "Port $PORT is already in use. Is the site already running? (or run: PORT=8090 ./start_class.sh)"; exit 1
fi

.venv/bin/python app.py --host 127.0.0.1 --port "$PORT" > logs/app.log 2>&1 &
APP=$!
rm -f logs/tunnel.log
"$CLOUDFLARED" tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" > logs/tunnel.log 2>&1 &
TUNNEL=$!

stop() {
  trap - EXIT INT TERM
  echo; echo "Stopping..."
  kill "$APP" "$TUNNEL" 2>/dev/null
  rm -f "$DATA_DIR/public_url.txt"
  rm -f logs/showcase.pid
  echo "Stopped."
  exit 0
}
trap stop EXIT INT TERM

URL=""
for _ in $(seq 1 60); do
  URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' logs/tunnel.log | head -1)
  [ -n "$URL" ] && break
  sleep 1
done
if [ -z "$URL" ]; then
  echo "Could not get a public link from Cloudflare. See logs/tunnel.log"; exit 1
fi
echo "$URL" > "$DATA_DIR/public_url.txt"

if [ -n "${ADMIN_PASSWORD:-}" ]; then PW="(your ADMIN_PASSWORD)"; else PW=$(cat "$DATA_DIR/admin_password" 2>/dev/null); fi
cat <<EOF

  ============================================================
   RL Project Showcase is ONLINE
  ------------------------------------------------------------
   Student link:   $URL
   TA admin:       $URL/admin
   Admin password: $PW
   QR for class:   $URL/admin/qr   (open after logging in as admin)
   Data (keep it safe): $DATA_DIR
  ------------------------------------------------------------
   Keep this window open and the laptop plugged in and awake.
   The link changes every time you restart this script.
   Stop: Ctrl+C here, or run ./stop_class.sh
  ============================================================

EOF

# keep running; report if any part dies
while kill -0 "$APP" 2>/dev/null && kill -0 "$TUNNEL" 2>/dev/null; do sleep 5 & wait $!; done
echo "The website or the tunnel stopped unexpectedly. Check logs/app.log and logs/tunnel.log, then run this script again."
