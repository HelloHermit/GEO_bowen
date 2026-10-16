# 预实验记录模板

| 文件 | 说明 |
|---|---|
| `GEO预实验记录模板.xlsx` | 4 人版记录模板。组队后用"查找替换"把"成员1"到"成员4"换成真名 |
| `make_schedule.py` | 分层随机分配题目，生成每轮执行顺序，抽取 App 加测和交叉核对题；随机种子 20261016 |
| `schedule.json` | `make_schedule.py` 的输出 |
| `build_template.py` | 根据 `schedule.json` 生成记录模板 |

重新生成（在本目录下运行，需要 openpyxl）：

```
python3 make_schedule.py schedule.json
python3 build_template.py schedule.json GEO预实验记录模板.xlsx
```

改了题目或分配后要重新生成，并同步更新《GEO 预实验方案》里的问题清单。
