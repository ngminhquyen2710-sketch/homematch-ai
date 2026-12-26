"use client";

import { useEffect, useRef, useState } from "react";
import styles from "./RateLimitNotice.module.css";

export default function RateLimitNotice() {
  const dialog = useRef(null);
  const [until, setUntil] = useState(0);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const show = (event) => {
      setUntil((previous) => Math.max(previous, event.detail.until));
      setNow(Date.now());
      if (!dialog.current.open) dialog.current.showModal();
    };
    window.addEventListener("homematch:rate-limit", show);
    return () => window.removeEventListener("homematch:rate-limit", show);
  }, []);
  useEffect(() => {
    if (!until) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [until]);
  const seconds = Math.max(0, Math.ceil((until - now) / 1000));
  function resume() {
    dialog.current.close();
    window.dispatchEvent(new Event("homematch:retry-ready"));
  }
  return (
    <dialog ref={dialog} className={styles.dialog} aria-labelledby="cooldown-title" aria-describedby="cooldown-description">
      <div className={styles.icon} aria-hidden="true">⌛</div>
      <h2 id="cooldown-title">Vui lòng chờ một chút</h2>
      <p id="cooldown-description">Bạn đã gửi nhiều yêu cầu trong thời gian ngắn. Chúng tôi tạm dừng thao tác để giữ phiên tư vấn ổn định.</p>
      <p>Tin nhắn chưa gửi vẫn được giữ trong ô soạn thảo. Bạn có thể tiếp tục khi thời gian chờ kết thúc.</p>
      <div className={styles.countdown}>
        {seconds > 0 ? <>Thử lại sau <strong>{Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, "0")}</strong></> :
          <span role="status">Bạn có thể thử lại ngay bây giờ.</span>}
      </div>
      <div className={styles.actions}>
        <button type="button" className="btn btn-primary" disabled={seconds > 0} onClick={resume}>Tiếp tục</button>
        <button type="button" className="btn btn-outline" onClick={() => dialog.current.close()}>Đóng thông báo</button>
      </div>
    </dialog>
  );
}
