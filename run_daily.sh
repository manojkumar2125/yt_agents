#!/usr/bin/env bash
# Fully automatic run: research -> script -> edit -> review -> publish.
# Edit the flags below. Logs go to logs/.
cd "$(dirname "$0")" || exit 1
mkdir -p logs
python3 main.py --niche "space and physics" --yes --publish --privacy public \
  >> "logs/$(date +%Y%m%d).log" 2>&1
