"use client";
import { useState, useRef, useEffect, useId } from "react";

export const normalizeSearch = text => String(text || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d").replace(/Đ/g, "D").toLowerCase();

export default function CustomSelect({ id, name, value, onChange, options = [], placeholder = "Chọn...", variant = "filter", disabled = false, className = "", ariaLabel, searchable = false, searchPlaceholder = "Tìm kiếm..." }) {
  const generatedId = useId();
  const menuId = `${id || generatedId}-menu`;
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const containerRef = useRef(null);
  const triggerRef = useRef(null);
  const searchRef = useRef(null);
  const listRef = useRef(null);
  const selectedOption = options.find(opt => String(opt.value) === String(value));
  const filtered = options.filter(opt => normalizeSearch(`${opt.label} ${opt.subtitle || ""}`).includes(normalizeSearch(query)));

  useEffect(() => {
    const outside = event => { if (!containerRef.current?.contains(event.target)) setIsOpen(false); };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, []);
  useEffect(() => {
    if (isOpen) {
      setQuery("");
      setActiveIndex(Math.max(0, options.findIndex(opt => String(opt.value) === String(value))));
      if (searchable) searchRef.current?.focus();
      else listRef.current?.focus();
    }
  }, [isOpen]);
  useEffect(() => { if (disabled) setIsOpen(false); }, [disabled]);
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${activeIndex}"]`)?.scrollIntoView({ block: "nearest" });
  }, [activeIndex]);

  const select = opt => { onChange(opt.value); setIsOpen(false); triggerRef.current?.focus(); };
  const keyDown = event => {
    if (disabled) return;
    if (event.key === "Home" && isOpen && event.target !== searchRef.current) { event.preventDefault(); setActiveIndex(0); }
    else if (event.key === "End" && isOpen && event.target !== searchRef.current) { event.preventDefault(); setActiveIndex(filtered.length - 1); }
    else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setIsOpen(false); triggerRef.current?.focus(); }
    else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!isOpen) setIsOpen(true);
      else setActiveIndex(i => Math.max(0, Math.min(filtered.length - 1, i + (event.key === "ArrowDown" ? 1 : -1))));
    } else if (event.key === "Enter" && isOpen && event.target !== triggerRef.current) {
      event.preventDefault();
      if (filtered[activeIndex]) select(filtered[activeIndex]);
    }
  };
  return <div ref={containerRef} onKeyDown={keyDown}
    onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setIsOpen(false); }}
    className={`custom-select-wrapper variant-${variant} ${isOpen ? "is-open" : ""} ${disabled ? "is-disabled" : ""} ${className}`}>
    <select id={id} name={name} value={value ?? ""} onChange={event => onChange(event.target.value)} tabIndex={-1} aria-hidden="true" aria-label={ariaLabel} disabled={disabled} className="custom-select-native">
      {options.map(opt => <option key={opt.value} value={opt.value}>{opt.label}</option>)}
    </select>
    <button ref={triggerRef} type="button" className={`custom-select-trigger variant-${variant}`} disabled={disabled}
      aria-label={ariaLabel ? `${ariaLabel}: ${selectedOption?.label || placeholder}` : undefined} aria-haspopup="listbox" aria-expanded={isOpen} aria-controls={menuId}
      onClick={() => setIsOpen(open => !open)}>
      <span className="custom-select-label">{selectedOption?.label || placeholder}</span>
      <svg aria-hidden="true" className="custom-select-arrow" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="m6 9 6 6 6-6" /></svg>
    </button>
    {isOpen && <div className={`custom-select-dropdown variant-${variant}`}>
      {searchable && <div className="custom-select-search">
        <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" style={{flexShrink:0}}><circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 5 5" /></svg>
        <input ref={searchRef} type="text" role="combobox" aria-label={searchPlaceholder} placeholder={searchPlaceholder}
          aria-expanded={true} aria-controls={menuId} aria-autocomplete="list"
          aria-activedescendant={filtered[activeIndex] ? `${menuId}-${activeIndex}` : undefined}
          value={query} onChange={event => { setQuery(event.target.value); setActiveIndex(0); }} />
      </div>}
      <div ref={listRef} id={menuId} role="listbox" aria-label={ariaLabel || placeholder} tabIndex={-1}
        aria-activedescendant={filtered[activeIndex] ? `${menuId}-${activeIndex}` : undefined} className="custom-select-options">
        {filtered.map((opt, index) => <div key={opt.value} id={`${menuId}-${index}`} data-index={index} role="option"
          aria-selected={String(opt.value) === String(value)}
          className={`custom-select-option ${String(opt.value) === String(value) ? "selected" : ""} ${activeIndex === index ? "active" : ""}`}
          onPointerDown={event => event.preventDefault()} onClick={() => select(opt)} onMouseEnter={() => setActiveIndex(index)}>
          <div className="custom-select-option-content"><span className="custom-select-option-label">{opt.label}</span>
            {opt.subtitle && <span className="custom-select-option-sub">{opt.subtitle}</span>}
          </div>
          {String(opt.value) === String(value) && <svg aria-hidden="true" className="custom-select-check" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="m5 12 4 4L19 6" /></svg>}
        </div>)}
      </div>
      {!filtered.length && <p className="custom-select-empty" role="status">Không có kết quả phù hợp.</p>}
    </div>}
  </div>;
}
