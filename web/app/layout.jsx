import "./fonts.css";
import "./styles.css";
import "./theme.css";
import "./match-assessment.css";
import "../public/typography.css";
import { ToastProvider } from "../components/Toast";
import SiteHeader from "../components/SiteHeader";
import RateLimitNotice from "../components/RateLimitNotice";
import PublicSessionProvider from '../components/PublicSession';
import SiteFooter from '../components/SiteFooter';
import SkipLink from '../components/SkipLink';
import WebsiteVisitTracker from '../components/WebsiteVisitTracker';

export const metadata = {
  title: "HomeMatch — Demo và dịch vụ đại lý",
  description: "Tìm kiếm từ dữ liệu cấu trúc, phân tích có kiểm duyệt và quản lý dịch vụ dành cho đại lý bất động sản.",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 5,
};

export default function RootLayout({ children }) {
  return (
    <html lang="vi">

      <body>
        <SkipLink />
        <WebsiteVisitTracker />
        <PublicSessionProvider>
        <SiteHeader />

        <ToastProvider>
          <RateLimitNotice />
          <div id="hm-page-content" tabIndex={-1}>{children}</div>
        </ToastProvider>

        <SiteFooter />
        </PublicSessionProvider>
      </body>
    </html>
  );
}
