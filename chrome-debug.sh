#!/usr/bin/env bash
# Launch a real, visible Chrome with the DevTools protocol open, so `jl harvest`
# can attach to a session YOU logged into.
#
# Why a dedicated profile directory instead of your everyday one:
# since Chrome 136 (2025), Chrome REFUSES to open --remote-debugging-port when
# --user-data-dir points at the default profile directory. It fails silently --
# the browser starts, the port never opens. That was a deliberate security fix
# (an open debug port on your main profile is a cookie-theft primitive), and
# there is no flag to opt out of it.
#
# So this uses its own persistent profile at ~/.job-leads/chrome-profile. It is
# still a real Chrome with a normal fingerprint, real cookies and no automation
# flags (navigator.webdriver stays false) -- you just log into LinkedIn in it
# once, and the session persists across runs like any browser profile.
set -euo pipefail

PORT=9222
PROFILE="$HOME/.job-leads/chrome-profile"
LOG="$HOME/.job-leads/chrome-debug.log"

case "$(uname -s)" in
  Darwin) CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ;;
  *)      CHROME="$(command -v google-chrome || command -v google-chrome-stable || true)" ;;
esac

if [[ ! -x "$CHROME" ]]; then
  echo "Chrome not found at: $CHROME" >&2
  exit 1
fi

if curl -s --max-time 1 "http://127.0.0.1:$PORT/json/version" >/dev/null; then
  echo "Chrome is already listening on $PORT. Nothing to do."
  exit 0
fi

mkdir -p "$(dirname "$LOG")"
FIRST_RUN=0
[[ -d "$PROFILE" ]] || FIRST_RUN=1

"$CHROME" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE" \
  --no-first-run \
  --no-default-browser-check \
  "https://www.linkedin.com/feed/" \
  >"$LOG" 2>&1 &

# The port takes a second or two. Poll rather than guess.
for _ in $(seq 1 20); do
  if curl -s --max-time 1 "http://127.0.0.1:$PORT/json/version" >/dev/null; then
    echo "Chrome is listening on $PORT."
    if [[ $FIRST_RUN -eq 1 ]]; then
      echo
      echo "First run with this profile — it has no cookies yet."
      echo "Log into LinkedIn in the window that just opened, then: jl harvest --dry-run"
      echo "You only do this once; the session persists in $PROFILE"
    else
      echo "Check you're still logged into LinkedIn, leave the window open, then: jl harvest"
    fi
    exit 0
  fi
  sleep 0.5
done

echo "Chrome started but never opened port $PORT." >&2
echo "Last lines of $LOG:" >&2
tail -5 "$LOG" >&2
exit 1
