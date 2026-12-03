// 静态资源模块声明（react-app 未引用 vite/client 时的最小声明）
declare module "*.png" {
  const src: string;
  export default src;
}
