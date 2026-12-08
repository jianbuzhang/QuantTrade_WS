# 研究工作台模板（T2.6）

## 快速开始

1. 生成 SIM bars（risk 解锁）：

```powershell
curl -X POST "http://127.0.0.1:8000/api/v1/data/generate?symbol=XAUUSD&timeframe=M15&start=2026-12-07&end=2026-12-08" `
  -H "Authorization: Bearer <token>"
```

2. 打开 `research/strategy_research_template.ipynb`，依次运行：
   - `research_summary`：行数、收益/波动/ATR/RSI、regime 分布；
   - `compute_feature_set`：查看 EMA/ATR/ADX/RSI/regime；
   - `export_signals`：导出 CSV（signal=1/-1 + reason）。

3. 或使用 CLI：

```powershell
python scripts/research_export.py --symbol XAUUSD --timeframe M15 --limit 500
```

## 约束

- 特征必须通过 `FeatureSet.data_at` 访问，禁止未来数据；
- 信号导出文件在 `data/market/research/`；
- 研究结果需记录数据 manifest 版本与参数哈希，保证可复现。
