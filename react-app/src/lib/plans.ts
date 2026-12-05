import type { Locale } from './i18n'

// ══════════════════════════════════════════════════════════
// 卡密档位定义 —— 单线 3 卡（只有云端 token 套餐）
//
// 2026-12-05 用户拍板：付费面收敛为「只有一个云端 token 套餐」。
// 本地引擎 / BYOK（自带 Key）免费、不计次、不需要会员，所以这里不再有本地档位；
// 历史 -byok 卡只作为存量会员在账户页显示，不在本表。
// ══════════════════════════════════════════════════════════

export interface PlanInfo {
  name: string        // day | week | month
  days: number        // 1 | 7 | 30
  label: string
  labelEn: string
  price: string
  priceEn: string
  perday: string
  hero?: boolean
  badge?: string
  /** 折扣标签（如 "限时8折"）；不设置则不显示折扣样式 */
  discount?: string
  /** 原价（划线价）；配合 discount 显示 */
  origPrice?: string
  payUrl: string
  tokenQuota: number
  features: string[]
  featuresEn: string[]
  color: string
}

// 链动小铺同一店铺内选择不同商品，共用店铺首页地址。
const LIANDONG_SHOP = 'https://pay.ldxp.cn/shop/MEQFAD9E'
const LIANDONG_DAY      = LIANDONG_SHOP  // TODO: 替换为独立商品链接
const LIANDONG_WEEK     = LIANDONG_SHOP
const LIANDONG_MONTH    = LIANDONG_SHOP

export const PLAN_DEFS: PlanInfo[] = [
  {
    name: 'day', days: 1,
    label: '日卡', labelEn: 'Day Pass',
    price: '¥3.9 / 天', priceEn: '$0.5 / day',
    perday: '¥3.9 / 天',
    discount: '限时7折', origPrice: '6',
    payUrl: LIANDONG_DAY, tokenQuota: 300_000,
    // 2026-11-21 用户拍板：不写 token 数字，写"还能排几篇"。口径 = 60 页论文 2.4 万 token（p90 保守值）
    features: ['约 12 篇论文排版', '有效期 24 小时', '单篇最多 180 页', '可提前续卡，额度自动叠加'],
    featuresEn: ['About 12 thesis layouts', 'Valid for 24 hours', 'Up to 180 pages per document', 'Renew early — days and quota stack'],
    color: '#638cff',
  },
  {
    name: 'week', days: 7,
    label: '周卡', labelEn: 'Week Pass',
    price: '¥12.9 / 周', priceEn: '$1.8 / week',
    perday: '¥1.8 / 天',
    discount: '限时7折', origPrice: '18',
    payUrl: LIANDONG_WEEK, tokenQuota: 1_000_000,
    features: ['约 40 篇论文排版', '有效期 7 天', '单篇最多 180 页', '可提前续卡，额度自动叠加'],
    featuresEn: ['About 40 thesis layouts', 'Valid for 7 days', 'Up to 180 pages per document', 'Renew early — days and quota stack'],
    color: '#9c6ade',
  },
  {
    name: 'month', days: 30,
    label: '月卡', labelEn: 'Month Pass',
    price: '¥39.9 / 月', priceEn: '$5.5 / month',
    perday: '¥1.3 / 天 · 折算最低',
    discount: '限时7折', origPrice: '58',
    hero: true,
    badge: '最超值',
    payUrl: LIANDONG_MONTH, tokenQuota: 5_000_000,
    features: ['约 200 篇论文排版', '有效期 30 天', '单篇最多 300 页', '可提前续卡，额度自动叠加'],
    featuresEn: ['About 200 thesis layouts', 'Valid for 30 days', 'Up to 300 pages per document', 'Renew early — days and quota stack'],
    color: '#ffb74d',
  },
]

/** 按当前语言取方案展示字段 */
export function planLabel(p: PlanInfo, l: Locale): string { return l === 'en' ? p.labelEn : p.label }
export function planPrice(p: PlanInfo, l: Locale): string { return l === 'en' ? p.priceEn : p.price }
export function planFeatures(p: PlanInfo, l: Locale): string[] { return l === 'en' ? p.featuresEn : p.features }
