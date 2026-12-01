"""登录防暴力破解（1.1.0，POST /api/login）。

- 同一账号连续失败 MOM_LOGIN_MAX_FAILS 次（默认 5）→ 这个账号锁 MOM_LOGIN_LOCK_MINUTES 分钟（默认 15）；
  同一客户端 IP 在这段时间里失败 MOM_LOGIN_IP_MAX_FAILS 次（默认 30）→ 这个 IP 锁同样长的时间，不管试的是哪个账号。
  任一项设成 0 就关掉这一项；MOM_LOGIN_LOCK_MINUTES=0 两项都关。
- 账号不存在也照样计数；锁定后不再核对密码，回 429 和同一句话，不泄露账号是否存在、密码对不对。
  登录成功清掉这个账号的计数（IP 的计数不清）。
- 客户端 IP 取 context.client_ip：只有直连地址是可信代理（默认本机，MOM_TRUSTED_PROXIES 可加）时才看 X-Real-IP / X-Forwarded-For。
- 计数在内存里（单进程服务，重启清零）。
"""
import math
import threading
import time

from fastapi import HTTPException

from .env import get as env_get
from .i18n import _tr

_fails: dict = {}            # key -> [失败次数, 第一次失败时间, 锁到什么时候]
_lock = threading.Lock()
_now = time.time             # 测试里可以换掉


def _int(name, default):
    try:
        return max(0, int(str(env_get(name, default)).strip()))
    except ValueError:
        return default


def limits() -> dict:
    """{user: 账号失败上限, ip: IP 失败上限, window: 秒}；上限 0 = 不限。每次读环境变量（改了立即生效，测试也用）。"""
    window = _int('MOM_LOGIN_LOCK_MINUTES', 15) * 60
    if not window:
        return {'user': 0, 'ip': 0, 'window': 0}
    return {'user': _int('MOM_LOGIN_MAX_FAILS', 5), 'ip': _int('MOM_LOGIN_IP_MAX_FAILS', 30), 'window': window}


def _keys(name: str, ip: str | None):
    return ('u:' + (name or '').strip().lower()[:80], 'ip:' + (ip or '-'))


def _locked_msg(sec):
    return _tr('登录尝试过于频繁，请 {n} 分钟后再试', n=max(1, math.ceil(sec / 60)))


def precheck(name: str, ip: str | None):
    """核对密码之前：账号或 IP 被锁 → 429（和密码对不对无关）。"""
    lim = limits()
    now = _now()
    with _lock:
        for k, mx in zip(_keys(name, ip), (lim['user'], lim['ip'])):
            f = _fails.get(k)
            if mx and f and f[2] > now:
                raise HTTPException(429, _locked_msg(f[2] - now))


def failed(name: str, ip: str | None):
    """记一次失败；到了上限就锁。返回 True = 这次失败后被锁了。"""
    lim = limits()
    now = _now()
    locked = False
    with _lock:
        if len(_fails) > 20000:                     # 防止内存被大量不同账号 / IP 撑大
            for k in [k for k, f in _fails.items() if f[2] < now and now - f[1] > lim['window']]:
                _fails.pop(k, None)
        for k, mx in zip(_keys(name, ip), (lim['user'], lim['ip'])):
            if not mx:
                continue
            f = _fails.get(k)
            if not f or (now - f[1] > lim['window'] and f[2] < now):
                f = [0, now, 0.0]
            f[0] += 1
            if f[0] >= mx:
                f[2], f[0], f[1] = now + lim['window'], 0, now
                locked = True
            _fails[k] = f
    return locked


def succeeded(name: str):
    with _lock:
        _fails.pop(_keys(name, None)[0], None)


def reset():
    """清空全部计数（测试用）。"""
    with _lock:
        _fails.clear()
