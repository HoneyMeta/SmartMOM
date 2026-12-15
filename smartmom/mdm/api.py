"""主数据中心的通用接口：列表工具按钮、命名视图（页签）、导入器登记。

  POST /api/mdm/tool/{实体}/{键} {参数}     列表右上角的工具按钮（同步 MES / PLM / EAM、从 ERP 同步、批量生成、发起查重 …），权限点见 common.tool()
  GET  /api/mdm/tools/{实体}                这个实体有哪些工具按钮
"""
from ..i18n import _tr

from fastapi import APIRouter, Body, Depends, HTTPException

from .. import perms
from ..auth import principal
from ..crud import view
from ..schema import BY_NAME
from .common import TOOLS, lc_entities

router = APIRouter()


@router.post('/api/mdm/tool/{entity}/{key}')
def run_tool(entity: str, key: str, body: dict = Body(default={}), user=Depends(principal)):
    t = TOOLS.get(entity, {}).get(key)
    if not t:
        raise HTTPException(404, _tr('没有这个操作'))
    perms.check(user, t[3])
    res = t[1](body or {}, user) or {}
    return {'ok': True, **res}


@router.get('/api/mdm/tools/{entity}')
def list_tools(entity: str, user=Depends(principal)):
    return {'items': [{'key': k, 'label': _tr(v[0]), 'form': v[2], 'perm': v[3]} for k, v in TOOLS.get(entity, {}).items()]}


def register_views():
    """页签里的计算视图：未发布、ERP 编码待确认、分发失败。"""
    for ent in lc_entities():
        view(ent, 'md_unpublished', _tr('未发布'))(lambda t: (t.c.md_status != 'published') | t.c.md_status.is_(None))
    view('warehouse', 'no_erp_code', _tr('ERP 仓库编码待确认'))(lambda t: (t.c.erp_code.is_(None)) | (t.c.erp_code == ''))
    view('mdm_dist', 'dist_failed', _tr('分发失败'))(lambda t: (t.c.failed > 0) | (t.c.receipt == 'failed'))


IMPORT_ENTITIES = [  # (实体, 导入顺序, 分组, 唯一键)
    ('country', 1, '参考数据', ('code',)), ('admin_region', 2, '参考数据', ('code',)), ('time_zone', 3, '参考数据', ('code',)), ('language', 3, '参考数据', ('code',)),
    ('currency', 3, '参考数据', ('code',)), ('id_type', 4, '参考数据', ('code',)), ('industry', 4, '参考数据', ('code',)), ('hs_code', 4, '参考数据', ('code',)),
    ('tax_rate', 4, '参考数据', ('code',)), ('settle_method', 4, '参考数据', ('code',)), ('pay_term', 5, '参考数据', ('code',)), ('bank', 5, '参考数据', ('code',)),
    ('org_unit', 6, '组织', ('code',)), ('job_post', 7, '组织', ('code',)), ('cost_center', 7, '组织', ('code',)), ('partner_category', 8, '客户 / 供应商', ('code',)),
    ('shift_pattern', 16, '班次与日历', ('code',)), ('factory_calendar', 16, '班次与日历', ('code',)), ('holiday', 16, '班次与日历', ('code',)),
    ('calendar_dayoff', 16, '班次与日历', ('code',)), ('calendar_exception', 17, '班次与日历', ('code',)), ('work_center', 18, '车间与仓储', ('code',)),
    ('storage_area', 51, '仓储', ('code',)), ('downtime_reason', 70, '业务代码', ('code',)), ('doc_type', 70, '业务代码', ('code',)),
    ('gauge_category', 71, '设备与工装', ('code',)), ('gauge_type', 72, '设备与工装', ('code',)), ('tool_category', 71, '设备与工装', ('code',)),
    ('tool_type', 72, '设备与工装', ('code',)), ('std_time', 36, '工艺', ('code',)), ('sub_plan', 31, '物料', ('code',)), ('project', 80, '参考数据', ('code',)),
    ('mdm_xref', 90, '分发与同步', ('entity', 'local_code', 'system')),
]


def register_importers():
    """数据导入向导（系统 › 数据导入）里加上这些档案：表头按字段中文名，引用按编码 / 名称匹配。"""
    from ..impl.importer import REGISTRY, Importer, register
    for ent, order, grp, keys in IMPORT_ENTITIES:
        if ent in REGISTRY or ent not in BY_NAME:
            continue
        register(Importer(key=ent, label=BY_NAME[ent].label, entity=ent, keys=keys, order=order, group=grp))
