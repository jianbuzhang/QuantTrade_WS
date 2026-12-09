# ADR-0004：策略冻结 v1.0 与参数分组

- 状态：已接受
- 日期：2026-12-09
- 决策者：策略 / 风控 / 工程

## 背景

S1/S2/S3 已具备可回测的策略接口与信号规范，但如果没有冻结记录，参数、数据版本和代码 commit 会漂移，回测结果无法复现。同时黄金与外汇的点差、波动和交易时段差异明显，禁止一套参数通吃。

## 决策

1. 策略冻结版本为 **v1.0**，冻结内容：
   - 策略 ID、代码文件 SHA-256、app version、git commit；
   - 参数与参数 schema；
   - 数据 manifest 版本；
   - 代表性回测 run_id 与评分卡；
   - 检查清单（回测、压力、Monte Carlo、评分卡）。
2. 参数分组：
   - `gold` = XAUUSD；
   - `fx` = EURUSD / GBPUSD / AUDUSD；
   - 组内独立标定后取共识参数，并记录理由。
3. 未通过评分卡 / 成本压力 / Monte Carlo 的策略不得进入模拟盘冻结。
4. 冻结后修改参数必须新建版本（v1.1 或 v2），不得覆盖 v1.0。

## 后果

- 正向：回测可复现、参数来源可追溯、黄金/外汇分开验证；
- 负向：需要维护冻结清单与历史版本；
- 约束：模拟盘/实盘 runner 必须读取冻结参数，不得使用临时调参。

## 复现

```powershell
# 冻结策略
curl -X POST "http://127.0.0.1:8000/api/v1/strategies/freeze" `
  -H "Authorization: Bearer <risk-token>"

# 查看冻结清单
curl "http://127.0.0.1:8000/api/v1/strategies/freeze"
```
