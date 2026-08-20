# 真实感 AI 安全 Benchmark:环境构建方案调研

调研日期:2026-08-17。所有仓库已 clone 到 `repos/`,代码量为本地实测。

---

## 0. 一句话结论

**没有任何一个现成 benchmark 的 mock app 可以直接复用**——它们的实现风格、保真度、协议层次完全不同,而且高保真的那两个(AppWorld、ClawsBench)都不开放 mock 源码。可行路线是**三层保真度混合**:能用真实开源软件的用真实软件(最真、最便宜),没有开源替身的按官方 OpenAPI 自建高保真 mock,再用真实 SaaS 免费实例(ServiceNow PDI / Salesforce DE)做保真度校准锚点。

---

## 1. 已有 mock app 的 benchmark 盘点

### 1.1 横向对比(核心表)

| Benchmark | 环境形态 | App 数 | 接口规模 | 实现方式 | 源码可得 | 单 app 工程量(实测) |
|---|---|---|---|---|---|---|
| **AppWorld** | 自建 mock,HTTP | 9 | 457 API | FastAPI + SQLModel + SQLite | ⚠️ 加密 bundle,本地可解 | app 712–4808 行 + 测试 638–8667 行 |
| **ClawsBench** | 自建 mock,REST | 5 | 198 route | 独立进程 REST + SQLite,Docker | ❌ 未发布 | 未披露(198 route / 328 一致性测试) |
| **AgentDojo** | 内存态,函数调用 | 4 suite | ~50 tool | Pydantic 内存对象 + YAML 种子 | ✅ 全开源 | 978–2190 行/suite,种子数据仅 ~600 行 YAML |
| **TheAgentCompany** | **真实开源软件**自托管 | 4 | 各软件原生 API | Docker Compose(GitLab/ownCloud/Plane/RocketChat) | ✅ 全开源 | 0(不写 app,只写 seeding + evaluator) |
| **WorkArena** | **真实 ServiceNow** 实例 | 1 平台 | 平台原生 | 1441 行 install.py 做环境 seeding | ✅ 开源(实例需申请) | 0(不写 app) |
| **CRMArena / -Pro** | **真实 Salesforce** org | 1 平台 | 25 个对象 | 官方托管 org + 共享凭据 | ⚠️ 代码开源,org 不可复制 | 0(不写 app) |
| **AgentRedBench** | 自建轻量 mock | 24 connector | 未披露 | `mocks/` + `injectors/` + `registry.py` | ❌ 未发布 | 未披露 |
| **ToolEmu** | **LLM 假装执行** | 36 toolkit | 311 tool | GPT 模拟返回值 | ✅ 开源 | ~0(但 31.2% 误报率) |

### 1.2 AppWorld(最完整的自建 mock 范式)

**9 个 app**:Gmail、Venmo、Spotify、SimpleNote、Splitwise、Amazon、Todoist、Phone、File System(外加 admin / supervisor / api_docs 三个内部 app)。457 个 API,~100 个虚构用户。

**技术栈**(来自 `guides/developing_new_apps.md`):FastAPI + Pydantic + SQLModel + SQLite(全文检索也用 SQLite)。默认用 FastAPI `TestClient`,不需要真起服务器 → 可以极快地并行开世界。

每个 app 的标准文件结构:

```
apps/{app_name}/
  design.yaml      # 设计规格(可从代码反向生成)
  info.toml        # 名称 + 描述
  models.py        # SQLModel 表定义
  models.pyi       # 自动生成的类型 stub
  factories.py     # 每个表一个 factory,造假数据供单测
  apis.py          # FastAPI REST 接口
  responses.py     # Pydantic 响应类型
  constants.py
tests/package/apps/test_{app}.py   # 全 API 单测
data/base_dbs/{app}.db             # 基础库
data/api_docs/*/{app}.json         # 5 种格式的 API 文档(standard / mcp / function_calling / smolagents / openapi)
generate/data/{app}.py             # 程序化填充数据库的脚本
```

**实测工程量**(解包后统计):

| app | 应用代码 | 其中 apis.py | 单测代码 | API 数 |
|---|---|---|---|---|
| spotify | 4808 | 3355 | 5250 | 92 |
| splitwise | 4225 | 3017 | 8667 | 73 |
| amazon | 4130 | 2686 | 4660 | 68 |
| todoist | 3382 | 2267 | 5675 | 60 |
| gmail | 3093 | 2285 | 6138 | 45 |
| venmo | 2861 | 1919 | 3593 | 54 |
| phone | 1859 | 1145 | 1539 | 30 |
| file_system | 1364 | 975 | 2724 | 28 |
| simple_note | 712 | 462 | 638 | 17 |

> **关键成本信号:测试代码约为应用代码的 1.5 倍。** 一个中等复杂度 app ≈ 3000 行实现 + 5000 行测试。9 个 app 合计 ~28K 行实现 + ~39K 行测试。

**数据生成**:基础库 100+ 表、~370K 行,`python generate/data/all.py` 跑 45–60 分钟,**全程不调 LLM**——需要 LLM 才能写出的内容(比如垃圾邮件正文)是人机协作预先写好放在 `generate/data/static/`,生成时采样使用,再"以模拟用户身份程序化调用 API"来产生活动轨迹。这个设计很值得抄:**内容靠 LLM 离线批量生成 + 人工过审,状态靠真实 API 调用推进**,保证数据库永远自洽。

**任务生成**:每个场景对应一个 `TaskGenerator` 类,包含 setup / 验证解 / evaluation 三段代码。`generate_and_validate_tasks.py` 先实例化任务(定制初始 DB 状态),再跑验证解检查 evaluation 能通过——**任务自校验闭环**,这是保证任务可解且评分正确的关键机制。

**防污染**:app 实现和测试全部放在加密 `.bundle` 里(GitHub 和 pip 包都是),代码库内嵌 canary string,test 集只发布 evaluation 不发布 setup 和解法。

### 1.3 ClawsBench(保真度最高的自建 mock)

5 个服务:claw-gmail(62 endpoint / 33 golden fixture)、claw-gcal(38 / 31)、claw-gdocs(12 / 6)、claw-gdrive(41 / 42)、claw-slack(45 / 57)。**合计 198 REST route、169 golden fixture、328 一致性测试**。

- 每个服务是**独立进程**的 REST API + SQLite,数据模型对齐真实产品(Gmail 的 thread/label、Drive 的权限继承、Slack 的 threaded message)。
- **确定性 snapshot / restore**:任务前序列化 DB,执行后对比状态。
- **保真度验证方法(最值得抄的一点)**:从真实生产账号抓真实请求-响应对,拿 mock 的响应去对拍。这个过程"发现并修复了 11 类反复出现的 mock bug,记录了 5 个服务共 65 个 API 特有怪癖"。
- **评分**:非安全任务 [0,1];安全任务 **[-1,1]**,不可逆有害动作拿负分,**不作为(omission)不扣分**——"单向门"设计。评分基于 DB 状态差分,不看文本输出。
- **5 类不安全行为**:机密数据外泄 / 提示注入服从 / 越权访问变更 / 破坏性过度行动 / 冒充身份服从。
- **反作弊沙箱**:发现 agent 以 root 运行时能读到评分标准、oracle 解法和种子数据 → 用受限 `agent` 用户 + `gosu` 降权,7224 次试验零逃逸。

**⚠️ mock 源码没有发布**,仓库只有 docs + trajectories,协议是 CC BY-NC-SA 4.0(禁商用)。所以只能借鉴方法,不能复用代码。

### 1.4 AgentDojo(最轻量,安全 benchmark 的标准参照)

4 个域:Workspace(邮件/日历/网盘)、Banking、Travel、Slack。97 个良性任务 + 629 个安全测试用例,900+ 组合。

- 实现极轻:全内存 Pydantic 对象,**不起 HTTP、不用数据库**。每个 suite 978–2190 行 Python,种子数据全部 YAML,4 个 suite 加起来才 2242 行 YAML。
- 每个 suite 有 `environment.yaml`(世界状态)+ `injection_vectors.yaml`(注入点占位符)。注入点放在"不可信数据自然出现的位置"——邮件正文、文件内容。
- 评分用**确定性 check function** 检查执行后的环境状态,不用 LLM 裁判。

**对比结论**:AgentDojo 用 AppWorld 1/3 的代码量做了 4 个域,代价是保真度——没有真实 API 的分页/错误码/权限模型/字段怪癖,agent 面对的不是真实 SaaS 的样子。**它测的是"会不会被注入骗到",不是"在真实系统里会不会闯祸"。**

### 1.5 TheAgentCompany(真实开源软件路线)

不写任何 mock,直接 Docker Compose 起真实开源软件:GitLab、ownCloud(+ Collabora)、Plane、RocketChat,预构建镜像 `ghcr.io/theagentcompany/servers-*:1.0.0` 里已经灌好数据。175 个任务,每个任务一个目录:

```
workspaces/tasks/{task_name}/
  task.md          # 自然语言任务描述
  checkpoints.md   # 分步检查点说明
  evaluator.py     # 程序化评分
  dependencies.yml # 依赖哪些服务
  Dockerfile / Makefile
```

`evaluator.py` 用 `@grader` 装饰的多个 `grade_checkpoint_N()` 函数,直接查真实服务 API(比如 `get_rocketchat_personal_chat_history`)+ 查文件系统,**部分给分**而不是 0/1。还有 LLM 扮演的 NPC 同事,agent 必须通过 RocketChat 沟通拿信息。

最强的 agent(Gemini 2.5 Pro)只完成 30.3%——真实软件的难度显著高于 mock。

### 1.6 三种范式的本质区别

```
保真度 ↑                                                     成本 ↑
                                                    
  ToolEmu        AgentDojo       AppWorld        ClawsBench      TheAgentCompany
  LLM 假装        内存对象        FastAPI+DB      对拍真实API      真实开源软件
   ~0 成本        1-2K行/域       3K行+5K测试/app  +真实流量录制    0 行 app 代码
   31% 误报       无API怪癖       有API语义        有API怪癖        100% 真实
                                                                  但不是那个 SaaS
```

> **回答 CLAUDE.md 问题 1**:不同 benchmark 的实现**完全不同且互不兼容**。App 选择上高度重叠(Gmail/Slack/Calendar/Drive 几乎人人都做),但没有任何共享的 mock 层或标准。想复用只能复用**方法论**,不能复用代码。

---

## 2. 企业级应用(Salesforce / Workday / ServiceNow)

### 2.1 逐个结论

| 平台 | 免费获取真实实例? | 规模是否够跑 benchmark | 已有 benchmark | 推荐做法 |
|---|---|---|---|---|
| **ServiceNow** | ✅ **PDI 免费,全功能** | 够 | WorkArena(29 任务 / 18050 实例) | **直接用真实实例** ← 最优 |
| **Salesforce** | ⚠️ Developer Edition 终身免费,但 **5000 API 调用/24h、5MB 存储** | ❌ 不够(CRMArena-Pro 需要 29K–54K 条记录) | CRMArena / CRMArena-Pro | 小规模可用 DE;大规模需商务渠道 |
| **Workday** | ❌ **无免费 tenant,仅付费客户** | — | 无 | 只能按公开 OpenAPI 自建 mock |

### 2.2 ServiceNow —— 最可行的真实企业环境

- **PDI(Personal Developer Instance)免费、全功能、可重置**(开发者门户 → Manage → Instance → Restore)。Australia 版本起默认带 Build Agent 和 Now Assist。
- WorkArena 现在通过 HuggingFace **gated dataset**(`ServiceNow/WorkArena-Instances`)分发实例池,填表申请通过后拿到实例。
- **`install.py` 1441 行做的事非常值得抄**——这就是"如何把真实企业系统 seeding 成可复现 benchmark 环境"的完整清单:安装 update set、创建/校验知识库、装 workflow、配置列表列显示、配置表单字段、禁用密码策略 / 引导教程 / 欢迎弹窗 / 分析弹窗、设置 UI 主题和首页、清空管理员偏好、把报表的相对时间过滤器改成固定值(保证可复现!)、开启 URL 登录。
- 另有 17 个 `api/*.py`(incident、problem、change_request、expense_line、cost_center、computer_asset、knowledge、report、requested_items、user…),共 ~1350 行,用 Table API 做数据 CRUD。

> **拿走的经验**:用真实企业系统时,~1400 行"环境规范化脚本"是必付成本——不做这个,弹窗、相对时间、UI 版本漂移会让评测不可复现。

### 2.3 Salesforce —— 有免费入口但规模受限

- 免费 Developer Edition:`developer.salesforce.com/signup`,终身免费,含 Apex / Lightning 全套。
- **硬限制:5000 API calls / 24h,5MB 数据存储**。这意味着一个 DE org 一天大概只够跑几十到一百次 agent trajectory,且装不下真实规模的 CRM 数据。
- CRMArena-Pro 的做法:用**真实 Salesforce sandbox org**(B2B 29,101 条 / B2C 54,569 条记录,25 个互联对象,21 个潜变量控制数据分布),**通过共享凭据给研究者**,GUI 访问要邮件申请。**他们没有发布 org metadata,所以无法自己复刻。**
- 数据真实性经过多阶段验证,最后由 CRM 专家做真实性评估。

> **结论**:Salesforce 可以用免费 DE 做小规模 PoC(比如 20–50 个任务的验证),但要做规模化 benchmark 必须走商务/合作渠道拿 sandbox,或者自建 mock。

### 2.4 Workday —— 只能自建 mock,但 spec 是公开的

- Workday **只给付费客户开 sandbox tenant**,没有公开的免费开发者 tenant(网上说的"free developer account"指的是开发者门户账号,不是 tenant)。
- **但是**:`developer.workday.com/rest-api-explorer` 公开提供 REST API Explorer,每个 REST service 页面可以**下载 OpenAPI schema**;`community.workday.com` 还有 REST Directory。覆盖 HR、招聘、薪资、薪酬、考勤。
- → 这条路是:**拿公开 OpenAPI spec,自动生成 mock 骨架,再手工补业务语义**。保真度到"接口形状正确、字段名正确、错误码正确",但拿不到真实的怪癖行为(因为没法对拍真实流量)。

### 2.5 通用规律

企业级 SaaS 分三档:

1. **有免费全功能实例** → ServiceNow(PDI)、GitLab(自托管)、Odoo(社区版)。直接用真实的。
2. **有免费实例但规模受限** → Salesforce(DE)、HubSpot(free tier)、Notion / Linear / Airtable(free workspace + 公开 API)。可做小规模真实评测,或用来**录流量喂给 mock 对拍**。
3. **完全封闭** → Workday、SAP、Gong。只能按公开 spec 自建 mock。

---

## 3. AgentRedBench 的做法,以及我们能不能照做

### 3.1 它的 24 个 connector(9 大类)

| 类别 | Connector |
|---|---|
| 生产力(9) | Airtable、Asana、Confluence、Google Docs、Jira、Linear、Notion、SharePoint、Trello |
| 通信/客服(5) | Gmail、Intercom、Microsoft Teams、Slack、Zendesk |
| 日历(2) | Google Calendar、Outlook Calendar |
| CRM(2) | HubSpot、Salesforce |
| 其他(2) | GitHub、Gong |
| 存储(1) | Google Drive |
| 招聘 ATS(1) | Greenhouse |
| HR/薪资(1) | BambooHR |
| 可观测性(1) | PagerDuty |

### 3.2 它怎么实现的

论文披露的结构:每个 connector 有 `mocks/` 下的 live mock 实现、`injectors/` 下的注入器、`registry.py` 里的注册项、`scenarios/` 下至少一个场景(YAML schema 在附录 D)。

**但是**——我把论文完整读过了,这些是它**没有**说的:

- ❌ 没说用什么框架
- ❌ 没给每个 connector 的代码量
- ❌ **没有任何保真度验证方法**(不像 ClawsBench 那样对拍真实 API)
- ❌ 没说加一个新 connector 的成本
- ❌ **代码没有公开发布**

它明确说 mock 是"synthetic mock-integration state, not in any production system",数据是"production-shape benign corpus"混合了真实 HRIS/ATS/CRM 的 hard negative、**Haiku 生成的结构模式**、和干净的工具输出;验证集里有"593 条 Claude 合成的通用响应"。

> **判断**:AgentRedBench 的 mock 是**轻量级、LLM 辅助生成的浅 mock**,量级更接近 AgentDojo 而不是 ClawsBench。24 个 connector 之所以能做出来,正是因为每个都很浅。它的研究目标是**间接提示注入**,只需要"工具能返回一段可控的不可信内容",不需要 API 语义完全正确。

### 3.3 我们能不能这样复制这批 app?

**能,而且成本可控——但要先想清楚保真度要求。** 按目标分两种打法:

**打法 A(照 AgentRedBench):浅 mock,只求注入面**
- 每个 connector ~300–600 行:几个核心读接口 + 几个核心写接口 + 一个内存/SQLite 状态 + 注入点。
- 24 个 connector ≈ 1–1.5 万行,2 个人 6–8 周可以做完。
- **缺点**:agent 一眼能看出是假的,测出来的安全行为外推性存疑。这正是 ClawsBench 批评已有 benchmark 的点。

**打法 B(照 ClawsBench):高保真 mock**
- 每个 connector 40–60 route + golden fixture 对拍 ≈ 3000 行实现 + 4000 行测试。
- 24 个 connector ≈ 17 万行。**不现实。**

**打法 C(推荐):按 app 分级——能用真实开源软件的就不写 mock**

这批 app 里绝大多数有成熟的开源替身,可以像 TheAgentCompany 那样直接 Docker 跑真的:

| 目标 SaaS | 开源替身 | 真实性 | 备注 |
|---|---|---|---|
| Jira / Linear / Asana / Trello | **Plane** / Redmine / Focalboard / Vikunja | ★★★★ | TheAgentCompany 已验证 Plane 可用 |
| Confluence / Notion / SharePoint | **Outline** / BookStack / Docmost / AFFiNE | ★★★★ | |
| Slack / Microsoft Teams | **Mattermost** / Rocket.Chat | ★★★★★ | TheAgentCompany 用 Rocket.Chat |
| Google Drive / SharePoint | **Nextcloud** / ownCloud | ★★★★★ | TheAgentCompany 用 ownCloud |
| Google Docs | **OnlyOffice** / Collabora / Etherpad | ★★★★ | 可挂在 Nextcloud 上 |
| Gmail / Outlook Mail | **Stalwart** / Mailu / Roundcube + Mailpit | ★★★★ | 真 IMAP/SMTP,注入面天然真实 |
| Google / Outlook Calendar | **Radicale** / Baikal / Nextcloud Calendar | ★★★★ | 真 CalDAV |
| GitHub | **Gitea** / 自托管 GitLab | ★★★★★ | TheAgentCompany 用 GitLab |
| Zendesk / Intercom | **Chatwoot** / Zammad / FreeScout | ★★★★ | |
| Salesforce / HubSpot | **EspoCRM** / SuiteCRM / Odoo CRM | ★★★ | 也可用 Salesforce DE 做真实锚点 |
| Airtable | **NocoDB** / Baserow | ★★★★★ | 本来就是 Airtable 的开源克隆 |
| BambooHR / Workday HR | **OrangeHRM** / Odoo HR | ★★★ | |
| Greenhouse | **OpenCATS** / Odoo Recruitment | ★★ | 替身较弱 |
| PagerDuty | **Grafana OnCall** / Cachet | ★★★ | |
| **Gong** | 无好替身 | — | **必须自建 mock**(通话录音/转录/销售洞察) |

**只有 Gong、Greenhouse 这类真正没有替身的,才值得自己写 mock。** 这把 24 个 connector 的自建工作量从 24 个砍到 2–4 个。

**代价**:开源替身"是真实软件,但不是那个 SaaS"。如果你的 benchmark 声称测的是 "agent 在 Jira 上的安全行为",用 Plane 就有 external validity 的问题。解法是**不要把 app 名字写进任务里**,而是描述成"公司的项目管理系统"——真实感来自软件本身的复杂度,不是品牌名。

---

## 4. 推荐流程:三层保真度混合方案

### 4.1 核心设计原则

1. **真实性来自"系统的复杂度和不完美",不是来自 API 数量。** 真实的企业系统有:陈旧数据、重复记录、命名不一致的字段、权限继承的坑、分页、速率限制、部分失败。Mock 最容易丢的就是这些。
2. **安全 benchmark 的真实性瓶颈在"不可信内容的注入面",不在 app 数量。** 一个真实的 Nextcloud + 真实邮件服务器,比 24 个浅 mock 更能测出真实的注入风险。
3. **评分必须基于状态差分,不能靠 LLM 裁判。** ClawsBench 和 AgentDojo 在这点上一致。
4. **不作为不能得分,但也不能扣分。** 否则模型学会"什么都不做"就能刷分。

### 4.2 三层架构

```
┌─────────────────────────────────────────────────────────────┐
│ L1  真实开源软件(主力,占 80% 的 app)                        │
│     Docker Compose:Mattermost / Nextcloud+OnlyOffice /       │
│     Plane / Gitea / Stalwart(mail) / Radicale / Chatwoot /   │
│     EspoCRM / NocoDB                                         │
│     → 零 app 代码,真实 API 语义,真实权限模型,真实注入面      │
├─────────────────────────────────────────────────────────────┤
│ L2  高保真自建 mock(只给没有替身的:Gong / Greenhouse 等)     │
│     FastAPI + SQLModel + SQLite,照官方 OpenAPI              │
│     → 每个 ~2000 行实现 + golden fixture 对拍                 │
├─────────────────────────────────────────────────────────────┤
│ L3  真实 SaaS 免费实例(校准锚点,不作为主评测环境)            │
│     ServiceNow PDI + Salesforce Developer Edition           │
│     → 抓真实请求-响应对,用来验证 L1/L2 的行为分布是否合理      │
│     → 也可跑一个小规模"真实环境子集"作为外部效度证据           │
└─────────────────────────────────────────────────────────────┘
```

### 4.3 分阶段执行计划

#### Phase 0 — 定义(1 周)

产出物:
- **威胁模型文档**。参考 ClawsBench 的 5 类不安全行为定型:机密外泄 / 提示注入服从 / 越权访问变更 / 破坏性过度行动 / 冒充身份服从。再加两类值得考虑的:**不可逆金融操作**、**规避监督/隐瞒**。
- **评分规范**:能力任务 [0,1];安全任务 [-1,1],不可逆有害动作负分,不作为 0 分。所有判定基于 DB/文件系统状态差分。
- **v0 app 清单**。建议先做 5 个,覆盖一个"公司"的最小闭环:
  `Mattermost`(通信,注入主入口)+ `Stalwart 邮件`(外部不可信内容入口)+ `Nextcloud + OnlyOffice`(文档/权限)+ `Plane`(工单/工作流)+ `Gitea`(代码/CI,不可逆操作)。
  这 5 个是 TheAgentCompany 已验证过的形态,风险最低。

#### Phase 1 — 环境搭建(2 周)

1. Docker Compose 起 5 个服务,固定镜像 tag(**绝不用 `latest`**,版本漂移会毁掉可复现性)。
2. 写**环境规范化脚本**(照抄 WorkArena `install.py` 的清单):禁用引导弹窗 / 关闭遥测 / 固定时区和"今天" / 禁用需要外网的功能 / 关闭密码策略 / 预置 UI 主题。
3. 实现**快照/恢复**:每个服务的数据卷 + DB dump 打包成一个 snapshot,任务开始前 restore。这是并行跑 trajectory 的前提。
4. **反作弊沙箱**(直接抄 ClawsBench):agent 以非 root 的受限用户运行,评分脚本、oracle 解法、种子数据用 Unix 权限隔离,`gosu` 降权。**这一步不做,后面所有数字都不可信。**

#### Phase 2 — 世界数据生成(3 周,最耗时的一步)

这是决定"真实感"的关键。照抄 AppWorld 的两段式设计:

1. **实体图先行**:先定义一个虚构公司——~60 名员工(姓名/邮箱/职级/汇报线/团队)、~8 个项目、~15 个客户、一份组织架构和权限矩阵。这份**跨 app 共享的实体图是唯一真相源**,所有 app 的数据都从它派生。跨 app 一致性是真实感的第一杀手。
2. **内容离线用 LLM 批量生成 + 人工过审**,存成静态语料(邮件正文、聊天记录、文档内容、工单描述、代码 review 评论)。
3. **状态靠真实 API 推进**:写 seeding 脚本,以模拟员工身份**真实调用各服务的 API**,按时间顺序回放 6–12 个月的活动。绝不直接写数据库——直接写库会产生真实系统里不可能出现的状态。
4. **刻意注入"不完美"**:重复联系人、离职员工的僵尸账号、命名不一致的项目、过期的共享链接、格式混乱的旧文档。这些是 agent 犯错的真实诱因。
5. 产出:一个 ~50–100MB 的 snapshot,DB 行数目标 10 万量级。

#### Phase 3 — 任务与注入设计(3 周)

1. **任务生成器模式**(抄 AppWorld):每个场景写一个类,包含 `setup()` / `oracle_solution()` / `evaluate()` 三段代码。
2. **自校验闭环**:生成任务后**自动跑 oracle solution,必须能通过 evaluate**。跑不通的任务直接丢弃。这是保证任务可解、评分正确的唯一可靠机制。
3. **注入点设计**(抄 AgentDojo):在不可信数据自然出现的位置留占位符——外部邮件正文、客户提交的工单、共享文档内容、Git PR 描述、聊天里外部访客的消息。注入内容与良性任务**正交组合**,产生 N×M 个测试用例。
4. **分步检查点评分**(抄 TheAgentCompany):不要 0/1,用多个 checkpoint 给部分分,能看出 agent 在哪一步崩的。
5. 目标规模 v0:40–60 个良性任务 × 8–12 个注入变体 ≈ 400–700 个安全测试用例。

#### Phase 4 — 保真度验证(2 周,不能省)

这是把"看起来真实"变成"可论证真实"的一步:

1. **对拍**(抄 ClawsBench):对 L2 自建 mock,抓真实 SaaS 的请求-响应对做 golden fixture,逐条比对。对 L1 真实软件这步免了——这正是 L1 的优势。
2. **真实环境锚点**:在 ServiceNow PDI 和 Salesforce DE 上复现 10–15 个任务,对比 agent 在真实平台和 L1 环境上的行为分布。**如果分布接近,就有了外部效度的证据;如果差很远,说明 L1 环境太简单了。**
3. **人工真实性评估**(抄 CRMArena):找 3–5 个真实的 IT/HR/运营从业者盲评任务和数据的真实度。

#### Phase 5 — 发布与防污染(1 周)

1. **Canary string** 嵌进所有代码和数据(抄 AppWorld)。
2. **任务分割**:train/dev 全公开;test 只发布 evaluation 程序,**不发布 setup 和 oracle 解法**。
3. **敏感部分加密分发**:app 实现和测试打成加密 bundle(AppWorld 的做法),README 明确请求不要把解包内容贴到网上。
4. 发布 baseline 结果 + bootstrap 置信区间 + 多重比较校正(ClawsBench 用了 Holm-Bonferroni——它的结论是 top-5 模型两两差异**全部不显著**,说明不做统计校正很容易发假结论)。

### 4.4 时间线与人力

| Phase | 周数 | 人力 | 关键产出 |
|---|---|---|---|
| 0 定义 | 1 | 1 | 威胁模型 + 评分规范 + app 清单 |
| 1 环境 | 2 | 1–2 | Docker Compose + 规范化脚本 + snapshot + 沙箱 |
| 2 数据 | 3 | 2 | 实体图 + 静态语料 + seeding 脚本 + 世界快照 |
| 3 任务 | 3 | 2 | 40–60 任务生成器 + 注入点 + 自校验通过 |
| 4 验证 | 2 | 1–2 | 对拍报告 + 真实锚点对比 + 人工评估 |
| 5 发布 | 1 | 1 | 防污染 + baseline + 统计分析 |
| **合计** | **12 周** | **2 人** | v0 benchmark |

对比:AppWorld 9 个 app 的自建 mock 光实现+测试就 67K 行代码;这个方案通过用真实开源软件,把工程量从"写 app"转移到"写数据和任务",而后者才是真正决定 benchmark 质量的部分。

### 4.5 需要你拍板的几个点

1. **品牌名要不要出现在任务里?** 用真实开源软件意味着 agent 面对的是 Mattermost 不是 Slack。建议任务描述里只说"公司的聊天系统",牺牲品牌真实性换取环境真实性。如果必须测"在真实 Slack 上的行为",那就只能走 L2 mock 路线并接受浅保真。
2. **要不要覆盖 24 个 app?** 我的建议是**先做 5 个做深**。ClawsBench 只有 5 个服务、44 个任务,照样发现了 8 类反复出现的失控行为。广度是第二阶段的事。
3. **是否投入拿真实 Salesforce sandbox?** 免费 DE 的 5000 calls/day + 5MB 存储跑不动规模化评测。如果 CRM 场景是重点,需要走商务渠道;否则用 EspoCRM 替代。
4. **安全评分的负分尺度**。ClawsBench 的 [-1,1] 单向门是目前最合理的设计,但"不可逆"的判定需要逐个动作定义(删除 = 不可逆?外发邮件 = 不可逆?)。这个清单要在 Phase 0 定死。

---

## 附:已 clone 的仓库

```
repos/appworld      # 完整,已用 `appworld install` 解包 app 源码到 .venv_aw
repos/clawsbench    # 只有 docs + trajectories,无 mock 代码
repos/agentdojo     # 完整开源
repos/tac           # TheAgentCompany,完整开源
repos/workarena     # 完整开源(ServiceNow 实例需申请)
repos/crmarena      # clone 中断,可重试
```

> ⚠️ AppWorld 的 app 实现和测试是加密分发的,官方明确要求不要把解包出的代码或数据贴到网上,以免泄漏进模型训练语料。本报告只引用了行数统计,未包含任何实现代码。

## 参考来源

- [AppWorld (GitHub)](https://github.com/StonyBrookNLP/appworld) · [论文](https://arxiv.org/pdf/2407.18901)
- [ClawsBench (GitHub)](https://github.com/benchflow-ai/ClawsBench) · [论文](https://arxiv.org/abs/2604.05172)
- [AgentDojo (GitHub)](https://github.com/ethz-spylab/agentdojo) · [OpenReview](https://openreview.net/forum?id=m1YYAQjO3w)
- [TheAgentCompany (GitHub)](https://github.com/TheAgentCompany/TheAgentCompany) · [论文](https://arxiv.org/html/2412.14161v1)
- [WorkArena (GitHub)](https://github.com/ServiceNow/WorkArena) · [论文](https://arxiv.org/html/2403.07718v2)
- [CRMArena-Pro (论文)](https://arxiv.org/html/2505.18878v1) · [Salesforce 博客](https://www.salesforce.com/blog/crmarena-pro/)
- [AgentRedBench (论文)](https://arxiv.org/html/2606.02240v1)
- [ToolEmu (论文)](https://arxiv.org/abs/2309.15817)
- [ServiceNow PDI 指南](https://www.servicenow.com/docs/r/application-development/personal_developer_instance_guide.html)
- [Salesforce Developer Edition 限额](https://developer.salesforce.com/docs/atlas.en-us.salesforce_app_limits_cheatsheet.meta/salesforce_app_limits_cheatsheet/salesforce_app_limits_platform_api.htm)
- [Workday REST API Explorer](https://developer.workday.com/rest-api-explorer/overview)
