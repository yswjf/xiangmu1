# 知识库语料编写规格（给内容编写 agent）

项目：制造业智能质检与质量报告系统（RAG + DeepSeek）
根目录：`C:/Users/yangf/mfg-qc-rag`

这些文档会被切块、向量化、被大模型检索并引用，必须内容真实、术语专业、结构化、可被精准检索（含明确编号、条款号、表格、判定阈值），这样 RAG 的引用溯源才有说服力。

## 要产出的文件（只允许新建这些文件）

- data/knowledge_base/QC-SPEC-001-尺寸检验规范.md
- data/knowledge_base/QC-SPEC-002-外观与粗糙度检验规范.md
- data/knowledge_base/SOP-CNC-01-车铣复合加工工艺规程.md
- data/knowledge_base/HB-001-缺陷判定与处置手册.md
- data/knowledge_base/CAPA-001-8D与CAPA作业指引.md
- data/knowledge_base/QM-001-质量管理体系要点.md
- data/knowledge_base/PD-001-常见缺陷图谱与工艺对策.md
- data/knowledge_base/index.json
- data/samples/inspection_sample.csv
- data/samples/spc_sample.csv
- data/samples/eval_cases.json

## 文档格式规范（所有 markdown 文件统一）

文件开头必须是 YAML front-matter，字段为 title、doc_no、version、kb、domain、tags（数组）、effective_date。

正文使用清晰标题层级：一级章节用 `#`，二级条款用 `##`，三级用 `###`；条款号写进标题里（例如 `## 3.2 极限偏差判定规则`），便于检索与引用。每个关键判定规则都要有可检索的数字阈值。适度使用 Markdown 表格与列表；每篇篇幅 150 行以上，但不得灌水。

index.json 是数组，每项含 file、title、doc_no、version、kb、domain、tags（数组）、description（一句话说明）。

## 各文档内容要求

1. QC-SPEC-001 尺寸检验规范：量具选型分工表（卡尺、千分尺、塞规、三坐标）；公差等级 IT01 至 IT18 与常用配合 H7、g6、k6 的上下偏差表（真实近似数值）；测量点数与位置（9 点法、13 点法）；温度补偿要求（环境温度 20 正负 2 摄氏度）；判定规则（含边界值合格原则）；记录与复核要求；典型尺寸的 USL 与 LSL 示例表。
2. QC-SPEC-002 外观与粗糙度检验标准：Ra 等级对照表（Ra0.8、Ra1.6、Ra3.2、Ra6.3、Ra12.5 的适用范围）；常见外观缺陷描述与判定尺度（划伤长度与深度阈值）；清洁度与异物检查；油污与锈迹判定。
3. SOP-CNC-01 车铣复合加工工艺规程：机床与刀具规格；装夹与找正（跳动不超过 0.05 毫米）；切削参数表（转速、进给、切深，注明材料与刀具）；冷却与温度控制；过程监控与首检要求；完工防护与流转。
4. HB-001 缺陷判定与处置手册：缺陷代码表（DIM-01 尺寸超差、SUR-02 表面划伤、MAT-01 毛刺等，含名称、描述、等级、处置动作）；严重度分级 CR、MA、MI 的定义与判定原则；让步接收条件；隔离与标识要求；返工、返修、报废决策规则；追溯要求。
5. CAPA-001 8D 与 CAPA 作业指引：D1 至 D8 各步骤做法与交付物清单；时限要求（例如 D1 在 24 小时内）；根因分析工具（5Why、鱼骨图、4M1E）；措施类型（纠正、纠正措施、预防措施）；有效性验证方法与周期；责任人与关闭准则；常见错误与反例。
6. QM-001 质量管理体系要点：IATF 16949 与 ISO 9001 关键条款要点（用自己的话概括，不要抄原文）；不合格品控制；风险与机遇；审核与不符合项处置；记录保存期限；供应商管理。
7. PD-001 常见缺陷图谱与工艺对策：每类缺陷写成因机理、预防措施、检出方式、典型不合格现象描述、与工艺参数的对应关系。

## CSV 与 JSON 样例数据

- inspection_sample.csv：表头为 code,product,product_no,line,batch_no,quantity,operator,characteristic,nominal,tol_lower,tol_upper,measured,unit,defect_type,defect_level,note。至少 40 行，覆盖轴类零件多个检验特性（外径、长度、圆跳动、粗糙度等），含若干超差行；批次号按日期递增，便于演示 SPC 趋势与不良 Pareto。
- spc_sample.csv：针对单一特性（建议外径 50 正负 0.025）的连续 25 组测量值，每组 5 件，含轻微漂移与个别超差点，用于演示控制图判异。
- eval_cases.json：数组，每项含 question、expected_keywords（数组）、expected_doc_ids（数组，填文档编号如 QC-SPEC-001）、expected_kb_ids（数组，可为空）、category、expected_answer。至少 15 条，覆盖尺寸判定、公差等级、粗糙度、缺陷处置、8D 流程、5Why 工具、CPK 含义、量具选择、追溯要求等不同主题。

注意：所有文件使用 UTF-8 编码，不要写 BOM。
