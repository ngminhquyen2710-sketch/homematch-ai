"use client";
import { useState, useRef, useEffect } from "react";
import { formatBillion } from "../lib/api";

const MIN_LIMIT = 1000000000; // 1.0 tỷ VNĐ
const MAX_LIMIT = 8000000000; // 8.0 tỷ VNĐ
const STEP = 100000000;       // 0.1 tỷ = 100 triệu VNĐ

export default function HeroPriceRangePicker({
  budgetMin = MIN_LIMIT,
  budgetMax = MAX_LIMIT,
  onChange,
}) {
  const [isOpen, setIsOpen] = useState(false);
  const containerRef = useRef(null);
  const triggerRef = useRef(null);

  // Local text input states (in billions, e.g. "1.00", "8.00")
  const [minInput, setMinInput] = useState(String(Number((budgetMin / 1e9).toFixed(2))));
  const [maxInput, setMaxInput] = useState(String(Number((budgetMax / 1e9).toFixed(2))));

  // Sync inputs when external props change
  useEffect(() => {
    setMinInput(String(Number((budgetMin / 1e9).toFixed(2))));
  }, [budgetMin]);

  useEffect(() => {
    setMaxInput(String(Number((budgetMax / 1e9).toFixed(2))));
  }, [budgetMax]);

  // Click outside to close popover
  useEffect(() => {
    function handleClickOutside(event) {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setIsOpen(false);
      }
    }
    if (isOpen) {
      document.addEventListener("mousedown", handleClickOutside);
      return () => document.removeEventListener("mousedown", handleClickOutside);
    }
  }, [isOpen]);

  // Formatted display text when unfocused
  const isDefaultRange = budgetMin <= MIN_LIMIT && budgetMax >= MAX_LIMIT;
  const displayText = isDefaultRange
    ? "Tất cả mức giá"
    : `${String(Number((budgetMin / 1e9).toFixed(2)))} – ${String(Number((budgetMax / 1e9).toFixed(2)))} tỷ VNĐ`;

  // Handlers for typing into the 2 text boxes
  const handleMinInputChange = (e) => {
    const valStr = e.target.value;
    setMinInput(valStr);
    const num = parseFloat(valStr);
    if (!isNaN(num) && num >= 0.5) {
      const clampedVnd = Math.max(MIN_LIMIT, Math.min(Math.round(num * 100) * 10000000, budgetMax - STEP));
      if (onChange) onChange(clampedVnd, budgetMax);
    }
  };

  const handleMaxInputChange = (e) => {
    const valStr = e.target.value;
    setMaxInput(valStr);
    const num = parseFloat(valStr);
    if (!isNaN(num) && num >= 1.0) {
      const clampedVnd = Math.min(MAX_LIMIT, Math.max(Math.round(num * 100) * 10000000, budgetMin + STEP));
      if (onChange) onChange(budgetMin, clampedVnd);
    }
  };

  const handleMinBlur = () => {
    setMinInput(String(Number((budgetMin / 1e9).toFixed(2))));
  };

  const handleMaxBlur = () => {
    setMaxInput(String(Number((budgetMax / 1e9).toFixed(2))));
  };

  // Slider change handler
  const handleSliderChange = (newMin, newMax) => {
    if (onChange) onChange(newMin, newMax);
    setMinInput(String(Number((newMin / 1e9).toFixed(2))));
    setMaxInput(String(Number((newMax / 1e9).toFixed(2))));
  };

  // Percentage for track highlight
  const minPercent = Math.max(0, Math.min(100, Math.round(((budgetMin - MIN_LIMIT) / (MAX_LIMIT - MIN_LIMIT)) * 100)));
  const maxPercent = Math.max(0, Math.min(100, Math.round(((budgetMax - MIN_LIMIT) / (MAX_LIMIT - MIN_LIMIT)) * 100)));

  return (
    <div className="hero-price-picker-container" ref={containerRef} onKeyDown={event => { if (event.key === "Escape" && isOpen) { event.preventDefault(); setIsOpen(false); triggerRef.current?.focus(); } }} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setIsOpen(false); }}>
      {/* 1. Unfocused state: Displays text */}
      <button ref={triggerRef}
        type="button"
        id="hero-price"
        className={`hero-price-trigger ${isOpen ? "active" : ""}`}
        onClick={() => setIsOpen(!isOpen)}
        aria-expanded={isOpen}
        aria-haspopup="dialog"
        aria-label="Chọn khoảng giá"
      >
        <span className="hero-price-trigger-text">{displayText}</span>
        <span className="material-symbols-outlined hero-price-chevron">
          {isOpen ? "expand_less" : "expand_more"}
        </span>
      </button>

      {/* 2. Focused / Clicked state: Popover with 2 text boxes at the ends + Range slider */}
      {isOpen && (
        <div className="hero-price-popover" role="dialog" aria-label="Bộ chọn khoảng giá chi tiết">
          <div className="hero-price-popover-header">
            <span className="hero-price-popover-title">Khoảng giá mong muốn</span>
            <span className="hero-price-popover-badge">
              {formatBillion(budgetMin)} – {formatBillion(budgetMax)}
            </span>
          </div>

          {/* 2 text boxes at the 2 ends */}
          <div className="hero-price-ends-container">
            <div className="hero-price-box">
              <label htmlFor="price-min-input" className="hero-price-box-label">Thấp nhất</label>
              <div className="hero-price-box-input-wrap">
                <input
                  id="price-min-input"
                  type="number"
                  min="1.00"
                  max="7.99"
                  step="0.01"
                  value={minInput}
                  onChange={handleMinInputChange}
                  onBlur={handleMinBlur}
                  className="hero-price-box-input"
                  aria-label="Giá nhỏ nhất"
                />
                <span className="hero-price-box-suffix">tỷ</span>
              </div>
            </div>

            <div className="hero-price-ends-arrow" aria-hidden="true">
              <span className="material-symbols-outlined" style={{ fontSize: "20px", color: "var(--secondary)" }}>
                trending_flat
              </span>
            </div>

            <div className="hero-price-box">
              <label htmlFor="price-max-input" className="hero-price-box-label">Cao nhất</label>
              <div className="hero-price-box-input-wrap">
                <input
                  id="price-max-input"
                  type="number"
                  min="1.01"
                  max="8.00"
                  step="0.01"
                  value={maxInput}
                  onChange={handleMaxInputChange}
                  onBlur={handleMaxBlur}
                  className="hero-price-box-input"
                  aria-label="Giá cao nhất"
                />
                <span className="hero-price-box-suffix">tỷ</span>
              </div>
            </div>
          </div>

          {/* Dual range slider */}
          <div className="hero-price-slider-track-wrap">
            <div className="range-slider-wrapper">
              <div className="range-slider-track" />
              <div
                className="range-slider-highlight"
                style={{
                  left: `${minPercent}%`,
                  width: `${Math.max(0, maxPercent - minPercent)}%`,
                }}
              />
              <input
                type="range"
                min={MIN_LIMIT}
                max={MAX_LIMIT}
                step={STEP}
                value={budgetMin}
                aria-label="Kéo chọn giá cận dưới"
                onChange={(e) => {
                  const val = Math.min(Number(e.target.value), budgetMax - STEP);
                  handleSliderChange(val, budgetMax);
                }}
                className="range-input range-input-min"
              />
              <input
                type="range"
                min={MIN_LIMIT}
                max={MAX_LIMIT}
                step={STEP}
                value={budgetMax}
                aria-label="Kéo chọn giá cận trên"
                onChange={(e) => {
                  const val = Math.max(Number(e.target.value), budgetMin + STEP);
                  handleSliderChange(budgetMin, val);
                }}
                className="range-input range-input-max"
              />
            </div>

            <div className="range-bounds-label" style={{ marginTop: "0.5rem" }}>
              <span>1 tỷ</span>
              <span>4.5 tỷ</span>
              <span>8+ tỷ</span>
            </div>
          </div>

          {/* Quick presets */}
          <div className="hero-price-presets">
            <button
              type="button"
              className="hero-price-preset-chip"
              onClick={() => handleSliderChange(MIN_LIMIT, 2500000000)}
            >
              Dưới 2.5 tỷ
            </button>
            <button
              type="button"
              className="hero-price-preset-chip"
              onClick={() => handleSliderChange(2500000000, 3500000000)}
            >
              2.5 – 3.5 tỷ
            </button>
            <button
              type="button"
              className="hero-price-preset-chip"
              onClick={() => handleSliderChange(3500000000, 5000000000)}
            >
              3.5 – 5 tỷ
            </button>
            <button
              type="button"
              className="hero-price-preset-chip"
              onClick={() => handleSliderChange(MIN_LIMIT, MAX_LIMIT)}
            >
              Tất cả
            </button>
          </div>

          {/* Footer actions */}
          <div className="hero-price-popover-actions">
            <button
              type="button"
              className="btn btn-outline"
              style={{ padding: "0.4rem 0.8rem", fontSize: "0.82rem" }}
              onClick={() => handleSliderChange(MIN_LIMIT, MAX_LIMIT)}
            >
              Đặt lại
            </button>
            <button
              type="button"
              className="btn btn-primary"
              style={{ padding: "0.4rem 1.15rem", fontSize: "0.82rem" }}
              onClick={() => setIsOpen(false)}
            >
              Áp dụng
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
