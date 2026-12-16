import asyncio
import ipaddress
import socket
import time
from collections import deque
from contextlib import asynccontextmanager
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
import aiohttp
from aiohttp.abc import AbstractResolver
from config import ALLOWED_DOMAINS, MAX_DEPTH, MAX_PAGES, RATE_LIMIT_RPS, USER_AGENT
from extractor import extract_html, extract_sitemap
from models import Candidate, domain, normalize_url, is_media

class AccessDenied(Exception): pass
class RateLimited(Exception): pass

class PublicResolver(AbstractResolver):
    async def resolve(self,host,port=0,family=socket.AF_INET):
        records = await asyncio.get_running_loop().getaddrinfo(host,port,family=family,type=socket.SOCK_STREAM)
        result=[]
        for fam,_,proto,_,addr in records:
            if not ipaddress.ip_address(addr[0]).is_global:
                raise OSError('Non-public address rejected')
            result.append(dict(hostname=host,host=addr[0],port=port,family=fam,proto=proto,flags=socket.AI_NUMERICHOST))
        if not result: raise OSError('No public address')
        return result
    async def close(self): pass

class Network:
    def __init__(self,db):
        self.db=db
        self.session=None
        self.rate_lock=asyncio.Lock()
        self.next_request=0.0
        self.robots_cache={}
        self.denied_hosts=set()
    async def open(self):
        self.session=aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicResolver(),use_dns_cache=False,limit=4),trust_env=False,cookie_jar=aiohttp.DummyCookieJar(),auto_decompress=False,headers={'User-Agent':USER_AGENT,'Accept-Encoding':'identity'},timeout=aiohttp.ClientTimeout(total=None,sock_connect=20,sock_read=45))
    async def validate(self,url):
        url=normalize_url(url)
        host=domain(url)
        if host not in ALLOWED_DOMAINS or host in self.denied_hosts or await self.db.blocked(host):
            raise AccessDenied('Host not authorized or blocked')
        return url
    async def throttle(self):
        async with self.rate_lock:
            await asyncio.sleep(max(0,self.next_request-time.monotonic()))
            self.next_request=time.monotonic()+1/RATE_LIMIT_RPS
    @asynccontextmanager
    async def request(self,url,headers=None):
        url=await self.validate(url)
        await self.throttle()
        async with self.session.get(url,headers=headers or {},allow_redirects=False) as response:
            if response.headers.get('cf-mitigated','').lower()=='challenge' or response.status in (401,403,429):
                self.denied_hosts.add(domain(url))
                raise AccessDenied(f'HTTP {response.status}: challenge or access restriction; stopped')
            if 300<=response.status<400:
                raise AccessDenied('Redirect not followed')
            yield response
    async def read_limited(self,response,limit):
        result=bytearray()
        async for chunk in response.content.iter_chunked(65536):
            result.extend(chunk)
            if len(result)>limit: raise ValueError('Response too large')
        return bytes(result)
    async def allowed(self,url):
        url=await self.validate(url)
        p=urlsplit(url)
        origin=urlunsplit((p.scheme,p.netloc,'','',''))
        if origin not in self.robots_cache:
            parser=RobotFileParser()
            async with self.request(origin+'/robots.txt') as response:
                if response.status==404: parser.parse([])
                elif response.status==200:
                    body=await self.read_limited(response,512*1024)
                    if b'cf-chl-' in body or b'<title>Just a moment' in body:
                        self.denied_hosts.add(domain(url))
                        raise AccessDenied('Challenge on robots.txt')
                    parser.parse(body.decode('utf-8',errors='replace').splitlines())
                else: raise AccessDenied('Cannot verify robots.txt')
            self.robots_cache[origin]=parser
        return self.robots_cache[origin].can_fetch(USER_AGENT,url)
    async def close(self):
        if self.session: await self.session.close()

async def crawl(root,maximum,job_id,db,network,reporter,paused,stopped,wake):
    root=await network.validate(root)
    host=domain(root)
    p=urlsplit(root)
    sitemap=urlunsplit((p.scheme,p.netloc,'/sitemap.xml','',''))
    pending=deque([(root,0),(sitemap,0)])
    scheduled={root,sitemap}
    visited=set()
    accepted=sum((await db.counts(job_id)).values())
    reporter.new=accepted
    try:
        while pending and len(visited)<MAX_PAGES and accepted<maximum and not stopped.is_set():
            while paused.is_set() and not stopped.is_set(): await asyncio.sleep(.5)
            if stopped.is_set(): break
            url,depth=pending.popleft()
            if url in visited or depth>MAX_DEPTH or domain(url)!=host: continue
            visited.add(url)
            reporter.pages=len(visited)
            try:
                if not await network.allowed(url):
                    reporter.event='robots.txt disallowed URL'; continue
                if is_media(url): candidates,links=[Candidate(url,root,'Video')],[]
                else:
                    async with network.request(url) as response:
                        reporter.event=f'HTTP {response.status}; standard HTTP'
                        if response.status!=200: continue
                        body=await network.read_limited(response,5*1024**2)
                    if b'<title>Just a moment' in body or b'cf-chl-' in body:
                        network.denied_hosts.add(host)
                        raise AccessDenied('JS challenge detected')
                    if urlsplit(url).path.endswith('.xml'):
                        candidates,links=[],extract_sitemap(body)
                    else: candidates,links=extract_html(body.decode('utf-8',errors='replace'),url)
                for candidate in candidates:
                    if accepted>=maximum or stopped.is_set(): break
                    if domain(candidate.url)!=host: continue
                    reporter.found+=1
                    if await db.enqueue(job_id,candidate):
                        accepted+=1; reporter.new+=1; wake.set()
                    else: reporter.duplicates+=1
                if depth<MAX_DEPTH:
                    for link in links:
                        try: link=normalize_url(link)
                        except (ValueError,UnicodeError): continue
                        if domain(link)==host and link not in scheduled and len(scheduled)<MAX_PAGES:
                            scheduled.add(link); pending.append((link,depth+1))
            except (AccessDenied,RateLimited) as exc:
                reporter.event=str(exc); break
            except Exception as exc:
                reporter.event=f'Page skipped: {type(exc).__name__}'
    finally:
        reporter.crawl_finished=True
        wake.set()
