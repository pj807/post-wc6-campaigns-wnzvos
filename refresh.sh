#!/bin/bash
# One command to update the dashboard from your Mac: pull fresh numbers from GHL, check for private data, publish.
set -euo pipefail
cd "$(dirname "$0")"
if [ -d .git ]; then git pull -q --rebase; fi
echo "1/4 Pulling fresh numbers from GHL (read-only)…"
python3 -I scripts/pull.py
echo "2/4 Privacy check…"
python3 -I scripts/privacy_scan.py index.html data.json summary.json report.txt config.json changelog.json CHANGELOG.md README.md
echo "3/4 Saving a new version…"
git add index.html data.json summary.json report.txt config.json changelog.json CHANGELOG.md README.md robots.txt refresh.sh scripts .gitignore .github 2>/dev/null || true
python3 -I scripts/privacy_scan.py
if git diff --cached --quiet; then echo "No changes since last update."; exit 0; fi
git commit -q -m "Update numbers $(date '+%Y-%m-%d %H:%M')"
echo "4/4 Publishing to GitHub Pages…"
git push -q
echo "Done. The live page updates within about a minute."
