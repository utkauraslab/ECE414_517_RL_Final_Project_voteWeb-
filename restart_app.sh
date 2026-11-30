#!/usr/bin/env bash
# Restart only the website (e.g. after updating the code). The public link stays the same.
cd "$(dirname "$0")"
if [ -f logs/app.pid ] && kill -0 "$(cat logs/app.pid)" 2>/dev/null; then
  kill "$(cat logs/app.pid)" && echo "Website restarting (same link)..."
  sleep 3
  curl -s -o /dev/null -w "website status: %{http_code}\n" "http://127.0.0.1:${PORT:-8080}/register"
else
  echo "The website is not running. Start it with ./start_class.sh"
fi
