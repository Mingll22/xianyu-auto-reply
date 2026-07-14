import { describe, expect, it } from 'vitest'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'

describe('execution step presentation', () => {
  it('uses Chinese product language for model phases', () => {
    expect(executionStepTitle({ kind: 'provider_call', phase: 'decision', title: 'Provider 调用' })).toBe('模型决策')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'final_generation', title: 'Provider 调用' })).toBe('最终回答生成')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'output_correction', title: 'Provider 调用' })).toBe('回答纠正')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'retry', title: 'Provider 调用' })).toBe('模型重试')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'health_check', title: 'Provider 调用' })).toBe('模型健康检查')
  })
  it('keeps legacy and unknown steps safe', () => {
    expect(executionStepTitle({ kind: 'provider_call', phase: 'legacy_call', title: 'Provider 调用' })).toBe('历史模型调用')
    expect(executionStepTitle({ kind: 'other' as never, title: '' })).toBe('未知执行步骤')
    expect(executionStepDuration({ duration_ms: 42 })).toBe('42 ms')
  })
  it('keeps the backend result title for failed runs', () => {
    expect(executionStepTitle({ kind: 'run_result', title: 'Run 失败' })).toBe('Run 失败')
  })
})
