# VIX HARVEST

Private Telegram archive for direct video files on websites you own or have explicit permission to archive. Python 3.11+, Kurigram, asyncio, SQLite WAL, FFmpeg. This is the restricted direct-media implementation from the conversation, formatted into deployable files.

## 1. VPS setup (Ubuntu 24.04 recommended)

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip ffmpeg unzip
unzip VIX-HARVEST.zip
cd VIX-HARVEST
cp .env.example .env
chmod 600 .env
nano .env
```

Recommended: 2 GB RAM, at least 10 GB free disk, stable network.

## 2. Telegram configuration

Create your bot using @BotFather and /newbot. Put the token in BOT_TOKEN. Visit https://my.telegram.org, sign in, open API development tools, create an application and copy the numeric API_ID and API_HASH. Create a private channel and add your bot as an administrator with permission to post. Set TARGET_CHANNEL_ID to the numeric -100... channel ID (or @username for a public channel). Set ALLOWED_USER_IDS to your numeric Telegram user IDs, comma-separated. Only these users can command the bot in a private chat. Never share the .env or session files.

Set ALLOWED_DOMAINS to exact comma-separated hostnames you own or are explicitly authorized to archive. Do not add unrelated third-party sites. A job remains on the exact starting host. The crawler respects robots.txt, stops on access restrictions, and does not follow redirects. The supplied URL must be canonical. No credentials are included in this ZIP.

Other settings: MAX_FILE_MB (1900 by default, maximum 2000 MiB), MAX_VIDEOS_PER_JOB (200), MIN_DURATION_SEC (45), CONCURRENCY (always 1), WORK_DIR (./data), DISK_MIN_FREE_GB (3), RATE_LIMIT_RPS (1, max 2), MAX_DEPTH (6), MAX_PAGES (2000).

## 3. Start

```bash
bash run.sh
```

This installs pinned dependencies in .venv and starts the bot. Open your bot, send /start, and use /job followed by a canonical authorized website URL or a direct video URL on that host. Use `max=1` for a single-file test.

## 4. Commands

| Command | Purpose |
|---|---|
| /start, /help | Help |
| /job URL [max=N] | Start archive |
| /status | Live snapshot |
| /pause | Pause after current file |
| /resume | Continue |
| /cancel | Stop after current file |
| /purge | Clear pending records without removing dedupe history |
| /stats | Persistent state counts |
| /seen URL | Check confirmed or uncertain upload history |
| /blacklist DOMAIN | Reject hostname |
| /setchannel ID | Change destination after permission check |
| /limits | Configured limits |

## 5. Pipeline

The HTML/sitemap crawler and one sequential media processor run as separate asynchronous tasks. SQLite is the persistent queue. Downloads use bounded chunks, size and disk limits, stall timeout, three attempts, and range resume with a strong ETag. FFprobe checks duration and video dimensions. Duplicate detection uses normalized URL hashes, a fingerprint of the first MiB plus file length, and a heuristic duration/resolution/size signature. Thumbnail generation evaluates five grayscale frames. H.264 MP4/M4V files are sent as streaming videos with a custom thumbnail. The returned Telegram message ID is committed to SQLite before local cleanup. No concurrent media files are processed. Uncertain uploads stop the job and retain the local file temporarily to avoid accidental duplicate delivery.

## 6. 24/7 systemd service

After completing configuration and a foreground test, stop the foreground process with Ctrl+C. From the project folder:

```bash
sudo useradd --system --home-dir /opt/vixharvest --shell /usr/sbin/nologin vixharvest
sudo mkdir -p /opt/vixharvest
sudo cp -a . /opt/vixharvest/
sudo rm -rf /opt/vixharvest/.venv
sudo chown -R vixharvest:vixharvest /opt/vixharvest
sudo chmod 600 /opt/vixharvest/.env
sudo cp systemd/vixharvest.service /etc/systemd/system/vixharvest.service
sudo systemctl daemon-reload
sudo systemctl enable --now vixharvest
sudo systemctl status vixharvest
```

The useradd command is only needed once. Logs: `sudo journalctl -u vixharvest -f`. Restart: `sudo systemctl restart vixharvest`. Stop: `sudo systemctl stop vixharvest`. Do not run two instances simultaneously.

## 7. Data and recovery

- `data/harvest.sqlite3`: jobs, queue, dedupe history and settings.
- `data/temp/`: temporary media and thumbnails.
- `data/vixharvest.session`: sensitive MTProto session.
- `logs/bot.log`: rotating 10 MiB logs, three backups.
- Startup removes temporary files older than 24 hours. Interrupted downloads are queued again; interrupted uploads are marked UNCERTAIN. Inspect your channel before any manual reprocessing. Automatic exactly-once delivery is not guaranteed. A resumed job rescans the root; crawl frontier and live discovery counters are not persisted. Graceful shutdown finishes the current file where possible.

## 8. Honest limitations

Only authorized, direct media discovery is included. No anti-bot evasion, browser impersonation, FlareSolverr, Playwright challenge bypass, CAPTCHA circumvention, clearance cookie reuse, HLS/DRM or third-party embed extraction. Use an authorized export endpoint for protected websites you administer. HTTP 401/403/429 and detected challenges stop access for the host for the process lifetime. This version uses aiohttp rather than curl_cffi. Only H.264 MP4/M4V are uploaded; other formats are skipped. Oversized files are skipped, not split. The Telegram application limit is configured at 2000 MiB; additional account limitations may apply. Parallel upload connections are not configured. Thumbnail heuristics cannot guarantee nonblank frames. Duplicate signatures are heuristic and may produce false positives or miss re-encoded copies. This package is a source-code draft, not a production-certified deployment.

## 9. Verification

Python syntax, shell syntax and ZIP integrity are checked at packaging time. Live Telegram authentication, actual uploads, dependency installation on the target VPS, and end-to-end network behavior are not tested here. Verify /start, /limits, a single authorized video upload, channel playback, deletion, a repeated duplicate test, and pause/resume before large jobs. Review journal logs if startup fails.
