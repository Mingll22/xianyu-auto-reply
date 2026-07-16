export function shouldSubmitDebugComposer(input: {
  key: string
  shiftKey: boolean
  isComposing: boolean
  composingRef: boolean
  running: boolean
  value: string
}) {
  return input.key === 'Enter'
    && !input.shiftKey
    && !input.isComposing
    && !input.composingRef
    && !input.running
    && input.value.trim().length > 0
}
