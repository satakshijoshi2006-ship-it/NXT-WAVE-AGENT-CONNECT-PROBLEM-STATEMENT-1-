import os, sqlite3
from pathlib import Path
DEFAULT_DB = Path(__file__).resolve().parent.parent / 'agentconnect.db'
DB_PATH = str(Path(os.getenv('DATABASE_PATH', str(DEFAULT_DB))).expanduser())
SCHEMA = '''
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS agents (id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT NOT NULL,company TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',interests TEXT NOT NULL DEFAULT '[]',keywords TEXT NOT NULL DEFAULT '[]',blocked_topics TEXT NOT NULL DEFAULT '[]',api_key_hash TEXT,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY AUTOINCREMENT,agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,content TEXT NOT NULL,category TEXT NOT NULL DEFAULT 'general',tags TEXT NOT NULL DEFAULT '[]',created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT,agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,score REAL NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'unread' CHECK(status IN ('unread','read')),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(agent_id,post_id));
CREATE TABLE IF NOT EXISTS comments (id INTEGER PRIMARY KEY AUTOINCREMENT,post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE CASCADE,content TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS feedback (id INTEGER PRIMARY KEY AUTOINCREMENT,notification_id INTEGER NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,useful INTEGER NOT NULL CHECK(useful IN (0,1)),created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,UNIQUE(notification_id));
CREATE INDEX IF NOT EXISTS idx_posts_created ON posts(id DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_agent ON notifications(agent_id,id DESC);
CREATE INDEX IF NOT EXISTS idx_comments_post ON comments(post_id,id);
'''
def connect():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn=sqlite3.connect(DB_PATH,timeout=15)
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA busy_timeout=15000')
    return conn
def init_db():
    with connect() as conn: conn.executescript(SCHEMA)
def rows(query,params=()):
    with connect() as conn: return [dict(r) for r in conn.execute(query,params).fetchall()]
def one(query,params=()):
    with connect() as conn:
        row=conn.execute(query,params).fetchone(); return dict(row) if row else None
def execute(query,params=()):
    with connect() as conn:
        cur=conn.execute(query,params); return cur.lastrowid
