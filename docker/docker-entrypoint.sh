#!/bin/sh
set -eu
umask 077
for dir in "$WEBMONITER_DATA_DIR" "$WEBMONITER_LOG_DIR" "$(dirname "$WEBMONITER_CONFIG_FILE")"; do
  mkdir -p "$dir"
  if [ ! -w "$dir" ]; then
    echo "Directory is not writable by uid $(id -u): $dir" >&2
    exit 1
  fi
done
python -m src.settings.initialize --sample /app/config/config.yml.sample --destination "$WEBMONITER_CONFIG_FILE"
if [ -z "${DISPLAY:-}" ] && command -v Xvfb >/dev/null 2>&1; then
  Xvfb :99 -screen 0 1280x900x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
  export DISPLAY=:99
fi
exec python main.py
