#!/usr/bin/env bash
# Film queue & active-film resume state live on the `film-history` branch, not on `main`,
# because `main` only accepts pull requests (see .github/rulesets/protect-main.json).
#   load: copy film_queue.jsonl & film_state.json from `origin/film-history` into history/ before a run
#   save: commit & push updated history/film_queue.jsonl & history/film_state.json to `film-history`
set -euo pipefail

BRANCH=film-history
LOCAL_QUEUE=history/film_queue.jsonl
LOCAL_STATE=history/film_state.json

case "${1:-}" in
  load)
    mkdir -p history
    if git fetch -q origin "$BRANCH" 2>/dev/null; then
      git show "origin/$BRANCH:film_queue.jsonl" > "$LOCAL_QUEUE" 2>/dev/null || true
      git show "origin/$BRANCH:film_state.json" > "$LOCAL_STATE" 2>/dev/null || true
    fi
    echo "Film queue rows: $(grep -c . "$LOCAL_QUEUE" 2>/dev/null || echo 0)"
    echo "Film state exists: $([ -s "$LOCAL_STATE" ] && echo yes || echo no)"
    ;;
  save)
    WT="${RUNNER_TEMP:-/tmp}/film-history"
    for attempt in 1 2 3; do
      rm -rf "$WT"; git worktree prune
      if git fetch -q origin "$BRANCH" 2>/dev/null; then
        git worktree add -q -B "$BRANCH" "$WT" "origin/$BRANCH"
      else
        git worktree add -q --orphan -b "$BRANCH" "$WT"
        git -C "$WT" rm -rf --quiet . 2>/dev/null || true
      fi
      [ -f "$LOCAL_QUEUE" ] && cp "$LOCAL_QUEUE" "$WT/film_queue.jsonl"
      [ -f "$LOCAL_STATE" ] && cp "$LOCAL_STATE" "$WT/film_state.json"
      git -C "$WT" add -A
      if [ -z "$(git -C "$WT" status --porcelain)" ]; then echo "Film history unchanged"; exit 0; fi
      git -C "$WT" -c user.name="moderator-bot" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit -q -m "Update film_queue & film_state ($(date -u +%F))"
      if git -C "$WT" push -q origin "HEAD:$BRANCH"; then echo "Film history saved to $BRANCH"; exit 0; fi
      echo "Push raced with another run; retrying ($attempt)"; sleep $((attempt * 3))
    done
    echo "::warning::Could not save film history"; exit 0
    ;;
  *) echo "usage: $0 load|save" >&2; exit 2 ;;
esac
