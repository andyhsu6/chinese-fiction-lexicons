- - - - # chinese-fiction-lexicons 设计规格
      
        日期：2026-12-04（二审修订：2026-12-05）  
        定位：独立的开源中文小说词库与本地校验基座（AIFictionForge 及其他中文写作工具的上游词库源）  
        状态：二审修订定稿
      
        ## 1. 目标与核心原则
      
        `chinese-fiction-lexicons` 是一个 **独立于具体写作软件的数据与本地校验基座**，核心解决中文多题材小说创作中的三类顽疾：跨题材串味、简繁体混写、网文高频套话与机械标签。
      
        ### 核心设计原则
      
        1. **彻底中性的题材词库 + 引用式禁词规则（$O(N)$ 维护）**：
           - `lexicons/*.json`（`lexicon_type = "domain"`）存放完全中性的领域特征词表，**词条本身严禁携带 `level` 字段**（单一数据源，一处增删、全局受益）；
           - `lexicons/style_warnings.json`（`lexicon_type = "warning"`）存放跨题材通用的非破坏性风格预警规则，所有词条天然归入预警通道；
           - `rules/*.json` 通过引用 `ban_refs` / `allow_refs` 组合题材禁词边界，强制单向引用：仅允许 `rule:*` 引用已存在且 `lexicon_type == "domain"` 的 `lexicon:*`，**严禁引用 `rule:*`、`lexicon_type == "warning"` 词库或悬空 key**（防止预警库被误设为 `hard_ban`）；
           - `ban_refs` 按引用粒度指定生效模式：`hard_ban`（严格拦截，默认）或 `warning_only`（仅预警观察，适合新导入外部词库试跑）；
           - **与下游应用（如 AIFictionForge）的契约映射**：下游同步本仓词库时，`domain` 词条不读词条级 `level`，而是依据当前规则的 `ban_refs[].mode` 决定拦截或预警；`warning` 词库词条统一映射为预警级别。
      
        2. **双层放行优先消解（词库级 + 词条级）与确定性多题材合并管线**：
           - **题材匹配**：`resolve_rules(..., genre=...)` 支持复合题材（如 `"都市修仙"`），遍历全部规则检查其 `match_genres` 关键词是否命中当前 `genre`（按忽略大小写与空白后的子串匹配；`match_genres` 关键词编撰时避免过短歧义单字）；若同时传入显式 `rule_keys`，则直接使用指定规则而跳过自动匹配；未匹配任何规则且未传 `extra_ban_refs` 时返回空禁词计划（绝不默认兜底为武侠禁词）。
           - **词库级四步集合运算管线**（顺序写死，杜绝歧义）：
             1. **合并规则 `ban_refs`**：汇总全部命中规则的 `ban_refs`，同一 `lexicon_key` 同时出现 `hard_ban` 与 `warning_only` 时，**`hard_ban` 优先于 `warning_only`**；
             2. **扣除 `disabled_ban_refs`**：从上一步结果中移除调用方传入的禁用引用；
             3. **合入 `extra_ban_refs`**：将调用方显式追加的引用合入（允许调用方通过 `disabled_ban_refs + extra_ban_refs(mode="warning_only")` 将默认硬禁降级为预警；若与残留项同 key 冲突仍以 `hard_ban` 优先）；
             4. **扣除 `allow_refs`**：汇总全部命中规则的 `allow_refs` 并从生效禁词集合中彻底移除（**放行拥有绝对最高优先级**）。
           - **词条级放行优先与强覆盖边界**：
             - 领域词库词条与规则级 `extra_terms` 均参与词条级放行差集：`effective_banned_terms = banned_terms - allowed_terms`（对 `literal` 词条按归一化后的文本比对，对 `regex` 词条按原始 `term` 字符串精确比对），确保复合题材中即使两个词库或规则额外词出现重叠（如「人工智能」同时出现在都市与科幻词库），只要该词属于任一放行词库就绝不误杀；
             - 调用方显式传入的 `extra_forbidden_terms` 作为项目级强制覆盖，归入 `hard_ban` 通道且**不受 `allowed_terms` 抵消**。
           - **预警库传递与 `regex` 词条语义**：
             - `ResolvedPlan` 显式携带 `warning_packs`（自动收集 `registry` 中全部 `lexicon_type == "warning"` 的词库），供 `CompiledScanner.from_plan(plan, include_style_warnings=True)` 直接消费而无需重复传入 `registry`；
             - `match_mode == "regex"` 的词条同样经过全局豁免与词条级定向豁免过滤，并参与 `min_occurrences` 频次聚合统计；
             - `validate.py` 自动审计跨领域词库的重复词条清单，辅助维护者清理归属。
      
        3. **原生可扩展（自定义词库即插即用）**：
           - 不硬编码词库清单；在 `lexicons/` 或外部自定义目录中新增任意符合 Schema 的 `.json` 词库或规则文件，加载器、校验器、扫描器与清单生成器均自动发现。
      
        4. **万级词条毫秒级扫描（零 LLM token）与冻结执行管线**：
           - 核心引擎采用纯 Python 实现的 **Aho-Corasick 自动机（Trie + 失配指针）**，单趟扫描复杂度严格为 $O(L + K)$（$L$ 为章节字数，$K$ 为命中数），关联 2 万+ 词语含归一化端到端扫描 5,000 字章节耗时 < 50ms；构建失配输出时仅在 `out[fail[u]]` 非空时扩展，避免空列表无谓复制；**当多个被禁词库向自动机插入同一归一化 pattern 时，Trie 输出节点必须追加保留全部 payload（严禁覆盖）**，确保后续同跨度多词库合并不丢失来源词库与 `note`。
           - **严格 1:1 位置保真归一化**：扫描前对正文、自动机入库模式及豁免模式均执行同一套 `normalize_text_1to1(text, char_map)`：
             - 逐字符执行半角/兼容折叠：**仅当 `unicodedata.normalize("NFKC", ch)` 结果长度为 1 时才采用折叠结果**（彻底规避中文省略号 `…`→`...`、`™`→`TM`、`ﬁ`→`fi`、`½`→`1⁄2`、`㈱`→`(株)` 展开导致索引漂移）；
             - **仅对 ASCII 大写字母 `A-Z` 转小写**（规避 `'İ'.lower()` 变长）；
             - 可选叠加 1:1 单字映射 `char_map`（仅接受单字符到单字符映射）；
             - 硬不变量：`len(norm) == len(text)`，确保命中跨度 `[start, end)` 100% 精确回映原文，同时自动机输出保留词条原始 `term`（不被归一化小写覆盖）。
           - **ASCII 词边界校验**：对仅由 ASCII 字符组成且包含字母或数字的词条（如 `AI`、`HP`、`MP`、`KPI`、`5G`、`996`、`C++`）：
             - 若词条为纯 ASCII 字母（`[A-Za-z]+`），前后相邻字符不可为 ASCII 字母（避免 `AI` 误杀 `mail`、`HP` 误杀 `PHP`，同时允许 `HP100` 检出 `HP`；对于易与常见型号撞车的短词如 `MP`，须在词条级显式配置 `exemptions: ["MP3", "MP4"]`）；
             - 若词条包含数字或下划线（如 `5G`、`996`、`P0`），前后相邻字符不可为 ASCII 字母或数字（避免 `5G` 误杀 `25G`/`15GB`）；
             - 若词条端点为 ASCII 符号（如 `C++`），对字母/数字侧执行字母数字边界校验，对符号侧禁止同符号连续粘连（如 `C++` 不误杀 `C+++`）。
           - **冻结的单通道执行管线顺序**（防止未达频次阈值的“幽灵长词”吞没低阈值短词）：
             1. `AC 自动机 / Regex 原始命中`；
             2. `ASCII 词边界校验`；
             3. `分作用域豁免过滤`：词库级、规则级与项目级 `exemptions` 为**全局豁免**（`target_term = None`，抑制跨度 `[e_start, e_end)` 内全部字面及正则命中）；词条级 `entry.exemptions` 为**词条定向豁免**（携带 `target_term`，仅抑制所属 `term` 在该跨度内的命中，不误伤同一片段中的其他禁词）；
             4. `按词条 min_occurrences 频次过滤`（先淘汰未达阈值的词条，绝不让未达阈值长词提前参与包含去重）；
             5. `同跨度同词条多词库合并`（同一 `[start, end)` 命中同一词条时合并为单条记录，保留全部来源词库并优先采用非空 `note`）；
             6. `分通道 dedupe_contained_hits`：硬拦截通道（`hits`，含 `hard_ban` 字面词、`extra_terms`、`extra_forbidden_terms`、`scale_patterns`）与预警通道（`warnings`，含 `warning_only` 词库与 `style_warnings`）**各自独立执行最长包含去重**，严禁预警长词吞掉硬禁短词；嵌套不同长度命中按最长跨度优先（如「本命法宝」吸收内部嵌套的「法宝」）。
      
        5. **权威简繁四分区对照库 + 一套词库通吃纯简/纯繁创作**：
           - 独立于题材词库的 `script_mode` 检查：`zh-Hans`（纯简体，默认）、`zh-Hant`（纯繁体）、`off`（关闭，供科普简繁演进等特例）；
           - `common/script_purity.json` 以教育部、国家语委发布的 **《通用规范汉字表》（2013）附件 1《规范字与繁体字、异体字对照表》** 为权威主干（涵盖全表 8,105 字中全部 2,546 个规范字对应的 2,574 个繁体字、96 组一简对多繁分解及部分义项不简化脚注），并针对港台通行繁体（落在附件 1 异体字 `[...]` 栏的高频正体字，如 `眾/雞/牆/豔/淨/異/棄/淚/強/攜/疊/蹤/決/災/遊/註/誌/採/洩/傑/跡/祕/嶽`）进行补齐，由可复现的确定性脚本 `tools/build_script_purity.py` 从结构化权威数据与显式补齐清单生成，采用**四分区单字映射结构**同时彻底解决「防混写误报」「纯繁体检出纯简化错字」与「纯繁体词库零漏报」：
             1. **`strict_pairs`（严格 1:1 双射表，约 2,350–2,450 对）**：
                - 来源：附件 1 中非 96 组多对一、不含传承字 `~`、且无部分义项不简化脚注的严格 1:1 简繁对；外加港台唯一通行繁体落在 `[...]` 栏且对应简化字在繁体中不合法的补齐项（其中 `众(衆)[眾]`、`鸡(鷄)[雞]`、`墙(墻)[牆]`、`艳(艷)[豔]` 择主流 `眾/雞/牆/豔` 入本表，以及 `淨→净`、`異→异`、`棄→弃`、`淚→泪`、`強→强`、`攜→携`、`疊→叠`、`蹤→踪`、`決→决`、`災→灾` 等）。
                - 作用：`zh-Hans` 检出键（繁体字），`zh-Hant` 检出值（简体字），同时参与 `t2s_fold_map`。
             2. **`trad_only_to_simp`（纯繁体独占 → 多对一简体表，约 250–380 对）**：
                - 来源：① 附件 1 中 96 组一简对多繁/含传承字 `~` 里简体已不再规范使用的繁体字（如 `發/髮→发`、`當/噹→当`、`團/糰→团`、`後→后`、`裡/裏→里`、`雲→云`、`臺/檯/颱→台`、`係/繫→系`、`麵→面`、`餘→余`、`鬆→松`、`穀→谷`、`錶→表`、`歷/曆→历`、`鐘/鍾→钟`、`準→准`、`幹→干`、`複/復→复`、`製→制`、`築→筑`、`劃→划`）；② `衆→众`、`鷄→鸡`、`墻→墙`、`艷→艳` 等另一套传统写法；③ `[...]` 栏中港台分工使用、但对应规范字在繁体中本身仍合法的字（如 `遊→游`、`註→注`、`誌→志`、`採→采`、`洩→泄`、`傑→杰`、`跡/蹟→迹`、`祕→秘`、`嶽→岳`）。
                - 作用：**`zh-Hans` 下检出左侧繁体混写**，不反向自动推导 `zh-Hant`（避免误杀含传承字 `~` 的合法繁体词如「人云亦云」「皇后」「游泳」「制度」「建筑」）；全量参与 `t2s_fold_map`。
             3. **`fold_only_trad_to_simp`（仅折叠不报混写表，约 10–30 对）**：
                - 来源：附件 1 明确加注「在部分义项和用法上不简化」且本身位列《通用规范汉字表》8,105 个规范字内的字（如 `乾→干`、`藉→借`、`徵→征`、`瞭→了`、`麼→么`、`夥→伙`、`剋→克`；注：`4134 剋` 属二级规范字，附件 1 脚注 18 明确规定读 `kēi` 时不简化作“克”）。
                - 作用：**仅用于繁→简词库匹配折叠**，在 `zh-Hans` 与 `zh-Hant` 混写检测中均不触发报警（避免误杀简体合法词「乾坤」「狼藉」「瞭望」「么麼小丑」「挨剋」）。
             4. **`simp_only_to_trad_candidates`（纯简体独占 → 多繁体候选表，约 30–50 字）**：
                - 来源：附件 1 中 96 组一简对多繁里**不含传承字 `~`**、在繁体正体中 100% 非法的纯简化字（如 `"发": "發/髮"`、`"当": "當/噹"`、`"团": "團/糰"`、`"历": "歷/曆"`、`"钟": "鐘/鍾"`、`"脏": "髒/臟"`、`"汇": "匯/彙"`、`"苏": "蘇/甦"`、`"尽": "盡/儘"`、`"签": "簽/籤"`、`"须": "須/鬚"` 等）。
                - 作用：**专门并入 `hant_forbidden_map` 供 `zh-Hant` 检出繁体正文里误混入的高频纯简体错字**（`ScriptHit.suggested` 给出多候选提示如 `"發/髮"`），绝不参与 `zh-Hans` 检测与 `t2s_fold_map`。
           - **纯繁体模式三侧同步折叠（零漏报 + 豁免与正则全生效）**：当 `script_mode == "zh-Hant"` 时，扫描引擎合并前三张表生成完整的 `t2s_fold_map`，并对**以下三侧同步执行 1:1 繁→简折叠**：
             1. **输入正文副本**；
             2. **AC 自动机入库字面模式**（确保含 `fold_only_trad_to_simp` 字的简体词条如「乾坤袋」「瞭望塔」「慰藉」折叠后与正文一致，绝不失配）；
             3. **全部全局与词条级 `exemptions` 模式**（确保简体成语豁免如「各显神通」「灵丹妙药」在繁体正文「各顯神通」「靈丹妙藥」中 100% 生效）；
             4. **`scale_patterns` 与 `match_mode == "regex"` 词条**：在仅做 1:1 `t2s_fold_map`（保留原有 ASCII 大小写以兼容大小写敏感正则）的折叠副本上执行匹配，所有字符偏移 `[start, end)` 100% 精确回映繁体原文。**一套简体词库与正则即可零额外维护、零漏报拦截繁体禁词与战力尺度词（包括「靈氣」「築基」「系統」「發動」「復甦」「手錶」「電視臺」「遊戲追蹤」「乾坤袋」「一劍開山」）**。
      
        6. **原生输入法词库导入清洗 + 一次性 AI 替换提示补全**：
           - 内置纯 Python 解析器，直接支持搜狗细胞词库 `.scel`（UTF-16LE 二进制，兼容魔数第 4 字节 `0x00`/`0x44`/`0x45`；**在 `0x1540` 处读取 4 字节小端 `uint32` `pinyin_count`（标准文件为 `0x0000019D = 413`），从 `0x1544` 起顺序读取 `pinyin_count` 条 `(idx:u16, py_len:u16, utf16le[py_len])` 动态精准定位词表起始偏移（标准文件恰好落在 `0x2628`，非标准文件亦无缝兼容）**，附 50 MB 文件体积上限及 `pinyin_count`/每步 `py_len`/指针越界保护，畸形文件统一抛 `ValueError`）、Rime `.dict.yaml`、纯文本 `.txt`/`.csv` 与 `.json`；
           - 导入提供清洗预览：自动去重、过滤单字/纯数字/纯标点/长句（>12 字），并对照 `common/common_words_zh.txt` 标出易误报的高频通用词；
           - 提供一次性离线脚本 `tools/enrich_notes.py`，按需对缺失替换提示（`note` 为空）的词条批量调用 OpenAI 兼容接口生成跨题材替换参考并 **按批原子写回 JSON**（临时文件 + `os.replace`），带 HTTP 超时且严禁日志输出 API Key，日常扫词始终 100% 零 token。
      
        7. **单包级增量热更新协议（`manifest.json`）与确定性校验**：
           - `manifest.json` 固定包含 `schema_version`、`package_version`、`generated_at`、`lexicons`、`rules`、`common` 区块，每个文件独立记录 `version`、`sha256`、`path` 与计数；
           - **确定性幂等规则**：`build_manifest.py --check` 比对除 `generated_at` 外全部内容与哈希；`write_manifest` 在除 `generated_at` 外无任何内容变化时沿用原有 `generated_at`，确保重复执行零无意义 Git diff；
           - 下游应用热更新前必须校验 `schema_version` 兼容性与每个文件的 `sha256`，支持**选中单个词库或全量一键热更新**，且绝不覆盖用户自定义层。
      
        ## 2. 冻结的数据协议（JSON Schema 契约）
      
        ### 2.1 中性题材词库（`lexicons/<name>.json`）
      
        ```json
        {
          "schema_version": "1.0",
          "version": "1.0.0",
          "lexicon_key": "lexicon:xianxia",
          "lexicon_type": "domain",
          "name": "修仙/仙侠词库",
          "description": "修仙与仙侠题材高辨识度特征词语",
          "exemptions": ["灵丹妙药"],
          "entries": [
            {
              "term": "神通",
              "match_mode": "literal",
              "category": "功法术法",
              "min_occurrences": 1,
              "note": "修仙术法词；武侠可改用绝学/奇功，都市可用本事/手段",
              "exemptions": ["各显神通", "神通广大"],
              "enabled": true
            }
          ]
        }
        ```
      
        ### 2.2 禁词规则（`rules/<name>.json`）
      
        ```json
        {
          "schema_version": "1.0",
          "version": "1.0.0",
          "rule_key": "rule:wuxia",
          "name": "武侠禁词规则",
          "description": "传统武侠题材跨题材防串味与战力尺度约束",
          "match_genres": ["武侠", "江湖", "古风武侠"],
          "ban_refs": [
            { "lexicon_key": "lexicon:xianxia", "mode": "hard_ban" },
            { "lexicon_key": "lexicon:urban_modern", "mode": "hard_ban" }
          ],
          "allow_refs": ["lexicon:wuxia"],
          "extra_terms": [
            {
              "term": "查克拉",
              "category": "异体系能量",
              "note": "日漫能量体系词；武侠请改用内力/真气",
              "exemptions": []
            }
          ],
          "scale_patterns": [
            {
              "term": "(?:一剑|一掌|一指).{0,6}(?:开山|裂地|断江|崩碎山岳|毁天灭地)",
              "category": "武侠战力尺度膨胀",
              "note": "传统武侠避免仙侠级地形破坏描写"
            }
          ],
          "exemptions": []
        }
        ```
      
        - `ban_refs`：仅可引用 `lexicon_type == "domain"` 的词库；元素为 `{ "lexicon_key": "lexicon:...", "mode": "hard_ban" | "warning_only" }`，向下兼容纯字符串简写（等价 `mode: "hard_ban"`）。
        - `allow_refs`：仅可引用 `lexicon_type == "domain"` 的词库。
        - `extra_terms`：归入 `hard_ban` 通道，受多题材 `allowed_terms` 放行覆盖；支持 `{ "term", "category"?, "note"?, "exemptions"?, "min_occurrences"? }` 对象，同时向下兼容纯字符串简写。
        - `scale_patterns`：预编译正则列表，归入 `hard_ban` 通道，受规则/项目级全局 `exemptions` 掩码保护；在 `zh-Hant` 模式下作用于 1:1 繁→简折叠副本。
      
        ### 2.3 权威简繁四分区对照库（`common/script_purity.json`）
      
        ```json
        {
          "schema_version": "1.0",
          "version": "1.0.0",
          "authority": "《通用规范汉字表》（2013）附件1《规范字与繁体字、异体字对照表》+ 港台通行繁体补齐",
          "description": "权威常用汉字简繁四分区对照库（严格双射表 + 纯繁独占多对一表 + 仅折叠多对一表 + 纯简独占多候选表）",
          "strict_pairs": {
            "劍": "剑",
            "靈": "灵",
            "眾": "众",
            "淨": "净",
            "強": "强"
          },
          "trad_only_to_simp": {
            "發": "发",
            "髮": "发",
            "當": "当",
            "噹": "当",
            "團": "团",
            "糰": "团",
            "後": "后",
            "雲": "云",
            "臺": "台",
            "係": "系",
            "繫": "系",
            "遊": "游",
            "註": "注",
            "衆": "众"
          },
          "fold_only_trad_to_simp": {
            "乾": "干",
            "藉": "借",
            "徵": "征",
            "瞭": "了",
            "麼": "么",
            "夥": "伙",
            "剋": "克"
          },
          "simp_only_to_trad_candidates": {
            "发": "發/髮",
            "当": "當/噹",
            "团": "團/糰",
            "历": "歷/曆",
            "钟": "鐘/鍾"
          }
        }
        ```
      
        - 运行时自动派生：
          - `hans_forbidden_map = strict_pairs | trad_only_to_simp`（`zh-Hans` 纯简体混写检出表）；
          - `hant_forbidden_map = {v: k for k, v in strict_pairs.items()} | simp_only_to_trad_candidates`（`zh-Hant` 纯繁体混写检出表）；
          - `t2s_fold_map = strict_pairs | trad_only_to_simp | fold_only_trad_to_simp`（`zh-Hant` 词库/豁免/正则扫描用全量繁→简 1:1 折叠表）。
        - 校验器强制数学不变量：
          1. `strict_pairs`、`trad_only_to_simp`、`fold_only_trad_to_simp` 的所有键与值均为长度 1 的单字符且 `k != v`；
          2. `simp_only_to_trad_candidates` 的所有键均为长度 1 的单字符，值为 `"/"` 分隔的非空多候选繁体单字串（至少 2 个互异单字且均 `!= k`，且每个候选繁体字均在 `trad_only_to_simp | fold_only_trad_to_simp` 中映射回 `k`）；
          3. 四张表的键集合两两互不相交；
          4. `strict_pairs` 严格双射（值集无重复）且键集与值集无交集；
          5. `strict_pairs` 的值集不与 `trad_only_to_simp`、`fold_only_trad_to_simp`、`simp_only_to_trad_candidates` 的键集相交。
      
        ### 2.4 热更新清单（`manifest.json`）
      
        ```json
        {
          "schema_version": "1.0",
          "package_version": "1.0.0",
          "generated_at": "2026-12-05T00:00:00Z",
          "lexicons": {
            "lexicon:xianxia": {
              "path": "lexicons/xianxia.json",
              "version": "1.0.0",
              "lexicon_type": "domain",
              "name": "修仙/仙侠词库",
              "term_count": 120,
              "sha256": "<64-hex>"
            }
          },
          "rules": {
            "rule:wuxia": {
              "path": "rules/wuxia.json",
              "version": "1.0.0",
              "name": "武侠禁词规则",
              "ref_count": 5,
              "sha256": "<64-hex>"
            }
          },
          "common": {
            "script_purity": {
              "path": "common/script_purity.json",
              "version": "1.0.0",
              "strict_pair_count": 2400,
              "trad_only_count": 300,
              "fold_only_count": 15,
              "simp_only_count": 40,
              "total_fold_count": 2715,
              "sha256": "<64-hex>"
            },
            "common_words_zh": {
              "path": "common/common_words_zh.txt",
              "version": "1.0.0",
              "word_count": 500,
              "sha256": "<64-hex>"
            }
          }
        }
        ```
      
        - `common_words_zh.version` 来源约定：解析 `common/common_words_zh.txt` 首行 `# version: <x.y.z>` 注释头；若未标注则默认回落为 `package_version`。
      
        ## 3. 目录结构
      
        ```text
        chinese-fiction-lexicons/
        ├── pyproject.toml                # Python >=3.10、零运行时依赖、pytest pythonpath=["."]
        ├── README.md
        ├── .gitignore                    # 忽略 .DS_Store / .venv / __pycache__ / .pytest_cache / .agent-work
        ├── manifest.json                 # 自动生成：全局版本与单文件 sha256/计数清单
        ├── cfl/                          # 零第三方运行时依赖的纯 Python 核心库
        │   ├── __init__.py
        │   ├── models.py                 # 数据结构定义
        │   ├── ac_automaton.py           # Aho-Corasick 自动机（支持多 payload 追加）+ 严格 1:1 归一化 + ASCII 边界 + 分域豁免掩码 + 最长包含去重
        │   ├── script_purity.py          # 权威简繁四分区对照库加载、混写检测与全量繁→简折叠
        │   ├── resolver.py               # 动态词库/规则加载、单向引用校验、四步合并管线与双层差集解析
        │   ├── scanner.py                # 统一本地扫描器（单章/目录批量扫描 + 冻结管线 + zh-Hant 三侧同步折叠）
        │   ├── importer.py               # .scel（动态 0x1540 拼音表定位）/ .dict.yaml / .txt / .csv / .json 解析与清洗预览
        │   ├── validator.py              # Schema、引用合法性、无 level 约束、正则编译、四表简繁不变量、跨词库重叠审计
        │   └── manifest.py               # 确定性幂等 manifest.json 生成与 --check 校验
        ├── lexicons/                     # 首批 8 个高纯度内置词库（7 个 domain + 1 个 style_warnings）
        ├── rules/                        # 首批 5 套预设题材禁词规则（支持自由扩展新文件）
        ├── common/                       # script_purity.json、common_words_zh.txt 及简繁构建源数据
        ├── tools/                        # check_text.py / import_ime.py / validate.py / build_manifest.py / build_script_purity.py / enrich_notes.py
        └── tests/                        # 完整 pytest 自动化测试套件
        ```
      
        ## 4. 全局约束与 CLI 退出码约定
      
        - **运行时零第三方依赖**：Python 3.10+ 标准库即可运行全部核心能力与 CLI；开发测试环境使用独立虚拟环境（如 `uv venv -p 3.12 && uv pip install -e ".[dev]"`，依赖 `pytest`）。
        - **严格脱敏**：任何词库、规则、测试样例与文档中不得包含特定私人小说书名或专有角色名。
        - **确定性序列化**：所有 JSON 文件统一 UTF-8 无 BOM、`ensure_ascii=False`、2 空格缩进、确定性排序，确保 Git diff 清晰可读。
        - **CLI 退出码约定（`tools/check_text.py`）**：
          - `0`：扫描通过（无 `hard_ban` 命中且无 `script_hits`；仅有 `warnings` 时仍返回 `0`，避免误阻断）；
          - `1`：存在 `hard_ban` 命中或 `script_hits` 简繁混写；
          - `2`：参数错误、文件不存在或配置/规则加载失败。
