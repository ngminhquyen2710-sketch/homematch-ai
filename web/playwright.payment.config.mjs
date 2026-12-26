import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir:'./e2e', testMatch:'payment-demo.spec.js', workers:1, timeout:60000,
  outputDir:'../outputs/payment-browser', reporter:[['list']],
  use:{baseURL:'http://127.0.0.1:3018',browserName:'chromium'},
  webServer:[
    {command:`${process.platform === 'win32' ? '.venv\\Scripts\\python.exe' : '.venv/bin/python'} -m uvicorn src.api.main:app --host 127.0.0.1 --port 8018`,cwd:'..',url:'http://127.0.0.1:8018/api/payment-demo',env:{APP_ENV:'test',HM_ORIGIN:'http://127.0.0.1:3018',HM_SECURE_COOKIES:'false',HM_PAYMENT_DEMO_DB:'outputs/payment-e2e.sqlite3'},timeout:120000},
    {command:'npm run dev -- --hostname 127.0.0.1 --port 3018',url:'http://127.0.0.1:3018/demo/payment',env:{HM_API_INTERNAL:'http://127.0.0.1:8018',HM_NEXT_DIST_DIR:'.next-payment-e2e'},timeout:120000}
  ]
});
