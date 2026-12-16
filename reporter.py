import asyncio
import time
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from config import MAX_PAGES, REPORT_INTERVAL

def format_time(seconds):
    if seconds is None: return '--'
    h,r=divmod(int(max(seconds,0)),3600); m,s=divmod(r,60)
    return f'{h:02}:{m:02}:{s:02}'

class Reporter:
    def __init__(self,client,db,job_id,chat_id,host):
        self.client=client; self.db=db; self.job_id=job_id; self.chat_id=chat_id; self.host=host
        self.message=None; self.started=time.monotonic(); self.pages=0; self.found=0; self.new=0; self.duplicates=0
        self.stage='CRAWL'; self.filename='--'; self.live_speed=0.; self.average_speed=0.; self.downloaded=0; self.total_bytes=0; self.uploaded_bytes=0; self.upload_total=0; self.eta=None; self.event='Job initialized'; self.crawl_finished=False; self.done=asyncio.Event(); self.last_text=None; self.lock=asyncio.Lock()
    async def snapshot(self):
        c=await self.db.counts(self.job_id); dup=self.duplicates+c.get('SKIPPED-DUPLICATE',0)+c.get('SKIPPED-PROBABLE',0)
        return '\n'.join(['VIX HARVEST • LIVE STATUS','━━━━━━━━━━━━━━━━━━━━━━',f'DOMAIN: {self.host}',f'JOB: #{self.job_id}',f'Pages scanned: {self.pages}/{MAX_PAGES}',f'Videos found: {self.found}',f'New: {self.new}',f'Duplicates skipped: {dup}',f"Other skipped: {c.get('SKIPPED',0)}",f"Uploaded: {c.get('UPLOADED',0)}",f"Failed: {c.get('FAILED',0)}",f"Uncertain: {c.get('UNCERTAIN',0)}",f"Queue: {c.get('PENDING',0)}",'━━━━━━━━━━━━━━━━━━━━━━',f'Stage: {self.stage}',f'File: {self.filename[:100]}',f'Live speed: {self.live_speed:.2f} MiB/s',f'Average: {self.average_speed:.2f} MiB/s',f'Downloaded: {self.downloaded/1024**2:.2f} MiB',f'Upload: {self.uploaded_bytes/1024**2:.2f}/{self.upload_total/1024**2:.2f} MiB',f'ETA: {format_time(self.eta)}',f'Elapsed: {format_time(time.monotonic()-self.started)}',f'Event: {self.event[:180]}'])
    async def publish(self):
        async with self.lock:
            text=await self.snapshot()
            if text==self.last_text and self.message: return
            try:
                if self.message is None:
                    self.message=await self.client.send_message(self.chat_id,text,parse_mode=ParseMode.DISABLED)
                    try: await self.message.pin(disable_notification=True)
                    except Exception: pass
                else: await self.message.edit_text(text,parse_mode=ParseMode.DISABLED)
                self.last_text=text
            except FloodWait as exc: await asyncio.sleep(exc.value)
            except Exception as exc:
                if type(exc).__name__ in {'MessageIdInvalid','MessageEditTimeExpired','MessageAuthorRequired'}: self.message=None; self.last_text=None
    async def run(self):
        while not self.done.is_set():
            await self.publish()
            try: await asyncio.wait_for(self.done.wait(),REPORT_INTERVAL)
            except asyncio.TimeoutError: pass
    async def finish(self):
        self.done.set()
        try: await asyncio.wait_for(self.publish(),15)
        except asyncio.TimeoutError: pass
        summary=(await self.snapshot()).replace('LIVE STATUS','FINAL SUMMARY')+'\n\nTOP 5 DOWNLOADS'
        rows=await self.db.fastest(self.job_id)
        if not rows: summary+='\nNo confirmed uploads.'
        for n,row in enumerate(rows,1): summary+=f"\n{n}. {row['title'][:50]} — {row['speed']:.2f} MiB/s"
        try: await self.client.send_message(self.chat_id,summary,parse_mode=ParseMode.DISABLED)
        except Exception: pass
