import { API_BASE_URL } from './http'
import { fetchPointCloudBuffer } from '@/utils/pointCloud'
import { sessionToken } from '@/utils/session'

/** 点云地址可能是本站的，也可能是相机服务的。登录令牌只发给本站。 */
export function fetchPointCloud(sourceUrl, { signal } = {}) {
  return fetchPointCloudBuffer(sourceUrl, {
    signal, token: sessionToken(), apiBaseUrl: API_BASE_URL, pageUrl: window.location.href,
  })
}
