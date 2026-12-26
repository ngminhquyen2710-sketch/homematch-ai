import Link from 'next/link';
export default function NotFound() {
  return <main className="section"><h1>Không tìm thấy trang</h1><p>Liên kết có thể đã đổi hoặc không còn khả dụng.</p><div className="hm-actions"><Link className="hm-button" href="/">Về trang chủ</Link></div></main>;
}
