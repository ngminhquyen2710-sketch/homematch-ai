import { defineConfig } from '@playwright/test';
import { randomUUID } from 'node:crypto';
const evidence='../docs/audit/2026-10-10-phase2/evidence';
// External mode is only for the explicitly started local CLI audit runtime.
const external=process.env.HM_AUDIT_EXTERNAL==='1';
const port=external?3018:3030, apiPort=8030;
export default defineConfig({
  testDir:'./e2e',testMatch:['audit-live.spec.js','payment-demo.spec.js'],
  workers:1,retries:0,timeout:45000,outputDir:'../data/audit-live-browser',
  reporter:[['list'],['json',{outputFile:`${evidence}/live-payment.json`}]],
  use:{baseURL:`http://127.0.0.1:${port}`,browserName:'chromium',trace:'retain-on-failure',screenshot:'only-on-failure'},
  webServer:external?undefined:[
    {command:`${process.platform==='win32'?'.venv\\Scripts\\python.exe':'.venv/bin/python'} -m uvicorn src.api.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd:'..',url:`http://127.0.0.1:${apiPort}/api/payment-demo`,reuseExistingServer:false,
      env:{APP_ENV:'test',HM_ORIGIN:`http://127.0.0.1:${port}`,HM_SECURE_COOKIES:'false',HM_PAYMENT_DEMO_DB:`data/audit-payment-${randomUUID()}.sqlite3`},timeout:120000},
    {command:`node node_modules/next/dist/bin/next dev --hostname 127.0.0.1 --port ${port}`,
      url:`http://127.0.0.1:${port}/demo/payment`,reuseExistingServer:false,
      env:{HM_API_INTERNAL:`http://127.0.0.1:${apiPort}`,HM_NEXT_DIST_DIR:'.next-audit'},timeout:120000}
  ]
});
