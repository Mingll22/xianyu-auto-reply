import { describe, expect, it } from 'vitest'
import { executionStepDuration, executionStepTitle } from './agentExecutionSteps'

describe('execution step presentation', () => {
  it('uses Chinese product language for model phases', () => {
    expect(executionStepTitle({ kind: 'provider_call', phase: 'decision', title: 'Provider 调用' })).toBe('模型决策')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'final_generation', title: 'Provider 调用' })).toBe('最终回答生成')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'output_correction', title: 'Provider 调用' })).toBe('回答修正生成')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'retry', title: 'Provider 调用' })).toBe('模型重试')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'health_check', title: 'Provider 调用' })).toBe('模型健康检查')
    expect(executionStepTitle({ kind: 'provider_call', phase: 'decision', title: '工具结果评估' })).toBe('工具结果评估')
    expect(executionStepTitle({ kind: 'tool_call', title: '商品搜索' })).toBe('商品搜索')
  })
  it('keeps legacy and unknown steps safe', () => {
    expect(executionStepTitle({ kind: 'provider_call', phase: 'legacy_call', title: 'Provider 调用' })).toBe('历史模型调用')
    expect(executionStepTitle({ kind: 'other' as never, title: '' })).toBe('未知执行步骤')
    expect(executionStepDuration({ duration_ms: 42 })).toBe('42ms')
  })
  it('keeps the backend result title for failed runs', () => {
    expect(executionStepTitle({ kind: 'run_result', title: 'Run 失败' })).toBe('Run 失败')
  })
})
