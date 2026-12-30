"""Non-streaming, text-only OpenAI gateway for explicitly enrolled endpoints."""
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
from http.client import HTTPSConnection, HTTPException

from server.rules import matches

PATHS = ('/v1/responses', '/v1/chat/completions')
MAX_REPLY = 2_000_000


def error(status, code):
    return status, {'error': {'message': code, 'type': 'gateway_error', 'code': code}}


def strings(value, depth=0):
    if depth > 20:
        raise ValueError()
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from strings(v, depth+1)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v, depth+1)


def prepare(path, data):
    responses = path == PATHS[0]
    field = 'input' if responses else 'messages'
    limit = 'max_output_tokens' if responses else 'max_completion_tokens'
    allowed = {'model', field, limit, 'stream', 'store', 'temperature', 'tools',
               'tool_choice', 'parallel_tool_calls', 'top_p'}
    allowed.update({'instructions'} if responses else {'max_tokens'})
    if data.keys() - allowed or data.get('stream', False) is not False:
        raise ValueError()
    if data.get('model') != os.getenv('GATEWAY_MODEL', 'gpt-4.1-mini'):
        raise ValueError()
    cap = data.get(limit, data.get('max_tokens', 512))
    if type(cap) is not int or not 1 <= cap <= 1024:
        raise ValueError()
    if 'max_tokens' in data and limit in data:
        raise ValueError()
    if 'max_tokens' not in data:
        data[limit] = cap
    data['store'] = False
    if not isinstance(data.get('tools', []), list) or any(
            not isinstance(t, dict) or t.get('type') != 'function' for t in data.get('tools', [])):
        raise ValueError()
    items = data.get(field)
    if responses and isinstance(items, str) and items:
        items = [{'role': 'user', 'content': items}]
    if not isinstance(items, list) or not items:
        raise ValueError()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError()
        kind = item.get('type', 'message')
        if kind == 'message':
            if item.get('role') not in ('user','assistant','developer','system','tool'):
                raise ValueError()
            content = item.get('content')
            if isinstance(content, list):
                if not content or any(not isinstance(p, dict) or p.get('type') not in
                        ('text','input_text','output_text') or not isinstance(p.get('text'),str) for p in content):
                    raise ValueError()
            elif not isinstance(content, str) and not (item.get('role') == 'assistant' and item.get('tool_calls')):
                raise ValueError()
        elif not responses or kind not in ('function_call','function_call_output'):
            raise ValueError()
        elif not isinstance(item.get('output' if kind == 'function_call_output' else 'arguments'),str):
            raise ValueError()
    # Scan decoded values, including history, instructions and serialized tool results.
    fields = list(strings(data))
    for value in list(fields):
        if value.lstrip().startswith(('{','[')):
            try:
                fields.extend(strings(json.loads(value)))
            except json.JSONDecodeError:
                pass
    return '\n'.join(fields)


def forward(path, data, key):
    conn = HTTPSConnection('api.openai.com', timeout=18)
    try:
        conn.request('POST', path, json.dumps(data, allow_nan=False).encode(),
                     {'Authorization': 'Bearer '+key, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        if response.status != 200:
            return error(response.status if response.status in (400,429) else 502, 'provider_error')
        raw = response.read(MAX_REPLY+1)
        if len(raw) > MAX_REPLY:
            return error(502, 'reply_too_large')
        result = json.loads(raw)
        if not isinstance(result, dict):
            return error(502, 'invalid_reply')
        return 200, result
    except (OSError, HTTPException, ValueError, RecursionError):
        return error(502, 'provider_unavailable')
    finally:
        conn.close()


def handle(path, data, identity, connect):
    key = os.getenv('GATEWAY_OPENAI_KEY')
    if not key or not os.getenv('GATEWAY_ENDPOINT_ID'):
        return error(503, 'gateway_disabled')
    if not identity or identity['id'] != os.getenv('GATEWAY_ENDPOINT_ID'):
        return error(403, 'gateway_forbidden')
    try:
        text = prepare(path, data)
        text.encode()
    except (ValueError, TypeError, RecursionError):
        return error(400, 'unsupported_request')
    event = 'gateway:'+str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    eid = identity['id']
    try:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            count = db.execute("SELECT COUNT(*) FROM events WHERE endpoint_id=? AND received_at>=? AND id LIKE 'gateway:%'",
                               (eid, (now-timedelta(seconds=60)).isoformat())).fetchone()[0]
            if count >= 30:
                return error(429, 'gateway_rate_limit')
            hits = [dict(r) for r in db.execute('SELECT * FROM rules WHERE enabled=1') if matches(dict(r), text)]
            blocked = any(r['severity']=='critical' for r in hits)
            db.execute('INSERT INTO events(id,received_at,provider,prompt,matches,endpoint_id,action) VALUES (?,?,?,?,?,?,?)',
                       (event, now.isoformat(), 'chatgpt', '[Gateway] '+path, json.dumps(hits),
                        eid, 'blocked' if blocked else 'allowed'))
            db.execute('UPDATE endpoints SET last_seen=? WHERE id=?', (now.isoformat(),eid))
    except sqlite3.Error:
        return error(503, 'policy_unavailable')
    if blocked:
        return error(403, 'policy_blocked')
    status, reply = forward(path, data, key)
    usage = reply.get('usage') or {}
    total = usage.get('total_tokens') if isinstance(usage, dict) else None
    summary = f'[Gateway] {path} HTTP {status}'
    if type(total) is int:
        summary += f' · {total} tokens'
    try:
        with connect() as db:
            db.execute('UPDATE events SET prompt=? WHERE id=?', (summary,event))
    except sqlite3.Error:
        # Never retry a paid request because usage reporting failed.
        pass
    return status, reply
