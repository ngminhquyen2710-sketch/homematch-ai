"use client";
export default function GlobalError({ retry }) {
  return <html lang="vi"><head><link rel="stylesheet" href="/typography.css" /></head><body className="hm-standalone" style={{fontFamily:'system-ui, sans-serif',padding:'2rem',color:'var(--ink)',background:'var(--canvas)'}}>
    <title>HomeMatch — Khôi phục trang</title>
    <main className="hm-recovery"><h1>HomeMatch chưa thể hiển thị</h1><p>Thử tải lại. Kiểm tra trạng thái trước khi gửi lại thao tác đã thực hiện.</p>
      <button onClick={() => retry()}>Thử tải lại</button>{' '}<a href="/">Về trang chủ</a>
    </main>
  </body></html>;
}
