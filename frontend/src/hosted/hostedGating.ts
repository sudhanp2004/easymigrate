import type { HostedState } from './types'

export const HOSTED_STEPS = ['connect', 'scan', 'review', 'decisions', 'finish'] as const
export type HostedStep = (typeof HOSTED_STEPS)[number]

/** Pages that live under the Finish step: they unlock together, once decisions are done. */
export type HostedPage = HostedStep | 'download' | 'transfer'

export const STEP_LABELS: Record<HostedStep, string> = {
  connect: 'Connect',
  scan: 'Scan',
  review: 'Review',
  decisions: 'Decisions',
  finish: 'Finish',
}

const STAGE_FOR: Partial<Record<HostedStep, string>> = {
  scan: 'scan',
  review: 'analyze',
  decisions: 'resolve',
}

const BEFORE_MESSAGE: Record<HostedStep, string> = {
  connect: '',
  scan: 'Connect your account first.',
  review: 'Run the scan first.',
  decisions: 'Review what the scan found first.',
  finish: 'Go through the decisions first.',
}

export function stepComplete(step: HostedStep, state: HostedState): boolean {
  if (step === 'connect') {
    // A Render scan needs no connection of its own: the key is used once and forgotten.
    return Boolean(state.aws?.account_id) || state.source?.cloud === 'render'
  }
  if (step === 'finish') return false
  const stage = state.stages.find((s) => s.name === STAGE_FOR[step])
  if (!stage?.complete) return false
  return step !== 'decisions' || state.blocked.length === 0
}

export function firstIncompleteStep(state: HostedState): HostedStep {
  for (const step of HOSTED_STEPS) {
    if (!stepComplete(step, state)) return step
  }
  return 'finish'
}

export function stepProblems(page: HostedPage, state: HostedState): string[] {
  const step: HostedStep = page === 'download' || page === 'transfer' ? 'finish' : page
  const index = HOSTED_STEPS.indexOf(step)
  if (index === 0) return []
  if (step === 'finish') {
    const resolved = state.stages.find((s) => s.name === 'resolve')?.complete
    if (!resolved) return [BEFORE_MESSAGE.finish]
    return [...state.blocked]
  }
  return stepComplete(HOSTED_STEPS[index - 1], state) ? [] : [BEFORE_MESSAGE[step]]
}
