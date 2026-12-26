import Link from './BuyerLink';
import styles from "./InfoPage.module.css";

export { styles };

export default function InfoPage({ eyebrow, title, description, children }) {
  return (
    <main className={styles.page}>
      <div className={styles.container}>
        <nav className={styles.breadcrumb} aria-label="Đường dẫn">
          <Link href="/">Trang chủ</Link><span aria-hidden="true">/</span><span>{eyebrow}</span>
        </nav>
        <header className={styles.hero}>
          <p className={styles.eyebrow}>{eyebrow}</p>
          <h1>{title}</h1>
          <p className={styles.lead}>{description}</p>
        </header>
        {children}
        <nav className={styles.pageLinks} aria-label="Thông tin HomeMatch">
          <Link href="/about">Giới thiệu HomeMatch</Link>
          <Link href="/privacy">Chính sách quyền riêng tư</Link>
          <Link href="/homes">Khám phá căn hộ →</Link>
        </nav>
      </div>
    </main>
  );
}
