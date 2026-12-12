# AI Media Toolkit

Utility scripts for downloading YouTube reference videos, trimming frame-accurate clips (H.264 + AAC `.mp4`, ready for tools like Kling Motion Control), and picking crisp full-resolution frames from video files.

All commands below assume you are running from the `ai-media-toolkit/` folder:

```powershell
cd ai-media-toolkit
```

---

## Prerequisites (One-Time Setup)

- **Python 3.10+**
- **FFmpeg** on `PATH` (for video merging and trimming)
- **Deno** (required by `yt-dlp` for YouTube JavaScript challenge solving)
- **Chrome or Edge** (optional, used for automatic YouTube sign-in popup)

Install dependencies on Windows (PowerShell):

```powershell
pip install -U "yt-dlp[default]" opencv-python
winget install DenoLand.Deno
```

*(Restart your terminal after installing Deno if `deno` is not yet on `PATH`—though `yt_ref_downloader.py` also auto-detects WinGet's Deno install location.)*

---

## 1. YouTube Reference Downloader & Clipper (`yt_ref_downloader.py`)

Downloads YouTube videos in **H.264 (`avc1`) + AAC (`mp4a`) `.mp4`** format, caches full downloads locally, and trims clips with FFmpeg.

### Common Scenarios

#### Download a full video (or YouTube Short)
```powershell
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID"
python yt_ref_downloader.py "https://www.youtube.com/shorts/SHORT_ID"
```
Saved to `youtube_refs/<title> [<VIDEO_ID>].mp4`.

#### Download and extract a clip
```powershell
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --start 00:01:26 --duration 15
```
`--start` accepts either **`HH:MM:SS`** (seconds must be `00`–`59`, e.g., `00:01:26`, not `00:00:86`) or **plain seconds** (e.g., `86`):
```powershell
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --start 86 --duration 15
```

#### Trim an already-downloaded local video (no YouTube download)
Pass the local file path directly instead of a URL:
```powershell
python yt_ref_downloader.py "youtube_refs\your_video.mp4" --start 00:00:45 --duration 15
```
*(Tip: in PowerShell, type `youtube_refs\` and press **Tab** to auto-complete the filename.)*

#### Cut another clip from a video you already downloaded via URL
Re-running with the same YouTube URL automatically detects the cached `*[VIDEO_ID].mp4` in `youtube_refs/` and skips downloading:
```powershell
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --start 00:02:30 --duration 8
```

#### Sign in to YouTube (bot-check / age-gated / login-required videos)
- **Automatic**: If YouTube asks to confirm you're not a bot, the script automatically opens Chrome (or Edge) to YouTube sign-in. Once you sign in, it saves `youtube_cookies.txt` in your current working directory, closes the popup window, and retries the download. Future runs reuse `youtube_cookies.txt` automatically.
- **Sign in upfront or refresh expired cookies**:
  ```powershell
  python yt_ref_downloader.py --auth
  ```
- **Choose a specific browser for the sign-in popup**:
  ```powershell
  python yt_ref_downloader.py --auth --auth-browser edge
  ```
- **Use an existing `cookies.txt` file or read directly from Firefox**:
  ```powershell
  python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --cookies path\to\cookies.txt
  python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --cookies-from-browser firefox
  ```

#### Custom output folder, resolution cap, or force re-download
```powershell
# Cap resolution to 720p and save to a custom folder
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --max-height 720 --out clips_720p

# Ignore local cache and re-download
python yt_ref_downloader.py "https://www.youtube.com/watch?v=VIDEO_ID" --force
```

### All Options (`yt_ref_downloader.py`)

| Flag | Default | Description |
| :--- | :--- | :--- |
| `source` | *(required unless `--auth`)* | YouTube URL or path to a local `.mp4` file |
| `--start` | `None` | Clip start time (`HH:MM:SS` or seconds, e.g. `00:01:26` or `86`) |
| `--duration` | `None` | Clip length in seconds (e.g. `15` or `8.5`) |
| `--out` | `youtube_refs` | Output folder for downloaded videos |
| `--max-height` | `1080` | Maximum vertical video resolution |
| `--force` | `False` | Re-download even if a cached file exists |
| `--auth` | `False` | Launch browser sign-in popup and save cookies |
| `--auth-browser` | Auto (`chrome`, then `edge`) | Browser for `--auth` popup (`chrome`, `edge`, or exe path) |
| `--no-browser-auth` | `False` | Disable automatic sign-in popup on YouTube auth errors |
| `--cookies` | `./youtube_cookies.txt` | Path to Netscape `cookies.txt` file |
| `--cookies-from-browser` | `None` | Read cookies directly via `yt-dlp` (e.g. `firefox`) |
| `--js-runtimes` | Auto (`deno`/`node`/`bun`) | Explicit JS runtime for `yt-dlp` (e.g. `deno`, `node:C:\path\node.exe`) |

---

## 2. Frame Picker (`frame_picker.py`)

Interactively scrub through any `.mp4`, `.mov`, or `.mkv` video frame-by-frame to export clean, full-resolution PNGs (ideal for picking sharp, low-motion-blur reference portraits).

### Usage

```powershell
# Saves PNGs to <video_name>_frames/
python frame_picker.py "youtube_refs\your_video.mp4"

# Save PNGs to a custom output folder
python frame_picker.py "youtube_refs\your_video.mp4" my_selected_frames
```

### Controls

| Key | Action |
| :--- | :--- |
| `S` or `Space` | Save current frame (full native resolution, no HUD overlay) |
| `D` or `.` | Step forward 1 frame |
| `A` or `,` | Step backward 1 frame |
| `W` | Jump forward 1 second |
| `X` | Jump backward 1 second |
| Slider | Scrub anywhere in the video |
| `Q` or `Esc` | Quit |

Exported files are named `<video_name>_f<frame_number>_<timestamp>s.png` (for example, `clip_f00079_3.29s.png`).

---

## Git & Privacy

`.gitignore` is configured to ignore all media files (videos, audio, DAW projects, images), content folders (`youtube_refs/`, `*_frames/`, `sound/`, `pics/`, `kling generated/`, `song covers/`), and cookie files (`youtube_cookies.txt`). Never commit `youtube_cookies.txt` to version control.
