import asyncio
import json
import math
import statistics
from config import MIN_DURATION_SEC
from models import VideoInfo

class MediaRejected(Exception): pass

async def run_command(*args,timeout=90):
    p=await asyncio.create_subprocess_exec(*map(str,args),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    try: out,_=await asyncio.wait_for(p.communicate(),timeout)
    except (asyncio.TimeoutError,asyncio.CancelledError):
        if p.returncode is None: p.kill()
        await p.communicate(); raise
    if p.returncode: raise MediaRejected(f'{args[0]} exited with code {p.returncode}')
    return out

async def probe(path):
    data=json.loads(await run_command('ffprobe','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm','-show_streams','-show_format','-of','json',path))
    video=next((s for s in data.get('streams',[]) if s.get('codec_type')=='video' and not s.get('disposition',{}).get('attached_pic',0)),None)
    if not video: raise MediaRejected('No video stream')
    duration=float(data.get('format',{}).get('duration',0)); width=int(video.get('width',0)); height=int(video.get('height',0))
    if not math.isfinite(duration) or duration<=0 or duration<MIN_DURATION_SEC or width<=0 or height<=0: raise MediaRejected('Invalid duration or dimensions')
    return VideoInfo(duration,width,height,path.stat().st_size,video.get('codec_name',''))

async def frame_score(path,position):
    raw=await run_command('ffmpeg','-nostdin','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm','-ss',position,'-i',path,'-frames:v','1','-an','-vf','scale=128:128,format=gray','-pix_fmt','gray','-f','rawvideo','pipe:1')
    if len(raw)!=128*128: return None
    return statistics.mean(raw),statistics.pvariance(raw)

async def create_thumbnail(path,duration):
    output=path.with_suffix('.thumb.jpg'); selected=None; fallback=None; best=-1
    try:
        for fraction in (.08,.20,.35,.50,.70):
            position=duration*fraction
            try: score=await frame_score(path,position)
            except MediaRejected: continue
            if not score: continue
            mean,variance=score
            if variance>best: fallback=position; best=variance
            if 25<=mean<=230 and variance>=400: selected=position; break
        brighten=selected is None
        if selected is None: selected=fallback
        if selected is None: raise MediaRejected('No thumbnail frame')
        vf='scale=320:320:force_original_aspect_ratio=decrease,pad=320:320:(ow-iw)/2:(oh-ih)/2:black'
        if brighten: vf='eq=brightness=0.12,'+vf
        for quality in (2,4,7,10,15):
            await run_command('ffmpeg','-nostdin','-y','-v','error','-protocol_whitelist','file,pipe','-format_whitelist','mov,matroska,webm','-ss',selected,'-i',path,'-frames:v','1','-an','-vf',vf,'-q:v',quality,output)
            if output.exists() and 0<output.stat().st_size<200_000: return output
        raise MediaRejected('Thumbnail too large')
    except BaseException:
        output.unlink(missing_ok=True); raise
