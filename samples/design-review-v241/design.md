# 技术设计：detect 识别纯标准库 Python 项目

> 规格驱动开发第 2 步｜创建：2026-12-14

- **状态**：草稿（草稿 → 已确认）
- **确认人 / 日期**：[待填写：用户确认后填写]
- **基于规格指纹**：未确认（由 spec.py confirm-design 写入，勿手改）

## 1. 方案概述
- 在根目录与两级子目录内找 `.py` 文件，或找到 `setup.py` / `setup.cfg` / `Pipfile` 即判定为 Python（AC-1、AC-2）。
- pytest 线索：除依赖清单与 `pytest.ini` / `conftest.py` 外，读取 `setup.py` 正文，出现 `pytest` 字样（如 `tests_require=["pytest"]`）也算线索（AC-3）。

## 2. 备选方案与取舍
| 方案 | 优点 | 缺点 | 结论 |
|---|---|---|---|
| 只看依赖清单 | 简单 | 漏掉 `setup.py` 中声明的 pytest | 否决 |

## 3. 接口契约
无新增接口，`detect.py` 输出字段不变。

## 4. 数据结构与存储
无。

## 5. 边界与异常
`setup.py` 读取上限 64 KB，读取失败按无线索处理。

## 6. 测试策略（逐条对应 AC）
| 验收标准 | 测试方式（单元 / 集成 / 端到端 / 手工） | 测试位置 |
|---|---|---|
| AC-1 | 集成：只有根目录 `.py` 的临时仓库 | `tests/test_skill.py` |
| AC-2 | 集成：只有 `setup.py` 的临时仓库 | `tests/test_skill.py` |
| AC-3 | 集成：`setup.py` 正文含 `pytest` 时给 `pytest` | `tests/test_skill.py` |

## 7. 风险与回滚
回退提交即可。

## 8. 任务拆分
| 任务 | 内容 | write_scope | 依赖 |
|---|---|---|---|
| T001 | 实现与测试 | `scripts/detect.py`, `tests/` | — |
