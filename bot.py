import asyncio
import logging
import signal
import time
from logging.handlers import RotatingFileHandler
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
import config as cfg
from crawler import Network, crawl
from db import Database
from downloader import download, fingerprint
from models import normalize_url, domain, safe_filename
from reporter import Reporter
from thumbnailer import probe, create_thumbnail
from uploader import upload, verify_channel

logger=logging.getLogger('vixharvest'); logger.setLevel(logging.INFO)
fmt=logging.Formatter('%(asctime)s | %(levelname)s | %(message)s')
for handler in (logging.StreamHandler(),RotatingFileHandler(cfg.LOG_DIR/'bot.log',maxBytes=10*1024**2,backupCount=3)):
    handler.setFormatter(fmt); logger.addHandler(handler)
logging.getLogger('pyrogram').setLevel(logging.WARNING)
HELP='''VIX HARVEST • Private Media Archive
/job <url> [max=N] — start authorized archive
/status — live status
/pause — pause after current file
/resume — resume
/cancel — stop after current file
/purge — clear pending queue
/stats — persistent statistics
/seen <url> — check upload history
/blacklist <domain> — block hostname
/setchannel <id> — change destination
/limits — configured limits
/help — commands'''

def sweep():
    cutoff=time.time()-86400
    for path in cfg.TEMP_DIR.iterdir():
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_mtime<cutoff: path.unlink()
        except OSError: logger.warning('Temporary cleanup failed')

class Engine:
    def __init__(self,client,db,network,target):
        self.client=client; self.db=db; self.network=network; self.target=target
        self.task=None; self.reporter=None; self.job_id=None
        self.paused=asyncio.Event(); self.stopped=asyncio.Event(); self.wake=asyncio.Event()
        self.shutdown_requested=False; self.command_lock=asyncio.Lock()
    @property
    def active(self): return self.task is not None and not self.task.done()
    async def launch(self,job):
        if self.active: raise RuntimeError('Job already running')
        self.paused.clear(); self.stopped.clear(); self.wake.clear()
        if job['state']=='PAUSED': self.paused.set()
        self.job_id=job['id']; self.task=asyncio.create_task(self.run_job(job))
    async def process(self,item,target):
        r=self.reporter; path=None; thumb=None; uploading=False; confirmed=False
        r.stage='DOWNLOAD'; r.filename=safe_filename(item['url'],item['title']); r.live_speed=r.average_speed=0.; r.downloaded=r.total_bytes=r.uploaded_bytes=r.upload_total=0; r.eta=None
        try:
            await self.db.set_state(item['id'],'DOWNLOADING')
            path,average,peak=await download(item,self.network,r)
            r.stage='VERIFY'; info=await probe(path)
            digest=await asyncio.to_thread(fingerprint,path)
            dup=await self.db.duplicate(digest,item['domain'],info.signature)
            if dup:
                await self.db.set_state(item['id'],dup); r.event=dup; return
            if path.suffix.lower() not in {'.mp4','.m4v'} or info.codec!='h264':
                await self.db.set_state(item['id'],'SKIPPED','Unsupported streaming format'); r.event='Unsupported streaming format'; return
            r.stage='THUMBNAIL'; thumb=await create_thumbnail(path,info.duration)
            r.stage='UPLOAD'; await self.db.prepare_upload(item['id'],digest,info.signature); uploading=True
            mid=await upload(self.client,target,item,path,thumb,info,r)
            await self.db.uploaded(item['id'],mid,info.size,average); confirmed=True
            r.event=f'Confirmed Telegram message #{mid}'
            logger.info('Uploaded item=%s bytes=%s avg=%.2f peak=%.2f',item['id'],info.size,average,peak)
        except Exception as exc:
            reason=type(exc).__name__; state='UNCERTAIN' if uploading else 'SKIPPED' if reason in {'MediaRejected','DownloadRejected'} else 'FAILED'
            await self.db.set_state(item['id'],state,reason); r.event=f'{state}: {reason}'; logger.warning('Item %s: %s (%s)',item['id'],state,reason)
            # Stop the job if upload delivery is uncertain. Do not accumulate files.
            if uploading: self.stopped.set(); self.wake.set()
        finally:
            if confirmed or not uploading:
                r.stage='DELETE'
                for p in (path,thumb):
                    if p:
                        try: await asyncio.to_thread(p.unlink,missing_ok=True)
                        except OSError:
                            logger.warning('Cleanup failed for item %s',item['id']); self.stopped.set()
            r.live_speed=0.; r.eta=None
    async def run_job(self,job):
        jid=job['id']; target=cfg.chat_id(job['target'])
        self.reporter=Reporter(self.client,self.db,jid,job['chat_id'],domain(job['root'])); r=self.reporter
        reporter_task=asyncio.create_task(r.run())
        crawler_task=asyncio.create_task(crawl(job['root'],job['maximum'],jid,self.db,self.network,r,self.paused,self.stopped,self.wake))
        end='COMPLETED'
        try:
            while not self.stopped.is_set():
                if self.paused.is_set(): r.stage='PAUSED'; await asyncio.sleep(.5); continue
                self.wake.clear(); item=await self.db.next_item(jid)
                if item: await self.process(item,target); continue
                if crawler_task.done(): await crawler_task; break
                r.stage='CRAWL'
                try: await asyncio.wait_for(self.wake.wait(),1)
                except asyncio.TimeoutError: pass
            if self.stopped.is_set():
                end=('PAUSED' if self.paused.is_set() else 'RUNNING') if self.shutdown_requested else 'CANCELLED'
        except Exception as exc:
            end='FAILED'; r.event=type(exc).__name__; logger.error('Job %s: %s',jid,type(exc).__name__)
        finally:
            self.stopped.set(); self.wake.set()
            crawler_task.cancel(); await asyncio.gather(crawler_task,return_exceptions=True)
            if end=='CANCELLED': await self.db.execute("UPDATE queue SET state='CANCELLED' WHERE job_id=? AND state='PENDING'",(jid,))
            await self.db.job_state(jid,end)
            r.stage='SHUTDOWN — RESUMABLE' if self.shutdown_requested else end
            r.done.set(); reporter_task.cancel(); await asyncio.gather(reporter_task,return_exceptions=True)
            await r.finish()
    async def shutdown(self):
        self.shutdown_requested=True; self.stopped.set(); self.wake.set()
        if self.active: await self.task

async def main():
    sweep(); db=Database(); await db.open(); network=Network(db); await network.open()
    client=Client('vixharvest',api_id=cfg.API_ID,api_hash=cfg.API_HASH,bot_token=cfg.BOT_TOKEN,workdir=str(cfg.WORK_DIR),max_concurrent_transmissions=1)
    started=False; engine=None
    try:
        # Register before startup so commands are ready immediately.
        async def reply(message,text): await message.reply_text(text,parse_mode=ParseMode.DISABLED)
        @client.on_message(filters.private & filters.command(['start','help','job','status','pause','resume','cancel','purge','stats','seen','blacklist','setchannel','limits']))
        async def commands(_,message):
            if not message.from_user or message.from_user.id not in cfg.ALLOWED_USER_IDS: return
            if engine is None: await reply(message,'Starting up.'); return
            async with engine.command_lock:
                cmd=message.command[0].lower(); args=message.command[1:]
                try:
                    if cmd in {'start','help'}: await reply(message,HELP)
                    elif cmd=='job':
                        if engine.active: await reply(message,'A job is already running.'); return
                        if not args or len(args)>2: await reply(message,'Usage: /job <url> [max=N]'); return
                        root=normalize_url(args[0]); await network.validate(root)
                        maximum=cfg.MAX_VIDEOS_PER_JOB
                        if len(args)==2:
                            if not args[1].startswith('max='): raise ValueError('Expected max=N')
                            maximum=int(args[1].split('=',1)[1])
                        if not 1<=maximum<=cfg.MAX_VIDEOS_PER_JOB: raise ValueError('Invalid job limit')
                        jid=await db.new_job(root,message.chat.id,engine.target,maximum); await engine.launch(await db.job(jid)); await reply(message,f'Job #{jid} started.')
                    elif cmd=='status': await reply(message,await engine.reporter.snapshot() if engine.reporter else 'No job running.')
                    elif cmd in {'pause','resume','cancel'}:
                        if not engine.active: await reply(message,'No active job.'); return
                        if cmd=='pause':
                            engine.paused.set(); await db.job_state(engine.job_id,'PAUSED'); await reply(message,'Pause requested. Current file will finish.')
                        elif cmd=='resume':
                            engine.paused.clear(); engine.wake.set(); await db.job_state(engine.job_id,'RUNNING'); await reply(message,'Job resumed.')
                        else:
                            engine.stopped.set(); engine.wake.set(); await reply(message,'Cancel requested. Current file will finish.')
                    elif cmd=='purge':
                        if engine.active: await reply(message,'Cancel active job first.'); return
                        await db.purge(); await reply(message,'Pending queue cleared. Dedupe history preserved.')
                    elif cmd=='stats':
                        counts=await db.counts(); await reply(message,'VIX HARVEST • DATABASE\n'+f'Total records: {sum(counts.values())}\n'+'\n'.join(f'{k}: {v}' for k,v in sorted(counts.items())))
                    elif cmd=='seen':
                        if not args: await reply(message,'Usage: /seen <url>'); return
                        await reply(message,'Previously uploaded or uncertain.' if await db.seen(normalize_url(args[0])) else 'Not in upload history.')
                    elif cmd=='blacklist':
                        if not args: await reply(message,'Usage: /blacklist <domain>'); return
                        host=domain(normalize_url('https://'+args[0])); await db.blacklist(host); await reply(message,f'Blacklisted: {host}')
                    elif cmd=='setchannel':
                        if engine.active: await reply(message,'Finish active job first.'); return
                        if not args: await reply(message,'Usage: /setchannel <id>'); return
                        channel=await verify_channel(client,cfg.chat_id(args[0])); await db.set_setting('target_channel',channel); engine.target=channel; await reply(message,f'Target updated: {channel}')
                    elif cmd=='limits':
                        await reply(message,f'VIX HARVEST • LIMITS\nFile: {cfg.MAX_FILE_MB} MiB\nVideos/job: {cfg.MAX_VIDEOS_PER_JOB}\nMinimum duration: {cfg.MIN_DURATION_SEC}s\nPages: {cfg.MAX_PAGES}\nDepth: {cfg.MAX_DEPTH}\nRequests/sec: {cfg.RATE_LIMIT_RPS}\nConcurrency: 1\nMinimum free disk: {cfg.DISK_MIN_FREE_GB} GiB')
                except Exception as exc:
                    logger.warning('Command %s rejected: %s',cmd,type(exc).__name__); await reply(message,f'Command rejected: {type(exc).__name__}. Check arguments, permissions and configuration.')
        await client.start(); started=True
        saved=await db.setting('target_channel',str(cfg.TARGET_CHANNEL_ID)); target=await verify_channel(client,cfg.chat_id(saved)); engine=Engine(client,db,network,target)
        stop=asyncio.Event(); loop=asyncio.get_running_loop()
        for sig in (signal.SIGINT,signal.SIGTERM): loop.add_signal_handler(sig,stop.set)
        previous=await db.active_job()
        if previous:
            if previous['chat_id'] not in cfg.ALLOWED_USER_IDS: await db.job_state(previous['id'],'CANCELLED')
            else:
                await verify_channel(client,cfg.chat_id(previous['target'])); await engine.launch(previous)
        logger.info('VIX HARVEST started; target=%s',target); await stop.wait(); await engine.shutdown()
    finally:
        if started: await client.stop()
        await network.close(); await db.close(); logger.info('VIX HARVEST stopped')

if __name__=='__main__': asyncio.run(main())
