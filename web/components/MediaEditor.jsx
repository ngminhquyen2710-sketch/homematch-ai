"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import MediaImage from "./MediaImage";

function uploadFile(file, authorization, progress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", authorization.upload_url);
    xhr.timeout = 120000;
    xhr.upload.onprogress = (event) => { if (event.lengthComputable) progress(Math.round(event.loaded * 100 / event.total)); };
    xhr.onload = () => xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error("Tải ảnh thất bại. Kiểm tra định dạng, dung lượng và thử lại."));
    xhr.onerror = xhr.ontimeout = () => reject(new Error("Kết nối tải ảnh bị gián đoạn. Vui lòng thử lại."));
    const form = new FormData();
    for (const [key, value] of Object.entries(authorization.params)) form.append(key, value);
    form.append("file", file);
    xhr.send(form);
  });
}

export default function MediaEditor({ value = [], onChange, disabled, onBusyChange, max = 12, label = "Hình ảnh", migrationRequired = false }) {
  const photos = value || [];
  const photosRef = useRef(photos);
  photosRef.current = photos;
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(null);
  const [library, setLibrary] = useState(null);
  const [nextOffset, setNextOffset] = useState(null);
  const [libraryBusy, setLibraryBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { onBusyChange?.(busy || retry !== null); }, [busy, retry, onBusyChange]);

  function change(next) { photosRef.current = next; onChange(next); }
  function add(asset, name = "Ảnh bất động sản") {
    const current = photosRef.current;
    if (current.some((p) => p.asset_id === asset.asset_id)) return;
    if (current.length >= max) throw new Error(`Chỉ được chọn tối đa ${max} ảnh. Hãy bỏ ảnh cũ trước khi thay thế.`);
    change([...current, { ...asset, alt: name.slice(0, 200), caption: "", is_illustration: true }]);
  }
  async function run(files, previous = null) {
    if (busyRef.current) return;
    if (photosRef.current.length + files.length > max) { setError(`Chỉ được chọn tối đa ${max} ảnh.`); return; }
    busyRef.current = true;
    setBusy(true); setError(""); setRetry(null);
    for (let index = 0; index < files.length; index++) {
      const file = files[index];
      let state = index === 0 ? previous : null;
      try {
        if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 10 * 1024 * 1024 || !file.size) {
          throw new Error("Chọn ảnh JPG, PNG hoặc WebP có dung lượng tối đa 10 MB.");
        }
        setProgress(0);
        if (state && !state.uploaded) {
          try {
            const asset = await api(`/staff/media/uploads/${state.authorization.id}/complete`, "POST", {});
            if (alive.current) add(asset, file.name.replace(/\.[^.]+$/, ""));
            continue;
          } catch (err) {
            if (err.status !== 404) throw err;
            state = null;
          }
        }
        state = state || { authorization: await api("/staff/media/uploads", "POST", {}), uploaded: false };
        if (!state.uploaded) {
          await uploadFile(file, state.authorization, (percent) => { if (alive.current) setProgress(percent); });
          state.uploaded = true;
        }
        const asset = await api(`/staff/media/uploads/${state.authorization.id}/complete`, "POST", {});
        if (!alive.current) break;
        add(asset, file.name.replace(/\.[^.]+$/, ""));
      } catch (err) {
        if (alive.current) {
          setError(`${file.name}: ${err.message}`);
          // An uncertain provider result is reconciled by completion on retry before re-uploading.
          setRetry({ files: files.slice(index), state });
        }
        break;
      }
    }
    busyRef.current = false;
    if (alive.current) setBusy(false);
  }
  async function retryUpload() {
    await run(retry.files, retry.state);
  }
  async function loadLibrary(offset = 0) {
    setLibraryBusy(true); setError("");
    try {
      const data = await api(`/staff/media?offset=${offset}&limit=24`);
      setLibrary((old) => offset ? [...(old || []), ...data.items] : data.items);
      setNextOffset(data.next_offset);
    } catch (err) { setError(err.message); }
    finally { setLibraryBusy(false); }
  }
  const locked = disabled || busy || retry !== null;
  return <fieldset className="media-editor" disabled={disabled || busy}>
    <legend>{label} ({photos.length}/{max})</legend>
    {migrationRequired && <p role="alert">Ảnh cũ đang chờ chuyển đổi. Liên hệ quản trị hệ thống trước khi chỉnh sửa bản ghi này.</p>}
    <p>JPG, PNG, WebP · tối đa 10 MB/ảnh. Ảnh đầu tiên là ảnh bìa. Thay đổi được áp dụng khi lưu.</p>
    <div className="media-editor-actions">
      <label className="staff-btn staff-btn-secondary media-upload">Tải ảnh lên
        <input aria-label={`Tải ảnh lên ${label}`} type="file" accept="image/jpeg,image/png,image/webp" multiple={max > 1}
          disabled={locked || photos.length >= max || migrationRequired}
          onChange={(event) => { const files = Array.from(event.target.files || []); event.target.value = ""; if (files.length) run(files); }} />
      </label>
      <button type="button" className="staff-btn staff-btn-secondary" disabled={locked || libraryBusy || migrationRequired} onClick={() => library ? setLibrary(null) : loadLibrary()}>Thư viện ảnh</button>
    </div>
    {busy && <div role="status">Đang tải và xác minh ảnh… <progress max="100" value={progress} aria-label="Tiến độ tải ảnh" /> {progress}%</div>}
    {error && <div role="alert" className="staff-alert staff-alert-error">{error}</div>}
    {retry && <div className="media-editor-actions">
      <button type="button" className="staff-btn staff-btn-secondary" onClick={retryUpload}>Thử lại ảnh lỗi</button>
      <button type="button" className="staff-btn staff-btn-secondary" onClick={() => { setRetry(null); setError(""); }}>Bỏ qua ảnh lỗi</button>
    </div>}
    {libraryBusy && <p role="status">Đang tải thư viện…</p>}
    {library && <div>
      {!library.length && <p>Thư viện chưa có ảnh. Hãy tải ảnh đầu tiên.</p>}
      <div className="media-library">{library.map((asset) => <button type="button" key={asset.asset_id}
        aria-label={`Chọn ảnh ${asset.asset_id}`} disabled={locked || photos.length >= max || photos.some((p) => p.asset_id === asset.asset_id)}
        onClick={() => { try { add(asset); } catch (err) { setError(err.message); } }}>
        <MediaImage photo={asset} variant="thumbnail" alt="Ảnh trong thư viện" style={{ width: "100%", height: 90, objectFit: "cover" }} />
      </button>)}</div>
      {nextOffset !== null && <button type="button" className="staff-btn staff-btn-secondary" disabled={libraryBusy} onClick={() => loadLibrary(nextOffset)}>Xem thêm ảnh</button>}
    </div>}
    {!photos.length && !migrationRequired && <p>Chưa có ảnh.</p>}
    {photos.map((photo, index) => <div className="media-editor-row" key={`${photo.asset_id}-${index}`}>
      <MediaImage photo={photo} variant="thumbnail" style={{ width: 110, height: 82, objectFit: "cover", borderRadius: 6 }} />
      <div className="media-editor-fields">
        <label>Mô tả ảnh {index + 1}<input required maxLength={200} value={photo.alt} disabled={locked} onChange={(e) => change(photos.map((p, i) => i === index ? { ...p, alt: e.target.value } : p))} /></label>
        <label>Chú thích<input maxLength={500} value={photo.caption || ""} disabled={locked} onChange={(e) => change(photos.map((p, i) => i === index ? { ...p, caption: e.target.value } : p))} /></label>
        <label><input type="checkbox" checked={photo.is_illustration !== false} disabled={locked} onChange={(e) => change(photos.map((p, i) => i === index ? { ...p, is_illustration: e.target.checked } : p))} /> Ảnh minh họa</label>
      </div>
      <div className="media-editor-actions">
        <button type="button" className="staff-btn staff-btn-sm staff-btn-secondary" aria-label={`Đưa ảnh ${index + 1} lên`} disabled={locked || index === 0} onClick={() => { const next = [...photos]; [next[index - 1], next[index]] = [next[index], next[index - 1]]; change(next); }}>Lên</button>
        <button type="button" className="staff-btn staff-btn-sm staff-btn-secondary" aria-label={`Đưa ảnh ${index + 1} xuống`} disabled={locked || index === photos.length - 1} onClick={() => { const next = [...photos]; [next[index + 1], next[index]] = [next[index], next[index + 1]]; change(next); }}>Xuống</button>
        <button type="button" className="staff-btn staff-btn-sm staff-btn-danger" aria-label={`Bỏ ảnh ${index + 1}`} disabled={locked} onClick={() => change(photos.filter((_, i) => i !== index))}>Bỏ ảnh</button>
      </div>
    </div>)}
    <p>Bỏ ảnh khỏi bản ghi vẫn giữ ảnh trong thư viện để dùng lại.</p>
  </fieldset>;
}
