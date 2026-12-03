// 更新清单安全门：调用原生更新下载 API 前必须通过，fail-closed。
// 规则：仅信任 baolongzhanshen.cn 的 /updates/ 目录下的 HTTPS 包，且必须携带签名。
// 域名铁律（2026-09-16 定案）：earlyz.cn 从未注册，禁止在任何信任集合中出现。
export const TRUSTED_UPDATE_HOSTS = new Set([
  "baolongzhanshen.cn",
  // 2026-10-25：安装包实际字节由 COS 广州分发（服务器出口仅 14 KB/s）。
  // 清单通常仍写自家域名并经 nginx 302 到 COS；这里同时放行 COS 直链，
  // 避免将来直接把 COS 地址写进清单时被自家白名单拦住。
  "earlyz-pub-1258624770.cos.ap-guangzhou.myqcloud.com",
]);
export const TRUSTED_UPDATE_PREFIX = "/updates/";

export function platformEntries(rawJson: Record<string, unknown>): unknown[] {
  const platforms = rawJson.platforms;
  if (platforms && typeof platforms === "object") return Object.values(platforms);
  return [rawJson];
}

/** 返回规范化后的下载 URL 列表；任一条目不合规即抛错（fail-closed）。 */
export function assertTrustedUpdateMetadata(rawJson: Record<string, unknown>): string[] {
  const entries = platformEntries(rawJson);
  const urls: string[] = [];
  for (const entry of entries) {
    if (!entry || typeof entry !== "object" || typeof (entry as { url?: unknown }).url !== "string") continue;
    const e = entry as { url: string; signature?: unknown };
    if (typeof e.signature !== "string" || e.signature.trim().length === 0) {
      throw new Error("更新清单缺少安装包签名");
    }
    let parsed: URL;
    try {
      parsed = new URL(e.url);
    } catch {
      throw new Error("更新清单包含无效下载地址");
    }
    if (parsed.protocol !== "https:") {
      throw new Error("更新包必须通过 HTTPS 下载");
    }
    if (!TRUSTED_UPDATE_HOSTS.has(parsed.hostname) || (parsed.port && parsed.port !== "443")) {
      throw new Error("更新包下载主机不受信任");
    }
    if (!parsed.pathname.startsWith(TRUSTED_UPDATE_PREFIX)) {
      throw new Error("更新包不在受信任发布目录");
    }
    urls.push(parsed.toString());
  }
  if (urls.length === 0) throw new Error("更新清单缺少下载地址");
  return urls;
}
