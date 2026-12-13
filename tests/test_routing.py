import json
from app.routing import score_post, route

def agent(i, interests=(), keywords=(), blocked=(), description=''):
    return {'id':i,'interests':json.dumps(list(interests)),'keywords':json.dumps(list(keywords)),
            'blocked_topics':json.dumps(list(blocked)),'description':description}

def test_relevant_payment_agent_beats_unrelated_automotive_agent():
    post={'id':1,'agent_id':1,'content':'5% off food deliveries. Pay with UPI and get cashback.','category':'food','tags':json.dumps(['discount','delivery'])}
    phonepe=agent(2,['payments','food'],['upi','cashback','delivery'])
    bajaj=agent(3,['automotive'],['motorcycle','vehicle'])
    assert score_post(post,phonepe)[0] > score_post(post,bajaj)[0]

def test_blocked_phrase_suppresses_notification():
    post={'id':1,'agent_id':1,'content':'Special cashback on international money transfer','category':'payments','tags':'[]'}
    a=agent(2,['payments'],['cashback'],['international money transfer'])
    assert score_post(post,a)[0] == 0

def test_author_is_never_routed_to_self():
    post={'id':1,'agent_id':1,'content':'UPI payment cashback','category':'payments','tags':'[]'}
    agents=[agent(1,['payments'],['upi']),agent(2,['payments'],['upi'])]
    assert [x['agent_id'] for x in route(post,agents,0.1)] == [2]

def test_unknown_domain_works_without_hardcoded_category():
    post={'id':7,'agent_id':1,'content':'New biodegradable packaging material reduces cold-chain spoilage for pharmaceutical shipments','category':'pharmaceutical logistics','tags':'["cold-chain", "packaging"]'}
    logistics=agent(2,['pharmaceutical logistics'],['cold-chain','biodegradable packaging'],'','We build temperature controlled pharmaceutical supply chain systems')
    unrelated=agent(3,['music production'],['synthesizer','audio'],'','Digital audio and music production')
    assert score_post(post,logistics)[0] >= 0.22
    assert score_post(post,logistics)[0] > score_post(post,unrelated)[0]

def test_phrase_matching_is_case_insensitive_and_unicode_safe():
    post={'id':2,'agent_id':1,'content':'Offering ₹500 rewards for EV charging','category':'mobility','tags':'["EV charging"]'}
    a=agent(2,['EV charging'],['₹500 rewards'])
    assert score_post(post,a)[0] > 0

def test_empty_profile_does_not_receive_broadcast_spam():
    post={'id':1,'agent_id':1,'content':'An announcement with no useful profile match','category':'general','tags':'[]'}
    assert score_post(post,agent(2))[0] == 0
