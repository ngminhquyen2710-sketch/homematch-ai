"use client";
import { useState } from "react";
import MediaImage from "./MediaImage";

export default function PropertyGallery({ unitId, media = [] }) {
  const [activeIndex, setActiveIndex] = useState(0);
  const index = activeIndex < media.length ? activeIndex : 0;
  const active = media[index];
  if (!active) return <p>Chưa có ảnh.</p>;
  return <div>
    <div className="gallery-grid">
      <div className="gallery-hero">
        <MediaImage photo={active} variant="path" alt={`Căn hộ ${unitId}`} loading="eager"
          style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        {active.is_illustration && <span className="card-badge" style={{ top: "1rem", left: "1rem" }}>Ảnh minh họa</span>}
      </div>
      {media.slice(1, 5).map((photo, i) => <button type="button" key={`${photo.asset_id}-${i}`}
        className={`gallery-thumb ${index === i + 1 ? "active" : ""}`}
        aria-label={`Xem ${photo.alt}`} aria-pressed={index === i + 1}
        onClick={() => setActiveIndex(i + 1)} style={{ padding: 0, border: 0, cursor: "pointer" }}>
        <MediaImage photo={photo} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      </button>)}
    </div>
    {active.caption && <p>{active.caption}</p>}
    <div style={{ display: "flex", gap: 8, overflowX: "auto", paddingBottom: 8 }}>
      {media.map((photo, i) => <button type="button" key={`${photo.asset_id}-${i}`} aria-label={`Chọn ${photo.alt}`}
        aria-pressed={index === i} onClick={() => setActiveIndex(i)}
        style={{ width: 72, height: 52, padding: 0, flexShrink: 0, cursor: "pointer", borderRadius: 6, overflow: "hidden",
          border: index === i ? "2px solid var(--primary)" : "1px solid var(--border-subtle)" }}>
        <MediaImage photo={photo} variant="thumbnail" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      </button>)}
    </div>
  </div>;
}
