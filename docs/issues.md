# issues

I1. webui,"live" tab page-
  a. the `agent_message_chunk` entry type collapses and truncates when it reaches a set number of lines (7?) and then shows a `xN` line-count indicator, where `N` is the numbver of total lines in the message.
      Result: you cant read truncated lines.
      Requirements:
        - add a row entry expand/colapse triangle toggle button like the `json` entry type roes have AND,
        - a checkbox, text = "expand agenbt_message_chunks", checked = DONT truncate entries' lines who exceed limit, default = false

```log
1795184697-673d3c41-134 6:25:41 AM      agent_message_chunk     2c37cf18           ×6 I'm the orchestration agent for this `gh-issue-tracking:epic-implemented` dispatch on Epic #17. Per the canonical state map, this       run                                                                  must: review the epic's merged PRs, post a progress report on the Plan issue, close the epic, and advance the next unit. Let me orient first from live state.
1795184697-673d3c41-135 6:25:41 AM      agent_tool_call 2c37cf18         json
```

  b. need "top ^" button to take you back to top of page on the bottom of the page

I2. `home/nam20485/src/github/nam20485/swarm-orchestration-service/site/web/index.html`- "site" created by Qoder (it has a sites feature too)
  a. doesn't work when you open it, empty shell (maybe traces/log jsonl format has changed since it was created?) make it work. This was when i opened the `index.html` file in chrome (maybe it needs to be served by web-server instead?)
  b. if possible, add/port into zcode's "sites" feature
