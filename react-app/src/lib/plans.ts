import type { Locale } from './i18n'

// ══════════════════════════════════════════════════════════
// 卡密档位定义 —— 双线 6 卡（早睡 (EarlyZ) LLM / BYOK 各三档）
// ══════════════════════════════════════════════════════════

export interface PlanInfo {
  name: string        // day | week | month | day-byok | week-byok | month-byok
  tier: 'earlyz' | 'byok'
  days: number        // 1 | 7 | 30
  label: string
  labelEn: string
  tierLabel: string   // "早睡 (EarlyZ) LLM" | "自带 Key"
  tierLabelEn: string  // "早睡 (EarlyZ) LLM" | "Bring Your Own Key"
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
  tokenQuota: number  // BYOK 为 0（不消耗我们的额度）
  features: string[]
  featuresEn: string[]
  color: string
}

// 链动小铺同一店铺内选择不同商品，共用店铺首页地址。
const LIANDONG_SHOP = 'https://pay.ldxp.cn/shop/MEQFAD9E'
const LIANDONG_DAY      = LIANDONG_SHOP  // TODO: 替换为独立商品链接
const LIANDONG_WEEK     = LIANDONG_SHOP
const LIANDONG_MONTH    = LIANDONG_SHOP
const LIANDONG_DAY_BYOK  = LIANDONG_SHOP
const LIANDONG_WEEK_BYOK = LIANDONG_SHOP
const LIANDONG_MONTH_BYOK= LIANDONG_SHOP

export const PLAN_DEFS: PlanInfo[] = [
  // ═══ 早睡 (EarlyZ) LLM ═══
  {
    name: 'day', tier: 'earlyz', days: 1,
    label: '日卡', labelEn: 'Day Pass',
    tierLabel: '早睡 (EarlyZ) LLM', tierLabelEn: '早睡 (EarlyZ) LLM',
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
    name: 'week', tier: 'earlyz', days: 7,
    label: '周卡', labelEn: 'Week Pass',
    tierLabel: '早睡 (EarlyZ) LLM', tierLabelEn: '早睡 (EarlyZ) LLM',
    price: '¥12.9 / 周', priceEn: '$1.8 / week',
    perday: '¥1.8 / 天',
    discount: '限时7折', origPrice: '18',
    payUrl: LIANDONG_WEEK, tokenQuota: 1_000_000,
    features: ['约 40 篇论文排版', '有效期 7 天', '单篇最多 180 页', '可提前续卡，额度自动叠加'],
    featuresEn: ['About 40 thesis layouts', 'Valid for 7 days', 'Up to 180 pages per document', 'Renew early — days and quota stack'],
    color: '#9c6ade',
  },
  {
    name: 'month', tier: 'earlyz', days: 30,
    label: '月卡', labelEn: 'Month Pass',
    tierLabel: '早睡 (EarlyZ) LLM', tierLabelEn: '早睡 (EarlyZ) LLM',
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
  // ═══ BYOK（自带 Key） ═══
  {
    name: 'day-byok', tier: 'byok', days: 1,
    label: '日卡', labelEn: 'Day Pass',
    tierLabel: '本地LLM', tierLabelEn: 'Local LLM',
    price: '¥2 / 天', priceEn: '$0.3 / day',
    perday: '¥2.0 / 天',
    payUrl: LIANDONG_DAY_BYOK, tokenQuota: 0,
    features: ['24 小时畅用', '使用自己的 API Key', '不限 tokens 量', '时长可叠加'],
    featuresEn: ['24-hour access', 'Use your own API Key', 'Unlimited tokens', 'Stackable'],
    color: '#4db6ac',
  },
  {
    name: 'week-byok', tier: 'byok', days: 7,
    label: '周卡', labelEn: 'Week Pass',
    tierLabel: '本地LLM', tierLabelEn: 'Local LLM',
    price: '¥6 / 周', priceEn: '$1 / week',
    perday: '¥0.9 / 天',
    payUrl: LIANDONG_WEEK_BYOK, tokenQuota: 0,
    features: ['7 天畅用', '使用自己的 API Key', '不限 tokens 量', '时长可叠加'],
    featuresEn: ['7-day access', 'Use your own API Key', 'Unlimited tokens', 'Stackable'],
    color: '#26a69a',
  },
  {
    name: 'month-byok', tier: 'byok', days: 30,
    label: '月卡', labelEn: 'Month Pass',
    tierLabel: '本地LLM', tierLabelEn: 'Local LLM',
    price: '¥12 / 月', priceEn: '$1.7 / month',
    perday: '¥0.4 / 天 · 折算最低',
    hero: true,
    badge: '最超值',
    payUrl: LIANDONG_MONTH_BYOK, tokenQuota: 0,
    features: ['30 天畅用', '使用自己的 API Key', '不限 tokens 量', '时长可叠加'],
    featuresEn: ['30-day access', 'Use your own API Key', 'Unlimited tokens', 'Stackable'],
    color: '#00897b',
  },
]

/** 按当前语言取方案展示字段 */
export function planLabel(p: PlanInfo, l: Locale): string { return l === 'en' ? p.labelEn : p.label }
export function planPrice(p: PlanInfo, l: Locale): string { return l === 'en' ? p.priceEn : p.price }
export function planFeatures(p: PlanInfo, l: Locale): string[] { return l === 'en' ? p.featuresEn : p.features }
export function planTierLabel(p: PlanInfo, l: Locale): string { return l === 'en' ? p.tierLabelEn : p.tierLabel }
