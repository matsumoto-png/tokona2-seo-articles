#!/usr/bin/env bash
# queue.json などの変更をリポジトリに書き戻す（変更がなければ何もしない）
set -e
git config user.name "tokona2-bot"
git config user.email "tokona2-bot@users.noreply.github.com"
git add data/queue.json template/fixed 2>/dev/null || true
if git diff --cached --quiet; then exit 0; fi
git commit -m "$1"
for i in 1 2 3; do git pull --rebase && git push && exit 0; sleep 5; done
exit 1
