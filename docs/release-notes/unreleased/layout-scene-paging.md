---
level: fix
area: agents
---
## [en] Agents can read every vector object on a layout

When a layout held more than 150 text labels, arrows, shapes and paths, a connected agent could only read the first 150, and had no straightforward way to reach or edit the rest. The agent is now told how many objects remain and can read them page by page. If the layout changes between pages, the agent is asked to start again from the first page.

## [zh] Agent 可以读到排版中的全部矢量对象

当一份排版中的文字、箭头、形状与路径超过 150 个时，接入的 Agent 此前只能读到前 150 个，难以读取和修改其余对象。现在，Agent 会获知尚有多少对象未读取，并可逐页读取全部内容。如果翻页期间排版发生改动，Agent 会收到提示并从第一页重新读取。
