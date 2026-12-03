# earlyz-react（React 19 前端）

React 19 + Vite + Tailwind 4 + shadcn/ui (new-york-v4) + Motion。开发端口 **1421**。
> 2026-08-29 起 React 为唯一前端（Vue 壳已删除，commit `2e8fe3c`）；`tauri.conf.json` 三字段已指向本目录（见下）。

```bash
pnpm dev      # http://127.0.0.1:1421
pnpm build    # tsc --noEmit && vite build（构建即混淆；失败 = 整体构建失败）
```

## tauri.conf.json 现值（已切换）

```jsonc
"build": {
  "frontendDist": "../../react-app/dist",
  "devUrl": "http://127.0.0.1:1421",
  "beforeDevCommand": "cd ../react-app && pnpm dev"
}
```

> `frontendDist` 相对 `src-tauri/` 解析；react-app 在仓库根目录，故为 `../../react-app/dist`。
> 回滚单位：revert 对应 commit 即整体回滚换血。

## 约定

- 全库动画 linear；Motion spring 豁免仅「启动页→主界面」「弹窗进场」两处（用户 2026-08-29 拍板）
- Tauri 桥接一律走 `@/lib/tauri.ts`（invoke/listen/isTauri）
- 品牌 token：`--primary #494bd6`（已入 index.css）；深色用 `.dark` class 策略
- shadcn 组件在 `src/components/ui/`（new-york-v4 源码直拉，components.json 已配）
