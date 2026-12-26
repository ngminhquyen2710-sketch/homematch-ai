"use client";

import { useEffect, useState } from "react";
import { api } from "../lib/api";

// Coalesce legacy recommendation/Sale AI cards into one authoritative catalog lookup.
// No permanent cache: a new render after an inventory edit must see the saved cover.
let pending = [];
let timer;
function lookup(unitId) {
  return new Promise((resolve) => {
    pending.push({ unitId, resolve });
    if (timer) return;
    timer = setTimeout(async () => {
      const batch = pending;
      pending = [];
      timer = null;
      const ids = [...new Set(batch.map((item) => item.unitId))];
      const found = new Map();
      try {
        for (let start = 0; start < ids.length; start += 100) {
          const data = await api(`/catalog/media?ids=${encodeURIComponent(ids.slice(start, start + 100).join(","))}`);
          for (const item of data.items) found.set(item.unit_id, item.media);
        }
      } catch { /* A missing image never prevents reading the recommendation. */ }
      for (const item of batch) item.resolve(found.get(item.unitId) || []);
    }, 0);
  });
}

export default function MediaImage({ photo, src, alt = "Ảnh căn hộ", variant = "card", className, style, loading = "lazy", ...props }) {
  const url = src || photo?.[variant] || photo?.path;
  const [failedUrl, setFailedUrl] = useState(null);
  if (!url || failedUrl === url) {
    return <span className={className} role="img" aria-label="Chưa có ảnh" style={{ display: "flex", alignItems: "center", justifyContent: "center", background: "#f3f0eb", color: "#655e55", minHeight: 60, fontSize: 13, ...style }}>Chưa có ảnh</span>;
  }
  const responsive = !src && Number.isFinite(photo?.width) && photo.width > 0 && photo?.thumbnail && photo?.card && photo?.path;
  const sources = responsive ? [...new Map([[320, photo.thumbnail], [640, photo.card], [1600, photo.path]]
    .map(([width, url]) => [Math.min(width, photo.width), url])).entries()].map(([width, url]) => `${url} ${width}w`).join(", ") : undefined;
  return <img {...props} src={url} alt={photo?.alt || alt} className={className} style={style}
    width={photo?.width} height={photo?.height} loading={loading} decoding="async"
    srcSet={sources}
    sizes={responsive ? (variant === "thumbnail" ? "160px" : variant === "path" ? "(max-width: 800px) 100vw, 1000px" : "(max-width: 640px) 100vw, 480px") : undefined}
    onError={() => setFailedUrl(url)} />;
}

export function UnitImage({ unitId, media, ...props }) {
  const [result, setResult] = useState({ unitId: null, media: [] });
  useEffect(() => {
    if (media !== undefined || !unitId) return;
    let active = true;
    lookup(String(unitId)).then((photos) => { if (active) setResult({ unitId, media: photos }); });
    return () => { active = false; };
  }, [unitId, media]);
  const photos = media ?? (result.unitId === unitId ? result.media : []);
  return <MediaImage photo={photos?.[0]} {...props} />;
}
