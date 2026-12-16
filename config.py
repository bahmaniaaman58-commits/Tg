import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
os.umask(0o077)

def required(name):
    value = os.getenv(name, '').strip()
    if not value:
        raise RuntimeError(f'Missing configuration: {name}')
    return value

def chat_id(value):
    return int(value) if str(value).lstrip('-').isdigit() else str(value)

BOT_TOKEN = required('BOT_TOKEN')
API_ID = int(required('API_ID'))
API_HASH = required('API_HASH')
TARGET_CHANNEL_ID = chat_id(required('TARGET_CHANNEL_ID'))
ALLOWED_USER_IDS = {int(x.strip()) for x in required('ALLOWED_USER_IDS').split(',') if x.strip()}
ALLOWED_DOMAINS = {x.strip().lower().rstrip('.') for x in required('ALLOWED_DOMAINS').split(',') if x.strip()}
MAX_FILE_MB = int(os.getenv('MAX_FILE_MB', '1900'))
MAX_VIDEOS_PER_JOB = int(os.getenv('MAX_VIDEOS_PER_JOB', '200'))
MIN_DURATION_SEC = int(os.getenv('MIN_DURATION_SEC', '45'))
CONCURRENCY = 1
MAX_DEPTH = int(os.getenv('MAX_DEPTH', '6'))
MAX_PAGES = int(os.getenv('MAX_PAGES', '2000'))
DISK_MIN_FREE_GB = float(os.getenv('DISK_MIN_FREE_GB', '3'))
RATE_LIMIT_RPS = float(os.getenv('RATE_LIMIT_RPS', '1'))
if not (1 <= MAX_FILE_MB <= 2000 and 0 < RATE_LIMIT_RPS <= 2 and 1 <= MAX_DEPTH <= 6 and 1 <= MAX_PAGES <= 2000 and MAX_VIDEOS_PER_JOB >= 1 and MIN_DURATION_SEC >= 0 and DISK_MIN_FREE_GB >= 0):
    raise ValueError('Invalid media, crawl or storage limits')
if not ALLOWED_USER_IDS or not ALLOWED_DOMAINS:
    raise ValueError('User and domain allowlists cannot be empty')
WORK_DIR = Path(os.getenv('WORK_DIR', './data')).resolve()
TEMP_DIR = WORK_DIR / 'temp'
DB_PATH = WORK_DIR / 'harvest.sqlite3'
LOG_DIR = Path('./logs').resolve()
MAX_BYTES = MAX_FILE_MB * 1024**2
MIN_FREE_BYTES = int(DISK_MIN_FREE_GB * 1024**3)
USER_AGENT = 'VIX-Harvest/1.0'
CHUNK_SIZE = 1024**2
REPORT_INTERVAL = 3
for directory in (WORK_DIR, TEMP_DIR, LOG_DIR):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
