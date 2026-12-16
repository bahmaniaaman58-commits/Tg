import asyncio
import html
from pyrogram.enums import ChatMemberStatus, ChatType, ParseMode
from pyrogram.errors import FloodWait
from config import MAX_BYTES

async def verify_channel(client,target):
    chat=await client.get_chat(target)
    if chat.type!=ChatType.CHANNEL: raise ValueError('Destination is not a channel')
    member=await client.get_chat_member(chat.id,(await client.get_me()).id)
    if member.status not in {ChatMemberStatus.OWNER,ChatMemberStatus.ADMINISTRATOR}: raise PermissionError('Bot must be channel admin')
    if member.status==ChatMemberStatus.ADMINISTRATOR and (not member.privileges or not member.privileges.can_post_messages): raise PermissionError('Bot needs post permission')
    return chat.id

async def upload(client,target,item,path,thumbnail,info,reporter):
    if info.size>MAX_BYTES: raise ValueError('Upload exceeds limit')
    caption=f"<b>{html.escape(item['title'][:250])}</b>\n{html.escape(item['referer'][:650])}"
    async def progress(current,total):
        reporter.uploaded_bytes=current; reporter.upload_total=total
    for attempt in range(3):
        try:
            message=await client.send_video(chat_id=target,video=str(path),thumb=str(thumbnail),caption=caption,duration=int(info.duration),width=info.width,height=info.height,file_name=path.name,supports_streaming=True,parse_mode=ParseMode.HTML,progress=progress)
            if not message or not message.id: raise RuntimeError('Missing upload confirmation')
            return message.id
        except FloodWait as exc:
            if attempt==2: raise
            reporter.event=f'Telegram FloodWait: {exc.value}s'; await asyncio.sleep(exc.value)
    raise RuntimeError('Upload not confirmed')
