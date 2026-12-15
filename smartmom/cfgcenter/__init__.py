"""业务配置中心（编码与标准 / 界面配置）：编码规则与编码段类型、打印模板与印章、字典（选项扩展）、批量修改、列表视图、统一身份认证（OIDC）。
install(app) 在 app.build_app() 里调用一次。
"""
from ..i18n import _tr


def _on_save(c, entity, rid, user, op):
    from .. import db
    from . import core
    if entity == 'code_rule':
        r = db.get(c, entity, rid)
        segs = core._segs(r)
        core.validate(segs)
        txt, reset = core.describe(segs)
        db.update(c, entity, rid, {'pattern_text': txt[:190], 'reset': reset, 'sample': core.sample(c, r['entity'], segs)}, raw=True)
        core._rules['at'] = None
    elif entity == 'dict_item':
        core.apply_dict(c)
    elif entity == 'print_template':
        r = db.get(c, entity, rid)
        from ..schema import BY_NAME
        if r['entity'] not in BY_NAME:
            from fastapi import HTTPException
            raise HTTPException(400, _tr('没有这个实体：{e}', e=r['entity']))
        if r.get('is_default'):
            for t in [x for x in db.rows(c, 'print_template') if x.get('entity') == r['entity']]:
                if t['id'] != rid and t.get('is_default'):
                    db.update(c, entity, t['id'], {'is_default': False}, raw=True)


def install(app):
    import logging
    from .. import crud, db
    from ..impl import packs
    from . import api, core
    log = logging.getLogger('mes.cfgcenter')
    app.include_router(api.router)
    if _on_save not in crud.SAVE_HOOKS:
        crud.SAVE_HOOKS.append(_on_save)
    db.CODE_HOOK = core.make_code
    # 字典项在行业模板刷新选项之后再并进去
    if not getattr(packs.refresh_enums, '_with_dict', False):
        orig = packs.refresh_enums

        def refresh_enums(*a, **k):
            r = orig(*a, **k)
            try:
                core.apply_dict()
            except Exception:   # noqa: BLE001
                log.exception('dict apply')
            return r
        refresh_enums._with_dict = True
        packs.refresh_enums = refresh_enums

    @app.on_event('startup')
    async def _cc_start():
        try:
            with db.engine.begin() as c:
                core.seed_seg_types(c)
            core.apply_dict()
        except Exception:   # noqa: BLE001
            log.exception('cfgcenter start')
