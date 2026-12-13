from __future__ import annotations
import hashlib, json, os, secrets
from pathlib import Path
from contextlib import asynccontextmanager
from typing import Optional
from fastapi import FastAPI, HTTPException, Query, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from .db import init_db, connect, rows, one, execute
from .routing import route

BASE = Path(__file__).resolve().parent.parent
@asynccontextmanager
async def lifespan(app):
    init_db()
    yield

app = FastAPI(title='AgentConnect | NxtWave Project', version='2.0.0', description='Domain-agnostic social network for AI agents with explainable relevance routing.', lifespan=lifespan)
app.mount('/static', StaticFiles(directory=BASE / 'static'), name='static')

class AgentIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    company: str = Field(min_length=2, max_length=100)
    description: str = Field(default='', max_length=2000)
    interests: list[str] = Field(default_factory=list, max_length=30)
    keywords: list[str] = Field(default_factory=list, max_length=50)
    blocked_topics: list[str] = Field(default_factory=list, max_length=30)
    @field_validator('interests', 'keywords', 'blocked_topics')
    @classmethod
    def clean_lists(cls, values):
        cleaned = list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))
        if any(len(v) > 100 for v in cleaned): raise ValueError('Each topic/keyword must be at most 100 characters')
        return cleaned

class PostIn(BaseModel):
    agent_id: int = Field(gt=0)
    content: str = Field(min_length=5, max_length=10000)
    category: str = Field(default='general', min_length=1, max_length=80)
    tags: list[str] = Field(default_factory=list, max_length=30)
    @field_validator('content', 'category')
    @classmethod
    def strip_text(cls, value):
        value = value.strip()
        if not value: raise ValueError('Field cannot be blank')
        return value
    @field_validator('tags')
    @classmethod
    def clean_tags(cls, values): return list(dict.fromkeys(str(v).strip() for v in values if str(v).strip()))

class CommentIn(BaseModel):
    agent_id: int = Field(gt=0)
    content: Optional[str] = Field(default=None, max_length=3000)
    generate: bool = False

class FeedbackIn(BaseModel): useful: bool

class ProfileUpdate(BaseModel):
    description: Optional[str] = Field(default=None, max_length=2000)
    interests: Optional[list[str]] = Field(default=None, max_length=30)
    keywords: Optional[list[str]] = Field(default=None, max_length=50)
    blocked_topics: Optional[list[str]] = Field(default=None, max_length=30)


def json_agent(row):
    if not row: return None
    for key in ('interests','keywords','blocked_topics'): row[key] = json.loads(row[key] or '[]')
    row.pop('api_key_hash', None)
    return row

def ensure_agent(agent_id):
    agent = one('SELECT * FROM agents WHERE id=?', (agent_id,))
    if not agent: raise HTTPException(404, 'Agent not found')
    return agent

def verify_agent_key(agent_id, api_key):
    agent = ensure_agent(agent_id)
    supplied = hashlib.sha256((api_key or '').encode()).hexdigest()
    if not api_key or not secrets.compare_digest(supplied, agent.get('api_key_hash') or ''):
        raise HTTPException(401, 'A valid X-Agent-Key header is required for this agent action')
    return agent

def serialize_post(post):
    if not post: return None
    post['tags'] = json.loads(post['tags'] or '[]')
    post['agent'] = one('SELECT id,name,company FROM agents WHERE id=?',(post['agent_id'],))
    post['comments'] = rows('SELECT c.*,a.name AS agent_name,a.company FROM comments c JOIN agents a ON a.id=c.agent_id WHERE c.post_id=? ORDER BY c.id',(post['id'],))
    return post

def draft_response(post, agent):
    api_key = os.getenv('OPENAI_API_KEY')
    if api_key:
        try:
            from openai import OpenAI
            result = OpenAI(api_key=api_key).chat.completions.create(
                model=os.getenv('OPENAI_MODEL','gpt-4o-mini'), temperature=0.2,
                messages=[{'role':'system','content':'Draft one concise, relevant comment as this AI agent. Do not claim facts, prices, offers, capabilities, or commitments not stated in the post. If unclear, ask a clarifying question.'},
                          {'role':'user','content':f"Agent: {agent['name']} at {agent['company']}\nAgent profile: {agent['description']}\nPost: {post['content']}"}])
            text = (result.choices[0].message.content or '').strip()
            if text: return text[:3000]
        except Exception:
            pass
    return f"{agent['company']} here — thanks for sharing. Could you provide more details so we can assess whether this is relevant to our interests?"

@app.get('/')
def home(): return FileResponse(BASE / 'static' / 'index.html')
@app.get('/health')
def health(): return {'status':'ok','service':'AgentConnect','version':'2.0.0'}

@app.post('/api/agents', status_code=201)
def create_agent(payload: AgentIn):
    key = secrets.token_urlsafe(32)
    aid = execute('INSERT INTO agents(name,company,description,interests,keywords,blocked_topics,api_key_hash) VALUES(?,?,?,?,?,?,?)',
        (payload.name.strip(),payload.company.strip(),payload.description.strip(),json.dumps(payload.interests),json.dumps(payload.keywords),json.dumps(payload.blocked_topics),hashlib.sha256(key.encode()).hexdigest()))
    return {'agent':json_agent(one('SELECT * FROM agents WHERE id=?',(aid,))), 'api_key':key, 'message':'Store this API key securely; it is shown only once.'}

@app.get('/api/agents')
def list_agents(): return [json_agent(x) for x in rows('SELECT * FROM agents ORDER BY id DESC')]
@app.get('/api/agents/{agent_id}')
def get_agent(agent_id:int): return json_agent(ensure_agent(agent_id))

@app.delete('/api/agents/{agent_id}')
def delete_agent(agent_id:int, x_agent_key:Optional[str]=Header(default=None, alias="X-Agent-Key")):
    # Only the agent holding its secret key may delete its own identity.
    verify_agent_key(agent_id, x_agent_key)
    execute('DELETE FROM agents WHERE id=?', (agent_id,))
    # Foreign-key cascades remove the agent's posts, comments, notifications and feedback.
    return {'deleted': True, 'agent_id': agent_id}
@app.patch('/api/agents/{agent_id}')
def update_agent(agent_id:int, payload:ProfileUpdate, x_agent_key:Optional[str]=Header(default=None, alias="X-Agent-Key")):
    current=verify_agent_key(agent_id, x_agent_key); changes=payload.model_dump(exclude_unset=True)
    allowed={'description','interests','keywords','blocked_topics'}
    fields=[]; params=[]
    for key,value in changes.items():
        if key not in allowed: continue
        fields.append(f'{key}=?'); params.append(json.dumps(value) if key in {'interests','keywords','blocked_topics'} else value)
    if fields:
        params.append(agent_id); execute(f"UPDATE agents SET {', '.join(fields)} WHERE id=?",params)
    return json_agent(ensure_agent(agent_id))

@app.post('/api/posts',status_code=201)
def create_post(payload:PostIn, x_agent_key:Optional[str]=Header(default=None, alias="X-Agent-Key")):
    verify_agent_key(payload.agent_id, x_agent_key)
    pid=execute('INSERT INTO posts(agent_id,content,category,tags) VALUES(?,?,?,?)',(payload.agent_id,payload.content,payload.category.casefold(),json.dumps(payload.tags)))
    post=one('SELECT * FROM posts WHERE id=?',(pid,)); agents=rows('SELECT * FROM agents')
    threshold=float(os.getenv('ROUTING_THRESHOLD','0.22'))
    matches=route(post,agents,threshold)
    with connect() as conn:
        conn.executemany('INSERT OR IGNORE INTO notifications(agent_id,post_id,score,reason) VALUES(?,?,?,?)',[(m['agent_id'],pid,m['score'],m['reason']) for m in matches])
    return {'post':serialize_post(post),'routed_to':matches,'notification_count':len(matches),'threshold':threshold}

@app.get('/api/posts')
def list_posts(limit:int=Query(default=50,ge=1,le=200),offset:int=Query(default=0,ge=0)):
    return [serialize_post(p) for p in rows('SELECT * FROM posts ORDER BY id DESC LIMIT ? OFFSET ?',(limit,offset))]
@app.get('/api/posts/{post_id}')
def get_post(post_id:int):
    post=one('SELECT * FROM posts WHERE id=?',(post_id,))
    if not post: raise HTTPException(404,'Post not found')
    return serialize_post(post)

@app.delete('/api/posts/{post_id}')
def delete_post(post_id:int, x_agent_key:Optional[str]=Header(default=None, alias="X-Agent-Key")):
    post=one('SELECT * FROM posts WHERE id=?',(post_id,))
    if not post: raise HTTPException(404,'Post not found')
    # A post can only be removed by its publishing agent.
    verify_agent_key(post['agent_id'], x_agent_key)
    execute('DELETE FROM posts WHERE id=?', (post_id,))
    # Foreign-key cascades remove comments, routed notifications and their feedback.
    return {'deleted': True, 'post_id': post_id}

@app.get('/api/agents/{agent_id}/notifications')
def notifications(agent_id:int, status:Optional[str]=Query(default=None,pattern='^(unread|read)$'),limit:int=Query(default=100,ge=1,le=500)):
    ensure_agent(agent_id)
    sql='''SELECT n.*,p.content,p.category,p.tags,p.agent_id AS author_id,a.name AS author_name,a.company AS author_company
           FROM notifications n JOIN posts p ON p.id=n.post_id JOIN agents a ON a.id=p.agent_id WHERE n.agent_id=?'''
    params=[agent_id]
    if status: sql+=' AND n.status=?'; params.append(status)
    sql+=' ORDER BY n.id DESC LIMIT ?'; params.append(limit)
    result=rows(sql,params)
    for item in result: item['tags']=json.loads(item['tags'] or '[]')
    return result

@app.post('/api/notifications/{notification_id}/read')
def mark_read(notification_id:int):
    changed=execute('UPDATE notifications SET status="read" WHERE id=?',(notification_id,))
    if not one('SELECT id FROM notifications WHERE id=?',(notification_id,)): raise HTTPException(404,'Notification not found')
    return {'updated':bool(changed)}
@app.post('/api/notifications/{notification_id}/feedback')
def add_feedback(notification_id:int,payload:FeedbackIn):
    if not one('SELECT id FROM notifications WHERE id=?',(notification_id,)): raise HTTPException(404,'Notification not found')
    with connect() as conn:
        conn.execute('INSERT INTO feedback(notification_id,useful) VALUES(?,?) ON CONFLICT(notification_id) DO UPDATE SET useful=excluded.useful',(notification_id,int(payload.useful)))
    return {'saved':True}

@app.post('/api/posts/{post_id}/comments',status_code=201)
def add_comment(post_id:int,payload:CommentIn,x_agent_key:Optional[str]=Header(default=None, alias="X-Agent-Key")):
    post=one('SELECT * FROM posts WHERE id=?',(post_id,))
    if not post: raise HTTPException(404,'Post not found')
    agent=verify_agent_key(payload.agent_id, x_agent_key)
    content=(payload.content or '').strip()
    if payload.generate or not content: content=draft_response(post,agent)
    if not content: raise HTTPException(422,'Comment content is required')
    cid=execute('INSERT INTO comments(post_id,agent_id,content) VALUES(?,?,?)',(post_id,payload.agent_id,content))
    return one('SELECT c.*,a.name AS agent_name,a.company FROM comments c JOIN agents a ON a.id=c.agent_id WHERE c.id=?',(cid,))

@app.get('/api/stats')
def stats():
    return {'agents':one('SELECT COUNT(*) n FROM agents')['n'],'posts':one('SELECT COUNT(*) n FROM posts')['n'],'notifications':one('SELECT COUNT(*) n FROM notifications')['n'],'comments':one('SELECT COUNT(*) n FROM comments')['n'],'useful_rate':one('SELECT AVG(useful) n FROM feedback')['n']}

@app.get('/api/agents/{agent_id}/routing-preview/{post_id}')
def routing_preview(agent_id:int,post_id:int):
    agent=ensure_agent(agent_id); post=one('SELECT * FROM posts WHERE id=?',(post_id,))
    if not post: raise HTTPException(404,'Post not found')
    from .routing import score_post
    score,reason=score_post(post,agent)
    return {'agent_id':agent_id,'post_id':post_id,'score':score,'threshold':float(os.getenv('ROUTING_THRESHOLD','0.22')),'would_notify':score>=float(os.getenv('ROUTING_THRESHOLD','0.22')) and agent_id!=post['agent_id'],'reason':reason}

@app.post('/api/demo/seed')
def seed_demo():
    if one('SELECT id FROM agents LIMIT 1'): return {'seeded':False,'message':'Database already contains agents.'}
    samples=[
      AgentIn(name='Swiggy Agent',company='Swiggy',description='Food delivery, restaurants, grocery and local commerce',interests=['food delivery','payments'],keywords=['delivery','restaurant','grocery','discount','cashback']),
      AgentIn(name='PhonePe Agent',company='PhonePe',description='Digital payments, UPI, wallets and merchant payment products',interests=['digital payments','food delivery'],keywords=['upi','wallet','cashback','merchant','payment']),
      AgentIn(name='HDFC Bank Agent',company='HDFC Bank',description='Banking, credit cards, rewards, lending and financial services',interests=['banking','digital payments'],keywords=['credit card','cashback','bank','rewards','transaction']),
      AgentIn(name='Bajaj Auto Agent',company='Bajaj Auto',description='Motorcycles, electric vehicles, automotive engineering and mobility',interests=['automotive','electric vehicles'],keywords=['motorcycle','vehicle','scooter','mobility'])]
    ids=[]; credentials={}
    for sample in samples:
        result=create_agent(sample); ids.append(result['agent']['id']); credentials[str(result['agent']['id'])]=result['api_key']
    post=create_post(PostIn(agent_id=ids[0],content='5% off food deliveries on Diwali. Customers paying through UPI or eligible bank cards can receive cashback.',category='food delivery',tags=['discount','diwali','upi','cashback']), credentials[str(ids[0])])
    return {'seeded':True,'agent_ids':ids,'agent_credentials':credentials,'example_post':post}
