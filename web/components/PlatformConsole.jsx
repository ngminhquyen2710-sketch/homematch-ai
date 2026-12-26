"use client";

import { Suspense } from 'react';
import PlatformWorkbench from './PlatformWorkbench';
export default function PlatformConsole({
  tenantId,
  ai = false,
  view,
  section = ''
}) {
  return <Suspense fallback={<p role="status">Đang tải console…</p>}><PlatformWorkbench tenantId={tenantId} section={section} view={view || (ai ? 'ai' : 'overview')} /></Suspense>;
}
