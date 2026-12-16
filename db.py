import aiosqlite
from config import DB_PATH
from models import domain, url_hash

class Database:
    def __init__(self):
        self.conn = None

    async def open(self):
        self.conn = await aiosqlite.connect(DB_PATH, isolation_level=None)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        PRAGMA busy_timeout=5000;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, root TEXT NOT NULL, chat_id INTEGER NOT NULL,
            target TEXT NOT NULL, maximum INTEGER NOT NULL,
            state TEXT NOT NULL DEFAULT 'RUNNING', created TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS queue (
            id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id),
            url TEXT NOT NULL, url_hash TEXT NOT NULL, domain TEXT NOT NULL,
            referer TEXT NOT NULL, title TEXT NOT NULL, state TEXT DEFAULT 'PENDING',
            fingerprint TEXT, signature TEXT, telegram_id INTEGER,
            size INTEGER DEFAULT 0, speed REAL DEFAULT 0, error TEXT,
            UNIQUE(job_id,url_hash)
        );
        CREATE INDEX IF NOT EXISTS idx_queue_state ON queue(job_id,state);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_uploaded_url ON queue(url_hash) WHERE state='UPLOADED';
        CREATE INDEX IF NOT EXISTS idx_fingerprint ON queue(fingerprint,state);
        CREATE TABLE IF NOT EXISTS blacklist(domain TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        UPDATE queue SET state='PENDING' WHERE state='DOWNLOADING';
        UPDATE queue SET state='UNCERTAIN',error='Interrupted upload: inspect channel' WHERE state='UPLOADING';
        ''')

    async def query(self, sql, args=()):
        async with self.conn.execute(sql, args) as cur:
            return await cur.fetchall()

    async def execute(self, sql, args=()):
        async with self.conn.execute(sql, args) as cur:
            return cur.lastrowid

    async def new_job(self, root, chat, target, maximum):
        return await self.execute('INSERT INTO jobs(root,chat_id,target,maximum) VALUES(?,?,?,?)', (root,chat,str(target),maximum))

    async def active_job(self):
        rows = await self.query("SELECT * FROM jobs WHERE state IN ('RUNNING','PAUSED') ORDER BY id LIMIT 1")
        return rows[0] if rows else None

    async def job(self, jid):
        rows = await self.query('SELECT * FROM jobs WHERE id=?', (jid,))
        return rows[0] if rows else None

    async def job_state(self, jid, state):
        await self.execute('UPDATE jobs SET state=? WHERE id=?', (state,jid))

    async def seen(self, url):
        return bool(await self.query("SELECT 1 FROM queue WHERE url_hash=? AND state IN ('UPLOADED','UNCERTAIN') LIMIT 1", (url_hash(url),)))

    async def enqueue(self, jid, candidate):
        if await self.seen(candidate.url):
            return False
        async with self.conn.execute('INSERT OR IGNORE INTO queue(job_id,url,url_hash,domain,referer,title) VALUES(?,?,?,?,?,?)', (jid,candidate.url,url_hash(candidate.url),domain(candidate.url),candidate.referer,candidate.title)) as cur:
            return cur.rowcount == 1

    async def next_item(self, jid):
        rows = await self.query("SELECT * FROM queue WHERE job_id=? AND state='PENDING' ORDER BY id LIMIT 1", (jid,))
        return rows[0] if rows else None

    async def set_state(self, item_id, state, error=None):
        await self.execute('UPDATE queue SET state=?,error=? WHERE id=?', (state,error,item_id))

    async def duplicate(self, fingerprint, host, signature):
        if await self.query("SELECT 1 FROM queue WHERE fingerprint=? AND state IN ('UPLOADED','UNCERTAIN') LIMIT 1", (fingerprint,)):
            return 'SKIPPED-DUPLICATE'
        if await self.query("SELECT 1 FROM queue WHERE domain=? AND signature=? AND state='UPLOADED' LIMIT 1", (host,signature)):
            return 'SKIPPED-PROBABLE'
        return None

    async def prepare_upload(self, item_id, fingerprint, signature):
        await self.execute("UPDATE queue SET fingerprint=?,signature=?,state='UPLOADING' WHERE id=?", (fingerprint,signature,item_id))

    async def uploaded(self, item_id, message_id, size, speed):
        await self.execute("UPDATE queue SET state='UPLOADED',telegram_id=?,size=?,speed=?,error=NULL WHERE id=?", (message_id,size,speed,item_id))

    async def counts(self, jid=None):
        sql = 'SELECT state,COUNT(*) AS n FROM queue'
        args = ()
        if jid is not None:
            sql += ' WHERE job_id=?'
            args = (jid,)
        return {r['state']:r['n'] for r in await self.query(sql+' GROUP BY state',args)}

    async def purge(self):
        await self.execute("DELETE FROM queue WHERE state='PENDING'")

    async def blacklist(self, host):
        await self.execute('INSERT OR IGNORE INTO blacklist VALUES(?)', (host,))

    async def blocked(self, host):
        return bool(await self.query('SELECT 1 FROM blacklist WHERE domain=?', (host,)))

    async def setting(self, key, default=None):
        rows = await self.query('SELECT value FROM settings WHERE key=?', (key,))
        return rows[0]['value'] if rows else default

    async def set_setting(self,key,value):
        await self.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key,str(value)))

    async def fastest(self,jid):
        return await self.query("SELECT title,speed,size FROM queue WHERE job_id=? AND state='UPLOADED' ORDER BY speed DESC LIMIT 5", (jid,))

    async def close(self):
        await self.conn.close()
