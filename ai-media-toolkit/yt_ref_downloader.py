import argparse
import base64
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import yt_dlp


YOUTUBE_AUTH_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?service=youtube&continue=https%3A%2F%2Fwww.youtube.com%2F"
)
DEFAULT_COOKIE_FILENAME = "youtube_cookies.txt"
AUTH_COOKIE_NAMES = {"SAPISID", "__Secure-3PAPISID", "SID"}
SECONDARY_AUTH_COOKIE_NAMES = {"LOGIN_INFO", "HSID", "SSID", "__Secure-1PSID", "__Secure-3PSID"}
SAVE_COOKIE_DOMAINS = ("youtube.com", "google.com", "youtu.be")


def extract_youtube_id(url: str) -> str | None:
    match = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url)
    return match.group(1) if match else None


def find_chromium_browser(preferred: str | None = None) -> tuple[str, str] | None:
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")

    browser_candidates: dict[str, list[str]] = {
        "chrome": [
            str(Path(program_files) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(Path(program_files_x86) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            str(Path(local_app_data) / "Google" / "Chrome" / "Application" / "chrome.exe"),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            shutil.which("google-chrome") or "",
            shutil.which("chrome") or "",
            shutil.which("chromium") or "",
        ],
        "edge": [
            str(Path(program_files_x86) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(program_files) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            str(Path(local_app_data) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            shutil.which("msedge") or "",
            shutil.which("microsoft-edge") or "",
        ],
    }

    order = ["chrome", "edge"]
    if preferred:
        key = preferred.lower()
        if key in browser_candidates:
            order = [key] + [b for b in order if b != key]
        elif Path(preferred).exists():
            return (Path(preferred).stem, preferred)

    for name in order:
        for candidate in browser_candidates[name]:
            if candidate and Path(candidate).is_file():
                return (name, candidate)
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _SimpleCDPClient:
    """Minimal stdlib RFC 6455 WebSocket client for localhost Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 10.0):
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"

        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._buf = bytearray()
        self._next_id = 1

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"\r\n"
        ).encode("ascii")
        self._sock.sendall(handshake)

        while b"\r\n\r\n" not in self._buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket handshake failed: connection closed")
            self._buf.extend(chunk)

        header_end = self._buf.index(b"\r\n\r\n") + 4
        headers = bytes(self._buf[:header_end]).decode("latin-1", errors="replace")
        del self._buf[:header_end]

        status_line = headers.split("\r\n", 1)[0]
        if "101" not in status_line:
            raise ConnectionError(f"WebSocket handshake rejected: {status_line}")

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("CDP WebSocket closed")
            self._buf.extend(chunk)
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        length = len(payload)
        first_byte = 0x80 | (opcode & 0x0F)
        if length < 126:
            header = struct.pack("!BB", first_byte, 0x80 | length)
        elif length < 65536:
            header = struct.pack("!BBH", first_byte, 0x80 | 126, length)
        else:
            header = struct.pack("!BBQ", first_byte, 0x80 | 127, length)

        mask = os.urandom(4)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(header + mask + masked)

    def _recv_message(self) -> str:
        fragments = bytearray()
        while True:
            b0, b1 = self._read_exact(2)
            fin = bool(b0 & 0x80)
            opcode = b0 & 0x0F
            masked = bool(b1 & 0x80)
            length = b1 & 0x7F

            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]

            mask = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:  # Close
                raise ConnectionError("CDP WebSocket closed by browser")
            if opcode == 0x9:  # Ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue

            fragments.extend(payload)
            if fin:
                return fragments.decode("utf-8", errors="replace")

    def call(self, method: str, params: dict | None = None) -> dict:
        req_id = self._next_id
        self._next_id += 1
        message = json.dumps({"id": req_id, "method": method, "params": params or {}}).encode("utf-8")
        self._send_frame(0x1, message)

        while True:
            raw = self._recv_message()
            data = json.loads(raw)
            if data.get("id") == req_id:
                if "error" in data:
                    raise RuntimeError(f"CDP error for {method}: {data['error']}")
                return data.get("result", {})


def _cdp_http_json(port: int, endpoint: str) -> dict | list:
    url = f"http://127.0.0.1:{port}{endpoint}"
    with urllib.request.urlopen(url, timeout=2.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _domain_matches(domain: str, suffixes: tuple[str, ...]) -> bool:
    clean = domain.lstrip(".").lower()
    return any(clean == s or clean.endswith("." + s) for s in suffixes)


def _has_youtube_auth_cookies(cookies: list[dict]) -> bool:
    yt_cookie_names = {
        c.get("name", "")
        for c in cookies
        if _domain_matches(c.get("domain", ""), ("youtube.com",)) and c.get("value")
    }
    return bool(yt_cookie_names & AUTH_COOKIE_NAMES) and bool(yt_cookie_names & SECONDARY_AUTH_COOKIE_NAMES)


def _is_on_youtube_page(targets: list[dict]) -> bool:
    for target in targets:
        if target.get("type") != "page":
            continue
        url = target.get("url", "")
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        if host in ("www.youtube.com", "m.youtube.com", "youtube.com"):
            return True
    return False


def _write_netscape_cookies(cookies: list[dict], cookie_file: Path) -> int:
    lines = [
        "# Netscape HTTP Cookie File",
        "# Generated by yt_ref_downloader.py",
        "",
    ]
    count = 0
    for c in cookies:
        domain = str(c.get("domain", ""))
        if not domain or not _domain_matches(domain, SAVE_COOKIE_DOMAINS):
            continue

        name = str(c.get("name", "")).replace("\t", "").replace("\r", "").replace("\n", "")
        if not name:
            continue
        value = str(c.get("value", "")).replace("\r", "").replace("\n", "")
        path = str(c.get("path", "/")) or "/"
        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        raw_expires = c.get("expires", -1)
        expires = int(raw_expires) if not c.get("session") and raw_expires and raw_expires > 0 else 0

        lines.append(f"{domain}\t{include_subdomains}\t{path}\t{secure}\t{expires}\t{name}\t{value}")
        count += 1

    cookie_file.parent.mkdir(parents=True, exist_ok=True)
    cookie_file.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return count


def authenticate_youtube_in_browser(
    cookie_file: Path,
    preferred_browser: str | None = None,
    timeout_seconds: int = 300,
) -> Path:
    browser_info = find_chromium_browser(preferred_browser)
    if not browser_info:
        raise RuntimeError(
            "No supported Chromium browser (Chrome or Edge) was found for interactive sign-in. "
            "Pass --cookies <path> or --cookies-from-browser <browser> instead."
        )

    browser_name, browser_path = browser_info
    port = _pick_free_port()
    profile_dir = Path(tempfile.mkdtemp(prefix="yt_ref_auth_"))

    cmd = [
        browser_path,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        YOUTUBE_AUTH_URL,
    ]

    print(f"Opening {browser_name.title()} for YouTube authentication...")
    print("Sign in to your YouTube account in the browser window that opens.")
    print(f"Once signed in, cookies will be saved automatically to: {cookie_file.resolve()}")

    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cdp: _SimpleCDPClient | None = None

    try:
        # Wait for the browser's CDP endpoint to come up
        ws_url = None
        startup_deadline = time.monotonic() + 20.0
        while time.monotonic() < startup_deadline:
            if proc.poll() is not None:
                raise RuntimeError("Browser exited before authentication could start.")
            try:
                version_info = _cdp_http_json(port, "/json/version")
                if isinstance(version_info, dict) and version_info.get("webSocketDebuggerUrl"):
                    ws_url = version_info["webSocketDebuggerUrl"]
                    break
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
                time.sleep(0.25)

        if not ws_url:
            raise RuntimeError("Timed out waiting for the browser debugging endpoint.")

        def fetch_cookies() -> list[dict]:
            nonlocal cdp
            try:
                if cdp is None:
                    cdp = _SimpleCDPClient(ws_url, timeout=10.0)
                return cdp.call("Storage.getCookies").get("cookies", [])
            except RuntimeError:
                # Fallback to page-level Network.getAllCookies if Storage.getCookies is unavailable
                page_targets = _cdp_http_json(port, "/json/list")
                if isinstance(page_targets, list):
                    for target in page_targets:
                        page_ws = target.get("webSocketDebuggerUrl")
                        if target.get("type") == "page" and page_ws:
                            page_cdp = _SimpleCDPClient(page_ws, timeout=10.0)
                            try:
                                return page_cdp.call("Network.getAllCookies").get("cookies", [])
                            finally:
                                page_cdp.close()
                raise

        cdp = _SimpleCDPClient(ws_url, timeout=10.0)

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError("Browser was closed before YouTube sign-in completed.")

            try:
                targets = _cdp_http_json(port, "/json/list")
                on_youtube = isinstance(targets, list) and _is_on_youtube_page(targets)
                cookies = fetch_cookies()
            except (urllib.error.URLError, TimeoutError, OSError, ConnectionError, RuntimeError):
                if cdp is not None:
                    cdp.close()
                    cdp = None
                time.sleep(0.5)
                continue

            if on_youtube and _has_youtube_auth_cookies(cookies):
                # Give YouTube a brief moment to finish setting post-redirect session cookies
                time.sleep(2.5)
                try:
                    cookies = fetch_cookies()
                except (OSError, ConnectionError, RuntimeError):
                    pass

                saved_count = _write_netscape_cookies(cookies, cookie_file)
                print(f"Signed in! Saved {saved_count} cookies -> {cookie_file.resolve()}")
                if cdp is not None:
                    try:
                        cdp.call("Browser.close")
                    except (OSError, ConnectionError, RuntimeError):
                        pass
                return cookie_file

            time.sleep(1.0)

        raise TimeoutError(f"Timed out after {timeout_seconds}s waiting for YouTube sign-in.")
    finally:
        if cdp is not None:
            cdp.close()
        if proc.poll() is None:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        shutil.rmtree(profile_dir, ignore_errors=True)


def _parse_js_runtimes(spec: str | None) -> dict[str, dict[str, str]] | None:
    if spec:
        runtimes: dict[str, dict[str, str]] = {}
        for item in spec.split(","):
            item = item.strip()
            if not item:
                continue
            if ":" in item:
                name, path = item.split(":", 1)
                runtimes[name.strip()] = {"path": path.strip()}
            else:
                runtimes[item] = {}
        return runtimes or None

    # Auto-detect installed JS runtimes (including WinGet and default Windows install paths)
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    deno_candidates: list[str] = [
        shutil.which("deno") or "",
        str(Path.home() / ".deno" / "bin" / "deno.exe"),
    ]
    if local_app_data:
        deno_candidates.append(str(Path(local_app_data) / "Microsoft" / "WinGet" / "Links" / "deno.exe"))
        winget_pkgs = Path(local_app_data) / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            deno_candidates.extend(str(p) for p in winget_pkgs.glob("DenoLand.Deno_*/deno.exe"))

    for candidate in deno_candidates:
        if candidate and Path(candidate).is_file():
            return {"deno": {"path": candidate}}

    node_candidates = [
        shutil.which("node") or "",
        r"C:\Program Files\nodejs\node.exe",
        r"C:\Program Files (x86)\nodejs\node.exe",
    ]
    for candidate in node_candidates:
        if candidate and Path(candidate).is_file():
            return {"node": {"path": candidate}}

    bun_path = shutil.which("bun") or str(Path.home() / ".bun" / "bin" / "bun.exe")
    if bun_path and Path(bun_path).is_file():
        return {"bun": {"path": bun_path}}

    return None


def _is_auth_required_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    triggers = (
        "sign in to confirm",
        "not a bot",
        "use --cookies",
        "login required",
        "sign in to view",
    )
    return any(t in msg for t in triggers)


def resolve_video_source(
    source: str,
    out_path: Path,
    max_height: int,
    force: bool,
    cookie_file: Path,
    cookies_from_browser: str | None = None,
    js_runtimes_spec: str | None = None,
    auth_browser: str | None = None,
    allow_browser_auth: bool = True,
) -> Path:
    # 1. If 'source' is already a local file path, use it directly
    local_candidate = Path(source)
    if local_candidate.exists() and local_candidate.is_file():
        print(f"Using local video file -> {local_candidate.resolve()}")
        return local_candidate

    # 2. Check if a video with this YouTube ID already exists in the output folder
    video_id = extract_youtube_id(source)
    if video_id and not force:
        existing = [p for p in out_path.glob("*.mp4") if p.stem.endswith(f"[{video_id}]")]
        if existing:
            print(f"Found cached video (skipping download) -> {existing[0].resolve()}")
            return existing[0]

    # 3. Otherwise, download and merge from YouTube
    format_selector = (
        f"bestvideo[height<={max_height}][vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
        f"bestvideo[height<={max_height}]+bestaudio/best[height<={max_height}]/best"
    )

    def build_ydl_opts() -> dict:
        opts: dict = {
            "format": format_selector,
            "outtmpl": str(out_path / "%(title).80s [%(id)s].%(ext)s"),
            "merge_output_format": "mp4",
            "noplaylist": True,
            "overwrites": force,
            "postprocessor_args": {"merger": ["-c:v", "copy", "-c:a", "aac"]},
        }
        js_runtimes = _parse_js_runtimes(js_runtimes_spec)
        if js_runtimes:
            opts["js_runtimes"] = js_runtimes
            runtime_summary = ", ".join(
                f"{k} ({v['path']})" if v.get("path") else k for k, v in js_runtimes.items()
            )
            print(f"Using JS runtime -> {runtime_summary}")
        opts["remote_components"] = ["ejs:github"]

        if cookies_from_browser:
            opts["cookiesfrombrowser"] = tuple(cookies_from_browser.split(":", 1))
        elif cookie_file.is_file():
            print(f"Using saved cookies -> {cookie_file.resolve()}")
            opts["cookiefile"] = str(cookie_file)
        return opts

    print(f"Downloading video + audio from: {source}")
    for attempt in range(2):
        ydl_opts = build_ydl_opts()
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(source, download=True)
                downloaded_file = Path(ydl.prepare_filename(info)).with_suffix(".mp4")
            print(f"Saved full video -> {downloaded_file.resolve()}")
            return downloaded_file
        except yt_dlp.utils.DownloadError as exc:
            if attempt == 0 and allow_browser_auth and not cookies_from_browser and _is_auth_required_error(exc):
                print("\nYouTube requested sign-in. Launching browser authentication...")
                authenticate_youtube_in_browser(cookie_file, preferred_browser=auth_browser)
                print("Retrying download with saved cookies...\n")
                continue
            raise

    raise RuntimeError("Failed to download video.")


def trim_clip(video_file: Path, start_time: str, duration: float) -> Path:
    safe_start = start_time.replace(":", "-")
    clip_file = video_file.with_name(f"{video_file.stem}_clip_{safe_start}_{duration:g}s.mp4")
    cmd = [
        "ffmpeg",
        "-y",
        "-ss", str(start_time),
        "-i", str(video_file),
        "-t", str(duration),
        "-c:v", "libx264",
        "-crf", "18",
        "-preset", "fast",
        "-c:a", "aac",
        "-b:a", "192k",
        str(clip_file),
    ]
    print(f"Extracting {duration:g}s clip starting at {start_time}...")
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        print(f"FFmpeg failed (exit code {result.returncode}):", file=sys.stderr)
        if result.stderr:
            print(result.stderr.strip(), file=sys.stderr)
        sys.exit(result.returncode)
    print(f"Saved trimmed clip -> {clip_file.resolve()}")
    return clip_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Download or reuse a video and trim clips with FFmpeg.")
    parser.add_argument("source", nargs="?", help="YouTube URL OR path to an already-downloaded local .mp4 file")
    parser.add_argument("--out", default="youtube_refs", help="Output folder (default: youtube_refs)")
    parser.add_argument("--start", default=None, help="Clip start timestamp (e.g., 00:02:30 or 150)")
    parser.add_argument("--duration", type=float, default=None, help="Clip duration in seconds (e.g., 5)")
    parser.add_argument("--max-height", type=int, default=1080, help="Max vertical resolution (default: 1080)")
    parser.add_argument("--force", action="store_true", help="Force re-download even if cached locally")
    parser.add_argument(
        "--cookies",
        default=DEFAULT_COOKIE_FILENAME,
        help=f"Path to Netscape cookies.txt file (default: ./{DEFAULT_COOKIE_FILENAME} in current folder)",
    )
    parser.add_argument(
        "--cookies-from-browser",
        default=None,
        help="Read cookies directly from a browser via yt-dlp (e.g., firefox, chrome, edge)",
    )
    parser.add_argument(
        "--auth",
        action="store_true",
        help="Pop up a browser window to sign in to YouTube and save cookies before downloading",
    )
    parser.add_argument(
        "--auth-browser",
        default=None,
        help="Browser to launch for --auth popup (chrome, edge, or full executable path)",
    )
    parser.add_argument(
        "--no-browser-auth",
        action="store_true",
        help="Do not automatically pop up a browser when YouTube asks to sign in",
    )
    parser.add_argument(
        "--js-runtimes",
        default=None,
        help="JS runtime(s) for yt-dlp (e.g., node, deno, or node:C:\\Path\\to\\node.exe)",
    )
    args = parser.parse_args()

    cookie_path = Path(args.cookies)

    if args.auth:
        authenticate_youtube_in_browser(cookie_path, preferred_browser=args.auth_browser)
        if not args.source:
            sys.exit(0)

    if not args.source:
        parser.error("the following arguments are required: source (or pass --auth to just sign in)")

    if not shutil.which("ffmpeg"):
        print("Error: 'ffmpeg' binary not found in PATH. Install ffmpeg first.")
        sys.exit(1)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    full_video = resolve_video_source(
        args.source,
        out_dir,
        args.max_height,
        args.force,
        cookie_file=cookie_path,
        cookies_from_browser=args.cookies_from_browser,
        js_runtimes_spec=args.js_runtimes,
        auth_browser=args.auth_browser,
        allow_browser_auth=not args.no_browser_auth and not args.auth,
    )

    if args.start and args.duration:
        trim_clip(full_video, args.start, args.duration)
