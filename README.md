# chinese-fiction-lexicons

独立的开源中文小说词库与本地校验基座（零第三方运行时依赖，纯 Python 3.10+ 标准库），用于解决多题材中文小说创作中的三类问题：

1. **跨题材串味检测**：完全中性的题材词库（`lexicons/*.json`）与单向引用式禁词规则（`rules/*.json`），支持复合题材（如「都市修仙」）放行优先消解。
2. **简繁纯度校验与一套词库通吃纯简/纯繁**：基于《通用规范汉字表》（2013）附件 1 与港台通行繁体补齐构建的四分区对照库（`common/script_purity.json`），支持 `zh-Hans` / `zh-Hant` / `off` 三模式及 `zh-Hant` 三侧同步繁简折叠。
3. **跨题材风格预警与原生词库导入**：跨题材套话/机械标签预警（`lexicons/style_warnings.json`）、搜狗 `.scel` / Rime `.dict.yaml` / `.txt` / `.csv` / `.json` 本地清洗导入、全仓校验与确定性 `manifest.json` 热更新清单。

## 架构概览

- `cfl/`：零运行时依赖纯 Python 核心包（`models`, `ac_automaton`, `script_purity`, `resolver`, `scanner`, `importer`, `validator`, `manifest`）。
- `lexicons/`：7 个中性题材词库（`lexicon_type = "domain"`，严禁词条级 `level`）+ 1 个跨题材风格预警库（`lexicon_type = "warning"`）。
- `rules/`：5 套预设题材禁词规则，支持直接新增 `.json` 动态发现。
- `common/`：`script_purity.json`、`common_words_zh.txt` 及简繁构建源数据。
- `tools/`：本地命令行工具（`check_text.py`, `import_ime.py`, `validate.py`, `build_manifest.py`, `build_script_purity.py`, `enrich_notes.py`）。

## 与下游应用（如 AIFictionForge）的契约映射

- `lexicons/*.json`（`lexicon_type = "domain"`）不携带词条级 `level`；拦截或预警级别由生效规则的 `ban_refs[].mode`（`hard_ban` / `warning_only`）决定。
- `lexicons/style_warnings.json`（`lexicon_type = "warning"`）天然进入预警通道，不可被规则 `ban_refs` / `allow_refs` 引用。
- 下游增量热更新消费 `manifest.json`，逐文件校验 `schema_version` 与 `sha256`，不覆盖用户自定义层。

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
