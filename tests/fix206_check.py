"""2.0.6 fixes: numbers in AI answers are read the way people write them.

  python tests/fix206_check.py          (a temporary data directory; no server, no model)
"""
import json
import os
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MOM_DATA'] = tempfile.mkdtemp(prefix='hm_fix206_')
os.environ.setdefault('MOM_LANG', 'zh-CN')
bad = []


def ok(name, cond, detail=''):
    print('PASS' if cond else 'FAIL', name, '' if cond else detail)
    if not cond:
        bad.append(name)


from smartmom.services.assistant import ungrounded  # noqa: E402
cor = json.dumps({'rows': [['WO1', 143433.5, 191243.78, 53003.69, 79684.81], ['WO2', 454599.0, 210126.0, 97180.0, 47460.0]], 'ids': [101, 102]}, separators=(',', ':'))
for t, want in [('人工超支 143,433.50 元', []), ('应收 45.46 万元', []), ('编号 101,102', []), ('费用 191,243.78 + 53,003.69 = 244,247.47 元', []), ('97,180 元和 47,460 元，合计 144,640 元', []),
                ('| 项 | 元 |\n|---|---|\n| 机器 | 191,243.78 |\n| 能源 | 53,003.69 |\n| 制造 | 79,684.81 |\n| 合计 | 323,932.28 |', []), ('人工占 143,433.50 / 454,599.00 = 31.6%', []),
                ('- 应收 45.46 万元\n- 应付 21.01 万元\n- 净额 **24.45 万元**', []), ('| WO1 | 191,243.78 | 78.3% |\n| WO2 | 53,003.69 | 21.7% |', []),
                ('- 应收 45.46 万元\n- 应付 21.01 万元\n- 净额 **31.45 万元**', ['31.45万']), ('人工占 143,433.50 / 454,599.00 = 38.6%', ['38.6']),
                ('人工超支 188,433.50 元', ['188,433.50']), ('应收 61.2 万元', ['61.2万']), ('还有 3 万元没收', ['3万']), ('97,180 元和 47,460 元，合计 154,640 元', ['154,640'])]:
    ok(f'answer check: {t[:30]!r}', ungrounded(t, cor) == want, ungrounded(t, cor))
print('ALL PASS' if not bad else f'FAILED: {bad}')
sys.exit(1 if bad else 0)
