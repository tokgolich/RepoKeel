# 需求规格：detect 识别纯标准库 Python 项目

> 规格驱动开发第 1 步｜创建：2026-12-14

- **状态**：已确认（草稿 → 已确认 → 已实现）
- **确认人 / 日期**：用户 / 2026-12-14

## 1. 背景与目标
`detect.py` 只靠 `pyproject.toml` / `requirements.txt` 判断 Python 项目，纯标准库项目识别不出来。目标：没有依赖清单的 Python 项目也能识别，并在有把握时给出测试命令。

## 2. 范围
- **要做**：新增识别信号 `setup.py`、`setup.cfg`、`Pipfile` 与浅层 `.py` 源文件；有 pytest 线索时给 `pytest`。
- **不做（Non-goals）**：
  - 不读取 `.py` 文件内容（含 `setup.py`，只看文件名与位置）。
  - 不改其他语言的识别。

## 3. 用户故事
- 作为初始化纯标准库 Python 项目的用户，我希望 RepoKeel 认出这是 Python 项目，以便 `AGENTS.md` 不用手补。

## 4. 验收标准（可验证，逐条编号，审查时逐条核对）
- **AC-1**：假如目录根下只有 `.py` 文件，当运行 `detect.py`，那么 `tech_stack` 含 `Python`。
- **AC-2**：假如存在 `setup.py`（即使没有其他 `.py` 文件），那么识别为 Python。
- **AC-3**：假如有 pytest 线索（依赖清单文本里出现 pytest，或有 `pytest.ini` / `conftest.py`），那么 `detected_commands` 含 `pytest`；否则不给 `pytest`。

## 5. 防护边界
- **承诺**：`detect.py` 对目标目录严格只读，扫描有深度与数量上限。
- **防**：不跟随符号链接；跳过虚拟环境、依赖与隐藏目录。
- **不防**：只在三级及更深目录里的 Python 代码识别不到。
- **超出边界时**：识别不到就保持现状，不报错。

## 6. 约束与依赖
纯标准库，跨平台。

## 7. 待确认问题
无。
