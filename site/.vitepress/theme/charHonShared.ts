// 「角色本名分类一览」(CharHonTable) 与「本名分类思维导图」(CharHonMindmap) 的唯一共享数据源与转换规则。
// 两页必须 import 本模块，禁止各自复制 GROUP_ORDER / TEAM_LABEL_MAP / 覆盖规则 / 排序逻辑，
// 否则后续改规则会出现两页数据不一致。
import { computed, onMounted, ref, type Ref } from 'vue'
import { useData, withBase } from 'vitepress'

export interface FormItem {
  ja: string
  zh: string
  icon: string
  first: boolean
  date: string
}
export interface HonRow {
  hon: string
  avatar: string
  forms: FormItem[]
  group: string
  groupJa: string
  color: string
  teamLines: string[]
  extraTeams?: string[]
}
export interface CharHonData {
  v?: number
  rows: HonRow[]
  groups?: unknown[]
}

// 与 sitegen._char_hon_data() 返回的 v 对应；pageData 未注入或版本不一致时回退拉取 public/data/char-hon.json。
export const CHAR_HON_DATA_V = 3

export const GROUP_ORDER = [
  '异界战士',
  '现界战士',
  '想破闪忍',
  '久世闪忍',
  '天界神骑',
  '地上神骑',
  '魔女NAU伊丽莎白派',
  '魔女NAU齐格弗里德派',
  '魔女NAU维多利亚派',
  '魔女其他归类',
]

export function groupRank(g: string): number {
  const i = GROUP_ORDER.indexOf(g)
  return i === -1 ? GROUP_ORDER.length : i
}

export const TEAM_LABEL_MAP: Record<string, string> = {
  传奇: '系列作品',
  未归类: 'DIE-BEAT',
  ビート偶像: 'BEAT偶像',
}
export function teamLabel(s: string): string {
  return TEAM_LABEL_MAP[s] || s
}

// 指定本名覆盖编队（仅改编队，不动所属；行位置仍保留在原所属分组内）
export const HON_TEAM_OVERRIDE: Record<string, string[]> = {
  マドカ: ['系列作品'],
  高円寺ななか: ['系列作品'],
  高円寺遼子: ['系列作品'],
  四方堂ナリカ: ['系列作品'],
  報生キリカ: ['系列作品', '神骑医疗班'],
  鷹宮スバル: ['系列作品'],
  マディオン: ['无音乐团'],
}

// 九大神骑辅佐者名单（取自 glossary.html「九大神騎 / 補佐 / 元」表，按最初变身形态卡名匹配）
export const NINE_KNIGHT_ASSISTANTS = new Set([
  '神騎カペラ', '神騎ベガ',
  '神騎スピカ', '神騎アルデバラン', '神騎ルクセール',
  '神騎ベラトリクス', '神騎レグルス',
  '神騎リゲル', '神騎アクルックス',
  '神騎ミモザ', '神騎カノープス',
  '神騎ポラリス',
  '神騎アルゴル', '神騎ハダル',
  '神騎プロキオン',
])

// 一个本名所属的全部编队（直属 + 补充/子分组 - 去重，再叠加人工指定与辅佐者归类）
export function rowTeams(row: HonRow): string[] {
  const override = HON_TEAM_OVERRIDE[row.hon]
  let list = override
    ? override.slice()
    : Array.from(
        new Set([
          ...((row.teamLines || []).slice(-1).map(teamLabel)),
          ...((row.extraTeams || []).map(teamLabel)),
        ]),
      )
  if (row.forms.some((f) => NINE_KNIGHT_ASSISTANTS.has(f.ja))) {
    list = ['九大神骑辅佐者', ...list.filter((t) => t !== 'DIE-BEAT')]
    list = Array.from(new Set(list))
  }
  return list
}

export function sortHonRows(rows: HonRow[]): HonRow[] {
  const list = rows.slice()
  // 稳定排序：所属按指定顺序，内部保留原编队/本名顺序
  list.sort((a, b) => groupRank(a.group) - groupRank(b.group))
  return list
}

// 共享配色（与 .hon-g-0..9 色签一致，供思维导图分支/边/徽标取色）
export const GROUP_COLORS = [
  '#1F8A70', // 异界战士
  '#D46A1B', // 现界战士
  '#C93A32', // 想破闪忍
  '#4F46E5', // 久世闪忍
  '#0891B2', // 天界神骑
  '#2574D8', // 地上神骑
  '#B52D8C', // 魔女NAU伊丽莎白派
  '#9333EA', // 魔女NAU齐格弗里德派
  '#D63C64', // 魔女NAU维多利亚派
  '#7A8B2E', // 魔女其他归类（橄榄绿）
]
export function groupColor(group: string): string {
  return GROUP_COLORS[groupRank(group)] || '#64748B'
}

export function useCharHonData(): Ref<HonRow[]> {
  const { page } = useData()
  const remoteData = ref<CharHonData | null>(null)
  const rows = computed<HonRow[]>(() => {
    const raw = remoteData.value || (page.value as any)?.escahData?.charHon || {}
    return sortHonRows(raw.rows || [])
  })

  onMounted(async () => {
    const cur = (page.value as any)?.escahData?.charHon as CharHonData | undefined
    if (
      cur &&
      cur.v === CHAR_HON_DATA_V &&
      Array.isArray(cur.rows) &&
      cur.rows.length &&
      cur.rows.every((r) => Array.isArray(r.extraTeams))
    ) {
      return
    }
    try {
      const res = await fetch(withBase('/data/char-hon.json'))
      if (res.ok) remoteData.value = await res.json()
    } catch {
      // 拉取失败时保持 pageData 数据
    }
  })
  return rows as Ref<HonRow[]>
}
