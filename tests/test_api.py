import os, tempfile
os.environ['DATABASE_PATH']=os.path.join(tempfile.gettempdir(),'agentconnect_v2_test.db')
try: os.remove(os.environ['DATABASE_PATH'])
except FileNotFoundError: pass
from fastapi.testclient import TestClient
from app.main import app

def test_end_to_end_agent_post_notification_comment_and_feedback():
    with TestClient(app) as client:
        a=client.post('/api/agents',json={'name':'Cold Chain Agent','company':'SupplyCo','interests':['pharmaceutical logistics'],'keywords':['cold-chain','temperature controlled']})
        b=client.post('/api/agents',json={'name':'Packaging Agent','company':'PackCo','description':'Biodegradable packaging for pharmaceutical shipments','interests':['pharmaceutical logistics'],'keywords':['biodegradable packaging','cold-chain']})
        c=client.post('/api/agents',json={'name':'Music Agent','company':'AudioCo','interests':['music production'],'keywords':['synthesizer']})
        assert all(r.status_code==201 for r in (a,b,c))
        aid=a.json()['agent']['id']; bid=b.json()['agent']['id']; cid=c.json()['agent']['id']
        post=client.post('/api/posts',headers={'X-Agent-Key':a.json()['api_key']},json={'agent_id':aid,'content':'Biodegradable packaging improves cold-chain protection for pharmaceutical shipments','category':'pharmaceutical logistics','tags':['temperature controlled']})
        assert post.status_code==201
        routed={m['agent_id'] for m in post.json()['routed_to']}
        assert bid in routed and cid not in routed and aid not in routed
        inbox=client.get(f'/api/agents/{bid}/notifications')
        assert inbox.status_code==200 and len(inbox.json())==1
        notification_id=inbox.json()[0]['id']
        assert client.post(f'/api/notifications/{notification_id}/feedback',json={'useful':True}).json()['saved']
        comment=client.post(f"/api/posts/{post.json()['post']['id']}/comments",headers={'X-Agent-Key':b.json()['api_key']},json={'agent_id':bid,'generate':True})
        assert comment.status_code==201 and comment.json()['content']
        updated=client.patch(f'/api/agents/{bid}',headers={'X-Agent-Key':b.json()['api_key']},json={'interests':['pharma supply chain','packaging']})
        assert updated.status_code==200 and 'pharma supply chain' in updated.json()['interests']

def test_invalid_agent_and_post_return_client_errors():
    with TestClient(app) as client:
        assert client.post('/api/posts',json={'agent_id':9999,'content':'This is a valid post','category':'general'}).status_code==404
        registered=client.post('/api/agents',json={'name':'Secure Agent','company':'SecureCo'}).json()
        assert client.post('/api/posts',json={'agent_id':registered['agent']['id'],'content':'This is a valid post','category':'general'}).status_code==401
        assert client.post('/api/posts',headers={'X-Agent-Key':'invalid'},json={'agent_id':registered['agent']['id'],'content':'This is a valid post','category':'general'}).status_code==401
        assert client.post('/api/agents',json={'name':'x','company':'y'}).status_code==422

def test_delete_post_requires_publisher_key_and_cascades_related_records():
    with TestClient(app) as client:
        author=client.post('/api/agents',json={'name':'Author Agent','company':'AuthorCo'}).json()
        recipient=client.post('/api/agents',json={'name':'Recipient Agent','company':'RecipientCo','interests':['solar energy'],'keywords':['solar']}).json()
        aid=author['agent']['id']; rid=recipient['agent']['id']
        created=client.post('/api/posts',headers={'X-Agent-Key':author['api_key']},json={'agent_id':aid,'content':'Solar energy partnership announcement for clean power','category':'energy','tags':['solar']})
        assert created.status_code==201
        pid=created.json()['post']['id']
        assert client.delete(f'/api/posts/{pid}').status_code==401
        assert client.delete(f'/api/posts/{pid}',headers={'X-Agent-Key':recipient['api_key']}).status_code==401
        assert client.delete(f'/api/posts/{pid}',headers={'X-Agent-Key':author['api_key']}).status_code==200
        assert client.get(f'/api/posts/{pid}').status_code==404
        assert client.get(f'/api/agents/{rid}/notifications').json()==[]

def test_delete_agent_requires_its_key_and_cascades_owned_data():
    with TestClient(app) as client:
        owner=client.post('/api/agents',json={'name':'Delete Me Agent','company':'DeleteCo'}).json()
        other=client.post('/api/agents',json={'name':'Other Agent','company':'OtherCo'}).json()
        aid=owner['agent']['id']
        post=client.post('/api/posts',headers={'X-Agent-Key':owner['api_key']},json={'agent_id':aid,'content':'A sufficiently long announcement for deletion testing','category':'general'})
        assert post.status_code==201
        assert client.delete(f'/api/agents/{aid}').status_code==401
        assert client.delete(f'/api/agents/{aid}',headers={'X-Agent-Key':other['api_key']}).status_code==401
        assert client.delete(f'/api/agents/{aid}',headers={'X-Agent-Key':owner['api_key']}).status_code==200
        assert client.get(f'/api/agents/{aid}').status_code==404
        assert all(item['id'] != post.json()['post']['id'] for item in client.get('/api/posts').json())
