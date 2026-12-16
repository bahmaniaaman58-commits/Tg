import asyncio
import hashlib
import re
import shutil
import time
from collections import deque
from config import CHUNK_SIZE, MAX_BYTES, MIN_FREE_BYTES, TEMP_DIR
from crawler import AccessDenied, RateLimited
from models import safe_filename, domain

class DownloadRejected(Exception): pass
class DownloadMeter:
    def __init__(self,reporter):
        self.reporter=reporter; self.started=time.monotonic(); self.samples=deque(); self.transferred=0; self.peak=0.0
    @property
    def average(self): return self.transferred/max(time.monotonic()-self.started,.001)/1024**2
    def update(self,received,total,amount):
        now=time.monotonic(); self.transferred+=amount; self.samples.append((now,self.transferred))
        while len(self.samples)>1 and now-self.samples[0][0]>10: self.samples.popleft()
        speed=self.average
        if len(self.samples)>1:
            t,n=self.samples[0]; speed=(self.transferred-n)/max(now-t,.001)/1024**2
        self.peak=max(self.peak,speed)
        r=self.reporter; r.live_speed=speed; r.average_speed=self.average; r.downloaded=received; r.total_bytes=total
        r.eta=max(0,total-received)/(speed*1024**2) if total and speed>0 else None

def check_disk(extra=0):
    if shutil.disk_usage(TEMP_DIR).free<MIN_FREE_BYTES+extra: raise DownloadRejected('Insufficient disk space')

async def download(item,network,reporter):
    url=item['url']
    if not await network.allowed(url): raise DownloadRejected('robots.txt disallowed download')
    filename=safe_filename(url,item['title']); final=TEMP_DIR/filename; partial=TEMP_DIR/(filename+'.part')
    partial.unlink(missing_ok=True)
    meter=DownloadMeter(reporter); etag=None; reporter.filename=filename
    try:
        for attempt in range(3):
            try:
                check_disk()
                offset=partial.stat().st_size if partial.exists() else 0
                if offset and not etag: partial.unlink(); offset=0
                headers={}
                if domain(item['referer'])==domain(url): headers['Referer']=item['referer']
                if offset: headers.update({'Range':f'bytes={offset}-','If-Range':etag})
                async with network.request(url,headers=headers) as response:
                    if response.status not in (200,206): raise OSError(f'HTTP {response.status}')
                    if any(x in response.headers.get('Content-Type','').lower() for x in ('text/','json','mpegurl','xml')): raise DownloadRejected('Not a direct video')
                    new_etag=response.headers.get('ETag')
                    if response.status==206:
                        match=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',response.headers.get('Content-Range',''))
                        if not match or int(match.group(1))!=offset: raise OSError('Invalid Content-Range')
                        if not etag or new_etag!=etag:
                            partial.unlink(missing_ok=True); etag=None; raise OSError('Changed entity')
                        total=int(match.group(3))
                    else:
                        offset=0; total=int(response.headers.get('Content-Length','0')); etag=new_etag if new_etag and not new_etag.startswith('W/') else None
                    if total>MAX_BYTES: raise DownloadRejected('Size exceeds limit')
                    if total: check_disk(max(0,total-offset))
                    received=offset
                    with partial.open('ab' if offset else 'wb') as out:
                        async for chunk in response.content.iter_chunked(CHUNK_SIZE):
                            if received+len(chunk)>MAX_BYTES: raise DownloadRejected('Size exceeds limit')
                            check_disk(len(chunk)); await asyncio.to_thread(out.write,chunk); received+=len(chunk); meter.update(received,total,len(chunk))
                        await asyncio.to_thread(out.flush)
                    if total and received!=total: raise OSError('Incomplete transfer')
                    if received<100_000: raise DownloadRejected('File too small')
                    partial.replace(final); return final,meter.average,meter.peak
            except (AccessDenied,RateLimited,DownloadRejected): raise
            except Exception:
                if attempt==2: raise
                await asyncio.sleep((2,8)[attempt])
    finally: partial.unlink(missing_ok=True)

def fingerprint(path):
    with path.open('rb') as f: first=f.read(1024**2)
    return hashlib.sha256(first+path.stat().st_size.to_bytes(8,'big')).hexdigest()
