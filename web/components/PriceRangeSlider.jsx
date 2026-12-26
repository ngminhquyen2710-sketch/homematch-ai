"use client";
import { useState, useEffect } from "react";

export default function PriceRangeSlider({
  min = 1000000000,
  max = 8000000000,
  step = 100000000,
  minValue = 1000000000,
  maxValue = 8000000000,
  onChange,
}) {
  const [activeThumb, setActiveThumb] = useState(null);

  const clampedMin = Math.max(min, Math.min(minValue, max));
  const clampedMax = Math.max(min, Math.min(maxValue, max));

  // Local text input states (in billions, e.g. "1.00", "8.00")
  const [minInput, setMinInput] = useState(String(Number((clampedMin / 1e9).toFixed(2))));
  const [maxInput, setMaxInput] = useState(String(Number((clampedMax / 1e9).toFixed(2))));

  // Sync inputs with props (e.g. when reset button is clicked)
  useEffect(() => {
    setMinInput(String(Number((clampedMin / 1e9).toFixed(2))));
  }, [clampedMin]);

  useEffect(() => {
    setMaxInput(String(Number((clampedMax / 1e9).toFixed(2))));
  }, [clampedMax]);

  // Handlers for typing into the 2 text boxes
  const handleMinInputChange = (e) => {
    const valStr = e.target.value;
    setMinInput(valStr);
    const num = parseFloat(valStr);
    if (!isNaN(num) && num >= 0.5) {
      const clampedVnd = Math.max(min, Math.min(Math.round(num * 100) * 10000000, clampedMax - step));
      if (onChange) onChange(clampedVnd, clampedMax);
    }
  };

  const handleMaxInputChange = (e) => {
    const valStr = e.target.value;
    setMaxInput(valStr);
    const num = parseFloat(valStr);
    if (!isNaN(num) && num >= 1.0) {
      const clampedVnd = Math.min(max, Math.max(Math.round(num * 100) * 10000000, clampedMin + step));
      if (onChange) onChange(clampedMin, clampedVnd);
    }
  };

  const handleMinBlur = () => {
    setMinInput(String(Number((clampedMin / 1e9).toFixed(2))));
  };

  const handleMaxBlur = () => {
    setMaxInput(String(Number((clampedMax / 1e9).toFixed(2))));
  };

  // Slider change handler
  const handleSliderChange = (newMin, newMax) => {
    if (onChange) onChange(newMin, newMax);
    setMinInput(String(Number((newMin / 1e9).toFixed(2))));
    setMaxInput(String(Number((newMax / 1e9).toFixed(2))));
  };

  const minPercent = Math.max(0, Math.min(100, Math.round(((clampedMin - min) / (max - min)) * 100)));
  const maxPercent = Math.max(0, Math.min(100, Math.round(((clampedMax - min) / (max - min)) * 100)));

  return (
    <div className="price-slider-widget" role="group" aria-label="Bộ lọc khoảng giá">
      {/* 2 text boxes at the 2 ends for direct input */}
      <div className="price-slider-ends">
        <div className="price-slider-box">
          <label htmlFor="homes-price-min-input" className="price-slider-box-label">Thấp nhất</label>
          <div className="price-slider-input-wrap">
            <input
              id="homes-price-min-input"
              type="number"
              min="1.00"
              max="7.99"
              step="0.01"
              value={minInput}
              onChange={handleMinInputChange}
              onBlur={handleMinBlur}
              className="price-slider-num-input"
              aria-label="Mức giá nhỏ nhất"
            />
            <span className="price-slider-unit">tỷ</span>
          </div>
        </div>

        <div className="price-slider-arrow" aria-hidden="true">
          <span className="material-symbols-outlined" style={{ fontSize: "16px", color: "var(--secondary)" }}>
            trending_flat
          </span>
        </div>

        <div className="price-slider-box">
          <label htmlFor="homes-price-max-input" className="price-slider-box-label">Cao nhất</label>
          <div className="price-slider-input-wrap">
            <input
              id="homes-price-max-input"
              type="number"
              min="1.01"
              max="8.00"
              step="0.01"
              value={maxInput}
              onChange={handleMaxInputChange}
              onBlur={handleMaxBlur}
              className="price-slider-num-input"
              aria-label="Mức giá cao nhất"
            />
            <span className="price-slider-unit">tỷ</span>
          </div>
        </div>
      </div>

      {/* Dual Range Slider */}
      <div className="range-slider-wrapper" onPointerUp={() => setActiveThumb(null)} onPointerCancel={() => setActiveThumb(null)} onLostPointerCapture={() => setActiveThumb(null)} onBlur={() => setActiveThumb(null)}>
        {/* Background base track */}
        <div className="range-slider-track" />

        {/* Highlighted active range track */}
        <div
          className="range-slider-highlight"
          style={{
            left: `${minPercent}%`,
            width: `${Math.max(0, maxPercent - minPercent)}%`,
          }}
        />

        {/* Lower bound slider (Cận dưới) */}
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={clampedMin}
          aria-label="Khoảng giá cận dưới"
          onChange={(e) => {
            const val = Math.min(Number(e.target.value), clampedMax - step);
            handleSliderChange(val, clampedMax);
          }}
          onMouseDown={() => setActiveThumb("min")}
          onTouchStart={() => setActiveThumb("min")}
          className={`range-input range-input-min ${activeThumb === "min" ? "active-thumb" : ""}`}
        />

        {/* Upper bound slider (Cận trên) */}
        <input
          type="range"
          min={min}
          max={max}
          step={step}
          value={clampedMax}
          aria-label="Khoảng giá cận trên"
          onChange={(e) => {
            const val = Math.max(Number(e.target.value), clampedMin + step);
            handleSliderChange(clampedMin, val);
          }}
          onMouseDown={() => setActiveThumb("max")}
          onTouchStart={() => setActiveThumb("max")}
          className={`range-input range-input-max ${activeThumb === "max" ? "active-thumb" : ""}`}
        />
      </div>

      {/* Boundary labels below slider */}
      <div className="range-bounds-label">
        <span>1 tỷ</span>
        <span>4.5 tỷ</span>
        <span>8+ tỷ</span>
      </div>
    </div>
  );
}
