import axios from 'axios'
import type { ApiResponse } from '@/types'

export function getApiErrorMessage(error: unknown, fallback: string): string {
  const safeMessage = (value: unknown): string | null => {
    if (typeof value !== 'string' || !value.trim()) return null
    const normalized = value.trim()
    // Never surface transport diagnostics, URLs, stack fragments, or generic
    // server wording directly in an operator UI.
    if (/request failed with status code|axioserror|traceback|\bat\s+\S+\s*\(|https?:\/\/|internal server error/i.test(normalized)) return null
    return normalized
  }
  if (axios.isAxiosError(error)) {
    const responseData = error.response?.data as ApiResponse | string | undefined

    if (typeof responseData === 'string') {
      return safeMessage(responseData) || fallback
    }

    if (responseData && typeof responseData === 'object') {
      const message = responseData.message || responseData.msg || responseData.detail
      const safe = safeMessage(message)
      if (safe) {
        return safe
      }
    }

    const safe = safeMessage(error.message)
    if (safe) {
      return safe
    }
  }

  if (error instanceof Error) {
    return safeMessage(error.message) || fallback
  }

  return fallback
}
