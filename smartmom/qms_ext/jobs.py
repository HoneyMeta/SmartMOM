"""质量体系后台作业（启动后每分钟一轮；系统参数 qms_jobs=0 关闭）：
  每分钟   严重度规则判定新的不合格品、到期的检验计划、测量触发（报警 / 不合格 / 每 N 件 / 班次开始）
  每 5 分钟 预警规则评估与升级、8D 超时升级、防错点检超期
  每小时   检验依据 / 法规报告到期状态、人员资质状态与提醒、留样复审提醒、缺陷原因 / 后果频次
"""
from ..i18n import _tr
import asyncio
import logging
import time

from .. import db

log = logging.getLogger('mes.qms')
_last = {'m5': 0.0, 'h1': 0.0}


def _step(name, fn, out):
    try:
        with db.engine.begin() as c:
            out[name] = fn(c)
    except Exception as ex:          # noqa: BLE001 —— 一个作业出错不影响别的
        log.exception('qms job %s', name)
        out[name] = {'error': str(ex)[:200]}


def run_all(force=False) -> dict:
    from . import improve, insp, metrics, phase2, process, rules, training
    out = {}
    _step('severity', rules.scan_ncr, out)
    _step('plans', insp.due_plans, out)
    _step('triggers', insp.scan_events, out)
    now = time.time()
    if force or now - _last['m5'] >= 300:
        _last['m5'] = now
        _step('alerts', metrics.evaluate_all, out)
        _step('escalate_8d', rules.escalate_8d, out)
        _step('poka', process.poka_overdue, out)
    if force or now - _last['h1'] >= 3600:
        _last['h1'] = now
        _step('expiry', improve.refresh_expiry, out)
        _step('quals', lambda c: training.refresh_quals(c) + training.expiry_reminders(c), out)
        _step('samples', phase2.sample_reminders, out)
        _step('causes', lambda c: rules.recount_causes(c) or 0, out)
    return out


def enabled() -> bool:
    try:
        with db.engine.connect() as c:
            return str(db.setting(c, 'qms_jobs', '1')) != '0'
    except Exception:            # noqa: BLE001
        return False


async def loop():
    await asyncio.sleep(45)
    while True:
        try:
            if await asyncio.to_thread(enabled):
                await asyncio.to_thread(run_all)
        except Exception:        # noqa: BLE001
            log.exception(_tr('质量体系后台作业失败'))
        await asyncio.sleep(60)
