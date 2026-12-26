// Aborting a browser request does not roll back a command already accepted by the server.
// Callers retain their request identity; this transport never automatically retries writes.
export async function requestJson(url, init = {}, { timeoutMs = 30000 } = {}) {
  const controller = new AbortController();
  let timedOut = false;
  const abort = () => controller.abort(init.signal?.reason);
  if (init.signal?.aborted) abort();
  else init.signal?.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
  try {
    const response = await fetch(url, { ...init, signal: controller.signal });
    const raw = await response.text();
    let data = {};
    try { data = raw ? JSON.parse(raw) : {}; }
    catch {
      if (response.ok) throw new Error('Máy chủ trả về dữ liệu không hợp lệ. Thử tải lại; kiểm tra trạng thái trước khi gửi lại thao tác.');
    }
    if (!response.ok) {
      const fallback = {
        400: 'Dữ liệu chưa hợp lệ. Kiểm tra các trường rồi thử lại.',
        401: 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.',
        403: 'Bạn không có quyền thực hiện thao tác này.',
        404: 'Dữ liệu không còn khả dụng. Quay lại danh sách và kiểm tra.',
        409: 'Dữ liệu đã thay đổi. Tải lại và kiểm tra trước khi thử tiếp.',
        429: 'Bạn thao tác hơi nhanh. Vui lòng chờ một chút rồi thử lại.',
      };
      const error = new Error(response.status === 429 ? fallback[429] : typeof data?.detail === 'string' ? data.detail : fallback[response.status] || 'Dịch vụ tạm thời không phản hồi. Thử tải lại; kiểm tra trạng thái trước khi gửi lại thao tác.');
      error.status = response.status;
      if (response.status === 429) {
        const rawRetry = response.headers.get('Retry-After');
        const seconds = /^\d+$/.test(rawRetry || '') ? Number(rawRetry) : Math.ceil((Date.parse(rawRetry) - Date.now()) / 1000);
        error.retryAfter = Number.isFinite(seconds) && seconds > 0 ? Math.min(seconds, 86400) : 60;
        if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent('homematch:rate-limit', { detail: { until: Date.now() + error.retryAfter * 1000 } }));
      }
      throw error;
    }
    return data;
  } catch (error) {
    if (timedOut || (error instanceof TypeError && !init.signal?.aborted)) {
      const failure = new Error(timedOut ? 'Kết nối quá lâu. Kiểm tra trạng thái trước khi gửi lại thao tác.' : 'Mất kết nối với máy chủ. Kiểm tra mạng và trạng thái trước khi thử lại.');
      failure.code = timedOut ? 'TIMEOUT' : 'NETWORK';
      throw failure;
    }
    throw error;
  } finally {
    clearTimeout(timer);
    init.signal?.removeEventListener('abort', abort);
  }
}
