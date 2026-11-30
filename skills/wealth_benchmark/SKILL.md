# 理财产品对标

任务ID：`wealth_benchmark`；部门：`dept_wealth`。

此文档解释运行策略，实际白名单执行逻辑在 `jinshu/skills.py`；不是任意Python脚本。

## 输入
自然语言任务、当前身份/部门、可选受限参数。模拟数据在 `data/synthetic/`，不是公司生产数据。

## 基线
使用原SkillExecutor工作流动作：查询扩展与受限检索，top-k默认2，生成预定义模板；数值任务调用 `tools.py` 对应工具。所有结果保留数据文件哈希与人工复核提示。

## 可进化范围
Loop可提出查询扩展、3—12范围的top-k和已批准模板。先回放、再独立审核进入5%灰度；后续样本满足门槛才扩量。模型不能改变工具白名单、权限、财务值或正式风险规则。

## 失败与撤回
无有效证据拒绝；未知字段或参数不执行。候选劣化时自动回滚并保留历史版本。`knowledge_gap`只生成补资料任务，不能由模型编成政策。

## 测试
历史全流程测试（`tests/test_fintech.py`）与Loop实验证据（`evidence/loop_lab.json`）已归档到 `archive/v11.1-full` 分支；当前回归见 `tests/core`。
