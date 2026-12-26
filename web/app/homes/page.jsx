"use client";
import { useEffect, useState, useMemo, Suspense } from "react";
import Link from "next/link";
import { useSearchParams, usePathname } from "next/navigation";
import { api, formatBillion } from "../../lib/api";
import PropertyCard from "../../components/PropertyCard";
import CustomSelect from "../../components/CustomSelect";
import PriceRangeSlider from "../../components/PriceRangeSlider";
import { collectPages, priceBounds } from "../../lib/pagination";

const MIN_PRICE_LIMIT = 1000000000; // 1.0 tỷ VNĐ
const MAX_PRICE_LIMIT = 8000000000; // 8.0 tỷ VNĐ


function matchesDistrict(unit, selectedDistrict) {
  if (!selectedDistrict) return true;
  const d = unit.district;
  if (!d) return false;
  if (d === selectedDistrict) return true;
  const norm = (s) =>
    s
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]/g, "");
  const uNorm = norm(d);
  const sNorm = norm(selectedDistrict);
  return uNorm.includes(sNorm) || sNorm.includes(uNorm);
}

function CatalogContent() {
  const pathname = usePathname();
  const agencyPrefix = pathname?.match(/^\/agencies\/[a-z0-9][a-z0-9-]{0,63}(?=\/|$)/)?.[0] || '';
  const searchParams = useSearchParams();
  const initialDistrict = searchParams.get("district") || "";
  const initialProject = searchParams.get("project_id") || "";
  const [initialBudgetMin, initialBudgetMax] = priceBounds(searchParams.get("budget_min"), searchParams.get("budget_max"));
  const initialBedrooms = searchParams.get("bedrooms") || "";

  const [propertyType, setPropertyType] = useState(searchParams.get("property_type") || "");
  const [district, setDistrict] = useState(initialDistrict);
  const [projectId, setProjectId] = useState(initialProject);
  const [budgetMin, setBudgetMin] = useState(initialBudgetMin);
  const [budgetMax, setBudgetMax] = useState(initialBudgetMax);
  const [bedrooms, setBedrooms] = useState(initialBedrooms);
  const [sortBy, setSortBy] = useState("default");
  const [projects, setProjects] = useState([]);
  const [catalogError, setCatalogError] = useState("");
  const [allUnits, setAllUnits] = useState([]);
  const [loading, setLoading] = useState(true);
  const [isFilterOpen, setIsFilterOpen] = useState(false);
  const [loadRevision, setLoadRevision] = useState(0);
  const [visibleCount, setVisibleCount] = useState(24);

  const activeFilterCount = useMemo(() => {
    let count = 0;
    if (district) count++;
    if (propertyType) count++;
    if (projectId) count++;
    if (budgetMin > MIN_PRICE_LIMIT || budgetMax < MAX_PRICE_LIMIT) count++;
    if (bedrooms) count++;
    if (sortBy !== "default") count++;
    return count;
  }, [propertyType, district, projectId, budgetMin, budgetMax, bedrooms, sortBy]);

  // Fetch all properties once on mount for instant, zero-latency client-side filtering
  useEffect(() => {
    let mounted = true;
    const controller = new AbortController();
    setLoading(true); setCatalogError("");
    async function load() {
      try {
        const options = { signal: controller.signal };
        const [projectResult, items] = await Promise.all([
          api("/catalog/projects", "GET", undefined, undefined, undefined, options),
          collectPages(offset => api(`/catalog/properties?limit=100&offset=${offset}`, "GET", undefined, undefined, undefined, options), options),
        ]);
        if (mounted) { setAllUnits(items); setProjects(projectResult.projects); }
      } catch (error) {
        if (mounted) { setAllUnits([]); setCatalogError(error.message); }
      } finally {
        if (mounted) setLoading(false);
      }
    }
    load();

    return () => { mounted = false; controller.abort(); };
  }, [loadRevision]);

  // Update states if URL query changes
  useEffect(() => {
    const d = searchParams.get("district");
    const p = searchParams.get("project_id");
    const bMin = searchParams.get("budget_min");
    const bMax = searchParams.get("budget_max");
    const br = searchParams.get("bedrooms");
    if (d !== null) setDistrict(d);
    const type = searchParams.get("property_type");
    if (type !== null) setPropertyType(type);
    if (p !== null) setProjectId(p);
    const [low, high] = priceBounds(bMin, bMax);
    setBudgetMin(low); setBudgetMax(high);
    if (br !== null) setBedrooms(br);
  }, [searchParams]);

  // Instant in-memory filtering: 0ms delay, zero choppy re-renders
  const filteredAndSortedUnits = useMemo(() => {
    let result = allUnits.filter(u => {
      if (propertyType && u.property_type !== propertyType) return false;
      if (district && !matchesDistrict(u, district)) return false;
      if (projectId && u.project_id !== projectId) return false;
      if (budgetMin > MIN_PRICE_LIMIT && u.price < budgetMin) return false;
      if (budgetMax < MAX_PRICE_LIMIT && u.price > budgetMax) return false;
      if (bedrooms) {
        const bedNum = Number(bedrooms);
        if (bedNum >= 3) {
          if (u.bedrooms < 3) return false;
        } else {
          if (u.bedrooms !== bedNum) return false;
        }
      }
      return true;
    });

    if (sortBy === "price_asc") {
      result.sort((a, b) => a.price - b.price);
    } else if (sortBy === "price_desc") {
      result.sort((a, b) => b.price - a.price);
    } else if (sortBy === "area_desc") {
      result.sort((a, b) => b.area - a.area);
    }
    return result;
  }, [allUnits, propertyType, district, projectId, budgetMin, budgetMax, bedrooms, sortBy]);

  useEffect(() => { setVisibleCount(24); }, [propertyType, district, projectId, budgetMin, budgetMax, bedrooms, sortBy]);

  function resetFilters() {
    setDistrict("");
    setPropertyType("");
    setProjectId("");
    setBudgetMin(MIN_PRICE_LIMIT);
    setBudgetMax(MAX_PRICE_LIMIT);
    setBedrooms("");
    setSortBy("default");
  }

  return (
    <main className="section">
      {/* Breadcrumbs */}
      <div style={{ fontSize: "0.85rem", color: "var(--tertiary)", marginBottom: "1.25rem" }}>
        <Link href={agencyPrefix || '/'} style={{ color: "var(--primary)" }}>Trang chủ</Link>
        <span style={{ margin: "0 0.5rem" }}>/</span>
        <span>Căn hộ và nhà ở đang bán</span>
      </div>

      <div className="section-header" style={{ marginBottom: "1.5rem" }}>
        <div>
          <h1 className="section-title">Khám Phá Căn Hộ Và Nhà Ở</h1>
          <p className="section-subtitle">
            Tìm bất động sản phù hợp, hỗ trợ tư vấn 1:1.
          </p>
        </div>
      </div>

      {catalogError && <div role="alert"><p>{catalogError}</p><button className="hm-button" onClick={() => setLoadRevision(value => value + 1)}>Thử tải lại kho căn</button></div>}

      {/* Nút kích hoạt Bộ lọc nhỏ gọn */}
      <div className="filter-trigger-header">
        <button
          type="button"
          onClick={() => setIsFilterOpen((prev) => !prev)}
          className={`btn-filter-toggle ${isFilterOpen ? "active" : ""}`}
          aria-expanded={isFilterOpen}
          aria-label="Bộ lọc"
        >
          <span className="material-symbols-outlined filter-icon">tune</span>
          <span className="filter-toggle-text">Bộ lọc</span>
          {activeFilterCount > 0 && (
            <span className="filter-badge-count">{activeFilterCount}</span>
          )}
          <span className="material-symbols-outlined filter-chevron-icon">
            {isFilterOpen ? "expand_less" : "expand_more"}
          </span>
        </button>

        <span className="filter-trigger-meta">
          Tìm thấy <strong>{filteredAndSortedUnits.length}</strong> căn hộ phù hợp tiêu chí
        </span>
      </div>

      {/* Filter Bar (nảy ra khi ấn vào nút Bộ lọc) */}
      {isFilterOpen && (
        <div className="filter-bar filter-bar-open">
          {/* Bộ lọc Khu vực (Quận / Huyện) */}
          <div className="search-field">
            <label>Khu vực</label>
            <CustomSelect
              value={district}
              onChange={setDistrict}
              options={[
                { value: "", label: "Tất cả khu vực" },
                ...[...new Set(allUnits.map(p => p.district).filter(Boolean))].sort().map(d => ({ value: d, label: d })),
              ]}
              variant="filter"
              ariaLabel="Khu vực"
            />
          </div>

          <div className="search-field">
            <label>Loại bất động sản</label>
            <CustomSelect value={propertyType} onChange={setPropertyType}
              options={[{value:"",label:"Tất cả loại"},{value:"APARTMENT",label:"Căn hộ"},{value:"HOUSE",label:"Nhà ở"}]}
              variant="filter" ariaLabel="Loại bất động sản" />
          </div>
          {/* Bộ lọc Dự án */}
          <div className="search-field">
            <label>Dự án</label>
            <CustomSelect
              value={projectId}
              onChange={setProjectId}
              options={[
                { value: "", label: "Tất cả dự án" },
                ...projects.map(p => ({value:p.id,label:p.name,subtitle:p.district})),
              ]}
              variant="filter"
              ariaLabel="Dự án / Khu vực"
            />
          </div>

          <div className="search-field price-filter-field">
            <div className="search-field-header">
              <label>Khoảng giá</label>
              <span className="price-range-badge">
                {budgetMin <= MIN_PRICE_LIMIT && budgetMax >= MAX_PRICE_LIMIT
                  ? "Tất cả mức giá"
                  : `${formatBillion(budgetMin)} – ${formatBillion(budgetMax)}`}
              </span>
            </div>
            <PriceRangeSlider
              min={MIN_PRICE_LIMIT}
              max={MAX_PRICE_LIMIT}
              step={100000000}
              minValue={budgetMin}
              maxValue={budgetMax}
              onChange={(newMin, newMax) => {
                setBudgetMin(newMin);
                setBudgetMax(newMax);
              }}
            />
          </div>

          <div className="search-field">
            <label>Số phòng ngủ</label>
            <CustomSelect
              value={bedrooms}
              onChange={setBedrooms}
              options={[
                { value: "", label: "Tất cả phòng ngủ" },
                { value: "1", label: "1 Phòng ngủ" },
                { value: "2", label: "2 Phòng ngủ" },
                { value: "3", label: "3+ Phòng ngủ" },
              ]}
              variant="filter"
              ariaLabel="Số phòng ngủ"
            />
          </div>

          <div className="search-field">
            <label>Sắp xếp theo</label>
            <CustomSelect
              value={sortBy}
              onChange={setSortBy}
              options={[
                { value: "default", label: "Mặc định (Mã căn)" },
                { value: "price_asc", label: "Giá: Thấp đến cao" },
                { value: "price_desc", label: "Giá: Cao đến thấp" },
                { value: "area_desc", label: "Diện tích: Lớn nhất" },
              ]}
              variant="filter"
              ariaLabel="Sắp xếp theo"
            />
          </div>

          <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
            <button onClick={resetFilters} className="btn btn-outline" style={{ height: "46px", whiteSpace: "nowrap" }}>
              Đặt lại bộ lọc
            </button>
            <button
              type="button"
              onClick={() => setIsFilterOpen(false)}
              className="btn btn-outline"
              style={{ height: "46px", whiteSpace: "nowrap", padding: "0 0.85rem", color: "var(--tertiary)" }}
              title="Thu gọn bộ lọc"
            >
              Thu gọn
            </button>
          </div>
        </div>
      )}

      {/* Results Header / Active Filters */}
      <div className="results-meta">
        <div>
          <strong>{filteredAndSortedUnits.length}</strong> căn hộ phù hợp tiêu chí
        </div>

        <div className="filter-chips">
          {district && (
            <span className="chip">
              Khu vực: {district}
              <span className="chip-remove" onClick={() => setDistrict("")} title="Bỏ lọc khu vực">×</span>
            </span>
          )}
          {projectId && (
            <span className="chip">
              Dự án: {projects.find(p => p.id === projectId)?.name || projectId}
              <span className="chip-remove" onClick={() => setProjectId("")} title="Bỏ lọc dự án">×</span>
            </span>
          )}
          {(budgetMin > MIN_PRICE_LIMIT || budgetMax < MAX_PRICE_LIMIT) && (
            <span className="chip">
              Giá: {budgetMin > MIN_PRICE_LIMIT ? formatBillion(budgetMin) : "Từ 1 tỷ"} — {budgetMax < MAX_PRICE_LIMIT ? formatBillion(budgetMax) : "Trên 8 tỷ"}
              <span
                className="chip-remove"
                onClick={() => {
                  setBudgetMin(MIN_PRICE_LIMIT);
                  setBudgetMax(MAX_PRICE_LIMIT);
                }}
                title="Bỏ lọc khoảng giá"
              >
                ×
              </span>
            </span>
          )}
          {bedrooms && (
            <span className="chip">
              {bedrooms} Phòng ngủ
              <span className="chip-remove" onClick={() => setBedrooms("")} title="Bỏ lọc số phòng">×</span>
            </span>
          )}
        </div>
      </div>

      {/* Property Cards Grid */}
      {loading ? (
        <div className="property-grid">
          {[1, 2, 3, 4, 5, 6].map(n => (
            <div key={n} className="skeleton-card">
              <div className="skeleton skeleton-media" />
              <div className="skeleton-body">
                <div className="skeleton" style={{ height: "14px", width: "45%" }} />
                <div className="skeleton" style={{ height: "22px", width: "85%" }} />
                <div className="skeleton" style={{ height: "16px", width: "65%" }} />
                <div className="skeleton" style={{ height: "42px", marginTop: "auto" }} />
              </div>
            </div>
          ))}
        </div>
      ) : catalogError ? null : filteredAndSortedUnits.length === 0 ? (
        <div style={{ textAlign: "center", padding: "5rem 2rem", background: "#fff", borderRadius: "12px", border: "1px solid var(--border-subtle)" }}>
          <h3 style={{ fontSize: "1.35rem", color: "var(--primary)", marginTop: "1rem" }}>
            Chưa có căn hộ khớp với bộ lọc hiện tại
          </h3>
          <p style={{ color: "var(--tertiary)", marginTop: "0.5rem", maxWidth: "480px", margin: "0.5rem auto 1.5rem" }}>
            Bạn có thể nới rộng khoảng giá hoặc chọn thêm số phòng ngủ để khám phá các lựa chọn khả dụng khác.
          </p>
          <button onClick={resetFilters} className="btn btn-primary">
            Xóa bộ lọc và xem tất cả
          </button>
        </div>
      ) : (
        <div className="property-grid">
          {filteredAndSortedUnits.slice(0, visibleCount).map(unit => (
            <PropertyCard key={unit.id} unit={unit} />
          ))}
        </div>
      )}

      {!loading && !catalogError && visibleCount < filteredAndSortedUnits.length && <button className="btn btn-primary" onClick={() => setVisibleCount(count => count + 24)}>Xem thêm căn hộ ({Math.min(visibleCount, filteredAndSortedUnits.length)}/{filteredAndSortedUnits.length})</button>}

      {/* Bottom Consultation Banner */}
      <div className="consult-banner" style={{ marginTop: "4rem" }}>
        <div className="consult-text">
          <h2>Chưa chọn được căn hộ ưng ý?</h2>
          <p>
            Đội ngũ tư vấn HomeMatch luôn sẵn sàng hỗ trợ bạn tìm nhanh căn hộ chuẩn bị ra mắt hoặc các giỏ hàng độc quyền chưa công bố rộng rãi.
          </p>
        </div>
        <div className="consult-actions">
          <Link href={`${agencyPrefix}/chat`} className="btn btn-secondary">
            Trao đổi với chuyên viên tư vấn
          </Link>
        </div>
      </div>
    </main>
  );
}

export default function HomesPage() {
  return (
    <Suspense fallback={<div className="section"><p>Đang tải trang...</p></div>}>
      <CatalogContent />
    </Suspense>
  );
}
