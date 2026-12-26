// Validate cursors instead of silently truncating or looping forever on a bad response.
export async function collectPages(load, { signal, itemsKey = 'items' } = {}) {
  const items = [];
  const seen = new Set();
  let offset = 0;
  while (offset != null) {
    signal?.throwIfAborted();
    if (!Number.isSafeInteger(offset) || offset < 0 || seen.has(offset)) throw new Error('Phân trang không hợp lệ. Thử tải lại dữ liệu.');
    seen.add(offset);
    const page = await load(offset);
    if (!Array.isArray(page?.[itemsKey])) throw new Error('Danh sách trả về không hợp lệ. Thử tải lại dữ liệu.');
    items.push(...page[itemsKey]);
    const next = page.next_offset;
    if (next != null && next <= offset) throw new Error('Phân trang không tiến lên. Thử tải lại dữ liệu.');
    offset = next;
  }
  return items;
}

export function priceBounds(low, high, min = 1e9, max = 8e9, step = 1e8) {
  const finite = (value, fallback) => value != null && value !== '' && Number.isFinite(Number(value)) ? Number(value) : fallback;
  const lower = Math.max(min, Math.min(max - step, finite(low, min)));
  return [lower, Math.max(lower + step, Math.min(max, finite(high, max)))];
}
