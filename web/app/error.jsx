"use client";
import Link from 'next/link';

export default function ErrorPage({ retry }) {
  return <main className="section" role="alert"><h1>Trang chưa thể hiển thị</h1>
    <p>Dữ liệu hoặc kết nối có thể bị gián đoạn. Thử tải lại trang; kiểm tra trạng thái trước khi gửi lại thao tác đã thực hiện.</p>
    <div className="hm-actions"><button className="hm-button" onClick={() => retry()}>Thử tải lại</button><Link className="hm-button secondary" href="/">Về trang chủ</Link></div>
  </main>;
}
