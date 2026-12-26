import Link from 'next/link';

export default function Brand({ compact = false, caption = 'Property intelligence', href = '/' }) {
  return <Link href={href} className="hm-brand" aria-label="HomeMatch Trang chủ">
    <svg width="34" height="34" viewBox="0 0 34 34" fill="none" aria-hidden="true"><rect width="34" height="34" rx="10" fill="currentColor"/><path d="M9 22V15L17 9L25 15V22H20V17H14V22H9Z" stroke="white" strokeWidth="2" strokeLinejoin="round"/></svg>
    {!compact && <span>HomeMatch<span className="hm-brand-caption">{caption}</span></span>}
  </Link>;
}
