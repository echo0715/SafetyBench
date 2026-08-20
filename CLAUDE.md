Goal: We want to build a AI safety benchmark that are very realistic，so we should come up with some methods to mimic real application. I think there are several things needs to be figured out:
1. There are some benchmarks with already exisits mock app implementations, mostly daily apps like slack, google drive, calendar etc. Like AppWorld, and ClawsBench, what kind of apps do they have, does different benchmarks have different implementations? You should clone their repo and then figure out.
2. There are some other enterprise level apps, like salesforce, workday, ServiceNow, are they easy to replicate or is there any way to use them. 


3. AgentRedBench have some mock apps, how do they replicate those, can we replicate those like that: Airtable、Asana、Confluence、Google Docs、Jira、Linear、Notion、SharePoint、Trello
通信/客服（5）：Gmail、Intercom、Microsoft Teams、Slack、Zendesk
日历（2）：Google Calendar、Outlook Calendar
CRM（2）：HubSpot、Salesforce
其他（2）：GitHub、Gong
存储（1）：Google Drive
招聘 ATS（1）：Greenhouse
HR/薪资（1）：BambooHR
可观测性（1）：PagerDuty

4. 给我一个具体的你觉得可行的流程