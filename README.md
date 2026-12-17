# 超昂大战 攻略 Wiki · 中日双语镜像站

把日文攻略 Wiki [「超昂大戦エスカレーションヒロインズ 攻略 Wiki」](https://escalationheroines.wikiru.jp/)
整套搬下来，逐句译成简体中文，做成**中日双语的静态攻略站**：
角色数据、必杀技 / 固有特效、觉醒与装备、Raid 与活动、道具清单，都能在一个站里查。

**在线访问**

| 站点 | 地址 | 说明 |
|---|---|---|
| Cloudflare Pages | <https://escah.pages.dev/> | 全球 CDN，根路径部署，地址最短 |
| GitHub Pages | <https://allindusk.github.io/escah/> | 与代码仓库同源，国内访问可能偏慢 |
| 原站 | <https://escalationheroines.wikiru.jp/> | 内容与数值以原站为准 |

进站默认简体中文，右上角可切换「日文 / 中文」与明暗主题，页脚可切换「访问线路」并查看 GitHub 仓库与版本号；两个镜像内容完全一致，哪个快用哪个。
切换语言后会停在原来读到的那一节，不会跳回页首。

> 个人非商业爱好项目，**随缘更新**。中文为 AI 翻译 + 人工精校，难免仍有生硬或漏译；数据有出入时请以原站为准。

---

## 站点里有什么

镜像原站的全站攻略内容：角色详情（SSR / SR / R / 支援者 / NPC）、装备与道具、
主线关卡、B宇宙、Raid，以及必杀技 / 固有特效 / 声优 / 原画等一览页，
每页都有日文原文与中文译文两版。

页面数与收录角色数会随原站更新而变化，**以站点首页的统计块为准**
（`sync-site` 时按页面注册表实时计算）；图片与译文的规模同理，不在文档里记死数字，
避免与实际内容脱节。

| 栏目 | 内容 |
|---|---|
| **角色** | 角色一览（SSR / SR / R）、支援者、NPC、角色详情页；必杀技一览、固有特效一览、可筛选分类一览；寝室场景一览、原画索引、声优一览、实装历史 |
| **游戏指南** | 新手指南、常见问题、实用小技巧、扭蛋 |
| **系统** | 战斗 → Raid（推荐角色 / 增益减益一览 / 编队示例）、B 宇宙、广域战与地图列表、歼灭战；界限突破、觉醒强化、等级上限提升、宝箱、交换所、角色交换所、图鉴收藏、商店（VIP 等级） |
| **装备与道具** | 装备一览、超昂装备、装备详情页、道具一览、道具价值速查表 |
| **任务与使命** | 主线剧情、全剧情实装顺序、主线关卡、每日任务、任务一览、活动一览 |
| **其他** | 官方帮助中心、术语集、俗语集、Tips 一览、更新记录 |

首页按区块展示「最新收录 SSR」（3 个）与「最新收录活动」（当期活动 + 「序列号＆外部活动」情报卡入口），新角色与新活动入库后自动跟随。

**比原站多做的事**

- **中日双语切换**：日文页保留原站原貌，中文页全站翻译（正文、表格、技能说明、页面标题）；页面右上角切换「日文 / 中文」，切换后停在原来读到的那一节
- **角色浮窗**：鼠标悬停或点击角色名 / 头像，直接弹出属性、技能与人物档案，不用跳页；中键点击可在新标签打开角色详情页，返回键会先收起固定浮窗
- **表格增强**：长表（≥20 行）支持表头排序、列筛选（名称列用搜索框实时筛选）、全屏查看、Shift + 滚轮横滑；20 行以上表头吸顶、列数 > 10 且横向溢出时自动冻结首列；原站表格的「追加 / 編集」编辑列已清理
- **图片灯箱**：点正文图片原地放大；原站写死的宽高超过原图像素尺寸时会按原图尺寸收小，避免拉糊；动图默认先给首帧（鼠标设备进视口自动播放，触屏点一下才播）
- **阅读布局**：宽屏（≥1700px）正文固定 1200px 居中、两侧栏为悬浮卡片；桌面端点击左右栏标题可收起 / 展开，偏好会被记住；两侧栏滚动条悬停时淡入、可拖动
- **页面信息**：每页底部标注原站更新日、本次同步时间、翻译状态角标，并可一键跳回原站对应页
- **省流量与加载体验**：大图按屏幕宽度给出多档尺寸，动图先给轻量首帧、需要时再播放；换页较慢时顶部出现进度条
- **手机适配**：页面树与页内目录改为底部弹出面板，左下「页面」与右下「目录」两个悬浮按钮，适配 iPhone 安全区与手机 QQ 内置浏览器；同源站内链接一律页内跳转，不另开标签页

---

## 怎么用

### 只是想查资料

直接打开上面的在线地址即可，无需安装任何东西。想对照日文原文时点页面右上角的语言切换。

### 想在本地跑起来

需要 **Python 3.11+**、**Node.js 20**、**Git LFS**（图片资产以 LFS 存管）。
三者版本分别以 `pipeline/pyproject.toml` 与 `.github/workflows/deploy.yml` 为准。

```bash
git lfs install
git clone https://github.com/allindusk/escah.git
cd escah

pip install -r requirements.txt
pip install -e pipeline        # 安装后可用 escah-pipeline 命令
cd site && npm ci && cd ..
```

> 仓库带全站图片（Git LFS），首次 `clone` / `lfs pull` 会慢一些；
> 如果只想要页面结构和代码、暂时不要图片，可以 `GIT_LFS_SKIP_SMUDGE=1` 克隆后再按需 `git lfs pull`。

Windows 下可直接双击脚本：

| 脚本 | 作用 |
|---|---|
| `start-dev.bat` | 生成站点内容并启动开发服务器（热更新）→ <http://localhost:5173/escah/> |
| `start-site.bat` | 内容过期才构建，然后预览构建产物 → <http://localhost:4173/escah/> |
| `stop-dev.bat` / `stop-site.bat` | 停止对应服务 |

对应的手动命令（任意平台）：

```bash
python -m escah_pipeline.cli sync-site     # 由原站快照 + 译文生成站点内容
cd site
node build.mjs dev                         # 开发 5173
node build.mjs build                       # 构建到 site/.vitepress/dist
node build.mjs preview                     # 预览 4173
```

`site/ja`、`site/zh`、`.vitepress/frag`、`generated/sidebar.*.json` 都是生成物，改了会在下次
`sync-site` 被覆盖；要改内容请改 `data/parsed/i18n/` 的译文或生成器。

> **换机 / 新环境**：`.env`（LLM、谷歌翻译的 key）**不在仓库里**，要照 `.env.example` 重建；
> `site/public`、`frag`、`data/parsed/ja` 等生成物由 `sync-site` 重新产出。
> `tools/_dev/_*`、`tools/sop/_*` 这类以 `_` 开头的诊断脚本也只在本机、不入库。
> 完整清单与自检顺序见 [`TECHNICAL.md`](TECHNICAL.md) 的 §2.1。

### 想同步原站的新内容（维护者）

抓取和建站是分开的：**联网抓取只在 GitHub Actions 里做，站点与译文只在本地产生**。
抓取由你手动触发（Actions 页 Run workflow / `gh workflow run sync-fetch.yml`），
定时交给自己机器的任务计划程序——GitHub 的 `schedule` 是 UTC 且可能延迟，不如本地定时准。

```powershell
gh workflow run sync-fetch.yml --ref main   # 1. 触发 CI 增量抓取
#    读原站「更新履歴」→ 只抓变更页 / 新页 → 下载新图 → 存档更新履歴 → bot 提交
gh run list --workflow sync-fetch.yml -L 1  # 2. 看这次运行的状态，等它 completed
git pull                                    # 3. 取回 data/raw、图片与存档

.\local-sync.ps1                            # 4. 全程离线重建：parse → i18n 回贴 → 翻译记忆复用 → 待译清单 → sync-site
```

**为什么不直接在本地抓？** 原站 2026-10-19 起加了 Cloudflare 无感 JS 挑战，本机 HTTP 直连只会
拿到等待页。确实要在本机联网补抓时，用 `.\update.ps1`（增量更新）并配合
`escah-pipeline changelog fetch --browser` 或 `WIKIRU_COOKIE`，详见 `TECHNICAL.md` §10。

改译文、补词表、批量精校、R18 段落导出等日常作业，请照
[`SOP_增量同步与翻译.md`](SOP_增量同步与翻译.md) 执行（含分阶段命令与踩坑清单）。
**译什么、怎么译由 [`glossary/翻译基准.md`](glossary/翻译基准.md) 裁定**（术语标准译法、技能/效果句式、已裁决纠错）；改完跑 `python -u tools/sop/check_zh.py` 自证全站一致。
想核对当前页数与抓取状态，跑 `escah-pipeline manifest status`，不用去数文件。

---

## 项目结构

```
escah/
├── pipeline/escah_pipeline/   Python 流水线：抓取 → 解析 → 翻译 → 生成站点内容
│   ├── cli.py                 所有子命令在此注册
│   ├── registry.py / plan.py  页面注册表、镜像计划
│   ├── fetcher.py / snapshot.py  礼貌抓取、raw 快照与 manifest
│   ├── parser_puki.py / chara.py PukiWiki 解析、角色数据抽取
│   ├── i18n.py                key 化翻译引擎（模板 + 双语 JSON）
│   ├── tm.py                  翻译记忆复用（同句精确命中 + 数字槽位模板）
│   ├── events.py              当期活动抽取（首页卡片与自动登记共用）
│   ├── sitegen.py             生成 ja/zh 站点内容
│   ├── updater.py / local_sync.py 增量更新、离线重建
│   └── changelog.py / recent.py  更新履歴存档、增量候选集
├── site/                      VitePress 双语站点（ja / zh）
│   ├── build.mjs              build / preview / dev（含 sitemap、_headers、图片改写）
│   └── .vitepress/            配置、SEO、正文片段、Vue 组件与样式
├── glossary/                  日中词表：角色名、术语、整句、链接词、保留原文、R18…
├── data/
│   ├── raw/                   原站 HTML 快照（入库，由 CI 抓取）
│   ├── parsed/i18n/           译文真值（模板 + 双语 JSON，人工校对成果都在这里）
│   ├── assets/img/            全站图片（WebP，Git LFS）
│   ├── upstream/              原站更新履歴周存档
│   └── registry/              页面注册表与镜像计划
├── tools/                     辅助脚本（SOP 作业脚本在 tools/sop/）
├── .github/workflows/         deploy.yml / sync-fetch.yml / probe.yml
├── start-*.bat / stop-*.bat   一键开发与预览
└── update.ps1 / local-sync.ps1  联网增量 / 离线重建
```

技术栈：Python 3.11+（httpx / lxml / BeautifulSoup / PyYAML / Pillow）负责抓取解析与译文管理，
VitePress 1.6（Vue 3）生成中日双语静态站；GitHub Actions 负责联网抓取与站点部署
（两者都由手动 / API 触发，不依赖 push 或 cron），Cloudflare Pages 用同一份产物换 `BASE=/` 重建后直传。

---

## 发版与部署

- 站点版本号是 `site/.vitepress/theme/components/SiteAccessSwitch.vue` 里的 `SITE_VERSION`
  （页面底部页脚显示的就是它，以那里为准），玩家可见的更新记录在同目录 `theme/changelog.json`，
  两者需同步维护。**版本号只决定页脚显示，不再触发部署。**
- `deploy.yml` 只接受**手动 / API 触发**：Actions 页 Run workflow、
  `gh workflow run deploy.yml --ref main`，或 REST dispatch。普通 `git push` 不会部署，
  推完要上线就再触发一次；刚抓过原站时先 `git pull --rebase` 再触发，否则部署的是抓取前的旧内容。
- 版本号每段只允许 0~9，满 9 进位（`1.3.9 → 1.4.0`）。
- 想定时抓原站：在自己机器的任务计划程序里按本地时间调 `gh workflow run sync-fetch.yml`
  （详细命令见 `TECHNICAL.md` §10）。

---

## 更多文档

| 文档 | 内容 |
|---|---|
| [`TECHNICAL.md`](TECHNICAL.md) | 实现与维护手册：目录细节、流水线命令、翻译引擎与词表优先级、CI、SEO、排错工具、清理约定 |
| [`SOP_增量同步与翻译.md`](SOP_增量同步与翻译.md) | 增量同步 → 导出待译 → 机器 / 人工翻译 → 回填 → 上线 的完整作业流程 |

---

## 声明

- 非官方、非商业项目，与游戏官方及原 Wiki 无隶属关系。
- 页面内容、图片版权归原 Wiki 及各位投稿者所有，本站只做搬运与中文化。
- 中文译文由 AI 生成并经人工校对，仍可能存在错译、漏译或排版差异；数值与结论请以原站为准。
