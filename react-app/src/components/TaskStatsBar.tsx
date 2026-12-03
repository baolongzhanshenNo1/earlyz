import type { ReactNode } from "react";
import type { TaskStatId, TaskStatItem } from "@/lib/task-stats";
import { groupTaskStats } from "@/lib/task-stats-presentation";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";

const ICONS: Record<TaskStatId, ReactNode> = {
  rounds: <><path d="M20 7h-5V2M4 17h5v5" /><path d="M5.1 8a8 8 0 0 1 13.4-3L20 7M4 17l1.5 2A8 8 0 0 0 18.9 16" /></>,
  steps: <><path d="M9 6h11M9 12h11M9 18h11M3 6h1M3 12h1M3 18h1" /></>,
  model: <><rect x="6" y="6" width="12" height="12" rx="2" /><rect x="9" y="9" width="6" height="6" rx="1" /><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3" /></>,
  tools: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
  "first-token": <><circle cx="12" cy="13" r="8" /><path d="M12 9v4l2.5 1.5M9 2h6M12 2v3" /></>,
  throughput: <><path d="M4 18a9 9 0 1 1 16 0M12 14l4-5M5 12h1M7 6l1 1M12 4v1M18 12h1" /><circle cx="12" cy="14" r="1.5" /></>,
  cache: <><ellipse cx="12" cy="5" rx="8" ry="3" /><path d="M4 5v7c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12v7c0 1.7 3.6 3 8 3s8-1.3 8-3v-7" /></>,
  input: <><path d="M12 3v12M8 11l4 4 4-4M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" /></>,
  output: <><path d="M12 15V3M8 7l4-4 4 4M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" /></>,
};

export default function TaskStatsBar({ items, running = false }: { items: readonly TaskStatItem[]; running?: boolean }) {
  const groups = groupTaskStats(items);
  return (
    <TooltipProvider delayDuration={360} skipDelayDuration={80}>
      <div className="bottom-stats" role="group" aria-label="任务统计" aria-busy={running} data-testid="task-stats">
        <div className="bs-rail">
          {groups.map(group => (
            <div className="bs-group" data-stat-group={group.id} key={group.id} role="group" aria-label={group.label}>
              <div className="bs-group-head">
                <span className="bs-group-title">{group.label}</span>
                {running && group.id === "flow" && <span className="bs-live-dot" aria-hidden="true" />}
              </div>
              <dl className="bs-metrics">
                {group.items.map(item => (
                  <Tooltip key={item.id}>
                    <TooltipTrigger asChild>
                      <div className="bs-item" data-stat={item.id} role="group" tabIndex={0} aria-label={`${item.label}：${item.missing ? "暂无数据" : item.value}`}>
                        <dt className="bs-label">
                          <svg className="bs-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
                            {ICONS[item.id]}
                          </svg>
                          <span>{item.label}</span>
                        </dt>
                        <dd className="bs-value">
                          <span className="bs-number" data-known={!item.missing} data-wide={item.number.length > 8} key={item.value}>{item.number}</span>
                          {item.unit && <span className="bs-unit">{item.unit}</span>}
                        </dd>
                      </div>
                    </TooltipTrigger>
                    <TooltipContent className="bs-tooltip" side="top" sideOffset={8} collisionPadding={12}>
                      <div className="bs-tooltip-title">{item.label} · {item.missing ? "暂无数据" : item.value}</div>
                      <div className="bs-tooltip-copy">{item.detail}</div>
                    </TooltipContent>
                  </Tooltip>
                ))}
              </dl>
            </div>
          ))}
        </div>
      </div>
    </TooltipProvider>
  );
}
