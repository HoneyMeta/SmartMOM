"""讲解模式（Step 模式）：设置里开启后，底部讲解面板一步一步讲解整个系统。

  api.py     /api/present/state（每个用户的开关、路线、上次的步骤、面板偏好）、/api/present/content（讲解词）
  narration.json  讲解词：main = 主线讲解（手写的章节和步骤，大白话中文；页面、按钮的定位写在步骤里，前端按它跳页、高亮），
             full = 完整讲解的句式（系统 / 分组 / 页面的开场白和要点模板，页面上的事实由前端从菜单和 /api/meta 填）
  pages.json 逐页说明（do = 干什么，more = 要点），完整讲解用；菜单里有页面没写说明时 tests/present_check.py 会列出来
前端：web/src/tour/present/（讲解面板、路线生成、翻页笔按键），引导引擎 web/src/tour/engine.ts 负责跳页和高亮。
install(app) 在 app.build_app() 里调用一次。
"""


def install(app):
    from . import api
    app.include_router(api.router)
