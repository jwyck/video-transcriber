---
name: video-transcriber
description: Transcribe video or audio files in a folder (or single files) on the user's computer into .txt and .srt transcripts using local Whisper, without opening an editor. Use when the user asks to transcribe footage, interviews, clips, a folder of videos, or wants captions/SRT or a paper edit from video files.
---

# Video transcriber

Runs [`transcribe-videos`](https://github.com/jwyck/video-transcriber) on the user's files. It pulls the audio out with ffmpeg (nothing is played back), transcribes locally with Whisper, and writes `<clip>.txt` and `<clip>.srt` next to each video. Clips that already have transcripts are skipped.

## 1. Get access to the folder

The footage is on the user's computer. If the folder isn't connected yet, call `get_device_info` to see what's connected, then `device_request_folder_access` for the folder they named. Request write access, because transcripts are saved next to the clips. If they only want read-only access, use `-o` to write the transcripts to a different connected folder.

In `device_bash`, the folder is at `$HOME/mnt/<folder-name>`.

## 2. Install (once per session)

```bash
which transcribe-videos || pip install --user -q "git+https://github.com/jwyck/video-transcriber" 2>&1 | tail -3
export PATH="$HOME/.local/bin:$PATH"; transcribe-videos --version
which ffmpeg ffprobe || echo "no ffmpeg"
```

If pip refuses with "externally-managed-environment", add `--break-system-packages`. If ffmpeg is missing, try `sudo apt-get install -y ffmpeg` (or `apt-get` without sudo). If that's not possible, the tool still works by decoding with PyAV, but `--audio-track` and `--channel` are ignored.

## 3. Check what will be transcribed

```bash
export PATH="$HOME/.local/bin:$PATH"
transcribe-videos "$HOME/mnt/<folder>" --dry-run
```

Tell the user how many clips there are and how many are already done.

## 4. Run it in the background

A device_bash call times out after about 3 minutes and transcription takes longer, so start it detached and poll the log:

```bash
export PATH="$HOME/.local/bin:$PATH"
LOG="$HOME/transcribe-$(date +%s).log"
nohup transcribe-videos "$HOME/mnt/<folder>" -l en -m small > "$LOG" 2>&1 &
echo "$LOG"
```

Then check on it every minute or so with `tail -5 "$LOG"` until it prints `Finished in`. Don't start a second run on the same folder while one is going.

### Choosing options

- `device_bash` runs in a Linux VM with no Apple GPU, so use the CPU engine. `-m small` is the default and a good balance. Use `-m medium` if the user cares more about accuracy than speed, or `-m base` for a quick rough pass.
- Pass `-l en` unless the footage isn't in English.
- Use `--prompt` for names and jargon you know from the conversation, like client names, places or brand names, for example `--prompt "MichieHamlett, Les Bowers, MRCOOL"`.
- If the user says the lav is on its own track, use `--audio-track 1`. If it's on one channel, use `--channel left` (or `right`).
- `-f txt,srt` is the default. Add `md` for timestamped paragraphs (good for a paper edit) or `json` for segment data.

## 5. Report back

When the run finishes, read the summary at the end of the log. Tell the user:

- How many clips were transcribed, how many were skipped because they were already done or had no audio, and which failed and why.
- Where the transcripts are.

If they want the content, read the `.txt` files with `cat` and summarize them, pull quotes, or build a paper edit from them. Use the `.md` or `.srt` output when timecodes are needed.

## Troubleshooting

- **The model download fails with 403 or a proxy error.** The Whisper models come from Hugging Face. Tell the user to allow `huggingface.co` and `*.hf.co` in claude.ai under Settings → Capabilities (on Team/Enterprise plans, their admin does this), then retry. Models download once per session.
- **"no audio track"** means B-roll. Those clips are skipped, which is expected.
- **BRAW/R3D** can't be decoded. Ask for proxies or an audio export.
- **Read-only file system** means the folder is connected read-only. Rerun with `-o "$HOME/mnt/<writable-folder>/Transcripts"`.
- **Very long batches.** The faster option is the user running the same command natively in Terminal with the `[mlx]` install (see the README), which uses the Mac's GPU at 15–30x realtime.
