import hashlib
import ipaddress
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

MEDIA_EXTENSIONS = ('.mp4', '.mov', '.webm', '.m4v')

def normalize_url(url):
    p = urlsplit(url.strip())
    if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
        raise ValueError('Invalid HTTP(S) URL')
    host = p.hostname.encode('idna').decode('ascii').lower().rstrip('.')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError('IP-literal URLs not accepted')
    if p.port is not None and p.port != (443 if p.scheme == 'https' else 80):
        raise ValueError('Nonstandard port')
    return urlunsplit((p.scheme, host, p.path or '/', p.query, ''))

def domain(url):
    return urlsplit(url).hostname or ''

def url_hash(url):
    return hashlib.sha256(normalize_url(url).encode()).hexdigest()

def is_media(url):
    return urlsplit(url).path.lower().endswith(MEDIA_EXTENSIONS)

def safe_filename(url, title):
    title = unicodedata.normalize('NFKD', title).encode('ascii', 'ignore').decode()
    title = re.sub(r'[^a-zA-Z0-9_-]+', '_', title).strip('_') or 'video'
    suffix = hashlib.sha1(url.encode()).hexdigest()[:10]
    extension = '.' + urlsplit(url).path.rsplit('.', 1)[-1].lower()
    if extension not in MEDIA_EXTENSIONS:
        extension = '.mp4'
    base = f'{domain(url)}_{title}'[:60-len(suffix)-len(extension)-1]
    return f'{base}_{suffix}{extension}'

@dataclass(slots=True)
class Candidate:
    url: str
    referer: str
    title: str
    kind: str = 'DIRECT'

@dataclass(slots=True)
class VideoInfo:
    duration: float
    width: int
    height: int
    size: int
    codec: str

    @property
    def signature(self):
        return f'{round(self.duration, 1)}:{self.width}x{self.height}:{self.size}'
