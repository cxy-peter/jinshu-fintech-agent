# 金枢 V11.1｜金融业务与个人知识工作台

[打开工作台](https://jinshu-workbench.vercel.app/) · [本轮架构与边界](docs/V11_UPGRADE.md) · [简历表述](docs/RESUME_PROJECT.md) · [面试准备](docs/INTERVIEW_MANUAL.md) · [历史资料索引](docs/history/README.md)

基于文枢参考工程的个人AI辅助改造。保留可信RAG、Memory、可执行Skill和受控反馈Loop；借鉴差旅V2的可靠执行思想，不更换项目业务定位、不训练模型。

## V11.1 新增

同一线上工作台支持个人 PDF/Word 上传、文件夹选择、页码原文、先检索后回答、显式知识缺口和单次跨设备认领。前后端统一金融术语与追问处理，检索索引预计算，数据库连接复用。3 秒是证据返回目标，实际时间见执行记录，不作为完整答案承诺。

[本轮知识库、业务与部署说明](docs/V11_1_KNOWLEDGE.md) · [业务能力目录](docs/BUSINESS_CAPABILITIES.md) · [指定本机资料文件夹](docs/LOCAL_FOLDER.md) · [V11.1 实际发布与验收](docs/V11_1_RELEASE.md)

## 对话内业务动作、前置规则与数字核对（本轮）

- **对话里直接运行业务工具：** 问题命中发行排期、同业对标、周报质检等工具时，回答下方出现预填参数的表单。补齐参数、选数据来源（内置2026中国节假日日历 / 本次参考资料按文件名匹配 / 明确选择的合成示例）后点确认，程序计算并给出逐期摘要，不调用模型；缺参数时列出缺项、不执行。结果可一键带到“业务工具”页复核导出，也会进入本次对话历史，便于追问。
- **前置规则：** 问题或附带资料含疑似身份证号（校验位）、带“卡/账户”上下文的银行卡号（Luhn）、手机号时，不检索、不发送给模型；要求写保本保收益宣传或规避监管/反洗钱时，直接给出边界说明。
- **回答数字核对：** 模型回答中的金额、比例、百分点、日期，逐个到本次引用资料、问题和对话中查找（支持万元/亿元换算、小数比率与百分数互换、百分点差）。找不到的列在提示里，请人工核对；这是“能否找到”的规则检查，不证明用法正确。

思路分别来自差旅助手V2（意图+前置门控、敏感路由）与股票投研助手V2（结论—证据规则核验），只迁移机制，不迁移其业务领域与评测数字。

## 现在可以演示

**知识与运营：** 上传资料、独立审核、版本与有效性管理；受审制度库可配置 BM25+CPU中文语义向量/RRF及重排，历史学习库、个人云端库与本机目录采用页级 BM25/别名/正文门控；DeepSeek引用回答；反馈形成受限候选，经回放和人工审核进入灰度、可回滚。

**可恢复业务流程（V11）：** “周报质检＋同业对标”复核包，以及八类原有工具的单任务流程。显式输入快照、请求防重、节点检查点、局部重试和复用、独立审核、服务器版本化JSON/CSV导出。KEEP/REVIEW/REWRITE来自规则，不是模型置信度。

**规则而非猜测：** 发行排期检查日历范围、工作日例外、日期顺序与批次冲突。模型不负责计算金额或决定发行。

## 本地与线上同一个入口

```bash
pip install -r requirements.txt
# 密钥通过服务端进程环境 / Vercel环境变量配置，不提交GitHub
# 当前启动器不自动加载.env；Windows目录接入见上方专门说明
uvicorn index:app --host 127.0.0.1 --port 8000
```

本地SQLite；线上连接已有MongoDB或私有Blob，不能用/tmp冒充持久数据库。DeepSeek需要`DEEPSEEK_API_KEY`；无密钥仍可使用确定性工具。语义模型通过`python scripts/fetch_embedding.py`获取固定版本。

`JINSHU_DEMO_ACCOUNTS=1`仅用于公开脱敏演示。新任务需要登录；编辑账号提交，另一审核账号复核。真实数据必须关闭演示账号并配置独立授权账号。不要在公共演示空间提交机构内部文件。

Vercel仍为`index.py → core.app`。一批工作完成后即保存，不运行永久后台循环；中断恢复需后续请求。新机制只覆盖白名单纯计算任务，不宣称全部模型调用可恢复、跨系统exactly-once或真实业务自动化。

## 验证与源代码组织

```bash
pip install -r requirements-dev.txt
python -m pytest -q tests/core
node --test tests/manual_deploy.test.mjs tests/personal_materials.test.mjs
python scripts/build_unified.py
python tests/core/browser_check.py
python tests/core/browser_workflows.py
python tests/core/browser_chat_actions.py
```

`core/`为当前工作台；`jinshu/`与`unified/`含业务工具及既有完整服务（`core/`运行依赖）；`engine/`保留原参考实现与来源。旧版网页、历史证据和旧评测集已移出主分支，保存在`archive/v11.1-full`分支，见[归档说明](docs/ARCHIVE.md)。数据库、浏览器身份、真实文档、模型密钥及字体不进入公开源码包。

测试通过、部署READY、实际模型返回、真实用户效果分别记录。历史489/500不可当本轮新版准确率。未实施压测、K8s/HPA验收或真实生产业务试点。
