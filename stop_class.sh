#!/usr/bin/env bash
# Stop the showcase started by start_class.sh / keepalive.sh (the data in data/ is kept).
cd "$(dirname "$0")"
if [ -f logs/keepalive.pid ] && kill -0 "$(cat logs/keepalive.pid)" 2>/dev/null; then
  kill "$(cat logs/keepalive.pid)" && rm -f logs/keepalive.pid && echo "Keepalive stopped."
fi
if [ -f logs/showcase.pid ] && kill -0 "$(cat logs/showcase.pid)" 2>/dev/null; then
  kill "$(cat logs/showcase.pid)" && echo "Showcase stopped."
else
  echo "The showcase is not running."
fi
