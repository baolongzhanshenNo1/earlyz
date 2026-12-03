// 会话 ID 总线：api 层与 session store 之间的解耦桥（React 重构引入）
// Vue 版 api.ts 直接 import composables/session 的 ref；React 版改为单向注入
let _activeConversationId: number | null = null;

export function setActiveConversationId(v: number | null) {
  _activeConversationId = v;
}

export function getActiveConversationId(): number | null {
  return _activeConversationId;
}
