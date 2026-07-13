import axios, { AxiosError, AxiosInstance, AxiosRequestConfig, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import { useAuthStore } from '@/store/authStore'

// 创建 axios 实例
const request: AxiosInstance = axios.create({
  baseURL: '',
  timeout: 90000,
  headers: {
    'Content-Type': 'application/json',
  },
})

let refreshPromise: Promise<string> | null = null

const refreshAccessToken = (): Promise<string> => {
  if (!refreshPromise) {
    const refreshToken = localStorage.getItem('refresh_token')
    if (!refreshToken) {
      useAuthStore.getState().clearAuth()
      return Promise.reject(new Error('Missing refresh token'))
    }
    refreshPromise = axios.post('/api/v1/auth/refresh', {}, { headers: { Authorization: `Bearer ${refreshToken}` } })
      .then(response => {
        const data = response.data
        if (!data.success || !data.token || !data.refresh_token) throw new Error('Refresh token response is invalid')
        const authStore = useAuthStore.getState()
        authStore.updateTokens(data.token, data.refresh_token)
        if (data.user_id && data.username !== undefined && data.is_admin !== undefined) authStore.updateUser({ user_id: data.user_id, username: data.username, is_admin: data.is_admin, account_limit: data.account_limit })
        return data.token as string
      })
      .catch(error => { useAuthStore.getState().clearAuth(); throw error })
      .finally(() => { refreshPromise = null })
  }
  return refreshPromise
}

// 请求拦截器
request.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('auth_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    // FormData 需要让浏览器自动设置 multipart/form-data + boundary，不能强制指定 JSON
    if (config.data instanceof FormData) {
      delete config.headers['Content-Type']
    }
    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// 响应拦截器
request.interceptors.response.use(
  (response: AxiosResponse) => {
    return response
  },
  async (error: AxiosError) => {
    const originalRequest = error.config as InternalAxiosRequestConfig & { _retry?: boolean }

    // 如果是401错误且不是刷新Token接口
    if (error.response?.status === 401 && originalRequest && !originalRequest._retry) {
      // 如果是刷新Token接口失败，直接退出登录
      if (originalRequest.url?.includes('/auth/refresh')) {
        useAuthStore.getState().clearAuth()
        return Promise.reject(error)
      }

      // 标记该请求已重试过
      originalRequest._retry = true

      try {
        const token = await refreshAccessToken()
        if (originalRequest.headers) originalRequest.headers.Authorization = `Bearer ${token}`
        return request(originalRequest)
      } catch (refreshError) {
        return Promise.reject(refreshError)
      }
    }

    return Promise.reject(error)
  }
)

// 封装 GET 请求
export const get = async <T = unknown>(
  url: string,
  config?: AxiosRequestConfig
): Promise<T> => {
  const response = await request.get<T>(url, config)
  return response.data
}

// 封装 POST 请求
export const post = async <T = unknown>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig
): Promise<T> => {
  const response = await request.post<T>(url, data, config)
  return response.data
}

// 封装 PUT 请求
export const put = async <T = unknown>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig
): Promise<T> => {
  const response = await request.put<T>(url, data, config)
  return response.data
}

// 封装 DELETE 请求
export const del = async <T = unknown>(
  url: string,
  config?: AxiosRequestConfig
): Promise<T> => {
  const response = await request.delete<T>(url, config)
  return response.data
}

// 封装 PATCH 请求
export const patch = async <T = unknown>(
  url: string,
  data?: unknown,
  config?: AxiosRequestConfig
): Promise<T> => {
  const response = await request.patch<T>(url, data, config)
  return response.data
}

// 复用 utils/apiError.ts 的实现，保留 re-export 以兼容 `import { getApiErrorMessage } from '@/utils/request'` 的旧调用点
export { getApiErrorMessage } from './apiError'

export default request
