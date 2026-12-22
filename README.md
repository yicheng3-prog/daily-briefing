# 投资每日简报 · 350+ 自选股 K 线柱状图与评分诊断系统

- **公网交互式看图与评分诊断网址（手机/电脑均可直接打开）**：
  [https://yicheng3-prog.github.io/daily-briefing/chart_report.html](https://yicheng3-prog.github.io/daily-briefing/chart_report.html)
- **评分规则与看图买卖逻辑说明书**：
  [https://yicheng3-prog.github.io/daily-briefing/chart_report.html#rules](https://yicheng3-prog.github.io/daily-briefing/chart_report.html#rules)

## 每日全自动云端流水线（GitHub Actions）
- 每天 **北京时间 08:25**（`00:25 UTC`）自动在云端运行（无需本机 Mac 开机）：
  1. 刷新 `watchlist.csv` 中全部 350+ 标的（美股/港股/A股/日股/韩股）最新量价与价值+看图三维评分；
  2. 自动更新并发布 GitHub Pages 公网交互式 K 线与成交量柱状图网页；
  3. 自动抓取全球指数、10 位 Substack 官方 RSS、10 只主动美股 ETF、9 位 YouTube 博主官方频道更新，并汇总发送 HTML 简报邮件（发信凭据全部加密保存在 GitHub Actions Secrets 中）。
