# Playwright 浏览器复现与回归

工具独立于 `frontend`，不改变前端业务依赖或构建。CLI 用于探索和复现，Playwright Test 用于保存可重复执行的回归。两个工具均为 Apache-2.0 许可，具体版本固定在本目录的 `package.json` 和 `package-lock.json`。

## 安装与自检

需要 Node.js 20+、npm 和本机 Google Chrome。所有命令从仓库根目录执行：

```sh
npm --prefix tests/browser ci
npm --prefix tests/browser run test:smoke
```

自检自动启动仅监听 `127.0.0.1:4198` 的静态页面，验证浏览器启动、页面加载、输入、点击和断言，结束后关闭页面服务。它不连接业务后端，也不代表 SQLBot 功能回归通过。端口冲突时可设置 `PLAYWRIGHT_DEMO_PORT`。

默认复用本机 Chrome，不自动下载浏览器。Test 可通过 `PLAYWRIGHT_CHANNEL=msedge` 改用已安装的 Edge。若 CI 使用 Playwright Chromium，先在本目录执行 `npm exec -- playwright install chromium`，再设置 `PLAYWRIGHT_CHANNEL=chromium`。CLI 的浏览器选择独立配置，默认 Chrome，可在 `open` 时指定 `--browser=msedge`。

## 使用 CLI 复现

确保目标开发或测试服务已就绪。本工具不启动 SQLBot 后端或执行数据库迁移。

```sh
npm --prefix tests/browser run cli -- -s=tapd-1077724 open http://127.0.0.1:5173
npm --prefix tests/browser run cli -- -s=tapd-1077724 find 登录
npm --prefix tests/browser run cli -- -s=tapd-1077724 snapshot
# 从快照取得目标 ref 后执行 click/fill，或使用稳定的 role/CSS 定位器。
npm --prefix tests/browser run cli -- -s=tapd-1077724 console error
npm --prefix tests/browser run cli -- -s=tapd-1077724 close
```

每条缺陷使用不同的 `-s=` 会话名，所有命令带上同一会话名。`open` 默认无头；需要可视操作时加 `--headed`。CLI 使用独立、非持久化浏览器上下文，不使用个人 Chrome 用户资料。

配置位于 `.playwright/cli.config.json`。快照及控制台等输出写入 `output/cli/`，终端显示文件路径；优先 `find` 或局部 `snapshot`，只读取相关片段。已知操作可合并为一条 `run-code`，只返回必要结果。按需截图，避免每个动作后全页截图；不要把完整快照反复读回上下文。

CLI 自检可使用静态演示页。在一个终端启动：

```sh
npm --prefix tests/browser run demo
```

另一个终端执行：

```sh
npm --prefix tests/browser run cli -- -s=tooling open http://127.0.0.1:4198
npm --prefix tests/browser run cli -- -s=tooling run-code 'async page => { await page.getByLabel("测试内容").fill("CLI 已就绪"); await page.getByRole("button", { name: "显示内容" }).click(); return await page.getByLabel("显示结果").textContent(); }'
npm --prefix tests/browser run cli -- -s=tooling close
```

完成后在演示页终端按 Ctrl-C 停止服务。不要使用 `close-all` 或 `kill-all` 影响其他任务的浏览器。

## 使用 Test 回归

多指标柱状图的百分比格式回归使用本地前端依赖打包 SQLBot 柱状图组件，在 Chrome 中悬停检查销售额和利润率的单位。运行 `npm --prefix tests/browser test -- --config=chart-percent.config.mjs`。

问数结果表排序回归运行 `npm --prefix tests/browser test -- --config=chart-table.config.mjs`。使用已安装的前端依赖，在 Chrome 中点击表头，核对负小数、高精度数值、空值及文本的顺序，以及取消单列和多列排序后的行序。无需启动后端。

折线图回归运行 `npm --prefix tests/browser test -- --config=chart-line.config.mjs`。用本地前端依赖在 Chrome 中渲染折线图，检查横纵轴标题、数值年份图例筛选、字符串分组和多指标提示框。无需启动后端。

```sh
# 工具自检 + 可选应用冒烟；未设置应用 URL 时明确跳过应用用例。
npm --prefix tests/browser test

# 仅访问已经启动的指定环境，不会自动启动完整产品。
PLAYWRIGHT_BASE_URL=http://127.0.0.1:5173 npm --prefix tests/browser run test:app

# 定向运行、调试及查看报告。
npm --prefix tests/browser test -- --project=tooling
npm --prefix tests/browser run test:smoke -- --headed
npm --prefix tests/browser run report
```

应用冒烟只验证 HTTP 导航、`#app` 挂载及挂载期间未捕获的页面脚本异常，不验证登录成功或任何业务流程。`PLAYWRIGHT_APP_PATH` 可指定入口路径，例如 `/#/login`。

`playwright.config.mjs` 使用单 worker，默认不重试，CI 重试一次。终端使用 dot 简短报告，HTML 报告保存在 `output/report/` 且不会自动打开。成功用例不保留截图、trace；失败时保留截图及 trace 到 `output/test-results/`，默认不录视频。失败后先查看断言和错误摘要，需要时再查看对应截图、trace。

新增业务回归时，将用例放在 `specs/`，并在配置中为实际项目增加明确的 `testMatch`；不要让应用用例误入工具自检项目。可按缺陷号建立文件，如 `tapd-1077724.spec.mjs`。优先 `getByRole/getByLabel` 等稳定定位，确有必要才给业务组件补 `data-testid`。回归必须包含能在修复前失败、修复后通过的行为断言；纯后端问题优先 Python 定向测试。

## 工作空间模型界面回归

工作空间模型设置的界面回归使用真实产品路由和组件，并以受控 API/xpack 身份适配器隔离外部服务：

```sh
PLAYWRIGHT_BASE_URL=http://127.0.0.1:5173 npm --prefix tests/browser test -- --project=workspace-model
```

该项目要求已启动前端，不访问真实后端或模型供应商；覆盖设置保存、取消、刷新回显，以及授权撤销和删除模型的影响确认。
真实后端路由、权限、SQLite 持久化及本地模型请求由 `backend/tests/test_workspace_model_policy.py` 覆盖。
两者不代表完整登录、真实 SQL 执行或部署验收。

## 工作空间成员界面回归

同名用户按账号搜索、勾选和全选的回归使用真实添加成员对话框，并以受控成员接口隔离后端：

```sh
npm --prefix tests/browser test -- --config=workspace-member.config.mjs
```

模型授权新增/修改空间时，搜索隐藏已选项后的清空行为由独立夹具覆盖：

```sh
npm --prefix tests/browser test -- --config=workspace-space.config.mjs
```

## 登录状态和输出

确需复用登录状态时，使用测试账号手动登录并保存到被忽略的 `.auth/`：

```sh
mkdir -p tests/browser/.auth
umask 077
npm --prefix tests/browser run cli -- -s=login open http://127.0.0.1:5173 --headed
# 在独立浏览器中完成登录后保存；路径相对 tests/browser。
npm --prefix tests/browser run cli -- -s=login state-save .auth/local.json
npm --prefix tests/browser run cli -- -s=login close
PLAYWRIGHT_BASE_URL=http://127.0.0.1:5173 PLAYWRIGHT_STORAGE_STATE=.auth/local.json npm --prefix tests/browser run test:app
```

`.auth/`、`output/`、CLI 临时输出、`.env*` 和 `node_modules/` 均被本目录 `.gitignore` 排除；`package-lock.json` 单独纳入版本管理。登录状态、快照、请求详情、截图和 trace 可能包含凭据或业务数据，不提交这些产物，也不要直接把原始内容贴到 TAPD 或公开报告。

## 参考

- [Playwright CLI](https://playwright.dev/docs/getting-started-cli)
- [Playwright Test 配置](https://playwright.dev/docs/test-configuration)
- [命令行运行测试](https://playwright.dev/docs/test-cli)

## 个人改密初始密码策略回归

```sh
npm --prefix tests/browser test -- --config=password.config.mjs
```

需要先安装 `frontend` 依赖。独立 Vite 夹具监听 `127.0.0.1:4208`，加载当前 checkout 的真实 `PwdForm.vue`、`userApi` 和 HTTP 请求封装，替换会话/Store 边界，并通过 Playwright 拦截改密响应。覆盖中英文策略拒绝提示、保留表单、修改后重试成功、允许保存及网络失败提示。测试使用合成密码，不访问业务数据库；它不验证真实系统参数保存、鉴权、数据库事务或重新登录。

后端对应离线测试为 `backend/tests/test_initial_password_policy.py`，提取实际函数并替换配置、用户和 Session 边界，验证开启/关闭策略、普通用户/管理员、旧密码与格式校验、拒绝时不写入。真实环境验收仍需在隔离账号上完成“开启策略 → 改密拒绝 → 合法改密 → 重新登录”。

## 嵌入助手流式请求语言

`npm --prefix tests/browser test -- --config=request-locale.config.mjs` 使用本机 Chrome 和已安装的前端依赖，在 `127.0.0.1:4243` 启动 Vite。测试加载真实嵌入页面并从问数 API 发起流式请求，检查未选择语言时浏览器发送的请求头、宿主 URL 语言及运行中 `setLang` 切换。许可证脚本和后端响应由测试替代。

## 菜单语言与切换账号回归

```sh
npm --prefix tests/browser test -- --config=menu-language.config.mjs
```

需要 Node.js 20+、本机 Chrome 及已安装的 `frontend` 依赖。独立 Vite 夹具仅监听
`127.0.0.1:4217`，加载当前 checkout 的真实静态/动态路由、用户 Store、i18n、
`Menu.vue` 和 `MenuItem.vue`，替换账号 API、缓存、页面内容及导航守卫。
测试模拟英语账号退出后另一账号登录，覆盖五种语言的普通导航、设置子菜单、
切回英语、管理员菜单即时切换语言、普通成员的动态菜单过滤及扩展直接标题兼容。
账号均为合成数据，不连接业务后端；本测试不替代真实登录、权限鉴权、xpack 路由或完整布局验收。

## 欢迎语与恢复默认回归

```sh
npm --prefix tests/browser test -- --config=welcome-language.config.mjs
```

独立 Vite 夹具监听 `127.0.0.1:4218`，需要已安装的前端依赖、Node.js 20+ 和本机 Chrome。
加载真实助手入口、设置组件、五种语言及聊天页的欢迎区域模板和相关 computed 声明；
隔离聊天记录、查询执行等无关生命周期，用合成会话及内存保存接口替代账号和服务端边界。
覆盖基础／高级助手浮窗与全屏、页面嵌入和普通问数首页的默认值、空值、旧版已翻译默认值、
自定义文案，以及两个设置页恢复默认、保存空字符串、重新打开、切换语言和再次编辑。
外观设置分别覆盖平台区域和登录区域的恢复默认；登录页保留真实欢迎区域模板和 computed，
隔离登录表单及认证生命周期，验证登录欢迎语预览、保存、显示开关及旧版默认文案兼容。
不访问业务数据库或 LLM，不替代完整 SDK 握手、真实鉴权和持久化验收。
后端 `tests/test_assistant_welcome_defaults.py` 提取真实 Schema 和保存函数，验证空字符串覆盖、
省略字段保留、会话提交和缓存失效；它同样隔离鉴权与数据库。

## 表关系画布自适应缩放回归

```sh
npm --prefix tests/browser test -- --config=table-relationship.config.mjs
```

夹具仅监听 `127.0.0.1:4291`，加载真实 `TableRelationship.vue`、X6 画布和前端依赖，
通过替换数据源接口返回仅含单个多字段表节点的已保存数据。覆盖重新进入表关系管理时
节点不再被放大超出画布、节点与全部字段端口完整位于画布可视区内。不启动后端或数据库，
不替代真实数据源保存与完整页面验收。

## CAS 地址与编辑组件回归

```sh
npm --prefix tests/browser test -- --config=cas.config.mjs
```

复用已安装的 frontend 依赖，独立 Vite 夹具仅监听 `127.0.0.1:4219`，加载真实
`CasEditor.vue`。HTTP 请求边界替换为内存记录，不访问或修改认证源配置。覆盖根回调
有无尾斜杠、历史 IdpUri 提交、错误回调拒绝、校验回调仅执行一次及连接检查提示。
组件库只采纳首次校验结果，因此用原始校验函数的调用计数补充 DOM 提交断言。
这不验证真实持久化、客户 CAS 服务或最终用户登录；后端地址、编码和票据回归在
独立 xpack 仓库的 `tests/test_cas_urls.py`。

## OpenAI 兼容供应商模型列表回归

```sh
npm --prefix tests/browser test -- --config=model-discovery.config.mjs
```

独立 Vite 夹具仅监听 `127.0.0.1:4231`，加载真实 `ModelForm.vue`、供应商配置和
模型 API 封装，替换 HTTP 边界，以合成配置验证成功获取时仅展示远端候选并保留当前选择、下拉项右侧来源标注与服务获取数量、超时及其他已知错误码的明确安全提示、未知或旧响应兜底及重试恢复、空列表或失败时回退内置候选、列表去重、手动输入和提交、加载期间
禁止重复请求、地址变化清空 Key、过期响应忽略及失败/空列表保留历史模型与高级参数。
另以真实 `Model.vue` 验证保留原抽屉尺寸、取消/保存按钮、高级设置默认展开，
并检查新增模型列表功能的原型状态；提示信息出现前后基础模型字段位置不变，且下拉面板紧贴输入框；夹具使用内存模型详情，不访问业务数据库或真实供应商，
覆盖供应商注册表中所有当前开放供应商的获取和手动回退，以及供应商切换时清空凭据、
忽略旧响应，保留模型专用默认端点并保护自定义地址。供应商列表接口全部使用合成响应，
不代表各供应商实际提供列表接口；不替代完整登录、模型持久化和真实供应商连接验证。
后端 `tests/test_model_discovery.py` 覆盖真实 HTTP 客户端及本机隔离服务、错误分类、
协议/路径约束、响应上限，并提取实际 handler 配合真实权限装饰器验证身份拒绝路径；
不代表完整应用中间件和路由注册集成验证。

## 账号绑定与认证窗口回归

```sh
npm --prefix tests/browser test -- --config=account-binding.config.mjs
```

夹具默认仅监听 `127.0.0.1:4236`；并行工作时可设置 `SQLBOT_BINDING_BROWSER_PORT` 使用独立端口。
`SQLBOT_BROWSER_SOURCE_ROOT` 可指向待对照版本的 `frontend/`，以相同用例验证基线。使用当前 checkout 的真实绑定页面、回调页、扫码组件和 API 封装，替换当前用户、HTTP 边界和外部扫码 SDK；不连接业务数据库或第三方认证平台。覆盖新窗口回调及关闭、轮询兜底、手动确认、解绑、密码错误、取消、窗口拦截和扫码刷新；二维码加载失败可刷新、验证中禁止重复刷新、按后端期限超时、停止轮询及忽略迟到响应。前端不自行推定平台二维码有效期。覆盖本地管理员绑定入口及非本地账号仅显示基本信息、不请求绑定接口；开源版不展示绑定标签或请求平台列表、许可证失效后仅可管理历史关联，解绑最后一项后回到基本信息。操作错误回归覆盖飞书身份冲突后的取消、关闭、Esc、Tab 切换、重复失败与重试成功；列表加载错误独立保留，旧操作的迟到响应不得污染新弹窗或解除其忙碌状态。真实平台的回调地址、嵌入策略和授权权限需单独联调；飞书扫码授权不能在内嵌页完成时提供新窗口继续授权入口。

## 分页容量与成员候选列表回归

```sh
npm --prefix tests/browser test -- --config=pagination.config.mjs
```

夹具仅监听 `127.0.0.1:4247`，加载真实工作空间授权弹窗、产品样式和 API 封装，使用合成 HTTP 响应隔离后端。覆盖 543 名候选用户按每页 500 条加载、搜索并保存末页成员、空列表，以及后续页失败时不展示不完整候选列表。它不替代真实登录、权限链或数据库验收。

## 平台登录与用户同步失败恢复

```sh
npm --prefix tests/browser test -- --config=platform-login.config.mjs
```

夹具仅监听 `127.0.0.1:4251`，加载真实 `Handler.vue`、`SyncUserDing.vue`、平台 API
和 HTTP 请求封装，替换用户 Store、导航、许可证状态及不相关的登录子组件。
通过受控 HTTP 响应覆盖回调失败结束加载、全局错误提示自动消失、原地清除回调参数且刷新不重放旧授权码、
成功登录对照、同步失败后清理全屏遮罩、懒加载节点失败可重试及切换加载模式后的恢复。
不访问业务数据库或企业微信；不替代真实扫码、配置或完整产品布局验收。
`SQLBOT_BROWSER_SOURCE_ROOT` 可显式指向待对照版本的 `frontend/`，用于同配置基线验证。

## 账号绑定密码限流回归

`account-binding-quota.config.mjs` 显式启动跨仓库测试，不进入默认测试收集。
先按 `docs/agents/xpack.md` 在隔离 Python 环境准备目标 xpack editable 安装及静态资源，
提供 `SQLBOT_BINDING_TEST_PYTHON`（解释器绝对路径）、`SQLBOT_XPACK_TEST_ROOT`
（xpack checkout 根目录）和 `PYTHONPATH`（待测主工程的 `backend/`），再执行：

```sh
npm --prefix tests/browser test -- --config=account-binding-quota.config.mjs
```

默认仅监听 `127.0.0.1:4267`、`127.0.0.1:4268`；冲突时设置
`SQLBOT_BINDING_UI_PORT`、`SQLBOT_BINDING_BACKEND_PORT`，不会复用已有服务。
加载真实绑定组件、回调页、API 封装，以及 xpack `tests/test_account_bindings.py`
的真实 FastAPI 路由、认证中间件和临时 SQLite 用户。浏览器 Store、请求封装、
许可证和飞书 SDK/身份响应为隔离边界，服务端使用合成登录 token。
覆盖二十次刷新后绑定及正确密码解绑、数据库关联删除、仅两次密码请求，
以及刷新/取消后十次真实密码验证仍耗尽额度并显示限流提示。
不连接产品数据库，不访问真实飞书，不替代 PostgreSQL 行锁、完整部署和实际扫码验收。

## 小助手浮窗拖拽

```sh
SQLBOT_XPACK_TEST_ROOT=/absolute/path/to/sqlbot-xpack npm --prefix tests/browser test -- --config=assistant-drag.config.mjs
```

先按 `docs/agents/xpack.md` 确认关联范围。显式提供待测 xpack checkout，夹具复用其
`xpack_static/node_modules` 的 esbuild，直接打包真实 UI 源码，不复制产品实现。
宿主页默认仅监听 `127.0.0.1:4288`，可用 `SQLBOT_DRAG_BROWSER_PORT` 更换端口；
不复用已有服务。浏览器加载合成配置，iframe 内容用空白页隔离，不请求业务数据库、
许可证或模型。覆盖四种初始定位、旧位置及透明区域的宿主点击、重复拖动、点击与
轻微移动、窗口缩小（含聊天打开期间）、自定义图标、禁用拖拽以及触摸拖动/取消。
触摸使用 Chrome CDP 注入，不代替真实移动设备验收。此夹具不验证完整认证和问数链。
相同命令指向未修改 xpack checkout 可执行基线对照。

账号绑定默认进入基本信息；绑定回归显式切换到绑定标签。LDAP 用例以合成目录凭据覆盖身份验证、确认前无关联及显式确认，不连接真实 LDAP。跨仓库 LDAP 路由、身份冲突、失效、凭据不持久化和历史绑定审计的展示/筛选由 xpack 的 `tests/test_account_bindings.py` 验证。国际飞书仅管理历史关联，不开放新增绑定。

账号绑定禁用操作通过按钮外层提供悬停与键盘聚焦提示，回归覆盖认证源/平台配置不可用、无法新增绑定的原因优先级，以及已有绑定仍可解绑。
