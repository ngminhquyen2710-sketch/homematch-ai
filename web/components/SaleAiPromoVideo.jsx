"use client";

export default function SaleAiPromoVideo() {
  return (
    <div className="home-promo-bg-stage" aria-hidden="true">
      {/* Real looping background promo video stream (no play bar / controls) */}
      <video
        className="home-promo-video-stream"
        src="/videos/sale-ai-promo.webm"
        autoPlay
        loop
        muted
        playsInline
        disablePictureInPicture
        preload="auto"
      />

      {/* Ambient warm orange-amber light orbs that blend seamlessly into the left page gradient */}
      <div className="home-promo-ambient-orb orb-1" />
      <div className="home-promo-ambient-orb orb-2" />
      <div className="home-promo-ambient-grid" />

      {/* Google-style 3D Camera Rig: performs smooth Move, Zoom In, Quote, Zoom Out across each Sale AI feature */}
      <div className="home-promo-camera-viewport">
        <div className="home-promo-camera-rig">
          <div className="promo-workspace-surface">
            {/* Top subtle status bar of the AI Saler Workspace */}
            <div className="promo-ws-topbar">
              <div className="promo-ws-brand">
                <span className="promo-ws-dot" />
                <strong>HomeMatch Sale AI</strong>
                <span className="promo-ws-tag">Workspace Chuyên Viên · Thời Gian Thực</span>
              </div>
              <div className="promo-ws-live-pill">
                <span className="promo-pulse-dot" />
                AI Copilot Đang Hoạt Động
              </div>
            </div>

            <div className="promo-ws-columns">
              {/* LEFT COLUMN: Live Customer Chat + Inline Private AI Copilot */}
              <div className="promo-ws-col promo-col-chat">
                <div className="promo-panel-card promo-focus-chat">
                  <div className="promo-panel-head">
                    <div>
                      <span className="promo-eyebrow">HỘI THOẠI KHÁCH HÀNG</span>
                      <h3>Khách tìm mua · Chị Minh Anh</h3>
                    </div>
                    <span className="promo-status-chip">Đang trực tuyến</span>
                  </div>

                  <div className="promo-chat-stream">
                    <div className="promo-msg promo-msg-customer">
                      <span className="promo-msg-author">Khách hàng · 14:20</span>
                      <p>
                        Chào bạn, gia đình mình đang tìm căn <mark className="promo-hl hl-1">2 phòng ngủ</mark> khu{" "}
                        <mark className="promo-hl hl-1">Thủ Đức hoặc Quận 2</mark>, tài chính khoảng{" "}
                        <mark className="promo-hl hl-1">3,5 tỷ</mark> quay đầu.
                      </p>
                    </div>

                    <div className="promo-msg promo-msg-sale">
                      <span className="promo-msg-author">Chuyên viên Sale · 14:21</span>
                      <p>Dạ chào chị Minh Anh! Chị có ưu tiên thêm về tầng, hướng ban công hay gần tuyến Metro không ạ?</p>
                    </div>

                    <div className="promo-msg promo-msg-customer promo-msg-featured">
                      <span className="promo-msg-author">Khách hàng · 14:22</span>
                      <p>
                        Ưu tiên <mark className="promo-hl hl-2">gần trạm Metro</mark> để đi làm Quận 1,{" "}
                        <mark className="promo-hl hl-2">tầng trung 8–18</mark> và ban công{" "}
                        <mark className="promo-hl hl-2">hướng Đông Nam</mark> thoáng mát nhé!
                      </p>
                    </div>
                  </div>
                </div>

                {/* FEATURE 2 TARGET: Private AI Copilot Suggestion Card */}
                <div className="promo-panel-card promo-copilot-card promo-focus-copilot">
                  <div className="promo-copilot-header">
                    <span className="promo-copilot-badge">✨ Gợi ý AI cho Saler · Riêng tư</span>
                    <span className="promo-copilot-time">Phân tích trong 0.8s</span>
                  </div>
                  <div className="promo-copilot-stock">
                    📦 Kho hiện có <strong>6 căn hộ</strong> đạt 100% điều kiện bắt buộc — giá tốt nhất từ{" "}
                    <strong>3,18 tỷ</strong>.
                  </div>
                  <div className="promo-copilot-question">
                    <span className="promo-q-label">Câu hỏi gợi ý tiếp theo (1 chạm để gửi):</span>
                    <div className="promo-q-pill">
                      💬 “Dạ chị ưu tiên nhận nhà ở ngay hay dự án mới bàn giao trong năm nay để em lọc 2 căn sát nhất ạ?”
                    </div>
                  </div>
                  <div className="promo-copilot-action">
                    <span>🔍 Tìm &amp; đối chiếu căn hộ phù hợp ngay</span>
                  </div>
                </div>
              </div>

              {/* RIGHT COLUMN: AI Structured Criteria Extraction + Smart Apartment Matching */}
              <div className="promo-ws-col promo-col-ai">
                {/* FEATURE 3 TARGET: Structured Criteria Profile */}
                <div className="promo-panel-card promo-criteria-card promo-focus-criteria">
                  <div className="promo-panel-head">
                    <div>
                      <span className="promo-eyebrow">TRÍCH XUẤT TỰ ĐỘNG TỪ HỘI THOẠI</span>
                      <h3>Hồ Sơ Nhu Cầu Khách Hàng</h3>
                    </div>
                    <span className="promo-ai-verified">✓ Đã chuẩn hóa</span>
                  </div>

                  <div className="promo-criteria-grid">
                    <div className="promo-crit-item">
                      <span className="promo-crit-label">Ngân sách tối đa</span>
                      <strong>≤ 3,5 tỷ VNĐ</strong>
                      <span className="promo-crit-badge hard">Bắt buộc</span>
                    </div>
                    <div className="promo-crit-item">
                      <span className="promo-crit-label">Quy mô căn hộ</span>
                      <strong>2 Phòng ngủ · ≥ 64m²</strong>
                      <span className="promo-crit-badge hard">Bắt buộc</span>
                    </div>
                    <div className="promo-crit-item">
                      <span className="promo-crit-label">Khu vực chỉ định</span>
                      <strong>TP. Thủ Đức · Quận 2</strong>
                      <span className="promo-crit-badge hard">Bắt buộc</span>
                    </div>
                    <div className="promo-crit-item">
                      <span className="promo-crit-label">Tầng &amp; Hướng</span>
                      <strong>Tầng 8–18 · Đông Nam</strong>
                      <span className="promo-crit-badge soft">Ưu tiên</span>
                    </div>
                    <div className="promo-crit-item wide">
                      <span className="promo-crit-label">Tìm kiếm ngữ nghĩa AI (Semantic Vector)</span>
                      <strong>“Gần trạm Metro đi Quận 1, ban công đón gió thoáng mát, khu dân trí cao”</strong>
                    </div>
                  </div>
                </div>

                {/* FEATURE 4 TARGET: Smart Apartment Recommendations & 1-Click Send */}
                <div className="promo-panel-card promo-match-card promo-focus-matches">
                  <div className="promo-panel-head">
                    <div>
                      <span className="promo-eyebrow">ĐỐI CHIẾU 128 CĂN TRONG GIỎ HÀNG</span>
                      <h3>Top Căn Hộ Đề Xuất Cho Saler</h3>
                    </div>
                    <span className="promo-send-status">✓ Đã chọn 2/2 căn</span>
                  </div>

                  <div className="promo-apt-list">
                    <div className="promo-apt-item">
                      <div className="promo-apt-top">
                        <div>
                          <span className="promo-apt-code">Mã #HM-208 · Thảo Điền</span>
                          <h4>Masteri Thảo Điền — Tòa T2</h4>
                        </div>
                        <div className="promo-apt-score">98% Phù hợp</div>
                      </div>
                      <div className="promo-apt-specs">
                        <span>2 PN · 68.5 m²</span>
                        <span>•</span>
                        <span>Tầng 12 · Đông Nam</span>
                        <span>•</span>
                        <strong className="promo-apt-price">3,35 tỷ</strong>
                      </div>
                      <div className="promo-apt-reason">
                        <strong>Lý do đề xuất:</strong> Đạt 100% điều kiện bắt buộc, cách ga Metro An Phú 250m, ban công Đông Nam thoáng mát.
                      </div>
                    </div>

                    <div className="promo-apt-item">
                      <div className="promo-apt-top">
                        <div>
                          <span className="promo-apt-code">Mã #HM-412 · An Phú</span>
                          <h4>Lumière Riverside — Tòa West</h4>
                        </div>
                        <div className="promo-apt-score score-2">94% Phù hợp</div>
                      </div>
                      <div className="promo-apt-specs">
                        <span>2 PN · 65.0 m²</span>
                        <span>•</span>
                        <span>Tầng 15 · Đông Nam</span>
                        <span>•</span>
                        <strong className="promo-apt-price">3,48 tỷ</strong>
                      </div>
                      <div className="promo-apt-reason">
                        <strong>Lý do đề xuất:</strong> Sát trạm Metro Rạch Chiếc, trong trần ngân sách 3,5 tỷ, nội thất bàn giao cao cấp.
                      </div>
                    </div>
                  </div>

                  <div className="promo-send-bar">
                    <div className="promo-send-btn">📤 Gửi 2 căn hộ phù hợp vào khung chat khách hàng</div>
                    <div className="promo-send-confirmed">✓ Đã gửi báo cáo căn hộ cho khách!</div>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* GOOGLE-STYLE FLOATING QUOTE CALLOUTS (Synchronized with each Zoom In / Move scene) */}
        <div className="promo-quote-layer">
          <div className="promo-google-quote quote-scene-1">
            <span className="promo-quote-icon">“</span>
            <div className="promo-quote-body">
              <span className="promo-quote-step">01 · LẮNG NGHE HỘI THOẠI</span>
              <p>Tự động nhận diện ngân sách, khu vực và ý định khách hàng ngay khi đang trò chuyện.”</p>
            </div>
          </div>

          <div className="promo-google-quote quote-scene-2">
            <span className="promo-quote-icon">“</span>
            <div className="promo-quote-body">
              <span className="promo-quote-step">02 · AI COPILOT RIÊNG TƯ</span>
              <p>Kiểm tra tồn kho tức thì và gợi ý câu hỏi thông minh giúp Saler dẫn dắt cuộc tư vấn.”</p>
            </div>
          </div>

          <div className="promo-google-quote quote-scene-3">
            <span className="promo-quote-icon">“</span>
            <div className="promo-quote-body">
              <span className="promo-quote-step">03 · HỒ SƠ NHU CẦU CHUẨN HÓA</span>
              <p>Bóc tách chính xác tiêu chí bắt buộc và nhu cầu ngữ nghĩa mà không cần nhập liệu thủ công.”</p>
            </div>
          </div>

          <div className="promo-google-quote quote-scene-4">
            <span className="promo-quote-icon">“</span>
            <div className="promo-quote-body">
              <span className="promo-quote-step">04 · CHỐT CĂN HỘ TRONG 1 CHẠM</span>
              <p>Xếp hạng căn hộ khớp nhất kèm lý do thuyết phục để Saler duyệt và gửi ngay cho khách.”</p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
