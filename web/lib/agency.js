// Agency selection belongs to the current route/subscription, never shared storage.
export function agencyPrefix(pathname = '') {
  return pathname.match(/^\/agencies\/[a-z0-9][a-z0-9-]{0,63}(?=\/|$)/)?.[0] || '';
}

export function buyerHref(path, pathname = '') {
  const prefix = agencyPrefix(pathname);
  if (typeof path !== 'string' || !prefix || !/^\/(?:$|[?#]|homes(?:\/|[?#]|$)|chat(?:\/|[?#]|$)|about(?:[?#]|$))/.test(path)) return path;
  return prefix + (path === '/' ? '' : path);
}

export function agencyApiBase(agencySlug) {
  const current = typeof window === 'undefined' ? '' : window.location.pathname;
  const slug = agencySlug || current.match(/^\/agencies\/([a-z0-9][a-z0-9-]{0,63})(?:\/|$)/)?.[1];
  if (!slug) return '/api/hm';
  if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(slug)) throw new Error('Invalid agency route');
  return '/api/hm/agencies/' + encodeURIComponent(slug);
}
