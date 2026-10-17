# 预实验记录模板

| 文件 | 说明 |
|---|---|
| `GEO预实验记录模板.xlsx` | 4 人版记录模板，只记采集的内容；标注在 `analysis/pilot` 生成的标注工作簿里做。组队后用"查找替换"把"成员1"到"成员4"换成真名 |
| `make_schedule.py` | 分层随机分配题目，生成每轮执行顺序，抽取 App 加测和交叉核对题；随机种子 20261016 |
| `schedule.json` | `make_schedule.py` 的输出 |
| `build_template.py` | 根据 `schedule.json` 生成记录模板 |
| `domain_map.csv` | 域名对照表（182 条）：中央级和湖北省的稿源单位、行业协会和常见平台。模板里的“域名对照”工作表由它生成；用 Excel 打开编辑即可 |
| `domain_todo.csv` | 没能在线核实的候选域名（35 条）。遇到时在浏览器打开确认，再移到 `domain_map.csv` |

重新生成（在本目录下运行，需要 openpyxl）：

```
python3 make_schedule.py schedule.json
python3 build_template.py schedule.json GEO预实验记录模板.xlsx
```

改了题目、分配或域名对照表后要重新生成；改了题目或分配，还要同步更新《GEO 预实验方案》里的问题清单。

域名对照表中的稿源单位依据网信办《2025 版互联网新闻信息稿源单位名单》（https://www.cac.gov.cn/2025-08/14/c_1756886951645965.htm）。"核实情况"为"已核实"的，是 2026-10-16 打开首页、标题与单位名称对得上的；"未在线核实"的，是境外网络打不开、按已知信息填写的。
