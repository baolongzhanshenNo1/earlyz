// 视图占位：阶段3 逐个替换为真实实现
export default function Placeholder({ title }: { title: string }) {
  return (
    <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
      {title}（阶段3 平移）
    </div>
  );
}
