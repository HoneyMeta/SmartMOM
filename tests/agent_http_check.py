"""智能体 HTTP 节点的出站检查（防 SSRF）：python tests/agent_http_check.py（不需要服务、不需要大模型）。"""
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
TMP = tempfile.mkdtemp(prefix='hm_agenthttp_')
os.environ['HM_DATA'] = TMP
os.environ['MOM_DATA'] = TMP
os.environ.setdefault('MOM_LANG', 'zh')

from smartmom import db  # noqa: E402

db.init('sqlite:///' + os.path.join(TMP, 'mes.db').replace(chr(92), '/'))
from smartmom.app import build_app  # noqa: E402
build_app()
from smartmom.agent import nodes  # noqa: E402

results = []


def ok(name, cond, detail=''):
    results.append((name, bool(cond)))
    print(('PASS ' if cond else 'FAIL ') + name, str(detail)[:200])


def blocked(url):
    try:
        nodes.check_http_target(url)
    except nodes.NodeError as ex:
        return True, str(ex)
    return False, 'allowed'


def allow(v):
    with db.engine.begin() as c:
        db.set_setting(c, 'agent_http_allow', v)


for u in ('http://127.0.0.1:8900/api/me', 'http://localhost/', 'http://[::1]/', 'http://169.254.169.254/latest/meta-data/', 'http://0.0.0.0/'):
    b, why = blocked(u)
    ok(f'拒绝本机 / 链路本地：{u}', b, why)
for u in ('http://10.1.2.3/', 'http://192.168.1.20:502/', 'http://172.16.0.9/'):
    b, why = blocked(u)
    ok(f'内网地址默认拒绝：{u}', b, why)
b, why = blocked('ftp://example.com/')
ok('只允许 http / https', b, why)
ok('公网地址可以', not blocked('http://93.184.216.34/')[0])
allow('192.168.1.0/24, erp.local')
ok('管理员放行的网段可以', not blocked('http://192.168.1.20:502/')[0] and blocked('http://10.1.2.3/')[0])


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/go':
            self.send_response(302)
            self.send_header('Location', f'http://127.0.0.1:{self.server.server_port}/secret')
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *a):
        pass


srv = HTTPServer(('127.0.0.1', 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_port
allow('localhost')
r = nodes.n_http(None, None, {'url': f'http://localhost:{port}/ok', 'method': 'GET'})
ok('放行的主机名可以请求', r.output['status'] == 200 and r.output['json'] == {'ok': True}, r.output)
try:
    nodes.n_http(None, None, {'url': f'http://localhost:{port}/go', 'method': 'GET'})
    red = False, 'followed'
except nodes.NodeError as ex:
    red = True, str(ex)
ok('重定向到没放行的地址被拦下', red[0], red[1])
srv.shutdown()

fail = [n for n, c in results if not c]
print(f'{len(results) - len(fail)}/{len(results)} passed' + ('' if not fail else '; failed: ' + '; '.join(fail)))
db.engine.dispose()
sys.exit(1 if fail else 0)
