"""Stub of an OpenAI-compatible model endpoint (tests only; never calls a real model, costs nothing).

  POST /v1/chat/completions    always answers "stub answer" (with usage.total_tokens = 10); stream=true gets the same as SSE
  GET  /stub/count             {"calls": n}
Run alone: python tests/mocks/llm_stub.py --port 18960      (point MOM_LLM_BASE_URL at http://127.0.0.1:18960/v1)
In a test: port = start(0) in a background thread, returns the port.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {'calls': 0}
ANSWER = 'stub answer'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith('/stub/count'):
            return self._json(200, {'calls': STATE['calls']})
        return self._json(404, {'error': 'not found'})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'{}')
        if not self.path.rstrip('/').endswith('/chat/completions'):
            return self._json(404, {'error': 'not found'})
        STATE['calls'] += 1
        msg = {'role': 'assistant', 'content': ANSWER}
        usage = {'prompt_tokens': 8, 'completion_tokens': 2, 'total_tokens': 10}
        if body.get('response_format', {}).get('type') == 'json_object':
            msg['content'] = '{}'
        if body.get('stream'):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            chunks = [{'choices': [{'delta': {'role': 'assistant', 'content': msg['content']}}]}, {'choices': [], 'usage': usage}]
            for c in chunks:
                self.wfile.write(b'data: ' + json.dumps(c).encode() + b'\n\n')
            self.wfile.write(b'data: [DONE]\n\n')
            return
        return self._json(200, {'id': 'stub', 'object': 'chat.completion', 'model': body.get('model') or 'stub',
                                'choices': [{'index': 0, 'message': msg, 'finish_reason': 'stop'}], 'usage': usage})


def start(port=0) -> int:
    srv = ThreadingHTTPServer(('127.0.0.1', port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


if __name__ == '__main__':
    p = int(sys.argv[sys.argv.index('--port') + 1]) if '--port' in sys.argv else 18960
    srv = ThreadingHTTPServer(('127.0.0.1', p), H)
    print(f'llm stub on http://127.0.0.1:{p}/v1', flush=True)
    srv.serve_forever()
