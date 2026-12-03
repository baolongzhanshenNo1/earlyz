// 启动时序状态：自 Vue 版 startup/state.ts 平移
export type SetupStep = 'python' | 'venv' | 'libreoffice'
export type SetupPhase = 'downloading' | 'writing' | 'installing' | 'verifying' | 'done'
export type FailureKind = SetupStep | 'service' | 'timeout'
export type FailureAction = 'retry' | 'skip' | 'exit'

const ranges: Record<SetupStep, readonly [number, number]> = {
  python: [0, 30],
  venv: [30, 60],
  libreoffice: [60, 80],
}

export function mapDownloadProgress(step: SetupStep, pct: number): number {
  const [start, end] = ranges[step]
  const clamped = Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0))
  return Math.round(start + ((end - start) * clamped) / 100)
}

export function phaseProgress(step: SetupStep, phase: SetupPhase): number {
  if (phase === 'downloading') return ranges[step][0]
  if (step !== 'libreoffice') return ranges[step][1]

  switch (phase) {
    case 'writing': return 81
    case 'installing': return 82
    case 'verifying': return 84
    case 'done': return 85
  }
}

export function failureActions(_kind: FailureKind): FailureAction[] {
  return ['retry', 'skip', 'exit']
}
