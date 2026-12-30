import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from server import app, gateway


class Gateway(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(app, 'DB', tmp.name+'/db'))
        self.enterContext(patch.object(app, 'TOKEN', 'admin'))
        app.init_db()
        self.ep = app.create_endpoint({'name':'Chat'})
        self.enterContext(patch.dict(os.environ, GATEWAY_ENDPOINT_ID=self.ep['id'],
                                     GATEWAY_OPENAI_KEY='fake', GATEWAY_MODEL='gpt-4.1-mini'))
        with app.connect() as db:
            db.execute("INSERT INTO rules(name,type,contains,severity) VALUES ('email','email','','critical')")
        server = ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = 'http://127.0.0.1:'+str(server.server_port)
        self.provider = self.enterContext(patch.object(gateway,'HTTPSConnection'))
        self.response = self.provider.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"usage":{"total_tokens":12},"output":[]}'

    def post(self, token=None, **data):
        path = gateway.PATHS[int('messages' in data)]
        data.setdefault('model','gpt-4.1-mini')
        req = Request(self.url+path,json.dumps(data).encode(),headers={
            'Authorization':'Bearer '+(token or self.ep['token']), 'Content-Type':'application/json'})
        try:
            with urlopen(req) as r:
                return r.status
        except HTTPError as exc:
            exc.close()
            return exc.code

    def test_allowed(self):
        self.assertEqual(self.post(input='hello private',tools=[{'type':'function','name':'wiki'}]),200)
        self.assertEqual(self.post(input=[{'type':'function_call','arguments':'{}'},
                                          {'type':'function_call_output','output':'facts'}]),200)
        self.assertEqual(self.post(messages=[{'role':'user','content':'hello private'}]),200)
        calls = self.provider.return_value.request.call_args_list
        self.assertEqual(len(calls),3)
        for call in calls:
            self.assertFalse(json.loads(call.args[2])['store'])
            self.assertEqual(call.args[3]['Authorization'],'Bearer fake')
        with app.connect() as db:
            for row in db.execute('SELECT prompt FROM events'):
                self.assertIn('12 tokens',row[0])
                self.assertNotIn('private',row[0])

    def test_policy(self):
        for data in [dict(input='a@example.org'),dict(input='ok',instructions='a@example.org'),
                     dict(input=[{'type':'function_call_output','output':'a@example.org'}]),
                     dict(messages=[{'role':'assistant','content':'a@example.org'},{'role':'user','content':'ok'}])]:
            self.assertEqual(self.post(**data),403)
        self.provider.assert_not_called()
        with app.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE action='blocked'").fetchone()[0],4)

    def test_access(self):
        self.assertEqual(self.post('bad',input='ok'),401)
        self.assertEqual(self.post('admin',input='ok'),403)
        self.assertEqual(self.post(app.create_endpoint({'name':'other'})['token'],input='ok'),403)
        self.assertEqual(self.post(input='ok',stream=True),400)
        self.assertEqual(self.post(input='ok',tools=[{'type':'web_search'}]),400)
        self.assertEqual(self.post(input='ok',model='other'),400)
        self.assertEqual(self.post(input='ok',max_output_tokens=1025),400)
        with patch.dict(os.environ,GATEWAY_OPENAI_KEY=''):
            self.assertEqual(self.post(input='ok'),503)
        with app.connect() as db:
            db.execute('UPDATE endpoints SET revoked=1')
        self.assertEqual(self.post(input='ok'),401)
        self.provider.assert_not_called()

    def test_failure(self):
        self.response.status = 302
        self.assertEqual(self.post(input='ok'),502)
        self.response.read.assert_not_called()
