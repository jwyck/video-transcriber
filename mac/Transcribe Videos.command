#!/bin/bash
# Double-click to transcribe every video in the folder this file sits in.
# Copy it into any footage folder and double-click it there.
# First run installs the tool (no password, no Homebrew); later runs start right away.

cd "$(dirname "$0")" || exit 1
DIR="$PWD"
LOG="$DIR/transcribe-log.txt"
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
export PYTHONUNBUFFERED=1

echo "=============================================="
echo " Transcribing videos in:"
echo " $DIR"
echo "=============================================="
echo

if ! command -v uv >/dev/null 2>&1; then
  echo "First run: installing the uv Python installer (one time)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh || { echo "Install failed. Check your internet connection."; read -n1 -r -p "Press any key to close."; exit 1; }
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi

SRC="video-transcriber[mlx] @ https://github.com/jwyck/video-transcriber/archive/refs/heads/main.zip"
echo "Checking for updates to video-transcriber..."
uv tool install --quiet --python 3.12 --reinstall-package video-transcriber "$SRC" || {
  echo "Couldn't install video-transcriber."; read -n1 -r -p "Press any key to close."; exit 1; }
echo

transcribe-videos "$DIR" -l en 2>&1 | tee "$LOG"

echo
echo "All done. Transcripts are next to each video. You can close this window."
read -n1 -r -p "Press any key to close."
