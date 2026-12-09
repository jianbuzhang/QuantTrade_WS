# ADR-0005：模拟盘验收采用 GO / NO-GO 门禁与双角色签字

- 状态：已接受
- 日期：2026-12-09
- 决策者：风控 / 工程 / 策略

## 背景

T10.6 需要把模拟盘绩效、事故与偏差汇总为可签字的验收结论。如果允许签字直接覆盖未完成项，或允许单人自签，验收就会退化为形式流程。当前 T10.2 真实 4 周运行尚未完成，成本校准中的佣金/swap 也缺少经纪商对账单观测。

## 决策

1. 验收报告固定包含 6 项门禁：
   - 模拟盘运行完成度与检查点数；
   - 成交质量（滑点、成交率、延迟）；
   - 成本校准偏差 ≤20%；
   - 告警复盘至少 3 条且 SLA 100%；
   - P0/P1 告警全部闭环；
   - 策略冻结 ready。
2. 任一门禁不通过，报告结论必须为 `NO-GO`；签字只表示确认该结论，不改变门禁结果。
3. 报告必须有稳定的 `report_id`；签字必须引用该 ID，禁止对每次 GET 新生成的报告重复签字。
4. 签字需要 `risk` 与 `approver` 两个角色，`confirm=SIGN`，签名追加写入并写审计。
5. 测量值必须标注来源；没有实测的佣金/swap 使用 `config_fallback`，不得伪造为真实成本。
6. T10.2 完成前，验收报告保持 `NO-GO`，E11 实盘门槛不得开启。

## 后果

- 正向：验收结论可追溯、可复核，不会因签字绕过未完成项；
- 负向：T10.2 的墙钟时间成为硬阻塞，报告在当前阶段必然为 NO-GO；
- 约束：后续若调整门禁阈值，必须新增 ADR 并升版本，不得静默放宽。

## 复现

```powershell
# 生成报告
curl "http://127.0.0.1:8000/api/v1/simulation/acceptance"

# 双角色签字（report_id 来自上一步）
curl -X POST "http://127.0.0.1:8000/api/v1/simulation/acceptance/sign" `
  -H "Authorization: Bearer <risk-or-approver-token>" `
  -H "Content-Type: application/json" `
  -d '{"confirm":"SIGN","report_id":"ACC-20261209-ABC123","decision":"REJECTED"}'
```
