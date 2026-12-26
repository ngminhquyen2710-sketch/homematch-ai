"use client";
import WelcomeAtmosphere from "./WelcomeAtmosphere";
import SaleAiPromoVideo from "./SaleAiPromoVideo";

export default function HomePage() {
  return (
    <main className="home-welcome">
      {/* Seamless background promo video integrated into the right side of the welcome canvas */}
      <SaleAiPromoVideo />
      <div className="home-welcome-gradient-bridge" aria-hidden="true" />
      <WelcomeAtmosphere />

      {/* Left-half welcome slogan — zero buttons or interactive actions */}
      <div className="home-welcome-shell">
        <div className="home-welcome-intro">
          <p className="home-welcome-kicker">HOMEMATCH SALE AI · TRỢ LÝ TƯ VẤN BẤT ĐỘNG SẢN</p>
          <h1>
            Từ hội thoại với khách
            <br />
            <span className="home-heading-accent">đến căn hộ phù hợp</span>
          </h1>
          <p className="home-welcome-lead">
            Bạn kể điều mình cần. AI hỗ trợ chuyên viên phân tích cuộc trò chuyện, bóc tách tiêu chí và đối chiếu giỏ hàng để tìm đúng căn hộ mơ ước.
          </p>
        </div>
      </div>
    </main>
  );
}
