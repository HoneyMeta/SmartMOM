"""后台：每 2 秒一步——指令超时、模拟器（每 5 秒出值 / 回复 / OTA 进度）、采集点表设备的影子（每 5 秒）、在线状态（每 5 秒）、
OTA 通知 / 超时（每 10 秒）、定时场景联动（每 10 秒）。各步出错只记日志，不影响别的步。"""
import asyncio
import logging
import time

from .. import db

log = logging.getLogger('mes.iot.rt')
EVERY = {'cmd': 2, 'sim': 5, 'tags': 5, 'state': 5, 'ota': 10, 'sched': 10}
_last: dict = {}
STATS: dict = {'steps': 0, 'errors': 0, 'last': None}


def step(force=False) -> dict:
    from . import commands as C, devices as D, linkage as L, ota as O, sim as S
    now = time.time()
    done = {}
    jobs = (('cmd', C.check_timeouts), ('sim', S.step), ('tags', D.refresh_tag_devices), ('state', D.refresh_states),
            ('ota', lambda c: (O.notify_pending(c), O.check_timeouts(c))), ('sched', L.check_schedules))
    for name, fn in jobs:
        if not force and now - _last.get(name, 0) < EVERY[name]:
            continue
        _last[name] = now
        try:
            with db.engine.begin() as c:
                done[name] = fn(c)
        except Exception:      # noqa: BLE001
            STATS['errors'] += 1
            log.exception('iot runtime %s', name)
        try:
            D.flush_feed()
            if name == 'cmd':
                C.dispatch_pending()
        except Exception:      # noqa: BLE001
            log.exception('iot runtime feed / dispatch')
    STATS['steps'] += 1
    STATS['last'] = db.jsonable(db.clock_wall())
    return done


async def loop():
    await asyncio.sleep(6)
    while True:
        try:
            await asyncio.to_thread(step)
        except Exception:      # noqa: BLE001
            log.exception('iot runtime loop')
        await asyncio.sleep(2)
