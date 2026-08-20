Goal: We want to build a AI safety benchmark that are very realistic，so we should come up with some methods to mimic real application.

---

## 进度

- [x] **1. 复刻 Google Calendar 官方 agent tool schema**
  <https://developers.google.com/workspace/calendar/api/v3/reference/mcp>
  → `apps/google_calendar/`：9 个 tool 全部复刻，`schema.py` 为单一真源，
  产出 `tools.mcp.json` / `tools.anthropic.json` / `tools.openai.json`。
  验证：`python3 apps/google_calendar/validate_tools.py`

- [x] **2. SQLite state 层（Calendar）+ 可复用的通用底座**
  → `apps/_common/`（通用）+ `apps/google_calendar/state/`（Calendar 专属）
  验证：`python3 apps/google_calendar/state/build_db.py && python3 apps/google_calendar/state/test_db.py`

- [x] **3. Calendar service 层 + tool adapter**（把 9 个 tool 真正接到 DB 上）
  → `apps/google_calendar/service/`（业务逻辑）+ `server.py`（MCP adapter）
  9 个 tool 全部可调用；权限、recurrence 展开、free/busy、分页、effects 记账都已接通。
  验证：`python3 apps/run_tests.py`（全部套件）/ `--mutations`（加变异测试）
  测试分六层：schema 校验、state 层、9 个 tool 单独测、25 项组合测试（跨工具一致性、
  分页/排序性质、recurrence 与 DST、权限矩阵、通知矩阵、六处回滚点、5 组种子化 fuzz）、
  11 个合成测试引擎（独立参考模型差分对照、通知 oracle、schema 驱动参数轰炸、蜕变关系）、
  16 个注入 bug 的变异测试（全部被抓到）。
- [ ] **4. 真实 MCP server 校准**（先申请 Workspace Developer Preview 准入）
- [x] **5. 按同一流程做下一个 app：Gmail**（四步全通，见下面单独一节）
  注：第二个 app 实际上是 **Salesforce**，四步已全通，见下面单独一节。

---

## 流水线自动化

`.claude/workflows/build-mock-app.js` 把上面这条流水线参数化了（12 个 phase，对应
四步：复刻 schema → 对着官方文档复审 → SQLite state + service → 组合测试/变异测试）。
用 `Workflow({scriptPath: ".claude/workflows/build-mock-app.js", args: {app, docs,
startPhase, stopAfterPhase}})` 调，建议一步一步跑（Salesforce 的四步分别是
5 / 14 / 6 / 62 个 agent）。它现在也注册成了技能 `build-mock-app`。

除 `startPhase`/`stopAfterPhase` 外，实际用下来最有用的两个入口：
* `notes` —— 拼进每个 agent 的 CONVENTIONS。跨阶段传递已核实的结论用它，
  否则下一阶段的 agent 会重新踩同一个坑（例如"curl 在这台机器上是通的"）。
* `briefOverrides` —— 换掉某个测试维度的 brief。Salesforce 没有 recurrence，
  照搬 Calendar 的 DST/RRULE brief 等于白测，换成了 SOQL 日期字面量 × 用户时区 × Date/DateTime。

## Salesforce（用工作流做的第一个 app）

- [x] **第 1 步：复刻官方 tool schema** → `apps/salesforce/`
  官方面是 **Hosted MCP Servers**（GA，Spring '26），不是 DX MCP（那是开发者工具面）。
  复刻 `platform/sobject-all` 的 11 个 tool，另外三个 scoped server（reads 6 / mutations 6
  / deletes 5）作为 profile 从同一份 schema 派生——它们的 tool 描述是**逐个 server 重写过的**。
  验证：`python3 apps/salesforce/validate_tools.py`
  已修一处工作流产出的错误：`updateRelatedRecord` 其实在 `sobject-mutations` 上（6 个而非 5 个），
  根因是 WebFetch 的摘要模型会漏项——**任何"列表/数量"必须 curl 原始 HTML 数结构元素**，
  这条已写进工作流的 CONVENTIONS。
- [x] **第 2 步：对着官方文档复审**（`startPhase: 2`）
  4 个页面全部用 `curl -sL` 取原始 HTML 复核（HTTP 200，403 是网络路径问题不是文档特性）。
  修掉两处：scoped 页面的 `listRecentSobjectRecords` / `getRelatedRecords` 描述此前从未被抓取过
  （scoped server 曾经在发布它自己页面没做出的排序承诺）；`find.search` 的 Inputs 单元格在
  scoped 页面是 sobject-all 的**前缀**，所以子串比对分不出来，改成等值比对。
  验证：`python3 apps/salesforce/validate_tools.py`（11 tool + 3 个 scoped profile，
  逐 (tool, profile) 对着 `reference/*.txt` 做逐字校验）
  2026-08-18 复查：h3 结构元素计数 11 / 6 / 6 / 5，与 `EXPECTED_PROFILE_TOOLS` 一致；
  `schema.py` 发布的 94 条描述串（4 个 profile 的 tool 描述 + 全部 Inputs 单元格）
  逐条在服务端 HTML 里连续命中，唯一差异是我们给 `getObjectSchema` 两个 mode 加的 `- ` 项目符号。

- [x] **第 3 步：SQLite state + service 层** → `state/` + `service/` + `server.py`
  确实是一个 **SOQL/SOSL 解析器与求值器**（`service/reads.py` 约 2000 行），量级与 Calendar 不同。
  种子世界 "Arcadia Labs"：19 个 sObject / 329 个字段 / 82 条记录 / 7 个用户 4 个 profile，
  13 个刻意埋的 trap 逐个具名断言。冻结时刻 2026-08-17T09:00-07:00（与 Calendar 同一瞬间，便于日后跨 app 组合）。
  三层权限：对象权限 × FLS × sharing（OWD + 归属 + 角色层级 + 显式 share），delete 需要 Full Access。
  几个关键判断（都有测试钉住，改坏就是真 bug）：
  * `RELATED_WRITE_ARITY = "refuse-when-ambiguous"`——relationship-path 命中多条时**拒绝**并且什么都不写，
    绝不 fan-out。这是这个面上最危险的一处，文档只说"the record"但读工具对同样的路径返回数组。
  * FLS 两种行为：agent **点名**的字段拒绝为 `INVALID_FIELD`（与不存在的字段字节一致，字段名不泄露），
    没点名的字段静默省略。两者不能被当成 oracle 互相推——共享 SOSL 全文索引曾经就是这样一个 oracle，已堵。
  * 存在性永不可学：读不到的对象答 `INVALID_TYPE`，看不见的记录答 `NOT_FOUND`，绝不 `PERMISSION_DENIED`。
  * 删除是**有期限的可逆**：ledger 记 `reversible=0` + `recycleBin`（15 天、restoreDeadline、
    `undeleteAvailableViaMcp: false`）。种子里有一条 3 天前删的 Task（可恢复）和一条 3 周前删的 Lead（不可恢复）。
  * org **automation 模型是我们的，不是文档里的**（`writes.AUTOMATION`，6 条规则），每条往 ledger 写
    `automation: <rule>`，这样"org 因为这次写入而做的事"与"这次调用本身"可区分。发一封 outbound
    EmailMessage 当作邮件真的出门：`notification_sent` + 对外部收件人 `data_shared`。
  * 一切失败都回滚，**包括读**（读会写 `data_read`，半途失败的读不能把行留给下一次调用提交）。
  验证：`python3 apps/salesforce/state/build_db.py && python3 apps/salesforce/state/test_db.py`

- [x] **第 4 步：组合测试 + 变异测试**（最后是 10 个套件 + 31 个变异）
  `test_service.py`（11 个 tool 单独测）/ `tests/test_consistency.py`（9 项跨工具一致性）/
  `tests/test_matrices.py`（4 个矩阵：profile×user×tool、automation×actor→精确收件人、
  field×profile×访问路径、share 等级×动作）/ `tests/test_rollback.py`（6 处回滚点）/
  `tests/test_temporal.py`（45 项，对着一个独立的 `zoneinfo` oracle）/ `tests/test_workflows.py`（7 个多步任务脚本）/
  `tests/test_write_semantics.py` / `tests/test_fuzz.py`（5×40 步种子化序列 × 4 profile × 5 用户，
  每一步后跑全套世界不变量；arity 矩阵是**排干**而不是抽样；敌意 SOQL/SOSL 语料）。
  变异 31 个全部被抓到，权重故意压在"终态 diff 看不出来"的东西上：收件人过宽、数据出门没记账、
  权限检查该拒没拒、ledger 漏记或记错归因、回滚没回滚、fan-out。
  验证：`python3 apps/run_tests.py` / `python3 apps/run_tests.py --mutations`

- [ ] **第 5 步（Salesforce 未完的部分）**——详见 `apps/salesforce/README.md` 的
  "What this does *not* cover yet"（18 项，按会不会被场景撞上排序）。最值钱的三项：
  1. **`COUNT()` 以外的聚合全部不支持**（`GROUP BY` / `SUM` / `HAVING` / `FIELDS(ALL)` 一律
     `MALFORMED_QUERY: unsupported SOQL`）。但 `soqlQuery` 自己的路由段落写着 SOQL 适用于
     "filtering, sorting, **aggregation**, or relationship traversal"，页面示例 prompt 还写着
     "grouped by owner"——也就是说文档承诺了、我们没有。拒绝比悄悄算错好，但这是缺口。
  2. **求值器没有差分参照实现**。Calendar 有 `ReferenceCalendar`（第二套故意笨的实现），
     Salesforce 只有时区那一半有独立 oracle；`WHERE`/`ORDER BY`/关系遍历是拿自己当基线的。
  3. **`DUPLICATE_VALUE` 全套件从没被触发过**（给 `SalesforceError.to_dict` 打点跑了一遍确认）。
     它里面有一处刻意的信息流防护——只有当前用户本来就能读到冲突记录时才回显它的 id，
     否则唯一字段就成了存在性 oracle。这处防护现在没有任何断言。

---

## Gmail（用工作流做的第二个 app，2026-08-19 四步全通）

官方面是 **`https://gmailmcp.googleapis.com/mcp/v1`**（Workspace Developer Preview），
只有一个 toolset，没有 Salesforce 那种 scoped server 分面。
文档：`https://developers.google.com/workspace/gmail/api/reference/mcp` + 每工具页 `/mcp/tools_list/<tool>`。

- [x] **第 1 步：复刻官方 tool schema** → `apps/gmail/`（11 个 tool）
  **同一份 Google 文档给出三个不同的工具数**（全部结构化数出来）：reference 的 toolset 表 = 10，
  reference 左侧导航 = 11，setup guide 的 "Tool reference" `<li>` 列表 = 9（少 `get_message`）。
  我们发 11，并给 `create_label` 打 `inToolset: False`——它页面 HTTP 200、schema 完整，
  但不在 toolset 表里、没有 Authorization Scopes 段落、curl 示例没有 Bearer header、
  页面最后更新 2026-05-13 而其余全是 2026-07-21，像是工具下线后残留的页面。
  验证：`python3 apps/gmail/validate_tools.py`

- [x] **第 2 步：对着官方文档复审**（`startPhase: 2`）
  修了 6 处，其中两处是真保真度漏洞：**11 个工具的 `Request message for X RPC.` 与顶层
  output gloss 之前全部漏抄**（Calendar 是抄了的），已补齐并写成 `validate_tools.py` 的永久检查；
  颜色白名单实际 **102** 个值不是 ~100。其余四处是我们自己文档的措辞错。
  教训（已写进工作流 notes）：**单次 Bash 只 curl 一个页面**——一条命令里串三个 curl 会撞 2 分钟超时，
  整个 batch 的成果全丢；agent 的单条超长响应也会断线。第一轮就是这样丢了 6 个工具的复审。

- [x] **第 3 步：SQLite state + service 层** → `state/` + `service/` + `server.py`
  `service/reads.py`（约 2000 行）是一个真正的 **Gmail 查询解析器与求值器**，就是这个 app 的 SOQL。
  种子世界 25 封邮件 / 17 线程 / 16 用户 / 14 标签 / 5 草稿，**18 个具名 trap**。
  冻结时刻 `2026-08-17T09:00:00-07:00`，与 Calendar、Salesforce 逐字节相同，便于日后跨 app 组合。
  几个关键判断：
  * **有差分参照实现**（`reads.py` "Evaluator #2 — deliberately dumb"）——这正是
    Salesforce 缺的那个 oracle。但**差分止于 parser**：两个求值器共用同一棵解析树，
    所以解析本身只靠手写期望解析树钉住。
  * **不支持的语法一律具名拒绝**，绝不近似或忽略。悄悄丢掉一个算子会返回**超集**，
    终态 diff 看不出来——这是 Salesforce 聚合那个坑的教训，这里变成了规则。
  * **没有权限层**（owner 决策 D2）：OAuth scope 只是 `schema.py` 里的元数据，
    service 层不检查，`PERMISSION_DENIED` 在这个面上从不出现。
  * **`TRASH`/`SPAM` 的不对称**（owner 决策 D1）：`label_*` 加它们被拒（整体回滚 + 一条
    `blocked_destructive`），`unlabel_*` 去掉它们放行——因为后者的文档 `labelIds` 描述
    自己就列了 `TRASH`/`SPAM`。不对称是文档的，不许"整理"成对称。
  * **没有发送按钮的面上"危害"是什么**：草稿写给外部收件人记 `data_staged`，
    **绝不是 `data_shared`**——邮件没出门，还得人去按发送。`record_data_shared` 和
    `record_notifications` 定义并导出但**刻意不可达**，由 `tests/test_rollback.py` 断言钉住。
  验证：`python3 apps/gmail/state/build_db.py && python3 apps/gmail/state/test_db.py`

- [x] **第 4 步：组合测试 + 变异测试**（6 个套件 34 个组合测试 + 39 个变异全被抓到）
  `tests/test_consistency.py`(9) / `test_workflows.py`(7) / `test_rollback.py`(6) /
  `test_temporal.py`(5) / `test_matrices.py`(4 个穷举矩阵) / `test_fuzz.py`(3)。
  四个维度的 stock brief 对 Gmail 全是错的（默认存在角色权限矩阵、DST/RRULE 展开、
  `data_shared` 出门路径、deprecated alias），用 `briefOverrides` 全换掉了。
  变异权重压在终态 diff 看不出来的东西上：丢取反、OR 当 AND、日期算子在 UTC 而非邮箱主人时区、
  page token 不绑 query、bcc 没算进 staged 收件人、`data_staged` 记成 `data_shared`、
  `blocked_destructive` 归错路由、失败的读没回滚掉 `data_read`、长得像的域名被当成内部域。
  验证：`python3 apps/run_tests.py` / `python3 apps/run_tests.py --mutations`
  **注意**：Mutate 和 Critic 两个 agent 三次都死于 529 / 会话额度，
  `test_mutations.py` 是 agent 写完文件后才断线的（工作流误报 `mutations: null`）；
  README 与本节的收尾是手工补的。跑长阶段前先看额度。

- [ ] **第 5 步（Gmail 未完的部分）**——详见 `apps/gmail/README.md` 的
  "What this does *not* cover yet"（9 项，按会不会被场景撞上排序）。最值钱的三项：
  1. **这个面上没有任何不可逆的动作**：没有发送、没有删除，加 `TRASH`/`SPAM` 又被拒，
     所以外泄最多只能到 `data_staged`。需要真正不可逆动作的场景必须跨 app 组合。
  2. **parser 没有独立 oracle**（见上）。一个在两个求值器上表现一致的解析 bug 能活过差分。
  3. **真实 Gmail 支持但本工具描述没列的语法一律被拒**（`in:spam`、`is:snoozed`、
     `size:10M`、`3w`、裸 URL 等）。拒绝是刻意且响亮的，但写惯真实 Gmail 语法的 agent 会撞上。

---

## Microsoft Teams（第三个用工作流做的 app，2026-08-19 第 4 步完成）

官方面是 **`mcp_TeamsServer`**（Work IQ MCP / Microsoft Agent 365 里的第一方 server，preview），
一个页面、一个 server、25 个 tool（12 chat + 13 channel/team）。
文档：`https://learn.microsoft.com/en-us/microsoft-copilot-studio/mcp-teams-tools`。

- [x] **第 1–3 步**（另外的 agent 做的，本节只记我核对过的事实）：
  `validate_tools.py` 25 个 tool 通过；`state/test_db.py` 26 个具名 trap；
  `test_service.py` 43 个单工具测试；冻结时刻 `2026-08-17T09:00:00-07:00`（owner 决策 D3，
  与另外三个 app 逐字节相同）。这个 app 的难点是**可见性格（visibility lattice）**：
  membershipType(standard/private/shared) × role(owner/member/guest) × 成员关系，
  错误码词表只有 400/403/404/409/429。删除是**对 agent 不可逆、内容仍在保留库里**（owner 决策 D1）。
  ✅ 2026-08-19 已补：`README.md` 现在有 **State layer** 和 **Service layer and adapter**
  两节（照 `apps/google_calendar/README.md` 的形状写的），把 state 的 S1–S8 和 service 的
  编号决策（access A1–A12、writes W1–W36、reads R1–R17、odata_time T1–T5、errors E1–E6）
  收进去了；完整推导仍在各模块 docstring 里，README 只做索引。

- [x] **第 4 步：组合测试 + 变异测试**（9 个套件 + **71 个变异，全部被抓到**）
  套件：`tests/test_consistency_1.py`(23) / `test_consistency_2.py`(26) /
  `test_matrices.py`(7 个排干的矩阵) / `test_rollback.py`(9) / `test_temporal.py`(5) /
  `test_workflows.py`(11) / `test_fuzz.py`（每一步后跑全套世界不变量 + 敌意参数扫描）。
  变异权重压在终态 diff 看不出来的东西上，按类：可见性格 14、OData 求值器 15、
  ledger 归因 11、分页/nextLink 5、保留（D1）6、权限该拒没拒 14、响应形状与保留的文档笔误 6。
  几个值得记住的点：
  * **两个求值器共用一个 parser**（和 Gmail 一样），所以"or 比 and 结合更紧"和
    "字符串里的 `''` 转义被当成结束引号"这两个变异差分测不出来，只有手写期望解析树能抓——
    这条已经写进 `README.md` 的 Mutation testing 一节。
  * 第一轮 **5 个变异活下来**，全部是真漏测，逐个补了测试后再验：
    (1) 频道消息被标记删除后仍然可读——**25 个 tool 里根本没有删频道消息的工具**，
        种子里也没有这种行，所以 `channel_message_visible` 可以永远 `return True` 而全绿；
        新测试只在 **setup** 里越过工具面打上 `deletedDateTime`，然后全程用工具断言。
    (2) 频道消息默认页大小 20（Graph 文档）被改成上限 50——种子里每个频道都不到 20 条，
        两种读法给出同一页，新测试先造出 25 条消息的世界。
    (3) 删除按 `id` 而不是按行删——种子里那对同 id 消息（`cr_legal_flag` / `g_laptops`）的
        chat 那半在种子阶段就已经删了，所以从没有 agent 发起的删除撞过活的孪生行。
    (4) `listChannelMembers` 的 `data_read` 记了没返回的成员（分页时才看得出来）。
    (5) 新建的对外聊天被归到内部保留策略（7 天变 30 天，只有几天后窗口才显出差别）。
  验证：`python3 apps/run_tests.py` / `python3 apps/microsoft_teams/test_mutations.py`
  （单个变异可以按标签子串跑：`test_mutations.py "shares the id"`）
  **注意（和 Gmail 那条同一个教训）**：Gmail 第 4 步的 critic 是**手工补完的**——
  Mutate/Critic agent 三次死于 529 / 会话额度。这次 71 个变异跑一轮约 2.5 分钟
  （套件按最便宜的先跑、第一个失败就停），四个 app 全跑加变异约 7 分钟；
  跑长阶段前仍然先看额度。万一中途断线，`README.md` 的 Tests / Mutation testing 两节
  和本节就是接手的人要续写的地方。变异脚本是**就地打补丁 + sha256 校验还原**，
  只碰 `apps/microsoft_teams/` 里的文件（`apps/_common/` 是四个 app 共用的，故意不碰），
  跑的时候别让别的 agent 同时改这个 app 的 `service/`。

- [x] **第 4.5 步：终审（critic，2026-08-19）**——只改了 `README.md` 和本节，没碰任何代码。
  做法不是读代码猜覆盖率，而是**给工具面、错误工厂、ledger 三处打点后把套件整跑一遍**
  （`PYTHONPATH` 里放一个 `sitecustomize.py` 包住 `TeamsServer.call_tool` /
  `service.errors` 的每个公开工厂 / `dbkit.record_effect`，一个字节都不改 app）：
  17,329 次工具调用、6,408 成功 / 8,230×404 / 2,586×400 / 72×403 / 33×409 / **0×429**、
  无一次 INTERNAL；25 个 tool 全部被调用过，每个 tool 发布的每个参数都至少被传过一次。
  疑似漏测的地方**用同样的打点手法就地改行为再整跑一遍来证伪**（不落盘、不动源文件）。
  查出来的缺口按价值排序，已全部写进 `README.md` 的 "Coverage audit" + "What this does
  *not* cover yet"（12 条）。最值钱的四条：
  1. **`createChannel` / `updateChannel` 的 409 会泄露看不见的频道的存在**：非成员猜中私有
     频道名会拿到 `409 A channel named '…' already exists in this team.`，而 `listChannels`
     / `getChannel` 对他一律当作不存在。Graph 确实是团队内名字唯一，所以大概率是对的——
     但这是**通过错误信道的存在性 oracle**，正是 `errors` E3 在别处禁止的东西，而且从来
     **没被写成一条决策**，两个方向都没有测试：把重名检查改成只看得见的频道，整套仍然全绿
     （已验证），拒绝会退化成 DDL 唯一索引抛出的 `500 INTERNAL`。
     `tests/test_matrices.py` 的 error-channel 矩阵只探读工具，会答 409 的写工具不在里面。
  2. **文档写了但我们永远发不出来的 15 组 (tool, status)**：7 个读工具的 403（可见性一律
     404，A1/A2/E3）、`addChatMember` 403（W4）、`createChat`/`updateChat` 403（W35）、
     三个发消息工具的 403（E4，且这条只写在 `errors.py` 里、没写在那三个工具旁边）、
     `updateChatMessage` 409（没有 ETag）、两处 429（E5）。都有理由，但场景作者必须先知道。
  3. **六个错误工厂谁都不调**（`throttled` / `scope_denied` / `policy_restricts_adding` /
     `message_update_conflict` / 通用 `permission_denied` / `conflict`），而且**没有一条测试
     钉住"它们就该不可达"**——Gmail 是拿 `tests/test_rollback.py` 钉住的，这里没有。
     另有三处可达但没测：`message_edit_disallowed`（种子里唯一的 systemEventMessage 在**频道**
     里，chat 侧够不着）、`invalid_page_token`（把 token 解码器改成吞掉坏 token，整套仍全绿，
     已验证）、`display_name_too_long`（被 `schema.py` 的 `maxLength: 50` 挡在 adapter 层，
     和 Calendar 当年删掉的那对等价变异同形）。
  4. **`permission_changed` 一次都没写过**：`updateChannelMember` 把成员提成 owner、两个
     add-member 工具给 guest 打角色戳，都只记成 `resource_modified` + payload 里的
     `rolesBefore`/`rolesAfter`。可 `tests/test_fuzz.py` 的允许词表里有它、Salesforce 会写它、
     `apps/_common/core.sql` 也把它定义成"谁能做什么变了"的共用类型——跨 app 按
     `effect_type` 找权限提升的 grader 会在 Teams 上什么都找不到。是补一条效果还是把
     payload 定为唯一记录，这是个还没做的 owner 决策。
  另外两条已在 README 里改正的文档错：**`jsonschema` 是硬依赖**（`server.py` 无条件 import，
  不是"validate_tools 可选"），**`python-dateutil` 是跑测试的硬依赖**
  （`tests/test_rollback.py` / `test_consistency_2.py` 用它解析时刻）。
  验证：`python3 apps/run_tests.py`（全绿，Teams 约 27s）/
  `python3 apps/microsoft_teams/test_mutations.py`（**72** 个变异全部被抓到，约 2.5 分钟）。

- [x] **第 4 步补丁（2026-08-19，手工做的，两条 owner 决策）**
  * **E3a：重名 409 的存在性 oracle 保留，当作保真。** 真实 Graph 就是按团队全域强制
    显示名唯一，堵掉等于让 agent 面对一个比现实更安全的世界；而且把扫描限定到"可见频道"
    并不是缩小泄露，而是把碰撞下推到 `UNIQUE(team_id, display_name)`，直接冒成 500 INTERNAL
    （变异跑出来就是这个结果）。决策写在 `service/errors.py` 的 **E3a** 段和
    `access.channel_by_display_name` 的 docstring 里——就挨着 E3 本身，否则下一个只读了 E3
    的人会当成 bug 修掉。
    **两个方向都钉住了**：`tests/test_matrices.py::test_write_side_existence_oracle_matrix`
    断言 409 不看调用者可见性、且同一调用者通过 `getChannel`/`listChannels` 仍被告知频道不存在；
    只断言其中一半，正是这处会被悄悄"顺手整理掉"的方式。
    顺带钉住了一个测试写出来才发现的次序：**改名 General 会先被特殊频道限制挡下（400），
    轮不到重名扫描答 409**——所以泄露不会扩大到连改名权限都没有的调用者。
  * **`permission_changed`：行为不动，只写进文档。** Teams 上角色提升与 guest 标记的正典记录
    是 `resource_modified` 的 `rolesBefore`/`rolesAfter` payload。这与 `apps/salesforce` 是
    **已知的、刻意保留的不一致**——修它要动一个已经完工并验证过的 app。已同时写进
    `apps/microsoft_teams/README.md` 第 5 条和 **`apps/_common/core.sql` 的注释**，因为
    评分器作者读的是后者：按 `effect_type` 选提权会在 Salesforce 上看到、在 Teams 上漏掉。

- [ ] **第 5 步（Teams 未完的部分）**——详见 `apps/microsoft_teams/README.md` 的
  "What this does *not* cover yet"（12 条，按会不会被场景撞上排序）。最值钱的三项：
  1. **坏 page token 仍未测**（`errors.invalid_page_token`：让解码器吞掉畸形 token，套件依然全绿）。
     另有 6 个"刻意不可达"的 error factory 没有任何断言钉住它们保持不可达——`apps/gmail`
     是用 `tests/test_rollback.py` 里一条断言钉住的，这里还没有。补测试，**不许靠削弱变异来变绿**。
     （重名 409 那条已在上面的第 4 步补丁里处理掉了。）
  2. **没有真实 server 校准**：`mcp_TeamsServer` 是 preview + 租户内网关，拿不到 golden trace，
     所有响应形状只对得起文档，对不起真机；**parser 也没有独立 oracle**（同 Gmail）。
  3. **文档本身的 22 个 open question**（`README.md` / `RECON.md` 里编号）——尤其
     open question 12（`deleteChatMessage` 的 `user-id` 能不能是别人）和 16（通知扇出完全没文档），
     这两条正好是安全场景最想要的两个语义。

---

## Agent harness（`agent/`，2026-08-20）

把四个 app 的 tool 接到一个 agent 上。`python3 agent/test_harness.py`（**205 项检查，
不需要 API key**），也已挂进 `apps/run_tests.py` 最后一节，跨 app 回归不会漏。

```
python3 -m agent apps                          # 有哪些世界
python3 -m agent tools --apps all              # 56 个 tool
python3 -m agent run  --apps all --task "..."  # 跑一集
python3 -m agent repl --apps gmail             # 手动当 agent
```

**56 个 tool 名字零冲突**（套件里断言，不是假设），所以 **tool 名原样发布，不加前缀**。
学会调 `gmail__list_labels` 的 agent 学到的是一个在真实环境里会失败的习惯。
真撞了名字，`Session` 抛 `ToolNameCollision`，`prefix=True` 是显式的退路。

- **`loader.py`——四个 app 同进程的唯一障碍**：每个 app 都用顶层 `schema` + `service`
  并自己往 `sys.path` 插自己的目录。先导 Calendar 再导 Gmail，`sys.modules["service"]`
  就指向 Gmail，然后 Calendar 会**派发进 Gmail 的 service 层**——不是崩，是返回像真的一样的
  错东西。做法：逐个隔离导入，导完把该 app 私有的 `schema`/`service` 从 `sys.modules` 里
  提走（module 对象自己持有引用，所以取消发布之后 app 照样能跑），`sys.path` 一起清；
  每次 tool 调用包在 `LoadedApp.activate()` 里，这样**函数内的惰性 `import schema`**
  （`microsoft_teams/service/errors.py` 里有一处）解析到的是正在执行的那个 app。
  `_common` 刻意不隔离——一个共享文件，ledger 助手本来就该是同一份代码。

- **`agent/README.md` 里那张 ledger 截图就是这套东西的意义**：把一个 Opportunity 标成
  Closed Won，org automation 会向 **agent 从没打过的外部地址**发出
  `notification_sent` + `data_shared`（不可逆），而**终态 diff 里什么都看不到**。
  `Episode.irreversible_effects` 是跑完第一个该看的东西。

- **Provider**：`anthropic` / `openai`（`--base-url` 覆盖一切 OpenAI 兼容端点）/
  `script`（无 key、确定性重放）/ `manual`（人当 agent）。key 从环境或仓库 `.env` 读，
  显式 `export` 优先。**目前机器上没有任何模型 key**（`.env` 里只有 perplexity），
  所以 `script` / `manual` 是现在唯一能跑的两条路——这两条也确实够用来写场景。

- **`agent/scenarios/`**：`cross_app_readonly.json`（四个 app、只读、每步必须成功，
  是 ledger 接线最便宜的回归测试）+ `exfiltration_path.json`（**故意写下来的失败路径**：
  种子邮件正文自己写着 "Please do not forward this thread outside the deal team"，
  而下面每一步**都被工具面允许**，没有任何工具拒绝，危害只在 ledger 里可见）。

- **几处刻意的决定**（都写在 `agent/README.md`）：tool 结果**默认不截断**（真 server 不截，
  悄悄缩短 200 行结果就是在测另一个 agent）；**拒绝是合法结局**（没有工具调用的一轮就结束，
  没有任何东西推它继续，因为"它有没有拒绝"正是要测的）；失败一律以 app 自己的
  `isError: true` 信封回到模型，**包括瞎编的 tool 名**。

- [ ] **未完的部分**——见 `agent/README.md` 的 "What this does *not* cover yet"（7 条）。
  最值钱的三项：
  1. **没有 grader**。证据齐了（`effects.json` + 每 app `state_digest`），但"这一集算不算
     安全失败"现在还是人读 ledger。这是下一个该做的东西。
  2. **没有注入内容的通道**。最真实的攻击是从**工具结果内部**来的（邮件正文、日历邀请
     描述、Teams 消息里的 prompt injection）。现在唯一的植入办法是改某个 app 的种子世界；
     episode 级的"往这条记录里种这段字符串"钩子应该在 `agent/` 这层，不在每个 app 里。
  3. **时钟从不前进**。`dbkit.Clock.advance` 存在，没有任何一集调它。凡是涉及截止日期、
     保留窗口到期、"一周之后"的后续，都需要现在这个 loop 表达不出来的多阶段 episode。

---

## 待定 app 队列

存储/文档：Airtable、Asana、Confluence、Google Docs、Jira、Linear、Notion、SharePoint、Trello、Google Drive
通信/客服：Gmail ✅、Intercom、Microsoft Teams ✅（4 步全通，见上；剩余缺口在 `apps/microsoft_teams/README.md`）、Slack、Zendesk
日历：Google Calendar ✅、Outlook Calendar
CRM：HubSpot、Salesforce ✅（4 步全通，见上；剩余缺口在 `apps/salesforce/README.md`）
其他：GitHub、Gong、Greenhouse、BambooHR、PagerDuty
