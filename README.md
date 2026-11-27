# 彩盒签样复检

印刷质检领班用这套工作台处理印刷色样偏差分类与签样复检。进入工作台可调整本班复核额度，查看每张色样票的预测、命中规则和处置，导出单班可复算记录。正式复扫之后，工作台还会用本班冻结的特征、模型和校准对联动推演重算风险，给出当班试样排程：暂停与待人工判读的票不参加，超训练域或不降险的方案不入排，每张票只排一个方案，剩余工位吃紧时先让更多达线票降到复检线下，未排的合格票继续排队。

## 本地运行

```sh
docker compose up -d --build
```

访问 `http://127.0.0.1:18647`。样例是可复算的模拟班次，涵盖正常历史、较迟回执、最新冲突版、缺测单和临时分区。

```sh
docker compose exec -T app python -m proofswatch.entry evaluate --capacity 8 --strategy focus
docker compose exec -T app pytest -q
docker compose down --remove-orphans
```

[字段和时间窗](docs/SPEC.md) · [模块与回归表](docs/DEPTH.md) · [HTTP 与自备数据](docs/RUNBOOK.md)
