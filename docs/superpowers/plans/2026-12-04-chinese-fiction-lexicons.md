- [ ] - # chinese-fiction-lexicons Implementation Plan (Revised v2 — 2026-12-05)
  
    > **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended, especially for parallel execution of Tasks 4–11) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
  
    **Goal:** Build the standalone `chinese-fiction-lexicons` repository — a zero-runtime-dependency Chinese fiction lexicon data & local scanning foundation with neutral domain lexicons, reference-based ban rules, authoritative four-partition script-purity checking (generated deterministically from 《通用规范汉字表》附件 1 + HK/TW standard traditional variants), native IME importer (`.scel`/`.dict.yaml`/`.txt`/`.csv`/`.json`), validator, deterministic hot-update `manifest.json` builder, and CLI tools.
  
    **Architecture:** Clean separation between declarative UTF-8 JSON data (`lexicons/`, `rules/`, `common/`, `manifest.json`) and a pure-Python standard-library package (`cfl/`) wrapped by thin CLIs (`tools/`). All text scanning runs locally via a pure-Python Aho-Corasick automaton ($O(L + K)$, multi-payload per normalized pattern) with strict 1:1 length-preserving NFKC + ASCII-only lowercase + synchronized `t2s_fold_map` normalization across text, literal patterns, exemptions, and regex/scale_patterns under `zh-Hant`, refined ASCII word boundaries, frozen per-channel execution pipeline (`match → ASCII boundary → scoped exemptions → min_occurrences → same-span merge → per-channel dedupe`), and authoritative four-partition script-purity checking — strictly zero LLM tokens during scanning.
  
    **Tech Stack:** Python 3.10+ (standard library only for runtime; dev/test via `uv venv -p 3.12 && uv pip install -e ".[dev]"` with `pytest`), UTF-8 JSON / plain text data packs.
  
    **Spec:** `docs/superpowers/specs/2026-12-04-chinese-fiction-lexicons-design.md` (Revised v2 — 2026-12-05)
  
    ---
  
    ## Global Constraints
  
    - Runtime code in `cfl/` and `tools/` MUST use Python 3.10+ standard library only (zero third-party runtime dependencies).
    - Development & test commands run inside the isolated virtualenv (`.venv/bin/pytest`, `.venv/bin/python`) configured via `uv venv -p 3.12 && uv pip install -e ".[dev]"`.
    - Strictly desensitized: zero private novel titles or character names anywhere in lexicons, rules, docs, or tests.
    - Neutral domain lexicons (`lexicon_type = "domain"`) MUST NOT store `level` on entries; enforcement mode (`hard_ban` vs `warning_only`) is controlled by `ban_refs[].mode` in `rules/*.json`; JSON files always declare `"schema_version": "1.0"`.
    - Single-direction DAG: `rule:*` may only reference existing `lexicon:*` with `lexicon_type == "domain"`; referencing `rule:*`, `lexicon_type == "warning"`, or missing keys must raise `ValueError` in resolver and fail `validate.py`.
    - Deterministic 4-step rule merge & term-level allow precedence: `merge ban_refs (hard_ban > warning_only) → subtract disabled_ban_refs → merge extra_ban_refs → subtract allow_refs`; `effective_banned_terms = banned_terms - allowed_terms` applies to domain entries & rule `extra_terms`, while caller `extra_forbidden_terms` overrides `allowed_terms`.
    - Strict 1:1 normalization invariant: `len(normalize_text_1to1(text, char_map)) == len(text)` for ALL Unicode strings (including `……`, `™`, `ﬁ`, `½`, `㈱`, `İ`); AC automaton normalizes patterns with the same `char_map` on insert, appends all payloads for duplicate normalized patterns, and preserves original `term` in `MatchHit`.
    - Frozen per-channel pipeline: `AC/Regex raw hits → ASCII boundary check → scoped exemptions → min_occurrences filter → same-span multi-lexicon merge → channel-separated dedupe_contained_hits`.
    - Zero LLM calls during scanning (`cfl/scanner.py` / `tools/check_text.py`); `tools/enrich_notes.py` is strictly opt-in, one-time, atomic per batch, timeout-bounded, never logs API keys, and only fills empty `note` fields.
    - All JSON files serialized with `encoding="utf-8"`, `ensure_ascii=False`, `indent=2`, deterministic ordering; `manifest.json` generation is idempotent (preserves `generated_at` when content/hashes are unchanged).
    - Dynamic discovery: dropping a new `lexicons/<name>.json` or `rules/<name>.json` works automatically without code edits.
  
    ## Review Focus
  
    1. **Strict 1:1 normalization, multi-payload AC & ASCII boundary precision:** `……` (`U+2026`), `™`, `ﬁ`, `İ` MUST NOT shift span offsets; `"ＫＰＩ"` matches `"KPI"`, `"HP100"` matches `"HP"`, while `"mail"`/`"PHP"`/`"25G"`/`"15GB"`/`"C+++"` MUST NOT trigger `"AI"`/`"HP"`/`"5G"`/`"C++"`, and `"MP3"`/`"MP4"` MUST NOT trigger `"MP"`; duplicate normalized patterns retain all payloads (Tasks 1 & 10).
    2. **Frozen pipeline order, scoped exemptions & channel-separated dedup:** an under-threshold long term (`min_occurrences: 3`, occurring once) MUST NEVER swallow a valid short term (`min_occurrences: 1`); term-specific `entry.exemptions` only suppresses its own `term`; `warning_only`/`style_warnings` long matches MUST NEVER swallow `hard_ban` short matches; same-span same-term multi-lexicon hits merge cleanly (Tasks 1 & 3).
    3. **Authoritative four-partition script purity & three-side synchronized `zh-Hant` scanning:** built reproducibly via `tools/build_script_purity.py` from 《通用规范汉字表》（2013）附件 1 + HK/TW standard traditional variants; `zh-Hans` catches `strict_pairs | trad_only_to_simp` (`雲`/`發`/`遊`/`眾`/`淨`), `zh-Hant` catches `strict_pairs.values() | simp_only_to_trad_candidates` (`剑`/`灵`/`发`/`当`/`团`/`历`/`钟`) with zero false positives on legitimate Traditional words (`人云亦云`/`皇后`/`游泳`/`制度`/`建筑`) and Simplified-legal words (`乾坤`/`狼藉`/`瞭望`/`挨剋`); under `zh-Hant`, literal patterns (`乾坤袋`/`瞭望塔`), exemptions (`各显神通` on `各顯神通`), and `regex`/`scale_patterns` (`一劍開山`) ALL fold synchronously with exact original Traditional spans (Tasks 2, 3, 12).
    4. **Multi-genre resolution, 4-step merge & warning-pack wiring:** `"都市修仙"` merges urban + xianxia with `allow_refs` winning; `disabled_ban_refs + extra_ban_refs(warning_only)` cleanly downgrades hard_ban to warning_only; rule `extra_terms` respects `allowed_terms` while caller `extra_forbidden_terms` overrides it; `ResolvedPlan.warning_packs` feeds `CompiledScanner` cleanly and rules cannot reference `warning` lexicons (Tasks 3, 12, 14).
    5. **Defensive `.scel` parsing, full validation & deterministic manifest:** `.scel` reads `u32` `pinyin_count` at `0x1540` and parses `pinyin_count` records from `0x1544` to dynamically reach word table start (supporting header byte 4 `0x00`/`0x44`/`0x45`, 50 MB size limit, bounds checks raising `ValueError`); `validate.py` catches all schema/DAG/4-partition invariant violations; `build_manifest.py` reads `# version:` from `common_words_zh.txt` and is byte-identical across repeated runs (Tasks 13 & 14).
  
    ---
  
    ## Phase 1: Zero-Dependency Core Engine (Sequential)
  
    ### Task 1: Project Scaffold, Data Models & Aho-Corasick Automaton
  
    **Files:**
    - Create: `pyproject.toml`
    - Create: `.gitignore`
    - Create: `README.md`
    - Create: `cfl/__init__.py`
    - Create: `cfl/models.py`
    - Create: `cfl/ac_automaton.py`
    - Test: `tests/test_ac_automaton.py`
  
    **Interfaces:**
    - Consumes: Python stdlib (`dataclasses`, `unicodedata`, `collections`, `re`)
    - Produces:
      - `cfl.models`: `LexiconEntry` (no `level`), `LexiconPack`, `BanRef`, `ScalePattern`, `BanRule`, `MatchHit`, `ScriptHit`, `ScanReport`, `ImportPreviewItem`, `ImportPreviewResult`
      - `cfl.ac_automaton`: `normalize_text_1to1(text: str, char_map: dict[str, str] | None = None, *, fold_ascii_case: bool = True) -> str`, `is_ascii_word(term: str) -> bool`, `check_ascii_boundary(norm_text: str, start: int, end: int, norm_term: str) -> bool`, `AhoCorasickMatcher(patterns: Iterable[tuple[str, Any]], *, char_map: dict[str, str] | None = None)` with `.iter_matches(text: str, *, normalized: str | None = None) -> list[tuple[int, int, str, Any]]`, `filter_exempt_spans(hits, exempt_spans) -> list[tuple[int, int, str, Any]]` (where `exempt_spans` carries `(start, end, target_term: str | None)`), `dedupe_contained_hits(hits) -> list[tuple[int, int, str, Any]]`
  
    - [ ] **Step 1: Initialize git repo & isolated Python 3.12 virtualenv, write scaffold**
      - Run `git init` (standard git CLI, no git MCP).
      - Create `.gitignore` ignoring `.DS_Store`, `.venv/`, `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.agent-work/`, `dist/`, `*.egg-info/`.
      - Create `pyproject.toml` with `requires-python = ">=3.10"`, empty runtime `dependencies = []`, `[project.optional-dependencies] dev = ["pytest>=8.0"]`, and `[tool.pytest.ini_options] pythonpath = ["."]`.
      - Create `README.md` (documenting architecture, AIFictionForge downstream contract mapping, and CLI usage) and `cfl/__init__.py`.
      - Run `uv venv -p 3.12 && uv pip install -e ".[dev]"`.
  
    - [ ] **Step 2: Write failing tests in `tests/test_ac_automaton.py`**
      - Offset preservation regression: strings containing `……`, `™`, `ﬁ`, `½`, `㈱`, `İ` verify `len(norm) == len(text)` and exact `(start, end)` slicing back to original text.
      - Pattern-side normalization & `char_map` folding: `"KPI"` matches `"ＫＰＩ"` / `"kpi"` and outputs original `"KPI"`; passing `char_map={"乾": "干"}` matches `"乾坤袋"` on folded text while keeping original `"乾坤袋"`.
      - Multi-payload retention: inserting `[("法宝", "lexicon:a"), ("法宝", "lexicon:b")]` returns BOTH payloads at the same `(start, end)` without overwriting.
      - ASCII boundary checks: `"AI"` does not match `"mail"`, `"HP"` does not match `"PHP"` but matches `"HP100"`, `"5G"` does not match `"25G"` or `"15GB"`, `"996"` does not match `"1996"`, `"C++"` matches `"用C++开发"` and does not match `"C+++"`.
      - Scoped exemptions: global exemption `(start, end, None)` suppresses all terms in span; term-specific exemption `(start, end, "神通")` suppresses `"神通"` in `"各显神通"` without suppressing another banned term overlapping the same region.
      - Longest-match containment dedup: `"祭出本命法宝"` reports only `"本命法宝"` instead of `["本命法宝", "法宝"]`.
      - End-to-end performance benchmark (including `normalize_text_1to1`): 20,000 patterns over ~5,000 CJK chars completes in `< 50 ms` (use generous CI ceiling e.g. `< 150 ms` in assertion while logging exact ms).
  
    - [ ] **Step 3: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_ac_automaton.py -v`
      - Expected: FAIL with `ModuleNotFoundError` / `ImportError`.
  
    - [ ] **Step 4: Implement `cfl/models.py` and `cfl/ac_automaton.py`**
      - Implement strict 1:1 `normalize_text_1to1` (per-char NFKC applied ONLY if `len(folded) == 1`; optional ASCII `A-Z` only lowercasing via `fold_ascii_case`; optional 1:1 `char_map`).
      - Implement pure-Python Trie + BFS failure links in `AhoCorasickMatcher`; normalize pattern with `normalize_text_1to1(term, char_map)` on insert while keeping original `term`; **append** payloads on duplicate normalized patterns; only `extend` output list when `out[fail[u]]` is non-empty.
      - Implement refined ASCII boundary check, scoped `filter_exempt_spans`, and `dedupe_contained_hits`.
  
    - [ ] **Step 5: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_ac_automaton.py -v`
      - Expected: PASS.
  
    - [ ] **Step 6: Commit Task 1**
      - Commit: `feat: scaffold chinese-fiction-lexicons and implement strict 1:1 Aho-Corasick matcher`
  
    ---
  
    ### Task 2: Authoritative Four-Partition Script Purity Builder, Table & Checker (`《通用规范汉字表》` 四分区对照库)
  
    **Files:**
    - Create: `tools/build_script_purity.py`
    - Create: `common/script_purity.json` (generated deterministically by `tools/build_script_purity.py` from authoritative structured source data + explicit HK/TW variant & `simp_only_to_trad_candidates` override lists)
    - Create: `cfl/script_purity.py`
    - Test: `tests/test_script_purity.py`
  
    **Interfaces:**
    - Consumes: `cfl.models.ScriptHit`, `cfl.ac_automaton.AhoCorasickMatcher`
    - Produces:
      - `cfl.script_purity.load_script_purity_maps(path: Path | None = None) -> ScriptPurityMaps` (exposing `strict_pairs`, `trad_only_to_simp`, `fold_only_trad_to_simp`, `simp_only_to_trad_candidates`, plus derived `hans_forbidden_map`, `hant_forbidden_map`, `t2s_fold_map`)
      - `cfl.script_purity.check_script_purity(text: str, *, mode: str = "zh-Hans", maps: ScriptPurityMaps | None = None, exemptions: Iterable[str] = ()) -> list[ScriptHit]`
      - `tools/build_script_purity.py`: reproducible stdlib builder producing deterministic `common/script_purity.json` and asserting all four-partition mathematical invariants before writing.
  
    - [ ] **Step 1: Write failing tests in `tests/test_script_purity.py`**
      - Mathematical invariants on `common/script_purity.json`:
        - All keys of all 4 tables are single chars (`len == 1`); values of first 3 tables are single chars with `k != v`.
        - Values of `simp_only_to_trad_candidates` are `"/"`-delimited strings of >= 2 distinct single chars, each `!= k` and present in `trad_only_to_simp | fold_only_trad_to_simp` mapping back to `k`.
        - Key sets of all 4 tables are pairwise disjoint.
        - `strict_pairs` is strictly bijective (`len(set(values)) == len(strict_pairs)`) and `set(strict_pairs.keys()).isdisjoint(set(strict_pairs.values()))`.
        - `set(strict_pairs.values())` is disjoint from `set(trad_only_to_simp.keys()) | set(fold_only_trad_to_simp.keys()) | set(simp_only_to_trad_candidates.keys())`.
        - Coverage sanity: `len(strict_pairs) >= 2000`, `len(trad_only_to_simp) >= 200`, `len(simp_only_to_trad_candidates) >= 30`, `len(t2s_fold_map) >= 2500`.
      - `zh-Hans` mode catches both `strict_pairs` (`劍`/`靈`/`眾`/`淨`/`強`) and `trad_only_to_simp` (`雲`/`發`/`後`/`遊`/`註`), while NOT flagging `fold_only_trad_to_simp` in Simplified-legal contexts (`乾坤`/`狼藉`/`瞭望`/`挨剋`).
      - `zh-Hant` mode catches BOTH `strict_pairs` Simplified chars (`剑`/`灵`/`众`/`净`/`强`) AND `simp_only_to_trad_candidates` Simplified errors (`发`/`当`/`团`/`历`/`钟`, asserting multi-candidate suggestion like `"發/髮"`), while producing ZERO false positives on `"人云亦云、皇后游泳、制度建筑、注意乾坤、一片狼藉"`.
      - `t2s_fold_map` accurately folds `"風雲再起、系統發動、電視臺手錶、遊戲追蹤、乾坤復甦"` → `"风云再起、系统发动、电视台手表、游戏追踪、干坤复苏"`.
      - `mode="off"` returns `[]`; exemptions suppress hits inside exempt spans; context snippets & exact indices verified.
  
    - [ ] **Step 2: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_script_purity.py -v`
      - Expected: FAIL with `ModuleNotFoundError`.
  
    - [ ] **Step 3: Implement reproducible `tools/build_script_purity.py`, generate `common/script_purity.json`, and implement `cfl/script_purity.py`**
      - Do NOT hand-type 2,700+ mappings from memory: build `tools/build_script_purity.py` to parse authoritative structured 《通用规范汉字表》（2013）附件 1 data (2,546 normative chars / 2,574 traditional chars, 96 multi-to-one groups distinguishing `~`-bearing vs non-`~` groups, and partial-meaning non-simplified footnotes including `乾/藉/徵/瞭/麼/夥/剋`) merged with explicit curated HK/TW `[...]` variant overrides and `simp_only_to_trad_candidates` rules, emitting deterministic `common/script_purity.json`.
      - Verify `("雲", "云")` is in `trad_only_to_simp` (NOT `strict_pairs`), `("發", "发")` / `("髮", "发")` are in `trad_only_to_simp` with `("发", "發/髮")` in `simp_only_to_trad_candidates`, and `("剋", "克")` is in `fold_only_trad_to_simp`.
      - Implement `load_script_purity_maps` and `check_script_purity` with exemption masking and context snippets.
  
    - [ ] **Step 4: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_script_purity.py -v`
      - Expected: PASS.
  
    - [ ] **Step 5: Commit Task 2**
      - Commit: `feat: add reproducible authoritative four-partition script-purity builder, map and checker`
  
    ---
  
    ### Task 3: DAG Rule Resolver & Local Scanner (Decoupled Core Engine)
  
    **Files:**
    - Create: `cfl/resolver.py`
    - Create: `cfl/scanner.py`
    - Test: `tests/test_resolver_and_scanner.py`
  
    **Interfaces:**
    - Consumes: `cfl.models`, `cfl.ac_automaton`, `cfl.script_purity`
    - Produces:
      - `cfl.resolver`: `LexiconRegistry.from_dirs(root_dir: Path, extra_dirs: Iterable[Path] = ()) -> LexiconRegistry`, `ResolvedPlan` (explicitly carrying `warning_packs: list[LexiconPack]`), `resolve_rules(registry, *, genre: str = "", rule_keys: Iterable[str] | None = None, disabled_ban_refs: Iterable[str] = (), extra_ban_refs: Iterable[BanRef | dict | str] = (), extra_forbidden_terms: Iterable[str | dict] = (), exempt_terms: Iterable[str] = ()) -> ResolvedPlan`
      - `cfl.scanner`: `CompiledScanner.from_plan(plan: ResolvedPlan, *, include_style_warnings: bool = True, script_mode: str = "zh-Hans", script_maps: ScriptPurityMaps | None = None) -> CompiledScanner`, `.scan_text(text: str, *, label: str = "") -> ScanReport`, `.scan_directory(dir_path: Path, *, pattern: str = "*.txt") -> list[ScanReport]`
  
    - [ ] **Step 1: Write failing fixture-based tests in `tests/test_resolver_and_scanner.py`**
      - Use `tmp_path` synthetic fixtures (fully decoupled from real curated lexicons) to test:
        - Dynamic directory discovery (`root_dir + extra_dirs`).
        - DAG & type enforcement: `ban_refs`/`allow_refs` referencing `rule:*`, `lexicon_type == "warning"`, or missing `lexicon:*` raises `ValueError`.
        - Multi-genre matching (`match_genres` case/whitespace-insensitive substring), explicit `rule_keys` override, and empty/unmatched genre returning zero bans.
        - Exact 4-step merge pipeline:
          - `disabled_ban_refs` + `extra_ban_refs(mode="warning_only")` cleanly downgrades a default `hard_ban` lexicon to `warning_only`.
          - `allow_refs` always overrides both rule `ban_refs` and `extra_ban_refs`.
          - Rule `extra_terms` IS suppressed by `allowed_terms`, while caller `extra_forbidden_terms` is NOT suppressed by `allowed_terms`.
          - Term-level `banned_terms - allowed_terms` works for both `literal` and `regex`.
        - `ResolvedPlan.warning_packs` feeds `CompiledScanner.from_plan(plan, include_style_warnings=True/False)` without needing `registry`.
        - **Frozen pipeline order regression:** a long term A (`min_occurrences: 3`, appearing once) containing short term B (`min_occurrences: 1`) MUST NOT swallow B.
        - **Cross-channel dedup isolation:** a `warning_only` or `style_warnings` long match containing a `hard_ban` short match MUST NOT suppress the `hard_ban` hit.
        - Same-span same-term multi-lexicon merge preserves all sources and prefers non-empty `note`.
        - **Three-side synchronized `zh-Hant` scanning:**
          - Multi-to-one words (`系統`/`發動`/`手錶`/`電視臺`) AND `fold_only` words (`乾坤袋`/`瞭望塔`) hit Simplified lexicon entries with exact Traditional spans and zero `script_hits`.
          - Simplified `exemptions` (`各显神通`) suppress `神通` in Traditional text `"八仙過海各顯神通"`.
          - Simplified `scale_patterns` & `regex` entries (`一剑.{0,4}开山`) match Traditional text `"一劍開山"` with exact Traditional spans.
  
    - [ ] **Step 2: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_resolver_and_scanner.py -v`
      - Expected: FAIL with `ModuleNotFoundError`.
  
    - [ ] **Step 3: Implement `cfl/resolver.py` and `cfl/scanner.py`**
      - Implement exact 4-step rule merge, `warning_packs` propagation, `extra_terms` vs `extra_forbidden_terms` override boundary, frozen per-channel execution pipeline, and three-side synchronized `t2s_fold_map` scanning (literal patterns, exemptions, input text, and case-preserving 1:1 folded text for `regex` & `scale_patterns`).
  
    - [ ] **Step 4: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_resolver_and_scanner.py -v`
      - Expected: PASS.
  
    - [ ] **Step 5: Commit Task 3**
      - Commit: `feat: implement DAG rule resolver and synchronized local scanner`
  
    ---
  
    ## Phase 2: Eight High-Purity Curated Lexicons (One Independent Task per Lexicon — Parallelizable)
  
    > **Shared Standard for Tasks 4–10 (`lexicon_type = "domain"`):**
    > - Strictly conforms to **Spec §2.1** (`"schema_version": "1.0"`, `"lexicon_type": "domain"`, **NO `level` field on any entry**).
    > - 60–150+ high-precision, unambiguous genre terms organized by `category`, each with a concise cross-genre replacement `note`, idiom/false-positive `exemptions` where needed, and `enabled: true`.
    > - Zero private novel titles or character names.
    > - Deterministic UTF-8 JSON (`ensure_ascii=False`, `indent=2`).
    > - Each task adds a dedicated lexicon smoke/precision test verifying JSON schema validity, absence of `level`, term count, positive detection, and zero false positives on idiomatic/boundary sentences.
  
    ### Task 4: 武侠词库 (`lexicons/wuxia.json`)
    - **Files:** Create `lexicons/wuxia.json`, Create `tests/test_lexicon_wuxia.py`
    - **Scope:** 内功心法、江湖门派、招式轻功、兵器暗器、江湖称谓与规矩（避开与修仙/历史高度模糊的日常词）。
    - [ ] **Step 1:** Author `lexicons/wuxia.json` (80–120+ terms, categorized, with cross-genre `note` & `exemptions`).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_wuxia.py -v` (Spec §2.1 conformance, no `level`, positive hits, idiom non-false-positives).
    - [ ] **Step 3:** Commit `feat(lexicons): add curated wuxia domain lexicon`.
  
    ### Task 5: 修仙/仙侠词库 (`lexicons/xianxia.json`)
    - **Files:** Create `lexicons/xianxia.json`, Create `tests/test_lexicon_xianxia.py`
    - **Scope:** 灵气境界（炼气/筑基/金丹/元婴/化神/渡劫等）、法宝丹药（含「乾坤袋」等测试同步折叠边界词）、宗门秘境、术法神通（内置「各显神通」「神通广大」「灵丹妙药」等豁免）。
    - [ ] **Step 1:** Author `lexicons/xianxia.json` (90–140+ terms).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_xianxia.py -v`.
    - [ ] **Step 3:** Commit `feat(lexicons): add curated xianxia domain lexicon`.
  
    ### Task 6: 玄幻/西幻词库 (`lexicons/xuanhuan.json`)
    - **Files:** Create `lexicons/xuanhuan.json`, Create `tests/test_lexicon_xuanhuan.py`
    - **Scope:** 斗气/魔力/斗技/魔法体系、血脉领域、异界种族与职业（魔导师/骑士团/精灵族/魔晶等，清晰区分于 `xianxia`）。
    - [ ] **Step 1:** Author `lexicons/xuanhuan.json` (70–120+ terms).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_xuanhuan.py -v`.
    - [ ] **Step 3:** Commit `feat(lexicons): add curated xuanhuan domain lexicon`.
  
    ### Task 7: 都市现代词库 (`lexicons/urban_modern.json`)
    - **Files:** Create `lexicons/urban_modern.json`, Create `tests/test_lexicon_urban_modern.py`
    - **Scope:** 电子通讯（手机/微信/二维码/WiFi/5G）、职场金融（KPI/PPT/996/董事会/股票）、现代交通与生活器具（高铁/红绿灯/电梯/空调/手表/电视台）。
    - [ ] **Step 1:** Author `lexicons/urban_modern.json` (100–150+ terms, including ASCII words `KPI`/`PPT`/`5G`/`996`/`WiFi`).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_urban_modern.py -v` (including ASCII boundary checks).
    - [ ] **Step 3:** Commit `feat(lexicons): add curated urban_modern domain lexicon`.
  
    ### Task 8: 历史古风词库 (`lexicons/historical.json`)
    - **Files:** Create `lexicons/historical.json`, Create `tests/test_lexicon_historical.py`
    - **Scope:** 官制朝堂（尚书省/御史台/翰林院/锦衣卫）、礼法称谓（微臣/奴婢/圣旨/册封）、古代器物货币历法（驿站/铜钱/银票/更漏/宣纸，规避现代通用词误报）。
    - [ ] **Step 1:** Author `lexicons/historical.json` (70–120+ terms).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_historical.py -v`.
    - [ ] **Step 3:** Commit `feat(lexicons): add curated historical domain lexicon`.
  
    ### Task 9: 科幻词库 (`lexicons/scifi.json`)
    - **Files:** Create `lexicons/scifi.json`, Create `tests/test_lexicon_scifi.py`
    - **Scope:** 星际航行（跃迁引擎/曲率驱动/虫洞/星舰）、人工智能与赛博（神经网络/义体/脑机接口/全息投影）、高能武器与生物科技（反物质/纳米机器人/克隆舱）。
    - [ ] **Step 1:** Author `lexicons/scifi.json` (80–130+ terms).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_scifi.py -v`.
    - [ ] **Step 3:** Commit `feat(lexicons): add curated scifi domain lexicon`.
  
    ### Task 10: 游戏/系统流词库 (`lexicons/gamelit.json`)
    - **Files:** Create `lexicons/gamelit.json`, Create `tests/test_lexicon_gamelit.py`
    - **Scope:** 属性面板与系统提示（属性面板/经验值/升级提示/技能树/冷却时间）、副本机制（副本/Boss/NPC/掉落/红名/排行榜）、ASCII 术语（`HP`/`MP`/`Buff`/`Debuff`/`DPS`/`EXP`）。**必须为 `MP` 显式配置 `exemptions: ["MP3", "MP4"]`**，防止现代文误报。
    - [ ] **Step 1:** Author `lexicons/gamelit.json` (70–120+ terms, with `MP` exemptions `["MP3", "MP4"]`).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_gamelit.py -v` (including `HP` vs `PHP`/`HP100`, and `MP` NOT triggering on `"MP3"`/`"MP4"`).
    - [ ] **Step 3:** Commit `feat(lexicons): add curated gamelit domain lexicon`.
  
    ### Task 11: 跨题材风格预警库 (`lexicons/style_warnings.json`)
    - **Files:** Create `lexicons/style_warnings.json`, Create `tests/test_lexicon_style_warnings.py`
    - **Scope:** `"schema_version": "1.0"`, `"lexicon_type": "warning"`。包含机械对话标签（如 `淡淡道` `min_occurrences: 3`、`冷笑道`、`沉声道`）、高频网文套话（`倒吸一口凉气`、`恐怖如斯`、`嘴角勾起一抹弧度`）与常见翻译腔。
    - [ ] **Step 1:** Author `lexicons/style_warnings.json` (60–100+ terms with tuned `min_occurrences` and revision `note`).
    - [ ] **Step 2:** Write and run `.venv/bin/pytest tests/test_lexicon_style_warnings.py -v` (verify `min_occurrences` threshold behavior and warning-channel routing).
    - [ ] **Step 3:** Commit `feat(lexicons): add cross-genre style_warnings lexicon`.
  
    ---
  
    ## Phase 3: Preset Ban Rules & Real-Repo Integration
  
    ### Task 12: Five Preset Ban Rules & End-to-End Integration Suite
  
    **Files:**
    - Create: `rules/wuxia.json`
    - Create: `rules/urban.json`
    - Create: `rules/historical.json`
    - Create: `rules/xianxia.json`
    - Create: `rules/scifi.json`
    - Test: `tests/test_real_repo_integration.py`
  
    - [ ] **Step 1: Author the 5 preset ban rules (`rules/*.json`)**
      - Strictly conforms to **Spec §2.2** (`"schema_version": "1.0"`) with calibrated `match_genres`, `ban_refs` (`mode: "hard_ban"` or `"warning_only"`, domain lexicons only), `allow_refs`, `extra_terms`, `scale_patterns`, and `exemptions`.
    - [ ] **Step 2: Write end-to-end tests in `tests/test_real_repo_integration.py`**
      - Verify single-genre scans (`武侠`, `都市`, `历史`, `修仙`, `科幻`) catch cross-genre hits, respect idiom exemptions (`各显神通`), trigger `scale_patterns`, and route `style_warnings` (`淡淡道` ×3) to `warnings`.
      - Verify compound genre `"都市修仙"` allows both `lexicon:urban_modern` and `lexicon:xianxia` while still banning `lexicon:scifi`.
      - Verify pure Traditional (`script_mode="zh-Hant"`) chapter containing multi-to-one, HK/TW variant, `fold_only`, exemption & scale patterns (`靈氣`/`築基`/`系統`/`發動`/`復甦`/`手錶`/`電視臺`/`遊戲追蹤`/`乾坤袋`/`各顯神通`/`一劍開山`) yields zero `script_hits`, exempts `各顯神通`, and 100% catches all banned Simplified lexicon entries & `scale_patterns` with exact Traditional `matched_text` spans; also verify mixing `"发"`/`"当"`/`"团"` into Traditional text produces `script_hits`.
      - Verify empty genre safety and `disabled_ban_refs + extra_ban_refs(warning_only)` downgrade routing.
    - [ ] **Step 3: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_real_repo_integration.py -v`
      - Expected: PASS.
    - [ ] **Step 4: Commit Task 12**
      - Commit: `feat(rules): add five preset genre ban rules and end-to-end integration tests`
  
    ---
  
    ## Phase 4: Importer, Validator, Manifest & CLI Tools
  
    ### Task 13: Native IME Lexicon Importer & Cleaner
  
    **Files:**
    - Create: `common/common_words_zh.txt` (leading header `# version: 1.0.0`)
    - Create: `cfl/importer.py`
    - Create: `tools/import_ime.py`
    - Test: `tests/test_importer.py`
  
    **Interfaces:**
    - Consumes: `cfl.models` (`ImportPreviewItem`, `ImportPreviewResult`, `LexiconEntry`, `LexiconPack`)
    - Produces:
      - `cfl.importer`: `parse_scel_bytes(data: bytes, *, max_bytes: int = 50 * 1024 * 1024) -> tuple[str, list[str]]`, `parse_rime_dict_yaml(text: str) -> list[str]`, `parse_plain_txt(text: str) -> list[tuple[str, str]]`, `preview_import(raw_terms, *, existing_terms=set(), common_words=None, max_len=12) -> ImportPreviewResult`, `commit_import_to_lexicon(path: Path, items, *, lexicon_key: str, name: str, description: str = "") -> int`
  
    - [ ] **Step 1: Write failing tests in `tests/test_importer.py`**
      - Synthetic `.scel` builder testing header byte 4 variants (`0x00`, `0x44`, `0x45`), reading `u32` `pinyin_count` at `0x1540` and sequentially scanning `pinyin_count` records `(idx:u16, py_len:u16, utf16le[py_len])` from `0x1544` to reach BOTH standard `0x2628` and non-standard word-table offsets; truncated/corrupt/bad-`pinyin_count`/oversized payloads raising `ValueError`.
      - Rime `.dict.yaml` header/comment/pinyin stripping; `.txt`/`.csv`/`.json` parsing.
      - Cleaning preview: dedup, single-char / pure-digit / punctuation / `>12` char filtering, common-word flagging.
      - **Spec §2.1** (`"schema_version": "1.0"`) deterministic JSON creation & merge (ensuring no `level` written on domain entries).
    - [ ] **Step 2: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_importer.py -v`
      - Expected: FAIL with `ModuleNotFoundError`.
    - [ ] **Step 3: Create `common/common_words_zh.txt` (with leading `# version: 1.0.0` header and ~500 high-frequency cross-genre everyday words), implement `cfl/importer.py` and `tools/import_ime.py`**
    - [ ] **Step 4: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_importer.py -v`
      - Expected: PASS.
    - [ ] **Step 5: Commit Task 13**
      - Commit: `feat: add native IME lexicon importer (.scel/.dict.yaml/.txt/.csv/.json) and cleaner`
  
    ---
  
    ### Task 14: Repository Validator & Deterministic Hot-Update `manifest.json` Builder
  
    **Files:**
    - Create: `cfl/validator.py`
    - Create: `cfl/manifest.py`
    - Create: `tools/validate.py`
    - Create: `tools/build_manifest.py`
    - Create: `manifest.json`
    - Test: `tests/test_validator_and_manifest.py`
  
    **Interfaces:**
    - Consumes: `cfl.resolver`, `cfl.models`, `cfl.script_purity`
    - Produces:
      - `cfl.validator.validate_repository(root_dir: Path) -> tuple[list[str], list[str]]` (returns `(errors, warnings)`)
      - `cfl.manifest.build_manifest(root_dir: Path, *, package_version: str = "1.0.0", generated_at: str | None = None) -> dict`
      - `cfl.manifest.check_manifest(root_dir: Path) -> list[str]` (compares everything except `generated_at`)
      - `cfl.manifest.write_manifest(root_dir: Path, *, package_version: str = "1.0.0") -> Path` (preserves existing `generated_at` when content/hashes unchanged)
  
    - [ ] **Step 1: Write failing tests in `tests/test_validator_and_manifest.py`**
      - `validate_repository(ROOT)` passes with `errors == []`.
      - Negative cases caught as errors: missing `lexicon:*` ref, `rule:*` ref or `lexicon_type == "warning"` ref in `ban_refs`/`allow_refs`, `level` field present on a `domain` lexicon entry, invalid `mode`, uncompilable `regex` or `scale_patterns`, empty/whitespace-padded `term`, normalized duplicate terms inside a lexicon, `min_occurrences < 1`, and `script_purity.json` four-partition invariant violations.
      - Cross-lexicon overlapping terms reported in `warnings`.
      - `manifest.json` schema & per-file 64-hex `sha256` verification (including `simp_only_count` in `common.script_purity` and `# version:` parsing for `common.common_words_zh`); calling `write_manifest` twice produces byte-identical output (preserves `generated_at`); `check_manifest` ignores `generated_at` differences and detects any tampered file hash.
    - [ ] **Step 2: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_validator_and_manifest.py -v`
      - Expected: FAIL with `ModuleNotFoundError`.
    - [ ] **Step 3: Implement `cfl/validator.py`, `cfl/manifest.py`, `tools/validate.py`, `tools/build_manifest.py`, and generate `manifest.json`**
      - Run `.venv/bin/python tools/validate.py` and `.venv/bin/python tools/build_manifest.py`.
    - [ ] **Step 4: Run tests and verify pass**
      - Run: `.venv/bin/pytest tests/test_validator_and_manifest.py -v`
      - Expected: PASS.
    - [ ] **Step 5: Commit Task 14**
      - Commit: `feat: add full repository validator and deterministic sha256 manifest builder`
  
    ---
  
    ### Task 15: Local Audit CLI (`check_text.py`) & One-Time AI Note Enricher (`enrich_notes.py`)
  
    **Files:**
    - Create: `tools/check_text.py`
    - Create: `tools/enrich_notes.py`
    - Test: `tests/test_cli_tools.py`
  
    **Interfaces:**
    - Consumes: `cfl.resolver`, `cfl.scanner`, `cfl.models`
    - Produces:
      - `tools/check_text.py`: `python3 tools/check_text.py <file_or_dir> --genre <题材> [--rule <rule_key>] [--script-mode zh-Hans|zh-Hant|off] [--extra-dir <dir>] [--json]`
        - Exit codes: `0` (clean or warnings-only), `1` (`hard_ban` hits or `script_hits`), `2` (CLI args / missing file / load error).
      - `tools/enrich_notes.py`: `python3 tools/enrich_notes.py <lexicon.json> [--batch-size 30] [--timeout 30] [--dry-run]`
        - Stdlib `urllib.request` against OpenAI-compatible env vars (`CFL_LLM_BASE_URL`, `CFL_LLM_API_KEY`, `CFL_LLM_MODEL`), skips non-empty `note`, atomic batch write (`NamedTemporaryFile` + `os.replace`), HTTP timeout, never logs API keys.
  
    - [ ] **Step 1: Write failing tests in `tests/test_cli_tools.py`**
      - Subprocess tests for `check_text.py`: exit `1` on hard hits / script hits with valid `--json`; exit `0` on clean chapter and warnings-only chapter; exit `2` on missing path / invalid rule key.
      - Unit tests for `enrich_notes.py` with mocked LLM callable: fills only empty `note`, never overwrites existing `note`, performs atomic batch persistence (partial failure keeps earlier completed batches intact), and respects `--dry-run`.
    - [ ] **Step 2: Run test to verify it fails**
      - Run: `.venv/bin/pytest tests/test_cli_tools.py -v`
      - Expected: FAIL.
    - [ ] **Step 3: Implement `tools/check_text.py` and `tools/enrich_notes.py`**
    - [ ] **Step 4: Run full verification suite**
      - Run:
        - `.venv/bin/pytest -v`
        - `.venv/bin/python tools/validate.py`
        - `.venv/bin/python tools/build_manifest.py --check`
      - Expected: All tests PASS, validator exits `0`, manifest check exits `0`.
    - [ ] **Step 5: Commit Task 15**
      - Commit: `feat: add local chapter audit CLI and atomic one-time AI note enricher`
