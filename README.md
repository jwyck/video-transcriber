# video-transcriber

Point it at a folder of footage and get a transcript next to every clip. You don't open Premiere, play anything back or upload anything.

```
transcribe-videos "/Volumes/T7/Walter Martin Interview"
```

```
Found 6 file(s): 5 to transcribe, 1 already done.
Engine: mlx / turbo
[1/5] A001_C003_interview.mov
   done: 4,812 words, 00:31:07 of audio in 94s, 19.9x realtime  -> A001_C003_interview.txt, A001_C003_interview.srt
[2/5] A001_C004_broll.mov
   skipped: no audio track (b-roll?)
...
```

Built for video editors who have drives full of interviews and need searchable text, captions or a paper edit, fast.

## How it works

1. **Finds every video** in the folders you give it, including subfolders. It handles .mov, .mp4, .mxf, .mts, .mkv and more, plus audio files.
2. **Pulls the audio track straight out with ffmpeg.** Nothing is played back in real time, so a 30-minute interview takes a minute or two.
3. **Transcribes on your machine with [Whisper](https://github.com/openai/whisper).** No footage leaves your computer, which matters if your work is under NDA.
4. **Writes transcripts next to each clip:** a `.txt` file to read and a `.srt` file with timecodes you can import into Premiere or Resolve as captions.
5. **Skips clips that already have transcripts**, so you can run it again on a folder as new footage comes in.

## No-Terminal option (Mac)

Download [`mac/Transcribe Videos.command`](mac/Transcribe%20Videos.command), drop it into a folder of footage and double-click it. It installs everything the first time, with no password and no Homebrew, then transcribes every video in that folder on your Mac's GPU. A `transcribe-log.txt` file is saved alongside the transcripts.

If macOS says it can't verify the file, right-click it, choose **Open** and confirm once.

## Install (Mac)

You need [Homebrew](https://brew.sh).

```bash
brew install ffmpeg pipx
pipx ensurepath
pipx install "video-transcriber[mlx] @ git+https://github.com/jwyck/video-transcriber"
```

Open a new Terminal window and `transcribe-videos --help` should work. The `[mlx]` extra uses Apple's GPU on M-series Macs, which is several times faster. On Intel Macs, Linux or Windows, leave it off:

```bash
pipx install "git+https://github.com/jwyck/video-transcriber"
```

The first run downloads the Whisper model (about 1.5 GB for `turbo`, 500 MB for `small`). After that, it runs fully offline.

**Updating:** `pipx upgrade video-transcriber`

## Usage

```bash
# A whole folder (and its subfolders)
transcribe-videos ~/Movies/Pender

# Specific clips
transcribe-videos clip1.mov clip2.mp4

# Several folders at once
transcribe-videos "/Volumes/T7/Day 1" "/Volumes/T7/Day 2"

# See what it would do without doing it
transcribe-videos /Volumes/T7 --dry-run
```

### Useful options

| Option | What it does |
|---|---|
| `-l en` | Set the language instead of auto-detecting. Slightly faster and avoids mistakes on short clips. |
| `--prompt "MichieHamlett, MRCOOL, Wardensville"` | Names and terms Whisper should spell correctly. |
| `--audio-track 1` | Use the second audio track (0 is the first). For when the lav is recorded on its own track. |
| `--channel left` | Use only the left channel (or `right`). For a lav on ch1 and the camera mic on ch2. |
| `-f txt,srt,vtt,json,md` | Choose output formats. `md` gives timestamped paragraphs, and `json` has every segment with times. |
| `-o ~/Transcripts` | Put transcripts in a separate folder, mirroring the source folders, instead of next to the clips. Use it when the footage drive is read-only. |
| `-m small` | Model choice: `tiny`, `base`, `small`, `medium`, `large-v3`, `turbo`. Bigger is more accurate but slower. |
| `--overwrite` | Redo clips that already have transcripts. |
| `--no-recursive` | Don't look inside subfolders. |

### Output formats

- **`.txt`**: clean paragraphs, split wherever the speaker pauses.
- **`.srt` / `.vtt`**: timecoded captions. In Premiere, use *File → Import* and drag the file onto a caption track.
- **`.md`**: paragraphs with `[00:12:41]` timestamps, good for a paper edit.
- **`.json`**: every segment with its start and end time, for scripts and other tools.

## Speed

Speed depends on the machine and the model. Rough numbers for an M-series Mac:

| Engine | Model | Approx. speed |
|---|---|---|
| mlx (Apple GPU) | turbo | 15–30x realtime |
| faster-whisper (CPU) | small | 5–10x realtime |
| faster-whisper (CPU) | large-v3 | 1–2x realtime |

## Using it with Claude

The [`skill/video-transcriber`](skill/video-transcriber/SKILL.md) folder is a Claude skill. If you add it to Claude, you can say *"transcribe the videos in my Walter Martin folder"*, and Claude installs the tool, runs it on the folder and reads you the results.

## Notes and limits

- **BRAW and R3D** can't be decoded by ffmpeg. Transcribe the proxies or an audio export instead.
- **B-roll without audio** is skipped automatically. B-roll *with* wind or ambient noise may produce a few junk lines. Silence skipping (VAD) filters most of them out.
- **Speaker labels** (who said what) aren't included yet.
- Whisper occasionally invents a phrase in long silences. Check quotes against the footage before they go in front of a client.

## License

MIT
