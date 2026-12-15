"""消息通道：站内消息、邮件（SMTP）、Webhook、企业微信 / 钉钉 / 飞书机器人、短信（HTTP 接口）。外部发送在后台线程里做，结果记消息发送记录。

send(c, 通道编码或类型, 标题, 内容, role=None, user=None, to=None)；render(模板编码, 变量) → (标题, 内容, 通道)。
"""
import json
import logging
import re
import smtplib
import ssl
import threading
import urllib.request
from email.mime.text import MIMEText
from email.utils import formataddr

from .. import db
from ..i18n import _tr

log = logging.getLogger('mes.channels')
TIMEOUT = 8


def _payload(ctype, title, content):
    if ctype == 'wecom':
        return {'msgtype': 'markdown', 'markdown': {'content': f'**{title}**\n{content}'}}
    if ctype == 'dingtalk':
        return {'msgtype': 'markdown', 'markdown': {'title': title[:60], 'text': f'#### {title}\n{content}'}}
    if ctype == 'feishu':
        return {'msg_type': 'text', 'content': {'text': f'{title}\n{content}'}}
    return {'title': title, 'content': content, 'time': db.jsonable(db.clock.now())}


def _post(url, payload):
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={'Content-Type': 'application/json; charset=utf-8'}, method='POST')
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:   # noqa: S310  （地址由管理员配置）
        body = r.read(2000).decode('utf-8', 'replace')
        if r.status >= 300:
            raise RuntimeError(f'HTTP {r.status}: {body[:200]}')
        return body


def _email(cfg, to, title, content):
    if not to:
        raise RuntimeError(_tr('没有收件人'))
    msg = MIMEText(content or title, 'plain', 'utf-8')
    msg['Subject'] = title
    msg['From'] = formataddr((cfg.get('from_name') or 'SmartMOM', cfg.get('from') or cfg.get('user') or ''))
    msg['To'] = ', '.join(to)
    port = int(cfg.get('port') or (465 if cfg.get('ssl', True) else 25))
    if cfg.get('ssl', True) and port == 465:
        s = smtplib.SMTP_SSL(cfg['host'], port, timeout=TIMEOUT, context=ssl.create_default_context())
    else:
        s = smtplib.SMTP(cfg['host'], port, timeout=TIMEOUT)
        if cfg.get('starttls'):
            s.starttls(context=ssl.create_default_context())
    try:
        if cfg.get('user'):
            s.login(cfg['user'], cfg.get('password') or '')
        s.sendmail(msg['From'], to, msg.as_string())
    finally:
        s.quit()


def _wechat_mp(cfg, to, title, content):
    """微信公众号模板消息：配置 {"app_id","app_secret","template_id","to":[openid…]}（直连 api.weixin.qq.com，可用 api_base 改地址）；
    或 {"url"} 交给自建中转服务。模板变量用 first（标题）/ keyword1（内容）/ remark。"""
    data = {'first': {'value': title}, 'keyword1': {'value': (content or '')[:200]}, 'remark': {'value': ''}}
    if cfg.get('url'):
        return _post(cfg['url'], {'touser': to or cfg.get('to'), 'template_id': cfg.get('template_id'), 'data': data})
    if not cfg.get('app_id') or not cfg.get('app_secret'):
        raise RuntimeError(_tr('没有配置 app_id / app_secret'))
    base = (cfg.get('api_base') or 'https://api.weixin.qq.com').rstrip('/')
    with urllib.request.urlopen(f"{base}/cgi-bin/token?grant_type=client_credential&appid={cfg['app_id']}&secret={cfg['app_secret']}", timeout=TIMEOUT) as r:   # noqa: S310
        tok = json.loads(r.read(2000) or b'{}')
    if not tok.get('access_token'):
        raise RuntimeError(tok.get('errmsg') or 'access_token')
    users = to or cfg.get('to') or []
    if isinstance(users, str):
        users = [x.strip() for x in users.split(',') if x.strip()]
    if not users:
        raise RuntimeError(_tr('没有收件人'))
    for oid in users:
        res = json.loads(_post(f"{base}/cgi-bin/message/template/send?access_token={tok['access_token']}", {'touser': oid, 'template_id': cfg.get('template_id'), 'data': data})
                         or '{}')
        if res.get('errcode'):
            raise RuntimeError(str(res.get('errmsg') or res.get('errcode')))
    return 'ok'


def _log(code, ctype, to, title, ok, err=''):
    try:
        with db.engine.begin() as c:
            db.insert(c, 'msg_log', {'channel': code, 'ctype': ctype, 'to': str(to or '')[:190], 'title': (title or '')[:190], 'result': 'ok' if ok else 'fail',
                                     'error': str(err or '')[:190], 'time': db.clock.now()}, raw=True)
    except Exception:   # noqa: BLE001
        log.exception('msg_log')


def deliver(ch: dict, title: str, content: str, to=None) -> tuple:
    """同步发一条（测试按钮用）：返回 (成功, 说明)。"""
    cfg = ch.get('config') or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    t = ch.get('ctype') or 'inbox'
    try:
        if t in ('webhook', 'wecom', 'dingtalk', 'feishu'):
            if not cfg.get('url'):
                raise RuntimeError(_tr('没有配置地址（url）'))
            _post(cfg['url'], _payload(t, title, content))
        elif t == 'wechat_mp':
            _wechat_mp(cfg, to, title, content)
        elif t == 'email':
            _email(cfg, to or cfg.get('to') or [], title, content)
        elif t == 'sms':
            if not cfg.get('url'):
                raise RuntimeError(_tr('没有配置地址（url）'))
            _post(cfg['url'], {'to': to or cfg.get('to') or [], 'text': f'{title} {content}'[:300], 'template': cfg.get('template')})
        _log(ch.get('code'), t, to or cfg.get('to') or '', title, True)
        return True, _tr('已发送')
    except Exception as ex:   # noqa: BLE001
        _log(ch.get('code'), t, to or cfg.get('to') or '', title, False, ex)
        return False, str(ex)[:300]


def send(c, channel, title, content='', role=None, user=None, to=None, link=None, level='info'):
    """发通知：站内消息总是写（给角色 / 账号）；通道是外部类型时再在后台线程推送。channel = 通道编码或类型（inbox / email / …）。"""
    ch = None
    if channel and channel != 'inbox':
        ch = db.get(c, 'msg_channel', code=channel) or next((x for x in db.rows(c, 'msg_channel', ctype=channel) if x.get('status') == 'active'), None)
    if role or user:
        db.insert(c, 'notice', {'title': (title or '')[:190], 'content': content or '', 'to_role': role or None, 'to_user': user or None, 'channel': 'inbox',
                                'level': level, 'link': link, 'source': _tr('消息通道'), 'read': False, 'time': db.clock.now()}, raw=True)
    if ch and ch.get('status') == 'active' and ch.get('ctype') != 'inbox':
        threading.Thread(target=deliver, args=(dict(ch), title, content, to), daemon=True).start()
        return True
    return bool(role or user)


_BAD_FIELD = re.compile(r'\{[^{}]*(?:[.\[]|:[^{}]*\d{4})[^{}]*\}')         # {a.b} / {a[0]} / {a:>99999}：模板里不许取属性、下标，不许超长填充


def fill(tpl, values) -> str:
    """用户写的模板套变量：只认 {变量名}，缺的变量原样保留。"""
    class _D(dict):
        def __missing__(self, k):
            return '{' + k + '}'
    if _BAD_FIELD.search(tpl or ''):
        raise ValueError(_tr('模板里只能写变量名，不能取属性或下标'))
    return (tpl or '').format_map(_D(values or {}))


def render(c, code, values: dict) -> tuple:
    """按消息模板渲染：返回 (标题, 内容, 通道编码)。缺的变量原样保留。"""
    t = db.get(c, 'msg_template', code=code)
    if not t:
        raise KeyError(code)
    return fill(t['title_tpl'], values), fill(t.get('body_tpl'), values), t.get('channel') or 'inbox'
