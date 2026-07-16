import axios, { type AxiosRequestConfig, type AxiosResponse } from 'axios'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

class MemoryStorage {
  private values = new Map<string, string>()
  getItem(key: string) { return this.values.get(key) ?? null }
  setItem(key: string, value: string) { this.values.set(key, String(value)) }
  removeItem(key: string) { this.values.delete(key) }
  clear() { this.values.clear() }
  key(index: number) { return [...this.values.keys()][index] ?? null }
  get length() { return this.values.size }
}

const storage = new MemoryStorage()

function success(config: AxiosRequestConfig): AxiosResponse {
  return { data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config: config as never }
}

function unauthorized(config: AxiosRequestConfig) {
  return Promise.reject({ config, response: { status: 401, data: { detail: 'expired' } } })
}

async function loadRequest() {
  vi.resetModules()
  return (await import('./request')).default
}

beforeEach(() => {
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: storage })
  storage.clear()
})

afterEach(() => vi.restoreAllMocks())

describe('Axios auth refresh interceptor', () => {
  it('两个并发认证 401 只刷新一次并共享结果，且每个原请求只重试一次', async () => {
    storage.setItem('auth_token', 'old')
    storage.setItem('refresh_token', 'refresh')
    let resolveRefresh: ((value: AxiosResponse) => void) | undefined
    const refresh = new Promise<AxiosResponse>(resolve => { resolveRefresh = resolve })
    const post = vi.spyOn(axios, 'post').mockReturnValue(refresh)
    const request = await loadRequest()
    const attempts = new Map<string, number>()
    request.defaults.adapter = async config => {
      const count = (attempts.get(config.url || '') || 0) + 1
      attempts.set(config.url || '', count)
      return config.headers?.Authorization === 'Bearer new-token' ? success(config) : unauthorized(config)
    }

    const first = request.get('/protected/one')
    const second = request.get('/protected/two')
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(1))
    resolveRefresh?.({ data: { success: true, token: 'new-token', refresh_token: 'next-refresh' }, status: 200, statusText: 'OK', headers: {}, config: {} as never })

    await expect(Promise.all([first, second])).resolves.toHaveLength(2)
    expect(attempts.get('/protected/one')).toBe(2)
    expect(attempts.get('/protected/two')).toBe(2)
  })

  it('refresh 失败会让全部等待请求走现有登录失效流程，不悬挂或循环', async () => {
    storage.setItem('auth_token', 'old')
    storage.setItem('refresh_token', 'refresh')
    const post = vi.spyOn(axios, 'post').mockRejectedValue(new Error('refresh failed'))
    const request = await loadRequest()
    request.defaults.adapter = async config => unauthorized(config)

    const results = await Promise.allSettled([request.get('/protected/one'), request.get('/protected/two')])

    expect(post).toHaveBeenCalledTimes(1)
    expect(results.map(result => result.status)).toEqual(['rejected', 'rejected'])
    expect(storage.getItem('auth_token')).toBeNull()
    expect(storage.getItem('refresh_token')).toBeNull()
  })

  it('重试后的不可恢复 401 和 refresh endpoint 401 都保留错误，不再次 refresh', async () => {
    storage.setItem('auth_token', 'old')
    storage.setItem('refresh_token', 'refresh')
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: { success: true, token: 'new-token', refresh_token: 'next-refresh' } } as AxiosResponse)
    const request = await loadRequest()
    request.defaults.adapter = async config => unauthorized(config)

    await expect(request.get('/protected')).rejects.toMatchObject({ response: { status: 401 } })
    expect(post).toHaveBeenCalledTimes(1)

    await expect(request.get('/auth/refresh')).rejects.toMatchObject({ response: { status: 401 } })
    expect(post).toHaveBeenCalledTimes(1)
  })
})
