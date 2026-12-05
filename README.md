# chinese-fiction-lexicons

独立的开源中文小说词库与本地校验基座（零第三方运行时依赖，纯 Python 3.10+ 标准库），用于解决多题材中文小说创作中的三类问题：

1. **跨题材串味检测**：完全中性的题材词库（`lexicons/*.json`）与单向引用式禁词规则（`rules/*.json`），支持复合题材（如「都市修仙」）放行优先消解。
2. **简繁纯度校验与一套词库通吃纯简/纯繁**：基于《通用规范汉字表》（2013）附件 1 与港台通行繁体补齐构建的四分区对照库（`common/script_purity.json`），支持 `zh-Hans` / `zh-Hant` / `off` 三模式及 `zh-Hant` 三侧同步繁简折叠。
3. **跨题材风格预警与原生词库导入**：跨题材套话/机械标签预警（`lexicons/style_warnings.json`）、搜狗 `.scel` / Rime `.dict.yaml` / `.txt` / `.csv` / `.json` 本地清洗导入、全仓校验与确定性 `manifest.json` 热更新清单。

## 架构概览

- `cfl/`：零运行时依赖纯 Python 核心包（`models`, `ac_automaton`, `script_purity`, `resolver`, `scanner`, `importer`, `validator`, `manifest`）。
- `lexicons/`：8 个中性题材词库（`lexicon_type = "domain"`，严禁词条级 `level`）+ 1 个跨题材风格预警库（`lexicon_type = "warning"`）。
  - 其中 `lexicons/tcm.json` 以搜狗「中医中药大全」词库为底本清洗导入，并补充少量基础术语；保留传统中药、方剂、针灸经络、证候病机、诊法脉象、医理治法与医籍医史词条，剔除现代医学、西药、细胞/基因/手术/检查等现代词与句式残片。
- `rules/`：6 套预设题材禁词规则，支持直接新增 `.json` 动态发现。
- `common/`：`script_purity.json`、跨题材高频通用词抑制表 `common_words_zh.txt` 及简繁构建源数据。
- `tools/`：本地命令行工具（`check_text.py`, `import_ime.py`, `validate.py`, `build_manifest.py`, `build_script_purity.py`, `enrich_notes.py`）。

## 词条准入准则

词库是题材判定的基座，不是名词大全。新增或扩充词条前须同时满足：

1. **体裁区分力**：唯一判准是「出现在本题材之外是否产生违和感」。个体人物、地名、政权名、历史事件名默认不收——「孝武帝刘骏」在都市文里出现毫无违和，不构成信号；专名仅在本身即体裁/时代标志时例外收录（如「微信」「5G」之于都市现代题材）。
2. **可写替换建议**：每条必须能写出合理的 `note`（如「驿站」→「站点」）；写不出替换建议，说明它不属于题材特征词。
3. **类型化优先**：同一题材内优先收制度性、机制性、器用性的类型化语汇（`八百里加急`、`微臣`），而非个体专名；弱信号词用 `min_occurrences ≥ 2` 或 `exemptions` 收敛误报。

清洗方向由目标题材决定，**不存在「某类词天然是垃圾」**：古代题材剔除现代事物词，都市现代题材则反向剔除古旧及异题材用语。

外部输入法词库（`.scel` / `.dict.yaml` 等）只能作为候选池，**禁止整包导入**；须按上述准则逐类筛选、与现有词条去重并人工复核后再入库。

## 与下游应用（如 AIFictionForge）的契约与职责边界

本仓定位为**独立的开源中文小说词库与本地校验基座**，专注数据质量、本地引擎与纯本地协议原语，不内置网络客户端或特定宿主的 UI/报表胶水逻辑：

- **数据与规则契约**：
  - `lexicons/*.json`（`lexicon_type = "domain"`）不携带词条级 `level`；拦截或预警级别由生效规则的 `ban_refs[].mode`（`hard_ban` / `warning_only`）决定。
  - `lexicons/style_warnings.json`（`lexicon_type = "warning"`）天然进入预警通道，不可被规则 `ban_refs` / `allow_refs` 引用。
  - `common/common_words_zh.txt` 维护跨题材高频日常通用词（目标 3,000–5,000 词），且与全部内置词库保持零重叠。
- **扫描报告语义契约**：
  - `ScanReport.hits` / `warnings` 按每处命中跨度展开；`MatchHit.occurrences` 表示该词条在当前单章内的总出现次数，跨章聚合总命中数或词频排行时应按 `MatchHit` 条目数计数，严禁对 `occurrences` 求和。
- **热更新与双仓分工**：
  - **本仓负责**：确定性 `manifest.json`、安全相对路径校验、无网络 `manifest` 差异比对与单文件/字节合法性校验原语。
  - **下游应用负责**：异步网络热更新（如 `httpx` 拉取 + 原子落盘至覆盖目录 + 缓存失效）、万词导入预览缓存/分桶分页/勾选合流、单章实时体检、全书多章聚合报表与「本书豁免」业务闭环。

## 开发与测试环境

```bash
uv venv -p 3.12
uv pip install -e ".[dev]"
.venv/bin/pytest -v
```

## 常用 CLI 命令

```bash
# 校验全仓 Schema、引用 DAG 与简繁四分区不变量
.venv/bin/python tools/validate.py

# 生成或校验确定性热更新清单 manifest.json
.venv/bin/python tools/build_manifest.py
.venv/bin/python tools/build_manifest.py --check

# 本地扫描章节或目录（退出码：0=通过/仅预警，1=硬禁词或简繁混写，2=参数/加载错误）
.venv/bin/python tools/check_text.py path/to/chapter.txt --genre 武侠 --script-mode zh-Hans

# 导入并清洗外部输入法词库（.scel / .dict.yaml / .txt / .csv / .json）
.venv/bin/python tools/import_ime.py input.scel --preview

# 一次性按需补全词库缺失的替换提示 note（需配置 CFL_LLM_* 环境变量）
.venv/bin/python tools/enrich_notes.py lexicons/wuxia.json --dry-run
```
