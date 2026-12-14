---
id: {{TASK_ID}}
title: {{TASK_TITLE}}
owner:
status: todo
write_scope:
  - {{WRITE_SCOPE}}
workspace: {{WORKSPACE}}
depends_on: []
spec:
sensitivity: none
lease_until:
reviewer:
---

## 背景与目标
{{TASK_TITLE_RAW}}

## 验收条件（acceptance，Reviewer 逐项勾选）
- [ ] 完成目标功能/交付物并实测验证（不修改 `write_scope` 以外的已有文件）
- [ ] 如填写了 `spec:`：逐条满足对应规格的验收标准（AC），并在进度记录中写明每条 AC 的验证结果
- [ ] 收尾 DoD 三项已核对（活文档正文 / 规范入口 / 交接看板）

## 进度记录（owner 追加）
- {{DATE}}｜{{AGENT}}｜初始化建卡，待认领。

## 留言区（他人诉求 / 阻塞原因 / Lead 回复，只追加）

## 复查结论（Reviewer 填写）
