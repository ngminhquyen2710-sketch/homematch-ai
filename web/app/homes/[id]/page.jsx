"use client";
import { useEffect, useState, useRef, use } from "react";
import Link from "next/link";
import { usePathname } from 'next/navigation';
import { api, formatMoneyNumber, formatBillion, formatPerM2, formatArea } from "../../../lib/api";
import PropertyGallery from "../../../components/PropertyGallery";
import { useToast } from "../../../components/Toast";

const BALCONY_LABELS = { N: "Bắc", S: "Nam", E: "Đông", W: "Tây", NE: "Đông Bắc", SE: "Đông Nam", NW: "Tây Bắc", SW: "Tây Nam" };

export default function PropertyDetailPage({ params }) {
  const pathname = usePathname();
  const agencyPrefix = pathname?.match(/^\/agencies\/[a-z0-9][a-z0-9-]{0,63}(?=\/|$)/)?.[0] || '';
  const unwrappedParams = use(params);
  const id = unwrappedParams.id;
  const { showToast } = useToast();

  const [unit, setUnit] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [revision, setRevision] = useState(0);
  const callbackLock = useRef(false);
  const callbackRequest = useRef(null);
  const [loading, setLoading] = useState(true);
  const [phone, setPhone] = useState("");
  const [callbackSent, setCallbackSent] = useState(false);
  const [callbackPending, setCallbackPending] = useState(false);
  const [callbackConsent, setCallbackConsent] = useState(false);

  // Mortgage Calculator state
  const [loanPct, setLoanPct] = useState(70);
  const [loanYears, setLoanYears] = useState(20);
  const [interestRate, setInterestRate] = useState(7.5);

  useEffect(() => {
    let mounted = true;
    const controller = new AbortController();
    setLoading(true); setUnit(null); setLoadError(null);
    setCallbackSent(false); callbackRequest.current = null;
    api(`/catalog/properties/${encodeURIComponent(id)}`, "GET", undefined, undefined, undefined, { signal: controller.signal })
      .then(res => {
        if (mounted) setUnit(res);
      })
      .catch(error => {
        if (!mounted) return;
        setLoadError(error); setUnit(null);
      })
      .finally(() => {
        if (mounted) setLoading(false);
      });

    return () => { mounted = false; controller.abort(); };
  }, [id, revision]);

  async function handleCallback(e) {
    e.preventDefault();
    const cleanPhone = phone.replace(/[\s()-]/g, "");
    if (!/^\+?[0-9]{9,15}$/.test(cleanPhone) || cleanPhone.length > 15) {
      showToast("Vui lòng nhập số điện thoại hợp lệ để nhận cuộc gọi.", "warning");
      return;
    }
    if (!callbackConsent || callbackLock.current) return;
    callbackLock.current = true; setCallbackPending(true);
    try {
      if (!callbackRequest.current || callbackRequest.current.phone !== cleanPhone) callbackRequest.current = { phone: cleanPhone, client_message_id: crypto.randomUUID() };
      const pending = callbackRequest.current;
      if (!pending.conversation_id) pending.conversation_id = (await api("/customer/session", "POST", {entry_unit_id: id})).conversation_id;
      await api(`/conversations/${pending.conversation_id}/callback`, "POST", {
        phone: cleanPhone, consent: true, client_message_id: pending.client_message_id,
      });
      setCallbackSent(true);
      showToast("Đã lưu yêu cầu gọi lại cho chuyên viên.", "success");
    } catch (error) {
      showToast(error.message || "Chưa gửi được yêu cầu. Vui lòng thử lại.", "error");
    } finally {
      callbackLock.current = false; setCallbackPending(false);
    }
  }

  if (loading) {
    return (
      <main className="section" style={{ textAlign: "center", padding: "5rem 1.5rem" }}>
        <div className="skeleton" style={{ width: "200px", height: "24px", margin: "0 auto 1.5rem" }} />
        <div className="skeleton" style={{ width: "100%", maxWidth: "380px", height: "40px", margin: "0 auto 2rem" }} />
        <div style={{ maxWidth: "800px", height: "320px", margin: "0 auto" }} className="skeleton" />
      </main>
    );
  }

  if (!unit) {
    return (
      <main className="section" style={{ textAlign: "center", padding: "5rem 1.5rem" }}>
        <h2 style={{ color: "var(--primary)", fontSize: "1.75rem", marginBottom: "1rem" }}>{loadError?.status === 404 ? "Không tìm thấy căn hộ" : "Chưa thể tải thông tin căn hộ"}</h2>
        <p role="alert">{loadError?.message || "Vui lòng thử tải lại."}</p>
        {loadError?.status !== 404 && <button className="hm-button" onClick={() => setRevision(value => value + 1)}>Thử tải lại</button>}
        <p style={{ marginTop: "1rem" }}>
          <Link href={`${agencyPrefix}/homes`} className="btn btn-primary">Quay lại danh sách</Link>
        </p>
      </main>
    );
  }

  // Calculate mortgage estimation
  const principal = (unit.price * loanPct) / 100;
  const monthlyRate = interestRate / 100 / 12;
  const numMonths = loanYears * 12;
  const monthlyPayment = Math.round(
    (principal * (monthlyRate * Math.pow(1 + monthlyRate, numMonths))) /
    (Math.pow(1 + monthlyRate, numMonths) - 1)
  );

  return (
    <main className="section">
      {/* Breadcrumbs */}
      <div style={{ fontSize: "0.85rem", color: "var(--tertiary)", marginBottom: "1.25rem" }}>
        <Link href={agencyPrefix || "/"} style={{ color: "var(--primary)" }}>Trang chủ</Link>
        <span style={{ margin: "0 0.5rem" }}>/</span>
        <Link href={`${agencyPrefix}/homes`} style={{ color: "var(--primary)" }}>Nhà bán</Link>
        <span style={{ margin: "0 0.5rem" }}>/</span>
        <span>{unit.title || unit.id}</span>
      </div>

      {/* Title & Info */}
      <div className="detail-header">
        <h1 style={{ fontSize: "2.1rem", fontWeight: 800, color: "var(--primary)", lineHeight: 1.25, marginBottom: "0.4rem" }}>
          {unit.title || unit.id}
        </h1>
        <p style={{ color: "var(--tertiary)", fontSize: "0.95rem", display: "flex", alignItems: "center", gap: "0.35rem" }}>
          <span aria-hidden="true" className="material-symbols-outlined text-secondary" style={{ fontSize: "18px" }}>location_on</span>
          <span>{[unit.address, unit.district, unit.city].filter(Boolean).join(', ')}</span>
        </p>

        <div className="detail-price" style={{ marginTop: "1rem" }}>
          <span>{formatBillion(unit.price)}</span>
          <span style={{ fontSize: "1.05rem", color: "var(--tertiary)", fontWeight: 500 }}>
            {formatPerM2(unit.price, unit.area)}
          </span>
        </div>
      </div>

      {/* Main Two-Column Layout */}
      <div className="detail-layout">
        {/* Left Column: Gallery, Specs, Amenities, Mortgage */}
        <div>
          <PropertyGallery unitId={unit.id} media={unit.media} />

          {/* Key Specs Bar */}
          <div style={{ background: "#fff", padding: "1.25rem", borderRadius: "12px", border: "1px solid var(--border-subtle)", display: "flex", justifyContent: "space-around", margin: "1.5rem 0", textAlign: "center", boxShadow: "var(--shadow-card)" }}>
            <div>
              <span style={{ fontSize: "0.8rem", color: "var(--tertiary)", display: "block" }}>Phòng ngủ</span>
              <strong style={{ fontSize: "1.2rem", color: "var(--primary)" }}>{unit.bedrooms == null ? "Chưa rõ" : `${unit.bedrooms ?? "Chưa rõ"} PN`}</strong>
            </div>
            <div>
              <span style={{ fontSize: "0.8rem", color: "var(--tertiary)", display: "block" }}>Diện tích</span>
              <strong style={{ fontSize: "1.2rem", color: "var(--primary)" }}>{formatArea(unit.area)}</strong>
            </div>
            <div>
              <span style={{ fontSize: "0.8rem", color: "var(--tertiary)", display: "block" }}>Vị trí tầng</span>
              <strong style={{ fontSize: "1.2rem", color: "var(--primary)" }}>{unit.property_type === "HOUSE" ? (unit.storeys == null ? "Chưa rõ" : `${unit.storeys} tầng`) : (unit.floor == null ? "Chưa rõ" : `Tầng ${unit.floor}`)}</strong>
            </div>
            <div>
              <span style={{ fontSize: "0.8rem", color: "var(--tertiary)", display: "block" }}>Ban công</span>
              <strong style={{ fontSize: "1.2rem", color: "var(--primary)" }}>
                {BALCONY_LABELS[unit.balcony] || "Chưa rõ"}
              </strong>
            </div>
          </div>

          {/* Detailed Facts Table */}
          <h2 style={{ fontSize: "1.4rem", fontWeight: 700, color: "var(--primary)", marginTop: "2rem" }}>
            Thông tin từ giỏ hàng
          </h2>
          <table className="specs-table">
            <tbody>
              <tr><td>Mã căn hộ</td><td><strong>{unit.id}</strong></td></tr>
              <tr><td>Dự án</td><td>{unit.project_name || "Chưa ghi nhận"}</td></tr>
              <tr><td>Khu vực</td><td>{[unit.district, unit.city].filter(Boolean).join(', ')}</td></tr>
              <tr><td>Chủ đầu tư</td><td>{unit.developer || "Chưa ghi nhận"}</td></tr>
              <tr><td>Tình trạng pháp lý</td><td>{unit.legal_status || "Chưa xác minh"}</td></tr>
              <tr><td>Số phòng ngủ</td><td>{unit.bedrooms ?? "Chưa rõ"}</td></tr>
              <tr><td>Diện tích theo nguồn</td><td>{formatArea(unit.area)}</td></tr>
              <tr><td>{unit.property_type === "HOUSE" ? "Số tầng nhà" : "Tầng căn hộ"}</td><td>{unit.property_type === "HOUSE" ? (unit.storeys == null ? "Chưa rõ" : `${unit.storeys} tầng`) : (unit.floor == null ? "Chưa rõ" : `Tầng ${unit.floor}`)}</td></tr>
              <tr><td>Hướng ban công</td><td>{unit.balcony ? `Hướng ${BALCONY_LABELS[unit.balcony] || unit.balcony}` : "Đang cập nhật"}</td></tr>
              <tr><td>Tầm nhìn</td><td>{unit.view === "city" ? "Thành phố" : unit.view || "Chưa ghi nhận"}</td></tr>
            </tbody>
          </table>

          <h2 style={{ fontSize: "1.4rem", fontWeight: 700, color: "var(--primary)", marginTop: "2rem" }}>Mô tả bất động sản</h2>
          <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{unit.description || "Chưa có mô tả."}</p>
          <p>Nội dung mô tả do bên đăng tải cung cấp và sẽ được chuyên viên xác minh chi tiết khi tư vấn.</p>

          {/* Amenities Grid */}
          <h2 style={{ fontSize: "1.4rem", fontWeight: 700, color: "var(--primary)", marginTop: "2rem" }}>
            Tiện ích đã ghi nhận
          </h2>
          <div className="amenities-grid">
            {(unit.amenities || []).map(amenity => <div className="amenity-chip" key={amenity}>
              {{pool:"Hồ bơi", park:"Công viên", gym:"Phòng tập", school:"Trường học", supermarket:"Siêu thị", parking:"Chỗ đậu xe", playground:"Sân chơi"}[amenity] || amenity}
            </div>)}
            {!unit.amenities?.length && <p>Chưa có thông tin tiện ích.</p>}
          </div>

          {/* Interactive Mortgage Calculator */}
          <div className="calculator-card">
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: "0.5rem" }}>
              <h3 style={{ fontSize: "1.25rem", fontWeight: 700, color: "var(--primary)" }}>
                Ước tính phương án tài chính vay mua nhà
              </h3>
              <span className="card-badge card-badge-gold" style={{ fontSize: "0.72rem" }}>
                Minh họa theo giả định
              </span>
            </div>
            <p style={{ fontSize: "0.85rem", color: "var(--tertiary)", marginBottom: "1.5rem" }}>
              Tùy chỉnh các thông số để ước tính khoản trả góp định kỳ. Kết quả mang tính tham khảo và không thay thế cho thông báo chính thức từ phía ngân hàng.
            </p>

            {/* Slider 1: Loan Percentage */}
            <div className="interactive-slider-group">
              <div className="slider-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="slider-label">Tỷ lệ vay vốn</span>
                <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <input
                    type="number"
                    min="5"
                    max="90"
                    step="0.1"
                    value={loanPct}
                    onChange={e => {
                      const v = parseFloat(e.target.value);
                      if (!isNaN(v)) setLoanPct(Math.max(5, Math.min(90, v)));
                    }}
                    onBlur={() => setLoanPct(Number(loanPct.toFixed(1)))}
                    style={{
                      width: "65px",
                      padding: "3px 6px",
                      border: "1px solid var(--border-input)",
                      borderRadius: "6px",
                      fontSize: "0.85rem",
                      fontWeight: 700,
                      color: "var(--primary)",
                      textAlign: "right"
                    }}
                    aria-label="Nhập tỷ lệ vay vốn"
                  />
                  <span style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--primary)" }}>%</span>
                  <span className="slider-val" style={{ marginLeft: "0.25rem" }}>({formatBillion(principal)})</span>
                </div>
              </div>
              <input
                type="range"
                min="10"
                max="85"
                step="0.5"
                value={loanPct}
                onChange={e => setLoanPct(Number(e.target.value))}
                className="interactive-slider"
                aria-label="Tỷ lệ vay vốn"
              />
              <div className="slider-presets">
                <button type="button" onClick={() => setLoanPct(30)} className={`slider-preset-btn ${loanPct === 30 ? "active" : ""}`}>30.0% (Nhẹ vốn)</button>
                <button type="button" onClick={() => setLoanPct(50)} className={`slider-preset-btn ${loanPct === 50 ? "active" : ""}`}>50.0% (Cân bằng)</button>
                <button type="button" onClick={() => setLoanPct(70)} className={`slider-preset-btn ${loanPct === 70 ? "active" : ""}`}>70.0% (Tối đa vốn)</button>
              </div>
            </div>

            {/* Slider 2: Loan Term */}
            <div className="interactive-slider-group">
              <div className="slider-header">
                <span className="slider-label">Thời hạn vay</span>
                <span className="slider-val">{loanYears} Năm ({loanYears * 12} tháng)</span>
              </div>
              <input
                type="range"
                min="5"
                max="30"
                step="5"
                value={loanYears}
                onChange={e => setLoanYears(Number(e.target.value))}
                className="interactive-slider"
                aria-label="Thời hạn vay"
              />
              <div className="slider-presets">
                <button type="button" onClick={() => setLoanYears(10)} className={`slider-preset-btn ${loanYears === 10 ? "active" : ""}`}>10 Năm</button>
                <button type="button" onClick={() => setLoanYears(15)} className={`slider-preset-btn ${loanYears === 15 ? "active" : ""}`}>15 Năm</button>
                <button type="button" onClick={() => setLoanYears(20)} className={`slider-preset-btn ${loanYears === 20 ? "active" : ""}`}>20 Năm (Phổ biến)</button>
                <button type="button" onClick={() => setLoanYears(25)} className={`slider-preset-btn ${loanYears === 25 ? "active" : ""}`}>25 Năm</button>
              </div>
            </div>

            {/* Slider 3: Interest Rate */}
            <div className="interactive-slider-group">
              <div className="slider-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <span className="slider-label">Lãi suất năm (%/năm)</span>
                <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                  <input
                    type="number"
                    min="3.0"
                    max="18.0"
                    step="0.1"
                    value={interestRate}
                    onChange={e => {
                      const v = parseFloat(e.target.value);
                      if (!isNaN(v)) setInterestRate(Math.max(1.0, Math.min(30.0, v)));
                    }}
                    onBlur={() => setInterestRate(Number(interestRate.toFixed(1)))}
                    style={{
                      width: "65px",
                      padding: "3px 6px",
                      border: "1px solid var(--border-input)",
                      borderRadius: "6px",
                      fontSize: "0.85rem",
                      fontWeight: 700,
                      color: "var(--primary)",
                      textAlign: "right"
                    }}
                    aria-label="Nhập lãi suất năm"
                  />
                  <span style={{ fontSize: "0.85rem", fontWeight: 600, color: "var(--primary)" }}>%/năm</span>
                </div>
              </div>
              <input
                type="range"
                min="5.0"
                max="12.0"
                step="0.1"
                value={interestRate}
                onChange={e => setInterestRate(Number(e.target.value))}
                className="interactive-slider"
                aria-label="Lãi suất năm"
              />
              <div className="slider-presets">
                <button type="button" onClick={() => setInterestRate(6.5)} className={`slider-preset-btn ${interestRate === 6.5 ? "active" : ""}`}>6.5% (Ưu đãi CĐT)</button>
                <button type="button" onClick={() => setInterestRate(7.5)} className={`slider-preset-btn ${interestRate === 7.5 ? "active" : ""}`}>7.5% (Chuẩn gói lớn)</button>
                <button type="button" onClick={() => setInterestRate(8.5)} className={`slider-preset-btn ${interestRate === 8.5 ? "active" : ""}`}>8.5% (Thị trường)</button>
              </div>
            </div>

            <div className="calc-result" style={{ marginTop: "1.25rem", border: "1px solid rgba(23, 79, 64, 0.15)" }}>
              <span style={{ fontSize: "0.85rem", color: "var(--tertiary)", display: "block" }}>
                Số tiền ước tính trả mỗi tháng (Gốc + Lãi)
              </span>
              <span className="calc-amount">{formatMoneyNumber(monthlyPayment)} VNĐ / tháng</span>
              <span style={{ fontSize: "0.78rem", color: "var(--secondary)", display: "block", marginTop: "0.35rem", fontWeight: 500 }}>
                * Bảng tính áp dụng phương thức trả góp đều với mức lãi suất giả định cố định, chưa bao gồm các khoản thuế, phí và bảo hiểm phát sinh.
              </span>
            </div>
          </div>
        </div>

        {/* Right Column: Sticky Consultant Sidebar */}
        <div className="sticky-consultant">
          <div className="consultant-profile">
            <div className="consultant-avatar">HM</div>
            <div>
              <strong style={{ display: "block", fontSize: "1.05rem" }}>Đội tư vấn HomeMatch</strong>
              <span style={{ fontSize: "0.82rem", color: "var(--tertiary)" }}>
                Chuyên viên tư vấn HomeMatch
              </span>
              <div style={{ fontSize: "0.78rem", color: "var(--secondary)", fontWeight: 600, marginTop: "0.2rem" }}>
                Chuyên viên tiếp nhận sau khi bạn bắt đầu tư vấn
              </div>
            </div>
          </div>

          <p style={{ fontSize: "0.88rem", color: "var(--tertiary)", marginBottom: "1.25rem", lineHeight: 1.5 }}>
            Trao đổi với chuyên viên về bất động sản <strong>{unit.id}</strong> và làm rõ thông tin còn thiếu.
          </p>

          <Link
            href={`${agencyPrefix}/chat?unit_id=${unit.id}`}
            className="btn btn-primary"
            style={{ width: "100%", padding: "0.85rem", fontSize: "1rem", marginBottom: "0.75rem", display: "inline-flex", alignItems: "center", justifyContent: "center", gap: "0.5rem" }}
          >
            <span aria-hidden="true" className="material-symbols-outlined" style={{ fontSize: "18px" }}>chat</span>
            <span>Chat về căn này ngay</span>
          </Link>

          <a
            href="tel:02873008899"
            className="btn btn-outline"
            style={{ width: "100%", padding: "0.75rem", fontSize: "0.92rem", marginBottom: "1.25rem", display: "inline-flex", alignItems: "center", justifyContent: "center", gap: "0.5rem" }}
          >
            <span aria-hidden="true" className="material-symbols-outlined text-secondary" style={{ fontSize: "18px" }}>call</span>
            <span>Gọi trực tiếp (028) 7300 8899</span>
          </a>

          {/* Quick Callback Form */}
          <div style={{ borderTop: "1px solid var(--border-subtle)", paddingTop: "1.25rem" }}>
            <h4 style={{ fontSize: "0.92rem", fontWeight: 600, marginBottom: "0.4rem" }}>
              Yêu cầu gọi lại
            </h4>
            <p style={{ fontSize: "0.8rem", color: "var(--tertiary)", marginBottom: "0.75rem" }}>
              Để lại số điện thoại để nhận tư vấn trực tiếp từ chuyên viên.
            </p>

            {callbackSent ? (
              <div style={{ background: "var(--primary-light)", padding: "0.85rem", borderRadius: "8px", fontSize: "0.85rem", color: "var(--primary)", textAlign: "center", fontWeight: 600 }}>
                Đã lưu yêu cầu tư vấn thành công. Chuyên viên sẽ liên hệ với bạn sớm nhất.
              </div>
            ) : (
              <form onSubmit={handleCallback} style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
                <label style={{width:"100%"}}><input type="checkbox" checked={callbackConsent} onChange={e => setCallbackConsent(e.target.checked)} required /> Tôi đồng ý nhận cuộc gọi tư vấn từ chuyên viên qua số điện thoại này.</label>
                <input
                  type="tel"
                  aria-label="Số điện thoại nhận tư vấn căn hộ"
                  autoComplete="tel"
                  maxLength={30}
                  placeholder="Nhập số điện thoại..."
                  value={phone}
                  onChange={e => setPhone(e.target.value)}
                  required
                  style={{
                    flex: 1,
                    padding: "0.55rem 0.75rem",
                    border: "1px solid var(--border-input)",
                    borderRadius: "6px",
                    fontSize: "0.88rem",
                    outline: "none"
                  }}
                />
                <button type="submit" disabled={callbackPending || !callbackConsent} className="btn btn-secondary" style={{ padding: "0.55rem 0.85rem", fontSize: "0.85rem" }}>
                  {callbackPending ? "Đang gửi…" : "Gửi"}
                </button>
              </form>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
