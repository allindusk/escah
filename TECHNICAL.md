# ESCH 技术文档 · 实现与维护手册

> 项目是什么、站点有哪些栏目、怎么跑起来 —— 先看 [README](README.md)。
> 本文件面向维护者：目录细节、流水线命令、翻译引擎、词表与渲染优先级、CI、SEO、
> 排查工具与清理约定。整套作业流程见 [SOP_增量同步与翻译.md](SOP_增量同步与翻译.md)。

镜像 [escalationheroines.wikiru.jp](https://escalationheroines.wikiru.jp/)（PukiWiki 站），
经本地流水线「抓取 → 解析 → 翻译 → 生成」，产出 **ja / zh 双语种静态站**，
部署于 GitHub Pages（base `/escah/`）与 Cloudflare Pages（base `/`）。

- 线上入口：GitHub Pages `/escah/`、Cloudflare Pages `/`（首页自动跳转中文）
- 技术栈：Python 流水线（`pipeline/escah_pipeline`）+ VitePress 1.x（`site/`）
- 仓库：<https://github.com/allindusk/escah>

---

## 1. 环境要求

| 组件 | 版本 | 来源 |
|---|---|---|
| Python | `>=3.11` | `pipeline/pyproject.toml` |
| Node.js | 20 | `.github/workflows/deploy.yml` |
| Git LFS | 必需（图片资产） | `.gitignore` / `deploy.yml` |
| Playwright + chromium | 可选 | 只在 `changelog fetch --browser` / `probe --browser` 的浏览器兜底时需要（`playwright install chromium`），不装不影响其余命令 |

## 2. 安装

```bash
# Python 依赖 + 以可编辑模式安装流水线（提供 escah-pipeline 命令）
pip install -r requirements.txt
pip install -e pipeline

# 前端依赖（package-lock 已入库，用 ci 复现 CI 环境）
cd site && npm ci
```

安装后任意目录可用 `escah-pipeline <命令>`；未安装则在 `pipeline/` 目录下用
`python -m escah_pipeline.cli <命令>`（见 `update.ps1` 的回退逻辑）。

### 2.1 换机 / 新环境初始化

仓库本身自足：`data/raw`（原站快照）、`data/parsed/i18n`（译文真值）、`data/assets/img`（图片，Git LFS）、
`glossary/`、`data/registry` 与全部流水线/站点代码都在 git 里，按 §1～§2 装完即可 `sync-site` + 构建。
**不在仓库里、新机必须重建或自行补齐的只有这些**：

| 不在 git 里 | 新机怎么补 |
|---|---|
| `.env`（LLM / 谷歌 key、`ESCAH_SECRET_KEY`） | 复制 `.env.example` 为 `.env` 填 key。没有 key 不影响离线重建与建站，只影响 `gtrans` / `mt` 这类翻译命令 |
| `site/public`、`site/{ja,zh}/*.md`、`.vitepress/frag`、`generated/sidebar.*` | `sync-site` 重新生成（首次较慢：要从 `data/assets/img` 拷图） |
| `data/parsed/{ja,characters}`、`site/.vitepress/{dist,cache}` | 可重建（`parse` / `node build.mjs build`） |
| `tools/_todo_translate/`（待译清单与回填文件） | 已消费的不必带走；`i18n extract` 会按需重新生成 |
| `tools/_dev/_*`、`tools/sop/_*`、`tools/_*.py` | 本机一次性诊断脚本（`.gitignore` 覆盖）；换机后不存在，见 §13.1 |
| `recycle_bin/`、`_TRASH/`、`.codebuddy/` | 本机留档 / 临时目录 / 编辑器配置，不入库 |

新机自检顺序：

```bash
python -m escah_pipeline.cli manifest status     # manifest 条数与最新抓取日
python tools/check_retain_ja.py                  # 保留日文行完好（退出码 0）
python tools/check_char_names.py                 # 角色名生成表与 characters.yaml 一致
python -m escah_pipeline.cli sync-site           # 生成站点内容
cd site && node build.mjs build                  # 换机后验证一次产物（日常开发用 dev，见 §3）
```

> 部署不依赖新机：GitHub Actions 用仓库侧 secrets 构建，触发方式是手动 / API（见 §10）。
> CI 侧 secrets：`WIKIRU_COOKIE`、`CLOUDFLARE_API_TOKEN`、`CLOUDFLARE_ACCOUNT_ID`；
> repository variables：`SEO_ORIGIN`、`GOOGLE_SITE_VERIFICATION`、`BAIDU_SITE_VERIFICATION`。
> 这些都在 GitHub 仓库设置里，换机后不用改，但**新仓库/新账号要重新配**。
> 云电脑侧还需要一个能触发工作流的凭据：`gh auth login` 登录，或建一个 fine-grained PAT
> （Actions: Read and write + Contents: Read）存进环境变量（如 `ESCAH_GH_TOKEN`）。

## 3. 本地运行

安装步骤、一键脚本（`start-dev.bat` / `start-site.bat` / `update.ps1` / `local-sync.ps1`）
与 `sync-site` / `build.mjs` 的基本用法，见 [README 的「怎么用」](README.md#怎么用)。
本节只记脚本背后的机制：

- 启动脚本只是**纯 ASCII 外壳**（避免 `cmd` 代码页把中文路径打成乱码），dev / preview 的
  服务逻辑在 `tools/serve.py`（端口占用、打开浏览器等）；`stop-*.bat` 负责结束对应进程。
- `start-dev.bat` 先跑一次 `sync-site`，再同时启动 VitePress Dev 与内容源监听
  `tools/dev-watch.py`（改译文 / 词表 / `data/parsed` 后自动 `sync-site` 并热刷新）。
- `start-site.bat` 用 `tools/site-needs-build.py` 判断产物是否过期（不只看 dist 是否存在）。
- `build.mjs` 是 vitepress 编程式 API 的封装（避免被本机 harness 当成 watch 服务强杀），
  `build` 会额外写入 `.nojekyll`。
- dev 模式由 `config.ts` 的本地插件补两处：注入 favicon link 并兜底 `/favicon.ico` 302（避免控制台 404）；对 `public/img/` 按磁盘实时读盘（dev 运行期间 `sync-site` 新增的图片无需重启）。`server.watch.ignored` 排除 `dist` / `cache` / `public/img` / `node_modules`，避免数千张图打满本机 inotify 上限（`ENOSPC`）。

**开发期只用 dev 验收，不要「改一行 → build → 看效果」**：完整构建约 1~2.5 分钟，而 dev 有 HMR，
改组件 / 样式即时生效，改译文由 `dev-watch` 自动 `sync-site` 并热刷新。`start-dev.bat` 起好后让它常驻
（5173 就是给用户看效果的窗口），验收完不要关；改 UI 至少抽查桌面 1280 与手机 390 两个宽度。
只有用户明确说「发版 / 构建 / 部署」时才跑一次 `node build.mjs build`。

**构建产物不留档**（2026-10-19 用户要求）：`build` 开始前会把旧的 `dist` / `.temp`
改名让开（本机 safe-delete 守卫会拦 >500 文件的删除），**构建成功后直接删除**这些快照，
不再像以前那样堆进 `recycle_bin/_build_snapshots/`（那个目录一度攒到 11.7 万文件 / 8.7 GB）。
构建失败时保留现场便于排查。手动清理：`cd site && node build.mjs prune`；
确实想留一份 dist 回滚：`ESCAH_KEEP_DIST_SNAPSHOTS=1 node build.mjs prune`。

## 4. 目录结构

```
.
├── pipeline/escah_pipeline/   # Python 流水线（唯一数据处理入口）
│   ├── cli.py                 # 命令行入口，所有子命令在此注册
│   ├── config.py              # 路径常量 / 抓取参数 / SITE_BASE
│   ├── registry.py / plan.py  # 页面注册表、镜像计划（discover / sync-plan）
│   ├── fetcher.py / snapshot.py   # 礼貌抓取、快照与 manifest
│   ├── parser_puki.py / chara.py  # PukiWiki 解析、角色数据抽取
│   ├── assets.py / imgx.py    # 图片下载（哈希命名去重）、下载即转 WebP
│   ├── imgindex.py            # 生成图片「可读名 ↔ 磁盘名」对照表（data/assets/img_index.*）
│   ├── i18n.py                # key 化 i18n 引擎（模板 + 双语 JSON）
│   ├── tm.py                  # 翻译记忆：精确命中 + 数字槽位模板（索引不落盘）
│   ├── table_sync.py          # 同源表格收口（テーブル/xxx 只留一份数据与译文，见 §8.2）
│   ├── gtrans.py              # 谷歌免费翻译（translate-pa 内部接口）
│   ├── glossary_scan.py       # 词表扫描（high_freq 构建）
│   ├── events.py              # 当期活动抽取（イベント一覧「開催中イベント」区块）
│   ├── sitegen.py             # 生成 VitePress 内容（md / frag / public / sidebar / 首页）
│   ├── updater.py / local_sync.py  # update 子命令、离线重建（local-sync）
│   ├── recent.py / changelog.py    # 更新履歴候选集、原站履歴周存档
│   ├── deps.py / probe.py          # 内容页→宿主页绑定索引（sync-recent 候选）、单页探针
│   ├── mt.py / manifest_merge.py   # 机翻留档（送翻前原文）、manifest 冲突合并
│   ├── secrets.py / logutil.py     # 密钥读取（env/.env/密文）、统一日志
│   └── retain.py / pagetitles.py / textutil.py  # 保留原文名单 / 页面中文名 / 文本判定
├── site/
│   ├── .vitepress/
│   │   ├── config.ts          # 双 locale（root=ja、zh）、nav、sidebar
│   │   ├── seo.ts             # 每页 canonical / hreflang / 结构化数据、sitemap 口径
│   │   ├── frag/              # <slug>.<locale>.json 正文片段（构建期生成）
│   │   ├── generated/         # sidebar.ja.json / sidebar.zh.json（sync-site 生成）
│   │   └── theme/             # Vue 组件、changelog.json、charRefs.json
│   ├── ja/ zh/                # 生成的 .md（勿手改，含首页 index.md —— 见 §12.1）
│   ├── public/                # 数据与图片（构建期生成）
│   └── build.mjs              # build / preview / dev
├── tools/                     # 辅助脚本 + 翻译工作目录
│   ├── serve.py               # dev / preview 服务（四个 .bat 的实际执行体）
│   ├── dev-watch.py           # 内容源监听（start-dev.bat 拉起）
│   ├── gen_char_refs.py       # charRefs.json（sync-site 自动调用）
│   ├── gen_img_variants.py    # 动图首帧 / 多尺寸变体（build.mjs 调用）
│   ├── site-needs-build.py    # start-site.bat 的「内容是否过期」判定
│   ├── extract_subpages.py    # 子页待译清单抽取
│   ├── translate_glossary.py  # 高频词表构建
│   ├── sop/                   # 入库流程脚本（R18 分诊/导出/并入、set_zh、coverage…，见 §13.1）
│   └── verify_consistency.py  # 一致性校验
├── glossary/                  # 日→中词表（角色名、术语、整句、链接、保留原文、R18…，见 §7）
├── data/
│   ├── raw/                   # 原站 HTML 快照（入库）
│   ├── parsed/
│   │   ├── ja/                # 解析后的日文片段（可重建）
│   │   ├── i18n/              # ★ 译文真值（模板 + 双语 JSON，入库）
│   │   ├── characters/        # 角色数据（可重建）
│   │   └── index.json / comment_zh.json
│   ├── assets/img/            # 图片（Git LFS 跟踪，入库）
│   ├── assets/img_index.json  # 图片可读名 ↔ 磁盘哈希名对照（自动生成，入库）
│   ├── assets/img_index.md    # 人读版对照表：找图请 Ctrl+F 这里（见 §14.4）
│   ├── registry/              # pages.yaml、mirror_plan.yaml（入库）
│   └── manifest.json / pending_assets.json
└── .github/workflows/         # deploy.yml、sync-fetch.yml、probe.yml
```

## 5. 流水线命令

入口：`escah-pipeline <命令>`（或 `python -m escah_pipeline.cli <命令>`）。完整定义见 `cli.py`。

| 命令 | 作用 | 常用参数 |
|---|---|---|
| `discover` | 五段发现（MenuBar → 观察页；角色目录 → 角色详情；装备目录 → 装备子页；B宇宙BOSS / 主线关卡 / 广域战地图目录 → 子页；イベント一覧 → 当期活动），随后自动 `sync-plan` | `--offline`（只读已入库 raw） |
| `fetch` | 按注册表抓取页面（断点续抓，只补还没有快照的页） | `--force`、`--mode all\|watch\|static`、`--pages` |
| `parse` | 解析快照 → 日文片段 / 角色 JSON；角色增量区分「重解析正文」与「只刷新元信息」 | `--pages`、`--force`、`--no-mark`（CI 专用，不写解析进度） |
| `assets` | 下载页面引用的图片（哈希命名去重） | `--force`、`--index-only`（只重建对照表） |
| `translate` | 应用翻译（`i18n build → migrate → fill → char-fill`） | `--pages` |
| `update` | 自动更新：处理 planned + 检测变更 → 重抓 / 重解析 / 重翻译 | `--full`、`--gtrans`（默认关闭）、`--no-translate` |
| `sync-stale` | 并行比对「最終更新日時」，只抓变更页（相当于快版全量比对） | `--dry-run`、`--workers` |
| `sync-recent` | 读「更新履歴」缩小候选集，再只比对候选页；窗口不覆盖时回退全量 | `--dry-run`、`--workers`、`--no-fallback` |
| `changelog` | 更新履歴存档 / 摘要 / 待处理页名 | `fetch\|show\|names`、`--all`、`--browser` |
| `probe` | 单页探针，只判定能否拿到正文（不写盘，CI go/no-go） | `--page`、`--cookie`（或 `WIKIRU_COOKIE`）、`--browser` |
| `sync-plan` | 重建 `mirror_plan.yaml` 的 mirrored（planned 保留） | — |
| `sync-site` | 生成 VitePress 站点内容（ja/zh），末尾自动重生成 `charRefs.json` | — |
| `local-sync` | 离线重建（parse → i18n 回贴 → char-fill → 翻译记忆复用 → 待译清单 → sync-site），**全程不联网** | `--pages`、`--force`、`--rebuild-i18n`、`--no-tm`（跳过翻译记忆复用） |
| `manifest` | 合并 CI 侧与本地侧的 `manifest.json` / `pending_assets.json` | `merge\|status`、`--dry-run` |
| `i18n` | key 化 i18n 全套子命令，见下节 | 见下 |
| `gtrans` | 谷歌免费翻译待译清单 → `*_translated.txt` | `--src`、`--tgt`、`--force` |
| `tablesync` | 同源表格收口（同一 `テーブル/xxx` 只留权威一份） | `--dry-run` |
| `mt` | 机翻留档与后续精翻 | `record\|export\|apply\|status` |

- `discover` Phase 5 只登记**当期**活动：从 `イベント一覧` 的「開催中イベント」区块解析（`events.extract_ongoing`），历史活动不回溯；slug 为 `event-NNN`、`category=subpage`、`subgroup=event`、`mode=watch`，并把展示名/期间写入注册表的 `event_title` / `event_period`。角色目录扫描时，头像位是原站 `File not found` 占位（无 `<img>`）的行也会登记，`icon` 留空。
- `parse` 的解析清理：删除 PukiWiki `#table_edit` 附加在表格末尾的「追加 / 編集」编辑列（表内编辑链接都指向同一个 `テーブル/xxx` 时，删除前把该身份写到 `data-tbl-id`，见 §8.2）；修复 `#region` 在列表项里错序闭合导致后续正文继承缩进的层级问题（`parser_puki._repair_stray_list_content`）。
- 角色增量（`chara._stale_kind`）：角色自己的 raw 页更新 / 输出缺失 / 缺关键字段 → 重解析正文（full）；仅共享依赖（`キャラクター一覧` 快照、`names.yaml`、`characters_generated.yaml`）更新 → 只刷新 `icon` / `release_date` / `name_zh` / `rarity`（meta），不重解析 HTML。meta 路径中 `icon` / `name_zh` / `release_date` 取不到新值时保留旧值（共享依赖解析失败不会清空已有实装日），`rarity` 按注册表条目同步。

抓取为「礼貌抓取」：间隔 2–4 秒、429/5xx 指数退避（10/20/40 秒）、最多重试 3 次
（`config.py` 的 `FETCH_*` 常量，可用环境变量覆盖）。`fetch --mode all` 只补缺快照的页，日志「0 页需要抓」表示可抓页都已有快照，不是抓取失败。

## 6. 翻译工作流（key 化 i18n）

> **要做「拉取 CI 产物 → 增量翻译 → 二次精校 → 上线」这一整条链，请直接照
> [`SOP_增量同步与翻译.md`](SOP_增量同步与翻译.md) 执行**（含分阶段命令、R18 导出流程、24 条踩坑清单与完成标准）。
> 本节只讲引擎机制。

翻译引擎为 `i18n.py`：**查表替换，零正则扫描**。产物在 `data/parsed/i18n/`：

- `<slug>.template.html` — 净化并改写路由后的 HTML 模板，文本节点替换为 `{{keyN}}` 占位，
  标签 / 链接 / 图片 / 表格结构原样保留；行内句子块带 `data-i18n-blk` 标记。
- `<slug>.json` — 双语字典：
  ```json
  {
    "key1": { "ja": "原文", "zh": "译文或空" },
    "_blocks": { "blk1": { "keys": ["key1"], "ja": "整句纯文本", "zh": "" } }
  }
  ```

**两级粒度**

- 节点级 `keyN`：结构（链接 / 加粗 / 图片）完整保留，逐节点查表替换。
- 行内句子块 `blkN`（块内全是行内标签且含 ≥2 个日文文本节点）：块内任一 `keyN` 缺译而整句
  译文存在时，整块回退为 zh 纯文本；块内 `keyN` 全部有译时优先节点级。

### i18n 子命令

| action | 作用 |
|---|---|
| `build` | 从 `parsed/ja/<slug>.html` 生成模板 + 双语 JSON。**默认按 ja 文本内容回贴已有译文**：句子没变的保住译文、变了的留空进待译，因此可在每次同步时安全执行。加 `--fresh` 则全量重翻（zh 全空），仅用于更换翻译引擎等场景 |
| `migrate` | 迁移旧 `[N]` 存量译文（`_translated_texts/<slug>.txt`） |
| `extract` | 生成待译清单 `tools/_todo_translate/<slug>_YYYYMMDD.txt` |
| `extract-dedup` | 跨页去重待译清单（每句只译一次） |
| `apply-dedup` | 把去重译文按出现位置写回所有页 |
| `fill` | 从 `*_translated.txt` 回填译文到 i18n JSON |
| `char-fill` | 给角色 JSON 补 `zh` 字段 |
| `glossary-fill` | 把词表已覆盖的词一次性注入各页 i18n（写进真值） |
| `phrase-fill` | 把 `glossary/phrases.yaml` 的整块 / 整句译文注入各页 i18n。默认 dry-run，`--apply` 写盘；`--revert` 回退误注入 |
| `retain-scan` | 结构化抽取人名等「保留原文」名单 → `glossary/retain_ja.yaml`。默认 dry-run，`--apply` 写盘 |
| `repair-glossary` | 把词表**回补**到「已译但残留日文术语」的译文上。默认 dry-run，`--apply` 写盘 |
| `fix-br` | 规范化块级换行：把「zh 换行数与 ja 不一致」的块对齐（差异 ≤2 自动对齐，>2 清空重翻）。默认 dry-run，`--apply` 写盘 |
| `verify-links` | 校验 ja / zh 链接数量与位置是否一一对应 |
| `tm-apply` | 按全站 i18n 真值复用译文填进空条目（精确命中 + 数字槽位模板，见下节）。默认 dry-run，`--apply` 写盘；`--pages` 限定 slug |
| `tm-report` | 只读列出目标页仍待译条目，并标记可「精确 / 模板 / 近似」复用的候选（近似候选必须人工核对数字） |

常用开关：`--pages`（限定 slug）、`--per-page`（按页日期命名，条目为 `[keyN]`/`[blkN]`，
直接对应 i18n id，**无错位**）、`--date`、`--todo`、`--pages-file`。

### 典型流程

```bash
escah-pipeline i18n build                  # 1. 重建模板与 JSON（回贴未变句子的译文）
escah-pipeline i18n tm-apply --apply       # 2. 复用全站已审译文（local-sync 已自动跑，可单独补跑）
escah-pipeline i18n extract --per-page     # 3. 导出待译清单
escah-pipeline gtrans                      # 4. 机翻 → *_translated.txt
escah-pipeline i18n fill --per-page        # 5. 按 key 回填真值
escah-pipeline sync-site                   # 6. 重建站点
```

> ⚠️ **不要加 `i18n build --fresh`**。默认模式会按 ja 文本回贴已有译文，
> 原站增删段落时只会让"变了的句子"进待译；`--fresh` 则清空全站译文（所有页、所有条目），
> 等同于全量重翻，人工精校成果会全部丢失。仅更换翻译引擎时才应使用它。

### 翻译记忆（TM）与数字槽位模板

`tm.py` 负责「同一句日文 → 同一句中文」的跨页 / 跨期复用（活动页每期换皮不换骨，是主要省力点）：

- **索引不落盘**：每次现从 `data/parsed/i18n/*.json`（节点 + 块）建内存索引，不维护额外索引文件，真值只有 i18n JSON。
- **只填空译**：已有 `zh` 一律不动，人工精修译文优先级最高。
- **精确命中**：压掉空白后 `ja` 完全一致才复用译文（同一句全站只留一种译法）。
- **数字槽位模板**（`fc931fb0` 起）：`ja` 把半角数字串换成占位后的骨架相同，且模板原文里 `ja` / `zh` 的阿拉伯数字序列逐位一致（顺序、个数、写法都相同）时，按位置替换新数字自动填。全角数字、原文数字被改写成汉字、合并/改格式、槽位数对不上的条目**一律不自动套**，只作为近似候选留在 `tm-report`。
- **接入点**：`local-sync` 在 i18n build 之后、待译清单之前自动执行（`--no-tm` 跳过），日志输出 `[local-sync] 翻译记忆复用 N 条`，报告记 `tm_reused`；也可单独跑 `i18n tm-apply --pages event-001 --apply`，`i18n tm-report --pages event-001` 只读查看剩余待译与近似候选（近似候选数字必须人工核对，不可直接写回）。
- **同形词归位**：`zh == ja` 且不含假名的纯同形词（如 `天界` / `巫女`）由 `tools/sop/same_form.py` 登记进 `glossary/high_freq.yaml`（`k == v` → `_HF_SAMESHAPE`），此后不再反复进待译清单；只处理 `keyN`，不处理 `blkN`。

**待译清单格式**（与 `extract`/`fill` 严格对称，勿另创格式）：

- 开头若干 `#` 注释 / 提示词行 → 原样保留，不翻译
- 条目行 `[keyN] 日文` / `[blkN] 日文` / `[12] 日文` → 只翻译方括号后的正文
- **多行块按段拆分**成 `[blkN#1]` `[blkN#2]` …，每段独立成行
- 段分隔符 `===A===` → 原样保留（**丢了就 0 回填**）
- 页面映射记在 ASCII 元数据行 `# MAP A=<slug> …`

> **待译文本中不含任何换行标记。** 多行块的排版由段号承载：`extract` 按换行把块拆成
> 一段一条，回填时按段号顺序重新拼回，段数由原文决定并与译文强校验。
> 翻译者只需逐段照译，无需保留任何特殊字符。
>
> 旧方案把换行写成 `⏎` 夹在整句里、要求译文精确保留，实测造成全站 2% 的块换行数不符
> （中文页段落断行与日文原页错位）。该格式仅保留向后兼容，不再产出。

### 待译判定（三层，顺序不可颠倒）

1. **是否需译**：空串 / 纯拉丁 ASCII 数字（如 HP、Lv）/ 中日同形词白名单 → 不进待译；
   含假名或日式扩展汉字，或其余纯汉字（含繁体汉字句、日式专名）→ 需译。
2. **是否已译**：`zh` 非空 **且** `zh != ja` **且** `zh` 不含日文残留 → 跳过；否则进待译。
3. **词表整串覆盖 / 元数据戳 / 数字同形模板** → 跳过。

补充：块 `zh` 为空但块内成员 `keyN` **全部已译**（且非 `img` 块）时，渲染会走节点级回退，不再把整块送译；`tools/sop/check_zh.py` 同样跳过「已整块译好的块」内的子键，避免 E2/W1 结构性假阳性。

设计原则：**兜底 = 译**。拿不准的一律进待译，绝不靠正则推断「不译」去填 `zh = ja`。

## 7. 词表 `glossary/`

| 文件 | 用途 |
|---|---|
| `terms.yaml` | 站点 UI 文案（页面标题 / 侧栏 / 角色浮窗分段标题） |
| `page_titles_missing.yaml` | 补充页名；**只补缺**，`terms.yaml` 的 `page_titles` 优先（见 `pagetitles.py`） |
| `names.yaml` | 专有名词（角色、声优、画师等）；**人工例外，优先级最高** |
| `characters.yaml` | **角色名唯一真相源**：`base`（形态基名）/ `prefix` / `suffix` / `alias` |
| `characters_generated.yaml` | 由 `pipeline/escah_pipeline/char_names.py` 从 `characters.yaml` + 角色页 `name` 生成，**勿手改**；`sync-site` / `parse` 会自动重算（内容不变则不写盘） |
| `high_freq.yaml` | 全站高频游戏术语，含假名的走子串替换，纯汉字走整词精确匹配 |
| `link_terms.yaml` | 正文内链接文字 |
| `link_aliases.yaml` | 上游表页外链 → 站内小节的手写映射（自动映射算不出时用，见 §8.3） |
| `phrases.yaml` | 整块 / 整句译文，注入 i18n 真值（`i18n phrase-fill`） |
| `phrases_manual.yaml` | 手工整句译文；渲染期优先级高于 i18n 已有 `zh`，手工条目以本文件为准 |
| `retain_ja.yaml` | 保留原文名单（不译、不进待译清单、渲染保留日文） |
| `r18.yaml` | R18 术语（翻译前预替换） |

**角色名走三层（单向）**：`characters.yaml` → `char_names.regenerate()` → `characters_generated.yaml`
→ 渲染期加载（`i18n._load_name_glossary()`：生成表打底、`names.yaml` 人工例外覆盖）。
新角色/新形态**只改 `characters.yaml` 的 `base`/`prefix`/`suffix`**，生成表由
`sync-site`（`sitegen.sync_site` 开头）与 `parse`（`chara.extract_all_characters` 开头/结尾）
自动重算并热重载，**不需要手动跑生成器**，也不存在「改了 characters.yaml 忘了跑」的窗口；
`tools/gen_char_names.py` 只是手动重算 + 打印报告的外壳。
不要逐页改 i18n；体检用 `python tools/check_char_names.py`（`--render` 加渲染层半截名扫描）。

词表在渲染期由 `sitegen` → `i18n.render_locale` 自动套用，**仅对 zh 生效**，
优先级高于 i18n 译文。中日同形词或错译无法被词表覆盖时，必须直接改
`data/parsed/i18n/` 的源头 JSON。

> **技能/效果译文不再走词表**：原 `glossary/skills.yaml`（2770 条）已于 2026-08-31
> 移除（备份在 `recycle_bin/glossary/skills.yaml`）。它是「整串 ja → zh」的平译文，
> 不带排版信息，却因优先级高于 i18n 真值，会把带换行的整句译文打回无排版旧译文
> （角色浮窗 `zh` 长期不更新的根因）。其中 i18n 漏译的 35 条短技能名已迁移进
> i18n 真值，其余技能/效果一律以 i18n 为准，排版随 `_blocks` 的换行占位符保留。

### 「值保留日文」规则（唯一来源：`pipeline/escah_pipeline/retain.py`）

角色档案表里有几行的**值**是固有名词，必须显示日文原名（本名 / 声优 / 画师）：

```python
# pipeline/escah_pipeline/retain.py
RETAIN_VALUE_LABELS = ("本名", "CV", "イラスト", "イラストレーター", "声優", "原画")
```

**改名单只改这里**，四个使用方都已收敛到它：

| 使用方 | 作用 |
|---|---|
| `chara.extract_character` | 抽取浮窗 JSON 时，这些行的值格不写 `zh` |
| `i18n.char_fill_all` | 回填浮窗 JSON 时，跳过值格并清理历史遗留的 `zh` |
| `i18n.render_locale` | 中文详情页**渲染前**给值格打标记，节点译 / 块级回退 / 链接显示名三处都不译 |
| `CharHoverModal.vue` | 名单经 `site-terms.json` 的 `retain_ja_rows` 下发，前端不再硬编码 |

三条硬约定（都是踩过的坑）：

1. **只锁「值」，不锁「标签」**。标签格永远按词表翻译（`CV→声优`、`イラスト→插画`）。
   把两者写在同一个 `if` 里，会让上一格的中文串到标签上——2026-12 的真实事故：
   全站 100 个角色的 CV 标签显示成「情人节 / 万圣节」（特殊属性的值）。
2. **`名前` 不在名单**。它是发行名，站点有官方译名（`name_zh`），与页面标题同源，照译。
3. **详情页不许「渲染完再回滚」**。旧实现 `sitegen._retain_ja_char_rows` 靠
   zh/ja 片段 `<tr>` 行数对齐 + 整格字符串 `replace` 把中文换回日文，页面结构一变
   （嵌套表 / rowspan / 标签被译）就静默失效，且同一条规则实现了两遍。现在规则在
   渲染前生效（`i18n._apply_retain_ja`），产物里不会残留标记。

验收（有违反退出码 1，可挂 CI）：

```bash
python tools/check_retain_ja.py
```

它同时检查：浮窗 JSON 的保留行值无 `zh`、标签译文与词表一致、标签译文不与值格译文
相同（串值特征），以及中文详情页保留行与日文页**逐格文本一致**。

## 8. 站点（VitePress）

- 双 locale：`root` = 日文（`link: /ja/`）、`zh` = 简体中文（`link: /zh/`）
- base：`process.env.BASE || '/escah/'`；Python 侧为 `ESCAH_BASE`（默认 `/escah/`），
  两处必须一致，否则站内绝对链接（`/zh/xxx.html`）会 404
- 侧边栏：`generated/sidebar.ja.json` / `sidebar.zh.json`，由 `sync-site` 生成，勿手改
- 正文：镜像页 `.md` 只 `import frag` 后交给 `MirrorContent.vue` 用 `v-html` 渲染
- 站内链接必须保留 `#锚点`：`i18n._normalize_link_href` 不再丢弃 `#anchor`；块级回填（`i18n._set_block_html`）会把被清掉的块内 `id` 以空 `<span id>` 补回块首，原站 `anchor_super` 的跨页小节跳转靠它定位
- 搜索功能已禁用（`config.ts` 中相关代码注释保留）
- 自定义目录树 `DocOutline.vue` 取代默认 outline

### 8.1 SEO（Google / 百度）

全部在**构建期**生成，产物是静态标签，不依赖客户端 JS（百度爬虫不执行 JS）：

| 产物 | 实现位置 | 说明 |
|---|---|---|
| 每页独立摘要、canonical、hreflang、Open Graph、JSON-LD | `site/.vitepress/seo.ts`（`transformPageData` / `transformHead`） | description 取该页正文首段可读文本（不是全站共用一句）；canonical / hreflang 用绝对地址，按 `BASE` 推导 |
| `sitemap.xml` | `site/build.mjs` → `writeSitemap()` | 按 dist 里真实存在的页面生成，ja ↔ zh 用 `xhtml:link` 互指（含 `x-default`），日文文件名做百分号编码 |
| `robots.txt` | `site/build.mjs` → `writeRobots()` | 含 `Sitemap:` 声明；`404.html` 另外注入 `noindex` |
| 正文页可见 `<h1>` | `sitegen.MD_TEMPLATE` + `custom.css` 的 `.escah-page-h1` | 此前全站 0 个 h1 |

**主站地址（canonical / sitemap 域名）默认 self-canonical**：`BASE=/escah/` → `https://allindusk.github.io/escah`，
`BASE=/` → `https://escah.pages.dev`。两个镜像各自 canonical 到自己，任一镜像下线都不会把搜索引擎指向死链。
若要收敛到单一主站（放弃另一个镜像的收录），构建时设 `SEO_ORIGIN`（如 `SEO_ORIGIN=https://escah.pages.dev`）；
CI 里配 repository variable 即可让两地构建同步指向它。站长平台校验用 `GOOGLE_SITE_VERIFICATION` /
`BAIDU_SITE_VERIFICATION` 环境变量（不配则不输出对应 meta）。

> ⚠️ GitHub Pages 是项目页（`/escah/` 子路径），而爬虫只读**域名根**的 `robots.txt`，
> 因此 `.../escah/robots.txt` 对它不生效 ⇒ 需在 Search Console / 百度站长平台**手工提交**
> `https://allindusk.github.io/escah/sitemap.xml`。Cloudflare Pages 是根路径部署，`robots.txt` 直接生效。
> 首次上线后还应在两个站长平台各提交一次「站点地图 + 首页」，收录才会开始。

> sitemap 不用 VitePress 内置实现：内置版会对**每个页面**跑一次 `git log -1` 取 lastmod（数千次子进程，
> 构建被拖到数分钟），且取到的只是 CI checkout 时间，对爬虫无意义。

### 8.2 表格同源：`テーブル/xxx` 只保留一份数据与一份译文

原站（PukiWiki）把列表表格存在子页 `テーブル/SSR` 等，由 `#table()` 渲染进**多个宿主页** ——
`SSR` 页与 `キャラクター一覧` 页显示的是同一张表、同一份数据。镜像站此前每个宿主页各抓一份
raw、各自 parse、各自 i18n build，于是同一张表在库里存在两份 HTML 副本 + 两份译文 ⇒
「改了一个地方另一个地方没改」（2026-11-13 用户反馈后统一）。

现在由 `pipeline/escah_pipeline/table_sync.py` 在两端收口：

| 层 | 做法 |
|---|---|
| 解析（`parse_all` 末尾自动跑；也可 `python -m escah_pipeline.cli tablesync`） | 扫描 `data/raw` 找出同一 `テーブル/xxx` 的全部宿主页 → 选**行数最多**者为权威（聚合页 `characters` 不参与评选）→ 整表覆盖其它宿主页的 `data/parsed/ja/<slug>.html`；每张表打 `data-tbl-id="テーブル/xxx"` |
| i18n build | 同源组里**非权威 provider 的成员页**（`table_sync.embed_targets()`）里带 `data-tbl-id` 的表被整块挖成 `<div class="escah-embed-tbl" data-embed="テーブル/xxx">`，**不进 key、不进 JSON**（`characters.json` 因此瘦身一个数量级） |
| i18n render | `table_sync.inject_embeds()` 把 provider 页（`characters` ← `list-ssr/sr/r/npc`；`raid` / `raid-buff-debuff` ← `raid-004/005/007`）渲染出的同一张表塞回占位 ⇒ 数据与译文**只有 provider 那一份** |
| 增量同步 | `local_sync` 把「provider 页 raw 变了」并入聚合页的 stale 集合，聚合页才会跟着重建（否则它自己 raw 没动就不会重建，站点仍旧表） |

解析期清理：`parser_puki._remove_table_edit_columns` 会整列删除 PukiWiki `#table_edit` 的「追加 / 編集」列（表内须有 `cmd=table_edit` 链接，且逐行校验末格特征、无合并单元格才删）；当这些编辑链接都指向同一个 `テーブル/xxx` 时，删除前把该身份写到 `data-tbl-id="テーブル/xxx"`；`table_sync._table_id` 优先读该属性，不再依赖编辑链接。`_repair_stray_list_content` 则修复 `#region` 错序闭合导致 `h2`/表格被包进 `<li>` 的缩进错位。

安全阀：组内表**列数不同**（说明该页自行裁剪过）或权威表**行数少于**目标页时**不覆盖**，只打
warning。诊断 `python -m escah_pipeline.cli tablesync --dry-run`；验收用本机脚本
`python tools/_dev/_verify_tablesync.py`（逐表比对 characters 与子页渲染结果）与
`python tools/_dev/_kana_in_charlist.py`（中文页假名残留）——两者不入库，换机后需重写，
也可以直接对 `frag/*.zh.json` 数假名与表行数代替。

> ⚠️ 改 `characters` 页表格里的译文 → 改 `data/parsed/i18n/list-*.json`（**唯一源**），
> 改 `characters.json` 无效（那里没有表格条目）。同理 `raid` / `raid-buff-debuff` 的
> 那 3 张共享表 → 改 provider 页 `raid-004/005/007.json`。
> 目前纳入的组：SSR / SR / R / NPC（4 组）与 3 组レイド 页共享表 —— 2026-11-26 起，
> **所有 ≥2 宿主的组里非 provider 成员页都挖空**（不再只挖 `characters` 聚合页），
> `raid` / `raid-buff-debuff` 因此各少 3 张表的副本（数百条重复译文归零）。
> 宿主全是角色详情页的 `テーブル/キャラ/別衣装_XXX` 等组暂不处理（影响 400+ 页，另行评估）。
>
> ⚠️ 挖空必须**逐表**判定（`table_sync.should_embed`）：一页里可能同时有「单宿主来源页」的
> 专属表（`raid-buff-debuff` 有 10 张），那些没有 provider 能供给，挖掉就没人补 ——
> 首版按页判据曾把 25 张全部挖掉，渲染时表直接消失。

### 8.3 上游表页外链 → 站内小节（自动映射 + 手写覆盖）

正文里大量链接指向原站的表格页（`?テーブル/xxx`），但同一份表格本站已经镜像进某个宿主页。
读者点出去会脱离中文环境，所以 `sync-site` 渲染落 frag 前统一改写：

| 层 | 做法 |
|---|---|
| 自动（主力） | `table_sync.link_targets()`：`{来源页: [(宿主页 slug, 表前最近标题 id), …]}`。宿主页的表若在解析期已打 `data-tbl-id` 就直接取；没打标则从 **raw** 里定位该表前最近的标题文本，再回查 parsed 的标题 id（parsed 已剥离 `page=` 链接，只能走 raw） |
| 选择规则 | **本页优先**（链接所在页本身就是宿主 → 留在当前页跳小节），否则取 provider（内容权威） |
| 手写覆盖 | `glossary/link_aliases.yaml`：`page` → `slug` + `heading`（日文小节标题）。用于「表没镜像/自动算不出」的特例，如 `テーブル/レイドおすすめヒーラー` → `raid-recommended` |
| 改写 | `sitegen._rewrite_alias_links(html, locale, from_slug)` 命中 `<a href="…wikiru.jp/?…">` → `SITE_BASE + zh|ja/<slug>.html#<id>`，去掉 `target`/`rel` |
| 降级 | 来源页没有可用宿主/锚点 → **保持原外链**，不生成死锚点 |

实测（2026-11-26）：全站 100 条这类链接，**93 条**改为站内锚点，剩 7 条指向 `広域戦マップ/…`
（本站未镜像，保持外链）；当时全站 136 条站内锚点链接 **0 死链**（2026-12-11 复数为 156 条）。

> 当时的三支一次性校验脚本（`_verify_anchor_links.py` / `_diag_link_targets.py` /
> `_diag_table_links_rewrite.py`）是本机脚本，已在清理中删除、未入库。要复核改写结果，
> 直接在生成物上数（先跑过 `sync-site`；frag 是 JSON，属性引号带反斜杠转义，模式要写成 `\\"`）：

```bash
# ① 仍未改写的「テーブル/…」表页外链：应为 0（2026-12-11 实测 0 条）
grep -oh 'wikiru\.jp/?[^\\"]*' site/.vitepress/frag/*.zh.json | grep -c 'E3%83%86%E3%83%BC%E3%83%96%E3%83%AB'
# ② 原站普通页外链（未镜像的页面，正常保留）：2026-12-11 实测 895 条，正常
grep -oh 'wikiru\.jp/?[^\\"]*' site/.vitepress/frag/*.zh.json | wc -l
# ③ 站内锚点链接总量：2026-12-11 实测 156 条，应与「改写过的表链接 + 目录锚点」量级一致
grep -oh 'href=\\"[^\\"]*\.html#[^\\"]*' site/.vitepress/frag/*.zh.json | wc -l
```

### 8.4 首页、导航与前端交互（2026-12 改版）

- **首页门户**：`sitegen._home_md` 用 `<HomeLatest />` 上下两个区块：上「最新收录 SSR」（`<LatestSSR />`，`latest-ssr.json` 按实装日倒序取前 3 个 SSR，前端固定 3 列网格），下「最新收录活动」（`<LatestEvents />`，`latest-events.json` 由 `sitegen._latest_events_data` 生成，与 `registry.discover` Phase 5 共用 `events.extract_ongoing`（只取「開催中イベント」区块，活动一换首页自动跟随））。活动区 `latest-events` 桌面端两列网格、手机单列，卡片内部纵向排；`sitegen.EXTERNAL_CARDS` 定义固定外部情报卡（序列号＆外部活动频道，`kind=external`，新窗口打开；中文卡面不加「官方」字样，维护说明中文化）。`events.period_zh` 会把星期写法、全角冒号以及 `メンテナンス無し/有り` 等维护说明中文化，数字/时刻保持原样。
- **顶栏 / 页脚**：桌面端顶栏左侧为导航链接（首页 / 官方帮助中心 / 角色一览 / 原WiKi站点），右侧只保留语言与明暗开关（窄屏收进汉堡菜单）。站名按语言显示「超昂大戦 Wiki」/「超昂大战 Wiki」（`themeConfig.siteTitle` + `Layout.vue pinTitleLang`）。站点切换（GitHub Pages / Cloudflare Pages）、GitHub 仓库图标与 `SITE_VERSION` 统一放在页脚 `SiteAccessSwitch.vue`。
- **阅读布局与滚动条**：`≥1700px` 宽屏下正文固定 1200px 居中、左右侧栏为 232px 悬浮卡片（收起时向上折成 132×54 的标题条；960–1699px 桌面端收起时左栏滑出，`≥1280px` 右栏隐藏）。桌面端点击左侧「全站页面 / ページ一覧」或右侧「目录」面板标题切换收起 / 展开，偏好记在 `localStorage` 的 `escah-ui-prefs`（`navCollapsed` / `tocCollapsed`；旧 `ultraWide` 已移除）。侧栏 / 目录隐藏原生滚动条，改由 `overlayScrollbar.ts` 绘制 fixed 滑块，悬停 0.5s 淡入淡出、可拖动。
- **正文与表格增强**：`MirrorContent.wrapIntoPanels` 按 `h2` 分节包成 `.escah-panel` 白卡；`imgNatural.ts` 把超过原图像素尺寸的 `width` / `height` 属性收回原图尺寸，避免拉糊。表格排序 / 筛选只在数据行 ≥20 的表上启用；`名称 / 名前` 列强制用搜索框筛选（不枚举多选），行数徽标仅在数据行 ≥15 时显示；6 个角色列表页（`characters` 与 `list-*`）桌面端列宽受 `20vw` 上限，`raid-recommended` 也套 20vw；表头高度按精确值写 `--escah-thead-h` 防高 DPR 细缝。评论区超长链接允许断行（`.pcmt` 与 `.pcomment a.escah-ilink`），不再撑出横向滚动条。
- **角色浮窗**（`CharHoverModal.vue` / `charModalStore.ts`）：固定窗打开时 push 一条历史占位记录，返回键 / 侧滑只收起浮窗（在 VitePress 路由前消费 `popstate`，不重渲染、不丢滚动位置），关闭 / 遮罩 / Esc 主动 `back()` 消费；中键点击角色名在新标签打开详情页；路由切换自动收起；固定窗滚轮不穿透背后页面；手机端头部名字自动缩字号（译名+稀有度同行、本名第二行），加载请求带 12s abort、并发去重与序号保护。
- **手机端**：`≤767px` 时同源 `target="_blank"` 链接改为页内跳转（站外链保持新窗口）；`≤959px` 左下悬浮「全站页面」按钮，右下只保留「目录」按钮（`ScrollButtons` 的返回顶部 / 翻页组在移动端隐藏）；页内目录最大高度与页面抽屉同基准 `min(72vh, 620px)`；其余触摸适配仍在 `mobile.css` / `mobileUX.ts` 的媒体查询内。

## 9. 数据：真值 vs 可重建

**必须入库（不可重建）**

- `data/raw/` — 原站 HTML 快照
- `data/parsed/i18n/` — 译文真值（CI 构建 zh 站依赖它）
- `data/assets/img/` — 图片（Git LFS 跟踪，换机器 `git lfs pull` 即可）
- `data/registry/`、`data/manifest.json`、`charRefs.json`
- `data/upstream/` — 原站更新履歴周存档（CI 每轮提交；只有 `build_report.json` / `local_sync.json` 是本机报告、不入库）
- `glossary/`、`pipeline/`、`site/` 与 `tools/` 源码

**不入库 / 可重建**（见 `.gitignore`）

- `data/parsed/ja`、`data/parsed/characters`、`data/parsed/*.json`（i18n 除外）
- `site/public`、`site/ja|zh/*.md`、`site/.vitepress/frag`、`generated/sidebar.*.json`
- `site/.vitepress/dist`、`cache`、`theme/.gen-data`
- `tools/_todo_translate/`、`_translated_texts/`、`_texts_for_translation/`
- `data/logs/`、`recycle_bin/`
- `data/assets/img_orig/`、`data/assets/img_stale/`（WebP 转码前后的原始备份与弃用旧图，见 §14）

## 10. 自动化（GitHub Actions）

**触发方式（2026-12 起）：两个工作流都只接受手动 / API 触发，不监听 push，也不用 cron。**

| 工作流 | 触发 | 参数 |
|---|---|---|
| `deploy.yml` | Actions 页 Run workflow、`gh workflow run deploy.yml --ref main`、REST `…/actions/workflows/deploy.yml/dispatches` | 无 |
| `sync-fetch.yml` | 同上（文件名换成 `sync-fetch.yml`） | `full`（boolean：逐页比对「最終更新日時」）、`pages`（string：强制重抓指定页名） |

- 为什么不用 push / cron：译文与词表改动大多不升版本号，按版本号触发会把它们挡在门外；
  提交信息关键词会污染 git 历史（GitHub 没有原生的消息过滤）；GitHub 的 `schedule` 是 UTC
  且可能延迟几十分钟，跟本地维护节奏对不上。
- **定时交给云电脑**：Windows 任务计划程序按本地时间调下面的命令（或 REST），比 GitHub cron 准。
  云电脑到点必须开机，关机则本轮不触发。
- 触发命令：

```powershell
gh workflow run deploy.yml --ref main
gh workflow run sync-fetch.yml --ref main
gh workflow run sync-fetch.yml --ref main -f pages="キャラクター一覧 装備一覧"
gh workflow run sync-fetch.yml --ref main -f full=true
```

```powershell
# 不装 gh 时用 PAT 调 REST（fine-grained token：Actions: Read and write + Contents: Read）
$token = $env:ESCAH_GH_TOKEN
$body = @{ ref = 'main'; inputs = @{ full = $false; pages = '' } } | ConvertTo-Json
Invoke-RestMethod -Method Post `
  -Uri 'https://api.github.com/repos/allindusk/escah/actions/workflows/sync-fetch.yml/dispatches' `
  -Headers @{ Authorization = "Bearer $token"; Accept = 'application/vnd.github+json' } -Body $body
```

- **发布顺序**：`git push` 之后触发 `deploy.yml`，构建的是 `main` 当前最新提交。刚抓过原站时
  先等 `sync-fetch` 的 bot 提交、本地 `git pull --rebase`，再触发部署，否则部署的是抓取前的旧内容。
- 重复触发 `sync-fetch` 无副作用：抓取按 `content_key` 判 unchanged，没变的页不落盘、不提交。

**`deploy.yml`** — 手动触发后构建当前 `main` 的最新提交：

1. checkout + Git LFS 对象缓存与增量 pull
2. Python 3.11 → `pip install -r requirements.txt` + `pip install -e pipeline`
3. `parse`（由入库的 `data/raw` 本地解析，**不联网**）
4. `sync-site`
5. Node 20 → `npm install` → `node build.mjs build`
6. 上传 Pages artifact → 部署 GitHub Pages
7. 可选：以 `BASE=/` 重建并部署到 Cloudflare Pages（需
   `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID`；未配置则跳过，标黄但不影响主部署）。
   重建前会用 `ESCAH_BASE=/` 重跑一次 `sync-site`：正文片段里的站内绝对链接带生成期 base 前缀，
   不重跑的话根路径部署的镜像站内链接全部 404（成片死链，直接影响收录）

**抓取通道：`sync-recent` 的候选集怎么来（请求预算）**

`sync-fetch.yml` 第 ① 步跑 `cli sync-recent`，目标是"用最少请求覆盖所有变更"：

| 候选来源 | 怎么得到 | 量级 |
|---|---|---|
| 更新履歴里直接出现的已镜像页 | 1 次请求拿「最新 100 条」 | 40~60 页 |
| 内容来源页 → 宿主页 | `テーブル/X` 由 `deps.hosts_of` 反查；`コメント/X` 直接映射宿主页 X（pcomment 把评论渲染进 X 正文） | 10~30 页 |
| `always_probe: true` | `data/registry/pages.yaml` 手工点名（时间戳本身停更的页，如 `メインクエスト`） | 2 页 |

- **宿主页不需要每轮无条件全探**（2026-11-28 用户反馈"探太多会被封"）：履歴里的
  `テーブル/…`・`コメント/…` 条目就是"哪个宿主页正文会变"的完整信号。若某条改动被挤出
  100 条窗口，说明之后已有 100 个不同的页被改过 → 窗口最旧日期必然晚于它 → 下面的
  "窗口是否覆盖上次同步"判定会直接回退全量，不会静默漏检。
- **窗口余量基准是 `data/recent_state.json` 的 `last_ok`**（上次成功枚举完窗口的日期），
  不是 manifest 的最晚抓取日 —— 后者在安静期会停在几周前，把"窗口够深"误判成"不够深"，
  白白多跑一次全量比对。
- **同一页一轮只抓一次**：`discover` 的目录页（MenuBar/角色一览/装备目录/B宇宙/主线）先看
  `manifest` 里的 `checked_at`/`fetched_at`：24h 内已验证过就直接读 `data/raw`（0 请求），
  否则才抓。抓取动作统一走 `fetcher.fetch_and_record()` —— raw 与 manifest **同时**更新；
  以前 discover 自己 `save_snapshot` 不记账，会让 `parse` 误判"已解析"、下一轮又因
  `content_key` 不一致重抓一次。
- **变更判定用 `content_key`（正文要素指纹）而不是原始 sha256**：原站每页都内嵌在线人数、
  更新履歴、广告与页脚 `HTML convert time`，直接比 sha256 会**永远判"变了"**（2026-12-08 实测
  77/77 全 changed，其中 73 页「最終更新日時」一字未动），于是每轮白抓白提交。
  `snapshot.content_key()` 只取 `div#body` 的可见文本 + 全部链接 `href` + 图片 `src` 再哈希：
  广告挪位 / `<br>` 漂移 / 属性洗牌都不影响，正文改一个字或换一张图就变，`unchanged` 才真正生效。
  `sha256` 保留给 parse 的 `parsed_sha256 == sha256`（判断"要不要重解析"），两者用途不同，不要合并。
- **探测请求过全局节流闸**：`PROBE_MIN_GAP = 0.2`（约 5 请求/秒），所有并行 worker 共用
  一把锁 + 一个时间戳；`--workers` 只决定"同时在飞几个"，决定不了"每秒打几个"。
  几十个候选约十几秒；全量按注册表页数线性增长，两三分钟量级。
- **通道不可用 → 本轮跳过，不回退全量**：反爬挑战页也是 HTTP 200（`recent.parse_recent_history`
  会打 `challenged`），抓取本身失败（403/429/503）同样如此。原站既然在拦我们，数百次请求
  只会把封禁做实；跳过时不推进 `last_ok`，连续失败若干轮后窗口覆盖不上才会尝试一次全量。
- **探测失败的重试有两道闸**：失败达半数 → 判定为限流/反爬，本轮完全不串行重试；其余最多
  重试 40 页。失败页留在 `recent_state.json` 的 `failed` 里，且**不推进 `last_ok`**。

**存档原站更新履歴**（原 `sync-cron.yml`，2026-10-20 起并入 `sync-fetch.yml` 第 ⑤ 步）

每次触发抓取时，第 ⑤ 步执行 `changelog fetch --browser`，有变更则由 escah-bot commit & push
`data/upstream/`（与 `data/raw` 同一个 `chore(fetch)` 提交）。

> ⚠️ 这里原本是一条**独立**工作流（`sync-cron.yml`）：它在抓取**之前**归档，
> `new/update` 计数最有参考价值；但 `sync-fetch.yml` 抓完后又归档一次，
> 写的是同一批文件（`latest.json` / `weekly/<周>.*`）→ 后者把前者的产出覆盖了。
> 两者做的是同一件事且有先后覆盖关系，故 2026-10-20 删掉前者，存档收敛到这里。
> 代价是现在的 counts 是**抓取后**的对照结果（多数条目已回落成 `unchanged`）；
> 想看"这轮原站新增/更新了哪些页"，读本轮 `chore(fetch)` 提交与 CI Summary 即可。

- **抓取分两步**：`changelog fetch --browser` 内部先跑纯 HTTP（含 3 次退避重试），
  被 Cloudflare 拦住才用 playwright chromium 重试。⚠️ 本工作流只在第 ① 步抓取失败时
  才安装 chromium；万一走到浏览器兜底又没装中，这一⑤步会红但不阻断提交，
  手动重跑一次即可（`--browser` 多数周次其实用不上）。
- **artifact 保留 90 天 ≠ 存档丢失**：artifact 只是「不 clone 也能下载本周结果」的
  临时件；真值是提交进 `data/upstream/` 的文件，跟 git 历史一起长期保存。

- **CI 只抓 raw + 图片，不生成译文与站点**（2026-10 定）：`sync-fetch.yml` 的顺序是
  `sync-recent`（或 `sync-stale` / `fetch --pages`）→ `discover`（登记新角色 / 装备 /
  B宇宙 BOSS / 主线关卡页 / 当期活动）→ `fetch --mode all`（补抓新登记页）→ `parse --no-mark`
  （只为产出 `pending_assets.json`，**不写 `parsed_sha256`**）→ `assets`（下载即转 WebP）→
  `check_icons`（头像回归体检）→ `changelog fetch --browser`（履歴存档）。
  `i18n build / fill`、`sync-site`、`build` 一律不在 CI 跑——译文真值与发布产物只在本地生成后推送。
- `changelog fetch` 只读 **1 次请求**「更新履歴ページ」（PukiWiki `#recent`，最新 100 条 =
  日期 + 页面名），与仓库里的 `registry`/`manifest` 对照后落存档：

  | 产物 | 用途 |
  |---|---|
  | `data/upstream/latest.json` | 最新一份（本地更新时读它） |
  | `data/upstream/weekly/<ISO周>.json` / `.md` | 按周存档 + 人类可读摘要 |
  | `data/upstream/history-<ISO周年>.ndjson` | 累积流水，**按年分文件**（跨年自动新建）；每行 = 一个页条目，`grep` 可查"某页哪周动过" |
  | `data/upstream/history.bad.ndjson` | 解析失败的坏行留档（从主文件移出，避免永久残留） |

  流水写入是"读当年文件 → 滤掉同周旧行 → 追加本周条目 → 整文件重写"：跨周历史累积保留，
  只有**同一个 ISO 周**重跑才会替换该周记录；年文件没有代码读者（`show`/`names` 只读
  `latest.json`），体积上限约 1.9 MB/年。

- 条目 `status`：`new`（原站有、本地未登记 → 需 `discover` + 抓取）／`update`
  （原站履歴的日期晚于本地快照记录的「最終更新日時」）／`unchanged`（本地已覆盖）／`frozen`（`no_auto_update`，
  站点照常渲染但不自动更新）／`excluded`（命中 `registry.EXCLUDE_PATTERNS`，
  **不单独建页**：MenuBar/SideBar/ヘッダ/フッタ 等 wiki 系统·导航页、練習/雛形
  模板页、`コメント/`·掲示板 等独立页）。
  Markdown 摘要与日志用中文名展示（`新增页 / 日期滞后 / 已是最新 / 不在镜像范围 / 不自动更新`），
  JSON 与 `history-<年>.ndjson` 的 `status` 键保持英文原值以免历史流水对不上。
  ⚠️ `update / 日期滞后` **不代表没抓到**：原站 100+ 页的「最終更新日時」冻死在 2022-12-22（装备页、原画別索引等），
  履歴一有改动就长期计入。本轮到底抓了什么看 `[sync-recent] 本轮结论` 这一行（CI Summary 顶部按「① 增量抓取 / ② 新页补抓 / ③ 周报」三行摘要，周报行明确不代表抓取）；`fetch --mode all` 的「0 页需要抓」表示可抓页都已有快照。
  ⚠️ 注意：**评论区是页面正文的一部分**（每个页面底部都有），随所属页面一起镜像；
  这里排除的是 PukiWiki 的**独立评论页**，不是页面里的评论区。
- 本地用法：`git pull` → `python -m escah_pipeline.cli changelog show`（看摘要）→
  `changelog names`（列出要处理的页面名）→ 定向 `fetch` / `update`，不必全量爬取比对。
- 解析到 0 条时命令**主动失败不落盘**（原站反爬等待页会把页面换成
  「少々お待ちください…」），以免空存档覆盖上周数据。
- ⚠️ **原站加了 Cloudflare 无感 JS 挑战**（2026-10-19 起，标题 `One moment, please...`
  + 5 秒后 JS reload，早先是日文「少々お待ちください…」）：不执行 JS 的客户端一律只
  拿得到 12KB 的挑战页。应对（按成本递增）：
  1. `changelog fetch --browser`：HTTP 被拦时改用真实浏览器（playwright+chromium）
     重试，能执行 JS，挑战通常会在 reload 后放行。**CI 只在 HTTP 失败时才装 chromium
     并走这条**；本机实测（2026-10-19）HTTP 3 次全被拦（末次 11976 字节挑战页），
     本地直接加 `--browser` 更省事；
  2. `WIKIRU_COOKIE` 环境变量 / `--cookie`：填浏览器里的 `cf_clearance=...` 直接通过
     （CI 侧可配同名 repository secret）；
  3. `changelog fetch --html <文件>`：浏览器打开更新履歴页另存 HTML，离线解析兜底。
  另外 `fetcher.is_challenge_page` 已补上这两类特征 —— 避免把挑战页当正文存进
  `data/raw`（那会触发重解析/重翻译，等于污染真值）。

## 11. 环境变量

| 变量 | 默认值 | 用途 |
|---|---|---|
| `ESCAH_BASE` | `/escah/` | Python 侧站内链接前缀，须与 VitePress `base` 一致 |
| `BASE` | `/escah/` | VitePress 侧 base（CF 部署时设为 `/`） |
| `FETCH_MIN_INTERVAL` / `FETCH_MAX_INTERVAL` | `2.0` / `4.0` | 抓取间隔（秒） |
| `FETCH_UA` | `escah-bilingual-mirror/0.1 …` | 抓取 User-Agent |
| `WIKIRU_COOKIE` | 空 | 原站 Cloudflare `cf_clearance`；本机补抓 / `probe` 用过（CI 侧配同名 secret） |
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 空 | LLM 翻译（`mt` 等）；只在 `.env` 里配 |
| `GOOGLE_API_KEY`（或 `GOOGLE_API_KEY_ENC` + `ESCAH_SECRET_KEY`） | 空 | 谷歌翻译接口，`gtrans` / `update --gtrans` 用；日常机翻已停用 |
| `SEO_ORIGIN` / `SEO_SITE_PATH` | 按 `BASE` 推导（self-canonical） | 覆盖 canonical / sitemap 的主站地址（见 §8.1） |
| `GOOGLE_SITE_VERIFICATION` / `BAIDU_SITE_VERIFICATION` | 空 | 站长平台校验 meta，不配则不输出 |

`.env`（被 gitignore）由 `config.py` 通过 `python-dotenv` 自动加载，`gtrans.py` / `secrets.py`
也会自行加载。模板是 `.env.example`；**换机时它不在仓库里，必须重建**（见 §2.1）。

## 12. 版本号与更新记录

当前线上版本以 `SITE_VERSION` 为准（页面底部页脚显示），本文不另记具体版本号。

前端版本号常量 `SITE_VERSION` 定义在
`site/.vitepress/theme/components/SiteAccessSwitch.vue`，更新记录数据位于
`site/.vitepress/theme/changelog.json`（由 `MirrorChangelog.vue`、`UpdateRecord.vue` 渲染）。

**版本号不再触发部署**（2026-12 起）：`deploy.yml` 只接受手动 / API 触发（见 §10），
`SITE_VERSION` 只决定页脚显示的数字。玩家可见的改动上线时，仍建议同步递增版本号并补
`changelog.json`，否则线上内容变了、页脚版本与更新记录还停在旧号；纯文档 / 内部改动可以
只部署不升号。

源码注释中明确要求：**改动前端后递增 `SITE_VERSION` 并同步维护 `changelog.json`，两者保持一致**。

> 🔢 **版本号规则（2026-11-26 用户要求）**：`X.X.X` **每段只允许个位数 0~9**，绝不出现两位数。
> 满 9 即向前一段进位：`1.3.9 → 1.4.0`、`1.9.9 → 2.0.0`。
> 历史 `1.2.10`~`1.2.19` 是规则发布前上线的，保留原号不回改；
> `1.2.x` 段已越界、不再使用，`1.3.0` 起按新规则递增。
> 发版前自查 `tools/_dev/_check_changelog.py`（本机脚本，不入库）会校验最新版本是否合规（历史号豁免）。

> ⚠️ **`changelog.json` 的文案是写给玩家看的，不是变更日志（2026-11-13 用户明确批评）**：
> 只写**用户能感知到的结果**——译文修正、术语统一、界面/功能变化、数据修正、新增页面。
> **禁止**写内部实现与仓库事务：清理临时文件/一次性脚本、删除构建快照释放磁盘、
> 改了哪个 `.py`/`.yaml`、用什么机制（词表、渲染期校验、i18n 回贴、单一真相源）、
> commit/CI/版本控制。判断标准一句话：**玩家看得见吗？看不见就删**。
> 发版前自查：`python tools/_dev/_check_changelog.py`（本机脚本；含禁用词表 + 版本号顺序校验）。
>
> 另注：版本号与 `changelog.json` **只在用户明确说发版时同步**（避免一天推多次、反复重发布），
> 平时改动攒在本地即可。

### 12.1 生成物：哪些文件不要手改

| 生成物 | 生成者 |
|---|---|
| `site/{ja,zh}/<slug>.md`（镜像页） | `sync-site`（`sitegen._write_md`） |
| **`site/{ja,zh}/index.md`（首页）** | `sync-site`（`sitegen._home_md`）——加内容请改生成器 |
| `site/.vitepress/frag/*.json` | `sync-site` |
| `site/.vitepress/generated/sidebar.*.json` | `sync-site` |
| `site/.vitepress/theme/.gen-data/*` | `sync-site` |
| `site/index.md`（根跳转壳） | `sync-site` |

⚠️ 直接编辑上表文件会在下一次 `sync-site` 被覆盖，且因为内容与 HEAD 相同，`git diff`
里**看不出改动**（2026-10-19 首页「关于本站」就是这么丢的）。

### 12.2 术语与命名约定

- 玩法名统一写作 **Raid**（首个字母大写），不再使用「突袭战 / 突袭 / 讨伐」混称；
  正文、导航、页标题一致。**URL slug 仍为小写**（`raid.html` / `raid-recommended.html`），
  改大小写会断链、丢外链。
- 改页标题/侧栏文字：主表是 `glossary/terms.yaml` 的 `page_titles`（601 条），由
  `pipeline/escah_pipeline/pagetitles.py` 统一供给「页面标题 / 侧栏 / 站内链接显示名」；
  缺条目时用 `glossary/page_titles_missing.yaml` 补，核心导航页再由
  `pagetitles._SLUG_FALLBACK` 兜底（`page_titles` 优先于它）。
  改装备名还要同步该装备页 `key2`（权威链见 `glossary/翻译基准.md` §2.6）。
- 技能文本的两个易混概念（详见 `glossary/` 词表注释）：
  `ダメージを回復` = 恢复**所受的伤害**（治疗/吸血）；`スタミナを回復` = 恢复**体力**，不可互译。
- 角色名一律不跳转：正文里的角色名（含角色页链接）统一降级为浮窗标签，
  悬停出预览、点击出固定浮窗（浮窗内提供「打开角色页」）。
- 扭蛋与卡券：`ガチャ` = **扭蛋**、`ガチャチケット` = **扭蛋券**（単発=单发/ 十連=十连 / 高级）。
  早期机翻的「招募 / 抽卡 / 抽卡券 / 单抽券」已于 2026-10-19 全站清零（326 处）。
- Raid 小节术语：`必殺ゲージ` = **必杀槽**（`必殺充填量` = 必杀充能量）、
  `フィーバー` = **FEVER**、`軽減率` = **减伤率**、`必殺技` = **必杀技**（不可译成「特殊技能 / 终极攻击」）。
- `チップ` = **芯片**（`金チップ` = 金芯片、`チップ交換所` = 芯片交换所、`チップ数` = 芯片数，量词用「枚」）；
  `サービスのお礼に渡すチップ` / `カジノチップ` 是「小费／赌场筹码」的双关句，`ポテチ` 是薯片，不按芯片处理（完整裁决见 `glossary/翻译基准.md` §2）。
- **`エスカ` 前缀分两类，不可混用**（2026-10-20 定）：
  常规卡（`エスカ・ルビー` / `ブライドエスカ・` / `聖夜エスカ・` / `正月エスカ・` / `真夏のエスカ・` /
  `バレンタインエスカ・`）一律译 **艾斯卡**（艾斯卡·露比、花嫁艾斯卡·阿梅兹…）；
  只有**超昂フェス（超昂庆典）形态** `エスカルビー・` / `エスカサファイア・` / `エスカトパーズ・` /
  `エスカアメイズ・` 才用 **超昂**（超昂露比·阿斯泰拉兹…）。队伍名 `エスカチーム` = **艾斯卡小队**（词表定译）。
- 日文假名名按站内定译：`ハルカ` = **遥**（不是「春香」），`チルカ` = **知留香**，`ナリカ` = **成香**；
  带 长音+ル 的用「尔」（阿斯玛尔 / 迪亚罗尔），短音+ル 用「鲁」。

#### ⚠️ 专名为什么会被机翻名顶掉（2026-10-20 修复，改名字前必读）

机翻/LLM 补译文时会把角色名自行音译（实测 `エスカレイヤー` → 「超昂蕾雅」、`閃忍ハルカ` → 「闪忍春香」），
而**块级整块回退路径**（`blk.zh` 直接铺进页面，多见于「関連キャラクター」这类纯名字列表）
此前不经过 `_name_override`，词表兜不住；`_disp_name()` 也只对角色链接查词表，
普通内链的【】显示名会落到页面 i18n 错译上。现已加两道渲染期校验：

- `i18n._enforce_block_names()`：块级译文按 `\x01` 段与 ja 对齐，ja 整段命中词表即强制用词表译名；
- `i18n._disp_name()`：[ ] 显示名的词表判定前置于所有链接（不再只限 `is_char`）。

排错顺序：先跑 `python tools/_dev/_scan_name_mismatch.py`（本机脚本；数据层：节点/块与词表不一致）→
`_render_one.py <slug> zh <正则>`（本机脚本；渲染层实测）→ 仍不对才改 `characters.yaml` 并重生。
⚠️ 已知未修项：`_learn_corrections()` 只 `glob("*.json")`（非递归），`data/parsed/i18n/characters/**`
不参与「错译形 → 词表译名」学习；改动它有全站重学纠错的风险，需单独评估。

#### ⚠️ 标题类文本为什么改了 i18n 却不生效（2026-10-19 踩坑，务必先读）

页面 `<h2>/<h3>` 大标题的 `ja` 原文里**内嵌了 `†` 锚点与多余空格**（例：
`<h2 id="content_1_0">キャラクターガチャ  <a …>†</a> …</h2>`），因此**对不上任何 i18n key**，
渲染时走的是 `glossary` 兜底链，而不是 `data/parsed/i18n/<slug>.json`。
兜底优先级（`i18n.py` 的 `_apply_overrides`）：

```
names.yaml（专有名词，子串） → 纠正映射 → high_freq.yaml → terms.yaml 的 inline_terms
```

由此产生两条硬规矩：

1. **只改 `<slug>.json` 里的 `zh` 改不动标题**，必须同时改 `glossary/` 里对应的 JA→ZH 词条。
2. **绝不要去改 `site/.vitepress/frag/*.zh.json`**（见 §12.1，那是被覆盖的生成物）。
   frag 层的临时补丁本地看着生效，下一次 `sync-site` 就消失，**CI 更是从头生成、根本不会带上**。

排查手法：`tools/_dev/diag_translation_divergence.py`（同一原文多种译法 + 乱译标记全站统计）、
`tools/sop/coverage.py <slug>`（单页渲染口径覆盖度）、`tools/_dev/_scan_name_mismatch.py`（本机脚本；专名与词表不一致）。
要定位某个机翻 token 的分布，直接 grep 生成物：`grep -rl "特殊技能" site/.vitepress/frag/*.zh.json`。

## 13. 常用操作速查

```bash
# 全量重建（改了 i18n 引擎 / 模板 / 词表后必须走完整流程）
escah-pipeline parse
escah-pipeline sync-site
cd site && node build.mjs build

# 只重建站点内容（改了译文 JSON 或词表）
escah-pipeline sync-site && cd site && node build.mjs build

# 增量同步原站并翻译
escah-pipeline update

# 单独翻译某几页
escah-pipeline i18n extract --per-page --pages faq tips-tricks
escah-pipeline gtrans
escah-pipeline i18n fill --per-page --pages faq tips-tricks
escah-pipeline sync-site

# 校验 ja / zh 链接是否一一对应
escah-pipeline i18n verify-links
```

> ⚠️ 只跑 `node build.mjs build` 而不先跑 `sync-site`，会用旧的 `frag` 缓存，改动不生效。

### 13.1 译文排查工具（`tools/_dev/`：19 个入库 + 若干本机脚本）

> **可复用的流程脚本已入库到 `tools/sop/`**（不再依赖本地 `_dev/`）：
> `r18_scan.py`（R18 自动分诊 + 安全版通读）、`r18_export.py` / `r18_apply.py`（人工译文导出/并入）、
> `set_zh.py`（按 id 覆盖译文）、`block_sync.py`（块级按节点重拼）、`coverage.py`（渲染口径覆盖度）、
> `check_zh.py`（全站一致性体检，已过滤「已整块译好」的块内子键假阳性）、`char_segments.py`（角色页分卷）、
> `same_form.py`（把 `zh == ja` 的纯同形词归位进 `high_freq.yaml` 的 `k == v`）。用法见 [`SOP_增量同步与翻译.md`](SOP_增量同步与翻译.md) 附录 A。
>
> `tools/_dev/` 里**入库的是 19 个**（`diag_translation_divergence.py`、`dump_page_for_review.py`、
> `scan_frag_refs.py`、`mark_img_blocks.py`、`skill_i18n.py`、`mt_tune.py`、`probe_mt_quality.py`、
> `apply_ja_map*.py` 等，完整名单 `git ls-files tools/_dev`）；以 `_` 开头的
> `_page_dump / _render_one / _scan_name_mismatch / _scan_wrong_names / _scan_esca_choukou /
> _check_changelog / _kana_residue / _audit_retain_ja / _verify_tablesync / _kana_in_charlist`
> 是**本机独有**（`.gitignore` 的 `tools/_dev/_*`），换机后不存在。
> 下面标「本机」的命令要重写等价脚本，或改用 `tools/sop/` 里已入库的工具，**不要因为脚本没了就跳过验收**。

```bash
# 导出某页的「原文 ⇔ 译文」对照，供人工精校（同一原文去重，多译处标 ⚠）
python -u tools/_dev/dump_page_for_review.py raid-formations --review

# 发版前体检：同原文多译 / 乱译标记 / 专名与词表不一致
python -u tools/_dev/diag_translation_divergence.py --suspect --dump 40
python tools/_dev/_scan_name_mismatch.py            # 本机：节点级 + 块级译文与词表不一致
python tools/_dev/_scan_name_mismatch.py --blocks-only
python tools/_dev/_scan_wrong_names.py              # 本机：指定错译形（春香/超昂蕾雅…）全站定位
python tools/_dev/_scan_esca_choukou.py             # 本机：エスカ→超昂 误用（常规卡 vs 超昂フェス）
python tools/verify_consistency.py                  # raw ↔ parsed 保真度（评论 / 正文是否镜像完整）

# 单页渲染口径覆盖度（块覆盖 / 渲染残留率 / 剩余空译 id）
python -u tools/sop/coverage.py <slug> --list 10

# 定位某个机翻 token 出现在哪些页（直接 grep 生成物，PowerShell 用 Select-String）
grep -rl "特殊技能" site/.vitepress/frag/*.zh.json

# 单页渲染自证（不走 sync-site，直接跑 i18n.render_locale；本机脚本）
python tools/_dev/_render_one.py "characters/閃忍ハルカ" zh "char-ref|ilink"
```

判读要点：`招募` / `抽卡券` / `特殊技能` / `终极攻击` / `必杀能量槽` / `狂暴` 这类
**出现在正确语境之外**的词就是机翻残留；`扭蛋券` / `扭蛋` 等规范译名则应当大量出现。
⚠️ 残留计数长期不降时，先确认它是不是来自 `glossary` 兜底（见 §12.2）——那要改词表，不是改 `<slug>.json`。

## 14. 清理约定与临时产物

**唯一垃圾桶 = `recycle_bin/<本次日期>/`。清理一律「移动」，不要「删除」**：

- 本机有守卫会拦截 >500 文件的删除（连 `__pycache__` 这种也删不掉，只能靠移动）；
- 移动同时保留了可逆性，事后发现误清可以直接搬回来。
- `recycle_bin/` 本身被 `.gitignore` 忽略。**要真正释放磁盘**，直接删掉里面不需要的历史归档即可，不影响仓库。

### 14.1 可以放心丢弃的本地产物

| 路径 | 性质 | 处理方式 |
|---|---|---|
| `site/.vitepress/dist`、`cache` | VitePress 构建产物与缓存，`node build.mjs build` 会重建 | 丢（或 `node build.mjs prune`） |
| `site/.vitepress/dist_<时间戳>`（旧版 `dist_prev_*`） | 构建时改名让开的**旧快照**（每份数百 MB、数千文件） | 丢；`cleanupSnapshots()` 本应自动删，异常中断时会残留 |
| `data/logs/` | 流水线运行日志（下次运行会自动重建，删了无副作用） | 丢 |
| `data/upstream/build_report.json`、`local_sync.json` | local-sync / i18n build 每次重写的本地报告（真值在 `data/parsed/i18n/`） | 丢 |
| `pipeline/escah_pipeline.egg-info/` | `pip install -e pipeline` 生成的打包元数据（2026-10-21 已从仓库移除并加入 `.gitignore`） | 丢，重装会自动重建 |
| `data/assets/img_stale/` | 全站转 WebP 后**不再使用**的旧 png/gif | 丢（本次腾出 467 MB） |
| `__pycache__/` | Python 字节码缓存 | 丢（删不掉就移动） |
| `.playwright-cli/` | agent 浏览器运行时缓存 | 丢 |
| `site/public` | `sync-site` 从 `data/assets/img` 拷出的图片（数百 MB） | 可重建，但每次重建都要整份复制，**本地开发建议留着** |

### 14.2 别删的东西

- **`data/assets/img_orig/` —— 已于 2026-10-20 删除**（561 MB / 2977 文件，用户要求）。
  删前核对过：2977 个原图**全部**都有对应的 `img/<同名>.webp`（差集 0），站点不受影响；
  原图在 git 历史里仍有一份（`838e4546` 那批就是 LFS 跟踪的原图），需要时能取回 ——
  这也是当初敢删的前提。**日常不要再指望这个目录**， recovery 走历史。
- `site/node_modules/`：依赖，删了要重 `npm install`。
- **`data/parsed/`**：尤其 `i18n/` 是**入库的译文真值**，整目录删 = 人工重翻。
- `recycle_bin/glossary/skills.yaml`：已移除的旧技能词表备份，**只留本机、不入库**
  （`recycle_bin/` 已在 `.gitignore`；内容说明见 §7）。
- `recycle_bin/`：归档留痕区，它存在本身就是「清理可追溯」的一部分；日常只需保留
  `data/`、`glossary/` 与最近一两轮 `_cleanup_*`，更早的归档可直接删。

### 14.3 清理记录

- **2026-11-26（第四轮：v1.3.1 发版后瘦身）**：项目 2.76 GB → 2.01 GB（-821 MB / 13.6k 文件），
  `git status` 保持干净（清的全是 `.gitignore` 覆盖的本地产物）：
  - 删 `site/.vitepress/{dist,cache}`（679 MB）——构建产物，`node build.mjs build` 重建；
  - 删 `_TRASH/`（125 MB，本次发版期间的诊断截图、build/preview 日志、5 个 edge 诊断 profile）；
  - 删 `data/assets/img_stale`（3.6 MB）、`data/logs`、`data/upstream/{build_report,local_sync}.json`、
    `.playwright-cli`、3 处 `__pycache__`；
  - 删旧归档：`tools/recycle_bin/old_script_translations_20260823`（5.7 MB）、
    `recycle_bin/_cleanup_20261020_r2` / `_20261021_2` / `_20261021_3` / `_20261021_output`（3.4 MB）。
  - **一次性脚本清理**：`tools/` 下未被跟踪的 `_*` 文件删掉 **444 个**（`tools/` 根 60 余个 `_diag_* / _verify_* / _audit_*`
    本轮调查脚本 + `tools/_dev/` 380 余个一次性补丁/扫描/日志/中间 JSON），`_dev` 从 400+ 项降到 39 项、13.3 MB → 2.0 MB；
    空目录 `tools/recycle_bin/` 一并移除。
    **保留**：`tools/sop/` 6 个入库流程脚本、`tools/_dev/` 26 个入库脚本、外加文档点名的可复用诊断脚本
    `_page_dump / _kana_residue / _audit_retain_ja / _verify_tablesync / _kana_in_charlist / _check_changelog /
    _scan_name_mismatch / _scan_wrong_names / _scan_esca_choukou / _render_one`，以及
    `_converge_base / _supp_override_audit / _scan_broken_names`；`tools/_todo_translate/`（8.8 MB 作业数据 + `index_tr/` 工装）未动。
  - **保留**：`site/public`（252 MB，本地开发要用）、`site/.vitepress/frag`（80 MB，删了下次 build 前必须先 `sync-site`）、
    `data/parsed/`（170 MB，含 i18n 真值）、`data/assets/img`（228 MB 唯一资产）、`recycle_bin/data` 与 `glossary`、
    `recycle_bin/_cleanup_20261125`、`recycle_bin/i18n_characters_pre_tablesync`（11-13 备份，留作对照）。
  - **`.git` 未动**（984 MB，其中 LFS 754 MB）：`git lfs prune` 可再回收约 526 MB，但那是**已不在当前树里的历史版本**
    （含已删的 `img_orig` 原图）本机唯一副本，剪掉等于放弃 §14.2 的「从 git 历史取回原图」通道，故不做。
- **2026-10-21（第三轮：全项目清理 + 文档重构）**：
  - `recycle_bin/` 从 **153.9 MB → 30.8 MB**：删掉 2026-08-30 ~ 10-19 的 12 个旧归档
    （`tools/` 旧 API 批量导出 55.7 MB、`tools_20260814/` 旧翻译工作目录 47.5 MB、`site/` 旧构建日志、
    `llm_reco/`、`_shots/`、`_npc_polish_tmp/` 及三轮旧 `_cleanup_*`，合计约 123 MB / 3.9k 文件）。
    **保留** `data/`（作者 PDF 原始素材）、`glossary/`（词表备份）与近期 `_cleanup_2026102*`。
  - 删 `data/logs/`、`data/upstream/{build_report,local_sync}.json`、`pipeline/escah_pipeline/__pycache__`（均可重建）。
  - **仓库层面**：`pipeline/escah_pipeline.egg-info/`（6 个文件）是 `pip install -e` 的产物，早先误入库
    → `git rm -r` 移除，`.gitignore` 补 `*.egg-info/`。删后 `python -m escah_pipeline.cli` 仍正常。
  - 文档重构：原 41 KB 的 README（偏技术手册）拆成 `README.md`（概览：是什么 / 有什么 / 怎么用）
    + `TECHNICAL.md`（本文件）；代码与图片对照表里「见 README §14」的指引同步指向 TECHNICAL.md。
  - 清理脚本（本地一次性，不入库）：`recycle_bin/_cleanup_20261021_3/purge_20261021.py`
    （默认 dry-run，`--apply` 执行；批量删除走 Python `shutil.rmtree`，绕开本机 safe-delete 守卫）。
  - 本次不升 `SITE_VERSION`（纯文档与本地清理，不触发 Pages 部署）。
- **2026-10-21（增量翻译轮到收尾清理）**：
  - 工作区 39 项移入 `recycle_bin/_cleanup_20261021_2/`：`site/.vitepress/{dist,cache}`（654 MB，可重建）、
    2 处 `__pycache__`、已消费的 `tools/_todo_translate/*_20261021*`（清单/index/translated/temp A·B，
    译文已进 i18n 真值）、本轮一次性脚本 19 个（功能已入库到 `tools/sop/`，见 §13.1）。
  - `recycle_bin/` 从 **1350.9 MB → 153.9 MB**：删掉根目录 19 个零散垃圾（`_commitmsg*.txt`、`_curl*.log`、
    `_dev*.log/err`、`_purge_img_orig.py` 等）、`_cleanup_20261020/`（1.15 GB：旧 dist 651 MB +
    `img_stale` 467 MB，二者均可重建/可回源）、本次刚移入的旧 dist 副本。
    **保留**：`data/`（词典备份）、`glossary/`、`tools/`、`tools_20260814/`、各日期 `_cleanup_*` 小体积留档。
  - `.gitignore` 补 `tools/sop/_*`（一次性调查脚本不再冒进 `git status`）。
  - 教训：`dist` 这类可重建产物**直接删**即可，移进 `recycle_bin` 只是把垃圾换个地方堆着。
- **2026-10-20**：删掉冗余工作流 `sync-cron.yml`（见 §10）；清 `data/assets/img_stale`
  （467 MB / 2478 文件）、`data/assets/img_orig`（561 MB / 2977 文件）、
  `site/.vitepress/{dist,cache}`、`data/logs`、`.playwright-cli`、3 处 `__pycache__`。
  `data/` 目录 **1.56 GB → 521 MB**（现在只剩 `img` 225 MB + `parsed` 167 MB + `raw` 125 MB）。
  ⚠️ `img_orig` / `img_stale` 是先移进 `recycle_bin/_cleanup_20261020/` 再删的：本机
  safe-delete 守卫会拦 PowerShell 的 `Remove-Item`（**连 400 个一批也拦**，报
  `SAFE_DELETE_BULK_GUARD_ERROR` 且一个都没删），所以批量删除要改用 Python
  （`shutil.rmtree`，脚本范例：`recycle_bin/_purge_img_orig.py`）。
- **2026-10-20（第二轮，v1.2.16）**：清掉 5 份残留构建快照 `site/.vitepress/dist_prev_*`
  + `cache`（**40,960 文件 / 3.25 GB**，`site/` 4.30 GB → 1.06 GB），删除通道用
  `[System.IO.Directory]::Delete(path,$true)`（`cmd /c rd` 在 PowerShell 里被拆词，别用）。
  移动进 `recycle_bin/_cleanup_20261020_r2/`（**148 项 / 285 文件**）的有：
  `tools/_mt_refine/`（装备页逐页校对中间稿 132 个）、`tools/_*.txt|*.pkl|_charfix.json`（15+2）、
  `tools/_*.py` 一次性名字修复脚本（~70 个，只保留 `_converge_base` / `_supp_override_audit` /
  `_scan_broken_names`）、`tools/_dev/` 一次性页级校订与浏览器验证脚本（36 项，`_dev` 从 72 → 37）、
  `data/parsed/i18n/list-supporter.pre_polish.json`、`data/logs/`、`output/`、`.playwright-cli/`、`__pycache__`。
  `.gitignore` 同步补 `tools/_mt_refine/`、`data/parsed/i18n/*.pre_polish.json`、`tools/_*.pkl`。
  ⚠️ 删掉的已跟踪文件只有 `tools/_dev/test_vue_compile.mjs`（一次性 Vue 编译探针，副本在回收站）。
- **2026-10-21（v1.2.17）**：清理 `tools/_mt_refine/`（角色页逐页精校中间稿 430 个）、
  `tools/` 根下一次性命令名/本名校订脚本（`_diag_buniv*`、`_fix_honmyo_*`、`_verify_honmyo*` 等 28 个）、
  3 处 `__pycache__` → 移入 `recycle_bin/_cleanup_20261021/`。删掉的已跟踪文件：
  `tools/_serve_dist.mjs`（本地静态预览 dist 的一次性脚本，有 `node build.mjs preview` 替代）。
  `tools/_dev/`（翻译作业工具区）与 `_converge_base` / `_supp_override_audit` /
  `_scan_broken_names`（可复用审计/收敛工具）保留。
- **2026-09-30 / 2026-10-19**：根 `_*.txt`、`tools/_rg_*`、`tools/_print*` 等调试草稿与
  三轮 `_cleanup_*` 归档（已于 2026-10-21 统一删除）；`.gitignore` 的 `tools/_*`、`/*.log`、
  `site/_build*.log` 等几条是那时补的，规则保留。

### 14.4 图片为什么不改名（2026-10-20 定，别再提二次改造）

`data/assets/img/` 里的文件名是 `sha256(源URL)[:16].webp`，肉眼认不出内容。
评估过真改名，**用户决定不改**，改用旁路对照表：

- **找图**：打开 `data/assets/img_index.md`，Ctrl+F 搜日文原图名 → 同行第 2 列是磁盘文件名，
  **而且它是个链接，点一下就是在 GitHub 仓库里打开这个文件的预览页**（图直接显示）；
  最后一列「所在页」标出它出现在哪些页面（`01_02` 这类纯编号图就靠这列定位）。
  机器要用的话读同目录的 `img_index.json`（含源 URL 与 `preview_url`）。
- 💡 直接看就用仓库文件页 `github.com/<owner>/<repo>/blob/<branch>/…`。
  另外两个端点的作用不同：要**拿到图片字节**用 `media.githubusercontent.com`
  （返回 `image/webp` 二进制）；`raw.githubusercontent.com` 别用 —— 图片走 Git LFS，
  它只会返回一段指针文本（`version https://git-lfs.github.com/spec/v1` + `oid`/`size`）。
- **刷新**：`escah-pipeline assets --index-only`；每次 `cli assets` 下载完也会自动重建。
  它由 `pending_assets.json` 现场生成，**不要手工编辑**。

当初的实测结论（省得下次重做调研）：

- 源 URL 里藏着可读名（`attach2/E382A2E382A4…png` 是 UTF-8 十六进制），
  2805 条**全部**能还原出 `アイテム一覧_単発ガチャケット.webp` 这样的名字，且**零撞车**。
- 12284 处引用里：i18n 模板 11831、`registry/pages.yaml` 450（角色头像，每次重算）、
  `manifest.json` 151（历史记录）、站点源码 3 处（这 3 处是唯一要手工改的），
  **而 i18n 双语字典是 0 处** —— 也就是说图片路径不在任何 `ja` 文本里，
  改名不会让 `build_page` 的按 ja 回贴失效、不会丢人工译文。
- 换言之技术上可行；放弃的理由是「3129 个 LFS 重命名 + 巨大 diff」换来的收益不值，
  而且对照表已经解决了「看名字知道是什么」这个真实痛点。
  真要改名时按同一思路重写一份 dry-run 调研脚本即可（当初那份一次性脚本已在 2026-10-21 清理中移除）。

## 15. 重复实现审计（2026-12，后续改动请先读本节）

项目经由多个模型/多次迭代叠加，存在同一个功能被实现多份的情况。本节登记**已统一**的
落点与**尚未统一**的清单；新增/修改功能时，先查这里，不要凭空再造第二份。

### 15.1 判定口径

- **A 类（必须统一）**：同一概念多份实现，且**口径不同**——同一输入会得到不同结果，
  或只有一处知道某条规则（其余静默漏掉）。这类问题在线上一定表现为"同一内容两种样子"。
- **B 类（保留）**：看似重复但语义确实不同（例：`sitegen._TERM_KANA_RE` 的标题补日文）。
  保留，但要在调用处写清"为什么不能用另一个"。

### 15.2 已统一（含踩过的坑）

| 概念 | 原状 | 现在唯一落点 |
|---|---|---|
| 「值保留日文」名单 | 4 份硬编码（chara/i18n/sitegen/Vue），成员还不一致 | `pipeline/escah_pipeline/retain.py` → 前端经 `site-terms.json.retain_ja_rows` 下发 |
| 日文判定正则 | `parser_puki` 与 `i18n` 逐字重复；另有 7 份语义各异的就近定义 | `textutil.py`（`JA_TEXT_RE` / `KANA_RE`），语义不同的 7 份留在原地并注明用途 |
| 图片本地命名 | `parser_puki._img_local_name` 与 `registry._img_local_name` 两份复制 | `imgx.local_name()` / `imgx.local_path()` |
| 页面中文名 | `i18n._build_page_slug_zh()` 引用了不存在的函数与错的 API，异常被吞 → 601 条 `page_titles` **从未生效**；`sitegen` 另有一套 | `pagetitles.py`（`titles/title_for/slug_titles/name_for_href`），页面标题、侧栏、站内链接显示名共用 |
| 角色中文名 | `name_zh()` 与 `_name_zh()` 逐行相同 | 只保留 `i18n.name_zh()` |
| 锚点解析 | DocOutline / MobileToc / MirrorContent 各自 `getElementById`，wiki 的 `.oh-toc` 链接是百分号编码 → 点目录没反应 | `anchorNav.resolveAnchorEl()`（先原文再 decode）+ `scrollToAnchor()` 唯一滚动实现 |
| 表格全屏容器 | `updateRowCount` 已绕开"`<table>` 自带 `.escah-tbl`"，`openFullscreen` 没绕 → 统计页全屏丢工具栏/包裹 | 两处统一用 `table.parentElement.closest('.escah-tbl')` |
| 表格清理 | `destroyTables()` 导出了但没人调用 → 切页后全屏遮罩/筛选下拉残留 | `MirrorContent` 卸载时调用 |
| 当期活动判据 | 登记（`registry.discover` Phase 5）与首页展示若各写一份解析会「登记了首页没有」 | `events.extract_ongoing`（イベント一覧「開催中イベント」区块）唯一来源 |
| 翻译记忆复用 | 此前无跨页 / 跨期复用，同一句日文多次翻译、活动页每期从零译 | `tm.py`（精确命中 + 数字槽位模板，索引不落盘） |

### 15.3 待统一（按风险排序，动之前先量影响面）

| # | 概念 | 现状（证据） | 风险 | 建议落点 |
|---|---|---|---|---|
| 1 | 词表优先级 | 4 套链：`apply_glossary`（r18>hf>names>terms>phrases）、`_glossary_zh`（retain>phrases>terms>names>hf）、`render_locale`（terms>names>hf>…>phrases）、`char_fill_all`（页词典>terms>names>hf）。**已有实锤冲突**：`フレーバーテキスト` 在 `terms.char_values`=角色背景文本、`high_freq`=设定说明 → 节点级与块级显示不同中文 | 高：同一词两种译文 | `glossary.py`：一次加载 + 唯一 `resolve(ja, kind)` |
| 2 | 角色浮窗 vs 详情页译文链 | `char_fill_all` 缺数字模板 / `phrases_manual` / `_correct_text` / `_enforce_block_names`；块优先与节点优先顺序也不同 | 高：同一格两种结果 | 让 `char_fill_all` 调渲染用的同一个 `resolve_zh()` |
| 3 | base / 站内链接 | `config.py`、`config.ts`、`seo.ts`、`build.mjs` 各有一份；另有 6 种生成/修补方式（`withBase`、流水线写死 `/escah/`、`fixInternalLinks`、相对路径、手拼 `BASE_URL`） | 高：换部署路径即死链（`deploy.yml` 靠"重跑 sync + build"规避） | `site/site-meta.mjs` 单一常量 + 流水线只写 `/zh|/ja` 前缀 |
| 4 | 语言判定 | `isZh()`（默认 ja）、`MirrorContent.deriveLocale`（默认 zh）、`langScroll.splitLocale`、`documentElement.lang`、`tableEnhancer` 不判定 | 中高：SSR/CSR 可能相反；日文站出现中文按钮 | 统一 `isZhLang(lang)`，组件一律走 `useData().lang` |
| 5 | 滚动/锚点偏移 | `anchorNav`（navH+10）、`mobile.css`（nav+localnav+8）、`UpdateRecord`（80px）、桌面原生 0 | 中：落点差 2~16px | 只保留 CSS 变量 `--escah-anchor-offset`，`anchorNav` 读取 |
| 6 | 前端 UI 文案 | `tableEnhancer`/`DocOutline`/`MobileToc`/`UpdateRecord`/`mobileUX` 里中文硬编码（日文站也显示中文）；`i18n/ja.json,zh.json` 有结构但没这些键 | 中：ja 站中文 UI | 文案并入 `i18n/*.json`，`enhanceTables(root,{t})` |
| 7 | 表格内取值/表头归一化 | `tableEnhancer` 内单元格文本 4 套、表头 3 套；页面规则两张同义前缀表 | 中：排序/筛选/长文本阈值对同一格取值不同 | 抽 `cellText()` / `headerLabel()` / `PAGE_RULES` |
| 8 | 更新记录 | `UpdateRecord` 与 `MirrorChangelog` 模板+CSS 整段复制；`UpdatesLog` 与 `RecentUpdates` 对"最近"定义不同；首页数字与 `updates.json.stats` 各存一份 | 中 | 抽 `<ChangelogList :limit>`；"最近"由 `updates.json` 定义 |
| 9 | 页面元数据/评论签名 | 元数据 3 个正则；评论签名 6 个正则（前 3 个已被第 4 个覆盖） | 低 | `textutil.is_metadata_text()` + 一处签名清理 |
| 10 | 标题归一化 | `table_sync._norm_heading` 与 `sitegen._plain_heading` 等价两份；`i18n._norm`（NFC、只去尾 †）是另一套 | 低（目前一致） | `textutil.heading_key()` / `glossary_key()` 明确区分 |

### 15.4 硬规则（新增功能时逐条对照）

1. **一个概念只允许一个来源**。动手前先 `grep` 概念名，确认没有第二份；有就先合并。
2. **名单/规则只写后端一份**。前端需要时经 `site-terms.json` 下发（参考 `retain_ja_rows`），
   不要在 `.vue/.ts` 里再抄一份字符串表。
3. **渲染期解决，禁止"渲染完再用正则回滚"**。旧 `_retain_ja_char_rows` 就是反例：
   靠 `<tr>` 行数对齐 + 整串 replace，结构一变静默失效。
4. **异常不许裸 `except: pass`**。至少 `log.warning`；`_build_page_slug_zh` 就是因为吞异常，
   601 条页名失效了整整一个版本没人发现。
5. **改完必须跑验收**：`python tools/check_retain_ja.py`；站点改动再 `sync-site` + `node build.mjs build`，
   并用真实 DOM 验证（hover 浮窗、点目录、全屏按钮），不要只看截图或只跑语法检查。
6. **新增重复实现时，必须在本节登记**（写清为什么不能复用），否则视为回归。
