import { test, expect } from '@playwright/test';
const tid = '11111111-1111-4111-8111-111111111111',
  other = '22222222-2222-4222-8222-222222222222',
  trace = '0123456789abcdef0123456789abcdef';
const tenant = {
  id: tid,
  name: 'Đại lý An Gia',
  slug: 'an-gia',
  state: 'ACTIVE',
  environment: 'PRODUCTION',
  control_version: 2,
  created_at: '2026-10-01T00:00:00Z'
};
const roster = [tenant, {
  ...tenant,
  id: other,
  name: 'Đại lý Minh Hòa',
  slug: 'minh-hoa',
  state: 'PROVISIONING'
}];
const invoice = {
  id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  amount_vnd: 2000000,
  purpose: 'FIRST_TERM',
  channel: 'MANUAL_BANK',
  status: 'OPEN',
  fulfillment: 'PENDING_PAYMENT'
};
const root = {
  id: trace,
  operation: 'job.analysis',
  service: 'worker',
  started_at: '2026-10-07T04:00:00Z',
  duration_ms: 1300,
  outcome: 'COMPLETED',
  span_count: 3,
  provider_attempts: 1
};
async function setup(page, {
  failure = false,
  conflict = false,
  noInvoices = false,
  forbidden = false
} = {}) {
  const writes = [],
    reads = [];
  let logPolicy = {
    version: 1,
    collection_enabled: true,
    retention_days: 30,
    payload_days: 7
  };
  let runtime = {
      version: 3,
      assistance_enabled: true,
      daily_call_limit: 1000
    },
    policy = {
      version: 2,
      approved_models: ['approved-model'],
      approved_presets: ['housing-v1'],
      max_input_characters: 12000,
      automatic_allowed: true
    };
  await page.route('**/api/hm/**', async route => {
    const url = new URL(route.request().url()),
      path = url.pathname.replace('/api/hm', '');
    reads.push({
      path,
      tenant: url.searchParams.get('tenant_id'),
      period: url.searchParams.get('period')
    });
    let data = {};
    if (forbidden) return route.fulfill({
      status: 403,
      json: {
        detail: 'MFA_REQUIRED'
      }
    });
    if (route.request().method() !== 'GET') {
      const body = route.request().postDataJSON();
      writes.push({
        path,
        body
      });
      if (conflict) return route.fulfill({
        status: 409,
        json: {
          detail: 'STALE_VERSION'
        }
      });
      if (path === '/platform/ai-pause') runtime = {
        ...runtime,
        assistance_enabled: body.enabled,
        version: runtime.version + 1
      };
      if (path === '/platform/ai-policy') policy = {
        ...body,
        version: policy.version + 1
      };
      if (path === '/platform/ai-logs/settings') logPolicy = {
        ...body,
        version: 2
      };
      if (path === '/platform/console/runtime') runtime = {
        ...runtime,
        daily_call_limit: body.daily_call_limit,
        version: runtime.version + 1
      };
      data = path === '/platform/ai-logs/settings' ? {
        policy: logPolicy
      } : path === '/platform/ai-logs/expire' ? {
        traces_deleted: 3,
        payloads_cleared: 8
      } : path === '/platform/tenants' ? {
        id: tid
      } : {
        id: 'synthetic-result',
        version: 2
      };
    } else if (path === '/auth/me') data = {username: 'Super Admin', platform_roles: ['OPERATOR']};else if (path === '/platform/tenants') data = {
      items: roster
    };else if (path.startsWith('/platform/tenants/')) data = {
      tenant: roster.find(t => path.endsWith(t.id)) || tenant,
      billing: {
        subscription: {
          state: 'ACTIVE'
        },
        invoices: noInvoices ? [] : [invoice],
        terms: []
      },
      costs: [],
      budgets: [],
      adjustments: [],
      credit_grants: [],
      job_exceptions: [],
      support_grants: [],
      audit: []
    };else if (path === '/platform/console/directory') {
      const q = url.searchParams.get('q') || '';
      const items = roster.filter(t => t.name.toLowerCase().includes(q.toLowerCase()) || t.slug.includes(q));
      data = {
        items,
        total: items.length,
        page: 0
      };
    } else if (path === '/platform/console/overview') data = {
      operator: {
        id: 'operator-id',
        name: 'Super Admin'
      },
      tenants: {
        active: 1,
        provisioning: 1,
        suspended: 0,
        production: 2,
        sandbox: 0,
        total: 2
      },
      website_activity: {total: 210, in_period: 36, tracking_started_at: '2026-10-11T00:00:00Z', trend: [{bucket: '2026-10-11T04:00:00Z', visits: 36}]},
      customer_activity: {total: 43, in_period: url.searchParams.get('period') === 'day' ? 2 : 12, trend: [{bucket: '2026-10-11T04:00:00Z', visits: 2}]},
      from_time: '2026-10-01T00:00:00+07:00',
      identities: 4,
      memberships: 5,
      exceptions: [],
      audit: [],
      server_time: '2026-10-11T04:00:00Z'
    };else if (path === '/platform/console/ai') data = {
      runtime,
      platform_policy: policy,
      agency_policy: null,
      costs: [{
        payer: 'TENANT',
        currency: 'USD',
        attempts: 3,
        unknown_attempts: 1,
        measured_microunits: 2500,
        input_tokens: 380,
        output_tokens: 100
      }, {
        payer: 'PLATFORM',
        currency: 'VND',
        attempts: 1,
        unknown_attempts: 1,
        measured_microunits: null
      }],
      trend: [{
        day: '2026-10-07',
        payer: 'TENANT',
        currency: 'USD',
        attempts: 3,
        unknown_attempts: 1,
        measured_microunits: 2500
      }],
      agencies: [],
      jobs: {
        completed: 2,
        failed: 1,
        unknown: 1
      },
      credits_committed: 2,
      from_time: '2026-09-11T04:00:00Z',
      server_time: '2026-10-11T04:00:00Z',
      timezone: 'Asia/Ho_Chi_Minh'
    };else if (path === '/platform/console/setup') data = {
      claims: [],
      readiness: null,
      server_time: '2026-10-11T04:00:00Z'
    };else if (path === '/platform/console/audit') data = {
      items: [],
      total: 0,
      page: 0
    };else if (path === '/platform/console/identities') data = {
      items: [],
      total: 0,
      page: 0
    };else if (path === '/platform/maintenance') data = {
      work_items: [],
      delivery_counts: [],
      mail_exceptions: []
    };else if (path === '/platform/ai') data = {
      runtime,
      policy
    };else if (path === '/platform/ai-logs') {
      if (failure) return route.fulfill({
        status: 503,
        json: {
          detail: 'Logs tạm thời không khả dụng'
        }
      });
      data = {
        items: url.searchParams.get('outcome') === 'ERROR' ? [] : [root],
        next_cursor: null,
        freshness: '2026-10-07T04:02:00Z',
        collection: {
          pending: 0,
          failed: 0,
          dropped: 0
        },
        settings: logPolicy,
        history: [],
        overview: {
          counts: {
            runs: 32,
            errors: 1,
            manual: 4,
            p95_ms: 1600
          },
          attempts: {
            attempts: 28
          }
        }
      };
    } else if (path.startsWith('/platform/ai-logs/traces/')) data = {
      trace: root,
      spans: [{
        id: 'root-span',
        parent_id: null,
        operation: 'job.analysis',
        service: 'worker',
        started_at: root.started_at,
        duration_ms: 1300,
        outcome: 'COMPLETED',
        attributes: {}
      }, {
        id: 'provider',
        parent_id: 'root-span',
        operation: 'provider.gemini',
        service: 'sale-ai',
        started_at: '2026-10-07T04:00:00.200Z',
        duration_ms: 900,
        outcome: 'COMPLETED',
        attributes: {
          model: 'approved-model',
          input: {
            text: '[FREE_TEXT_OMITTED]'
          }
        }
      }],
      attempts: [{
        id: 'attempt-1',
        model: 'approved-model',
        state: 'SUCCEEDED',
        input_tokens: 380,
        output_tokens: 100
      }],
      receipts: [{
        id: 'attempt-1',
        job_id: 'synthetic-job',
        payer: 'TENANT',
        cost_coverage: 'KNOWN',
        actual_cost_microunits: 2500,
        currency: 'USD',
        price_id: 'price-v1'
      }]
    };
    await route.fulfill({
      json: data
    });
  });
  return {
    writes,
    reads
  };
}
test('overview and searchable directory lead to persistent agency context', async ({
  page
}) => {
  await setup(page);
  await page.goto('/platform');
  await expect(page.getByRole('heading', {
    name: 'Tổng quan nền tảng'
  })).toBeVisible();
  await page.getByRole('link', {
    name: 'Quản lý đại lý',
    exact: true
  }).click();
  await expect(page.getByRole('heading', {
    name: 'Đại lý',
    exact: true
  })).toBeVisible();
  await page.getByLabel('Tìm kiếm').fill('minh-hoa');
  await page.getByRole('button', {
    name: 'Áp dụng bộ lọc'
  }).click();
  await expect(page.getByRole('link', {
    name: 'Đại lý Minh Hòa',
    exact: true
  })).toBeVisible();
  await expect(page.getByRole('link', {
    name: 'Đại lý An Gia',
    exact: true
  })).toHaveCount(0);
  await page.getByRole('link', {
    name: 'Đại lý Minh Hòa',
    exact: true
  }).click();
  await page.waitForURL(`**/platform/tenants/${other}`, {timeout:20000});
  await expect(page.getByRole('heading', {
    name: 'Đại lý Minh Hòa'
  })).toBeVisible({timeout:20000});
  await page.getByRole('link', {
    name: 'Thanh toán',
    exact: true
  }).click();
  await expect(page.getByRole('heading', {
    name: 'Đại lý Minh Hòa'
  })).toBeVisible();
  expect(new URL(page.url()).pathname).toContain(other);
});
test('invoice task saves the selected record directly and writes once', async ({
  page
}) => {
  const {
    writes
  } = await setup(page);
  await page.goto(`/platform/tenants/${tid}/billing`);
  await page.getByRole('button', {
    name: 'Đối soát',
    exact: true
  }).click();
  await page.getByLabel('Tham chiếu tài khoản nhận đã xác minh').fill('verified-account');
  await page.getByLabel('Mã giao dịch ngân hàng').fill('bank-123');
  await page.getByLabel('Tham chiếu bằng chứng').fill('proof-123');
  await page.getByLabel('Lý do thay đổi').fill('Verified bank transfer');
  await page.getByRole('button', {
    name: 'Lưu thay đổi',
    exact: true
  }).dblclick();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].body).toMatchObject({
    tenant_id: tid,
    invoice_id: invoice.id,
    amount_vnd: 2000000,
    transaction_reference: 'bank-123'
  });
});
test('no invoices gives setup guidance without a settlement form', async ({
  page
}) => {
  await setup(page, {
    noInvoices: true
  });
  await page.goto(`/platform/tenants/${other}/billing`);
  await expect(page.getByText('Chưa có hóa đơn.', {
    exact: false
  })).toBeVisible();
  await expect(page.getByLabel('Mã giao dịch ngân hàng')).toHaveCount(0);
  await page.getByRole('link', {
    name: 'Thiết lập',
    exact: true
  }).click();
  await expect(page.getByRole('heading', {
    name: 'Xác minh sẵn sàng sử dụng website'
  })).toBeVisible();
  await expect(page.getByLabel('Đã thử hợp đồng API sandbox')).toHaveCount(0);
});
test('conflict retains the editable financial draft', async ({
  page
}) => {
  await setup(page, {
    conflict: true
  });
  await page.goto(`/platform/tenants/${tid}/billing`);
  await page.getByRole('button', {
    name: 'Đối soát',
    exact: true
  }).click();
  await page.getByLabel('Tham chiếu tài khoản nhận đã xác minh').fill('draft-account');
  await page.getByLabel('Mã giao dịch ngân hàng').fill('draft-bank');
  await page.getByLabel('Tham chiếu bằng chứng').fill('draft-proof');
  await page.getByLabel('Lý do thay đổi').fill('Synthetic draft');
  await page.getByRole('button', {
    name: 'Lưu thay đổi',
    exact: true
  }).click();
  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await expect(page.getByLabel('Mã giao dịch ngân hàng')).toHaveValue('draft-bank');
});
test('global AI reports retain unknown costs and distinct currencies', async ({
  page
}) => {
  await setup(page);
  await page.goto('/platform/ai');
  await expect(page.getByRole('heading', {
    name: 'AI toàn nền tảng',
    exact: true
  })).toBeVisible();
  await expect(page.getByRole('cell', {name:'0,0025 USD',exact:true}).first()).toBeVisible();
  await expect(page.getByText('Chưa đủ bằng chứng', {
    exact: true
  })).toBeVisible();
  await expect(page.getByText('Nền tảng chi trả · VND')).toBeVisible();
  await page.screenshot({
    path: '../data/platform-ai-console-desktop.png',
    fullPage: true
  });
  await page.setViewportSize({
    width: 390,
    height: 844
  });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({
    path: '../data/platform-ai-console-mobile.png',
    fullPage: true
  });
});
test('pause and model policy submit directly to existing commands', async ({
  page
}) => {
  const {
    writes
  } = await setup(page);
  await page.goto('/platform/ai/settings');
  const pause = page.locator('section.pc-task').filter({
    has: page.getByRole('heading', {
      name: 'Tạm dừng hoặc mở AI',
      exact: true
    })
  });
  await page.getByText('Chỉnh sửa trạng thái AI', {exact: true}).click();
  await pause.getByLabel('Trạng thái mới').selectOption('false');
  await pause.getByLabel('Lý do thay đổi').fill('Synthetic pause');
  await pause.getByRole('button', {
    name: 'Lưu thay đổi',
    exact: true
  }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].body).toMatchObject({
    version: 3,
    enabled: false
  });
  await page.getByRole('link', {name: 'Models & chính sách', exact: true}).click();
  await page.getByText('Chỉnh sửa models & chính sách', {exact: true}).click();
  const model = page.locator('section.pc-task').filter({
    has: page.getByRole('heading', {
      name: 'Models và chính sách được phê duyệt',
      exact: true
    })
  });
  await model.getByLabel('Models được phép (mỗi dòng một model)').fill('approved-next');
  await model.getByLabel('Tham chiếu phê duyệt').fill('Synthetic approval');
  await model.getByLabel('Lý do thay đổi').fill('Synthetic policy');
  await model.getByRole('button', {
    name: 'Lưu thay đổi',
    exact: true
  }).click();
  await expect.poll(() => writes.length).toBe(2);
  expect(writes[1].body).toMatchObject({
    version: 2,
    approved_models: ['approved-next']
  });
});
test('scoped trace waterfall, redacted download and logging controls remain working', async ({
  page
}) => {
  const {
    writes,
    reads
  } = await setup(page);
  await page.goto(`/platform/tenants/${tid}/logs`);
  const view = page.getByRole('button', {
    name: 'Xem trace ' + trace
  });
  await view.click();
  await expect(page.getByRole('heading', {
    name: 'Đường đi của một lượt AI'
  })).toBeFocused();
  await page.getByRole('button', {
    name: /provider.gemini/
  }).click();
  await expect(page.getByText('[FREE_TEXT_OMITTED]', {
    exact: false
  })).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', {
    name: 'Tải trace đã che dữ liệu'
  }).click();
  expect((await download).suggestedFilename()).toBe(`trace-${trace}.json`);
  await page.getByRole('button', {
    name: 'Đóng chi tiết'
  }).click();
  await expect(view).toBeFocused();
  await page.getByText('Thu thập & thời hạn lưu · phiên bản 1', {
    exact: true
  }).click();
  await page.getByRole('combobox', {
    name: 'Thu thập trace mới'
  }).selectOption('false');
  await page.getByRole('textbox', {
    name: 'Lý do thay đổi'
  }).fill('Synthetic logging change');
  await page.getByRole('button', {
    name: 'Lưu cấu hình logs'
  }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].body).toMatchObject({
    version: 1,
    collection_enabled: false
  });
  expect(reads.filter(r => r.path.includes('ai-logs')).every(r => r.tenant === tid)).toBe(true);
});
test('failed logs and expired MFA have recovery affordances', async ({
  page
}) => {
  await setup(page, {
    failure: true
  });
  await page.goto(`/platform/tenants/${tid}/logs`);
  await expect(page.locator('main [role="alert"]')).toBeVisible();
  await expect(page.getByRole('button', {
    name: 'Thử tải lại'
  })).toBeVisible();
  await expect(page.getByRole('button', {
    name: 'Xem trace ' + trace
  })).toHaveCount(0);
});
test('MFA failure explains renewal and contains no invented metrics', async ({
  page
}) => {
  await setup(page, {
    forbidden: true
  });
  await page.goto('/platform');
  await expect(page.locator('main [role="alert"]')).toContainText('MFA đã hết hiệu lực');
  await expect(page.getByRole('link', {
    name: 'Xác thực MFA',
    exact: true
  })).toBeVisible();
  await expect(page.getByText('Đại lý đang hoạt động', {
    exact: true
  })).toHaveCount(0);
});
test('operations distinguish observed health from unavailable server telemetry', async ({
  page
}) => {
  await setup(page);
  await page.goto('/platform/operations');
  await expect(page.getByText('Chưa kết nối telemetry hosting')).toBeVisible();
  await expect(page.getByText('Chưa có tín hiệu heartbeat được tích hợp')).toBeVisible();
  await expect(page.getByText('Phản hồi được xác thực')).toBeVisible();
});

test('identity switching clears the previous draft and refresh retains the same draft', async ({ page }) => {
  const { writes } = await setup(page);
  let version = 7;
  await page.route('**/api/hm/platform/console/identities?*', route => route.fulfill({json: {items: [
    {id: tid, username: 'account-one', state: 'ACTIVE', session_version: version, memberships: []},
    {id: other, username: 'account-two', state: 'ACTIVE', session_version: 9, memberships: []}
  ], total: 2, page: 0}}));
  await page.goto('/platform/identities');
  await page.getByRole('button', {name: 'Quản lý account-one', exact: true}).click();
  await page.getByLabel('Lý do thay đổi').fill('Retained account draft');
  version = 8;
  await page.getByRole('button', {name: 'Tải lại dữ liệu', exact: true}).click();
  await expect(page.getByLabel('Lý do thay đổi')).toHaveValue('Retained account draft');
  await page.getByRole('button', {name: 'Quản lý account-two', exact: true}).click();
  await expect(page.getByLabel('Lý do thay đổi')).toHaveValue('');
  await expect(page.getByRole('button', {name: 'Lưu thay đổi', exact: true})).toBeVisible();
  await page.getByLabel('Lý do thay đổi').fill('Reviewed second identity');
  await page.getByRole('combobox', {name: 'Trạng thái', exact: true}).selectOption('DISABLED');
  await page.getByRole('button', {name: 'Lưu thay đổi', exact: true}).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0].path).toBe(`/platform/console/identities/${other}`);
  expect(writes[0].body.version).toBe(9);
});


test('AI settings show saved values before editing and separate price approval', async ({ page }) => {
  await setup(page);
  await page.goto('/platform/ai/settings');
  await expect(page.getByRole('heading', { name: 'Vận hành hiện tại' })).toBeVisible();
  await expect(page.getByLabel('Trạng thái mới')).toBeHidden();
  await expect(page.getByRole('heading', { name: 'Phê duyệt giá nhà cung cấp' })).toHaveCount(0);
  await page.screenshot({path: '../data/platform-settings-desktop.png', fullPage: true});
  await page.getByRole('link', { name: 'Models & chính sách', exact: true }).click();
  await expect(page.locator('dd').filter({hasText: /^approved-model$/})).toBeVisible();
  await expect(page.locator('dd').filter({hasText: /^housing-v1$/})).toBeVisible();
  await expect(page.getByLabel('Models được phép (mỗi dòng một model)')).toBeHidden();
  await page.getByText('Chỉnh sửa models & chính sách', {exact: true}).click();
  await page.getByLabel('Models được phép (mỗi dòng một model)').fill('unsaved-model');
  await page.getByRole('button', {name: 'Tải lại dữ liệu', exact: true}).click();
  await expect(page.getByLabel('Models được phép (mỗi dòng một model)')).toHaveValue('unsaved-model');
  await expect(page.locator('dd').filter({hasText: /^approved-model$/})).toBeVisible();
  await page.getByRole('link', { name: 'Giá nhà cung cấp', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Giá đã phê duyệt gần nhất' })).toBeVisible();
  await expect(page.getByLabel('Nhà cung cấp', {exact: true})).toBeHidden();
  await page.getByText('Phê duyệt giá mới', {exact: true}).click();
  await expect(page.getByLabel('Nhà cung cấp', {exact: true})).toBeVisible();
  await page.setViewportSize({width: 390, height: 844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path: '../data/platform-settings-mobile.png', fullPage: true});
});

test('each chart owns its period, spinner and refresh without navigating or reloading the page', async ({ page }) => {
  const {reads} = await setup(page);
  await page.goto('/platform');
  const website = page.getByRole('region', {name: 'Lượt truy cập website', exact: true});
  const consultation = page.getByRole('region', {name: 'Khách bắt đầu tư vấn', exact: true});
  const agencies = page.getByRole('region', {name: 'Trạng thái đại lý', exact: true});
  for (const chart of [website, consultation, agencies]) await expect(chart).toHaveAttribute('aria-busy', 'false');
  await expect(page.getByText('Đại lý đang hoạt động', {exact: true})).toBeVisible();
  await expect(page.getByText('Tổng phiên tư vấn', {exact: true})).toBeVisible();
  await expect(website.getByText('Trục dọc: Lượt truy cập', {exact: true})).toBeVisible();
  await expect(consultation.getByText('Trục dọc: Phiên tư vấn', {exact: true})).toBeVisible();
  await expect(website.getByRole('button', {name: 'Tháng', exact: true})).toHaveAttribute('aria-pressed', 'true');
  const originalUrl = page.url(), before = reads.filter(r => r.path === '/platform/console/overview').length;
  await page.evaluate(() => { window.previousPlatformHeading = document.querySelector('main h1'); });
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  await page.route('**/api/hm/platform/console/overview?*', async route => {
    if (new URL(route.request().url()).searchParams.get('period') === 'day') await wait;
    await route.fallback();
  });
  await website.getByRole('button', {name: 'Ngày', exact: true}).click();
  await expect(website).toHaveAttribute('aria-busy', 'true');
  await expect(website.getByRole('status')).toContainText('Đang cập nhật biểu đồ');
  await expect(website.locator('.pc-spinner')).toBeVisible();
  await expect(consultation.getByRole('status')).toHaveCount(0);
  await expect(consultation.getByRole('button', {name: 'Tháng', exact: true})).toHaveAttribute('aria-pressed', 'true');
  expect(page.url()).toBe(originalUrl);
  expect(await page.evaluate(() => window.previousPlatformHeading === document.querySelector('main h1'))).toBe(true);
  release();
  await expect(website).toHaveAttribute('aria-busy', 'false');
  await expect(website.getByText('Trục ngang: Giờ (GMT+7)', {exact: true})).toBeVisible();
  await expect(consultation.getByText('Trục ngang: Ngày (GMT+7)', {exact: true})).toBeVisible();
  expect(reads.filter(r => r.path === '/platform/console/overview').length).toBe(before + 1);
  await consultation.getByRole('button', {name: 'Tuần', exact: true}).click();
  await expect(consultation).toHaveAttribute('aria-busy', 'false');
  await expect(website.getByRole('button', {name: 'Ngày', exact: true})).toHaveAttribute('aria-pressed', 'true');
  await page.screenshot({path: '../data/platform-overview-desktop.png', fullPage: true});
  await page.setViewportSize({width: 390, height: 844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path: '../data/platform-overview-mobile.png', fullPage: true});
  await page.goto('/platform/ai');
  const ai = page.getByRole('region', {name: 'Lượt gọi nhà cung cấp', exact: true});
  await expect(ai).toHaveAttribute('aria-busy', 'false');
  const aiUrl = page.url(), beforeAI = reads.filter(r => r.path === '/platform/console/ai').length;
  await ai.getByRole('button', {name: 'Ngày', exact: true}).click();
  await expect(ai).toHaveAttribute('aria-busy', 'false');
  await expect(ai.getByText('Trục dọc: Lượt gọi', {exact: true})).toBeVisible();
  expect(page.url()).toBe(aiUrl);
  expect(reads.filter(r => r.path === '/platform/console/ai').length).toBe(beforeAI + 1);
  await page.emulateMedia({reducedMotion: 'reduce'});
  await expect(page.getByRole('heading', {name: 'Sử dụng và độ phủ · tháng này'})).toBeVisible();
});

test('logout clears the console and returns to password login, including browser back', async ({ page }) => {
  const {writes} = await setup(page);
  let loggedOut = false;
  await page.route('**/api/hm/auth/logout', async route => {
    loggedOut = true;
    writes.push({path: '/auth/logout'});
    await route.fulfill({json: {ok: true}, headers: {'set-cookie': 'hm_sale=; Path=/api/hm; Max-Age=0'}});
  });
  await page.route('**/api/hm/auth/me', route => route.fulfill(loggedOut ? {status: 401, json: {detail: 'Sign in again'}} : {json: {platform_roles: ['OPERATOR']}}));
  await page.goto('/platform');
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toBeVisible();
  await page.getByRole('button', {name: 'Đăng xuất', exact: true}).click();
  await expect(page).toHaveURL(/\/staff\/login$/);
  await expect(page.getByLabel('Mật khẩu', {exact: true})).toBeVisible();
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toHaveCount(0);
  expect(writes.filter(w => w.path === '/auth/logout')).toHaveLength(1);
  await page.goto('/platform');
  await expect(page).toHaveURL(/\/staff\/login$/);
  await expect(page.getByLabel('Mật khẩu', {exact: true})).toBeVisible();
});

test('failed logout hides privileged data and offers a retry', async ({ page }) => {
  await setup(page);
  await page.route('**/api/hm/auth/logout', route => route.fulfill({status: 503, json: {detail: 'Unavailable'}}));
  await page.goto('/platform');
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toBeVisible();
  await page.getByRole('button', {name: 'Đăng xuất', exact: true}).click();
  await expect(page.locator('aside [role=alert]')).toContainText('Chưa xác nhận được đăng xuất');
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toHaveCount(0);
  await expect(page.getByRole('button', {name: 'Đăng xuất', exact: true})).toBeEnabled();
});

test('logout in another tab invalidates the platform view', async ({ page }) => {
  await setup(page);
  let ended = false;
  await page.route('**/api/hm/auth/me', route => route.fulfill(ended ? {status: 401, json: {detail: 'Sign in again'}} : {json: {platform_roles: ['OPERATOR']}}));
  await page.goto('/platform');
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toBeVisible();
  ended = true;
  await page.evaluate(() => window.dispatchEvent(new StorageEvent('storage', {key: 'hm_auth_signal', newValue: String(Date.now())})));
  await expect(page).toHaveURL(/\/staff\/login$/);
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toHaveCount(0);
});


test('website visits reuse a browsing session, expire after inactivity and skip admin pages', async ({ page }) => {
  await setup(page);
  const visits = [];
  await page.route('**/api/hm/customer/visit', async route => {
    visits.push(route.request().postDataJSON().visit_id);
    await route.fulfill({json: {ok: true}});
  });
  await page.goto('/about');
  await expect.poll(() => visits.length).toBeGreaterThan(0);
  const first = visits[0];
  await page.goto('/about');
  await expect.poll(() => visits.length).toBeGreaterThan(1);
  expect(new Set(visits).size).toBe(1);
  await page.evaluate(() => {
    const key = 'hm_website_visit', visit = JSON.parse(localStorage.getItem(key));
    visit.lastSeen = Date.now() - 31 * 60 * 1000;
    localStorage.setItem(key, JSON.stringify(visit));
  });
  await page.goto('/about');
  await expect.poll(() => new Set(visits).size).toBe(2);
  expect(visits.at(-1)).not.toBe(first);
  const beforeAdmin = visits.length;
  await page.goto('/platform');
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toBeVisible();
  expect(visits.length).toBe(beforeAdmin);
});


test('legacy platform login redirects to shared login and an operator completes MFA there', async ({ page }) => {
  await setup(page);
  let authenticated = false;
  const profile = {id: 'operator-id', username: 'operator', role: 'ADMIN', tenant_mode: true, platform_roles: ['OPERATOR'], memberships: [], membership_id: null};
  await page.route('**/api/hm/auth/me', route => route.fulfill(authenticated ? {json: profile} : {status: 401, json: {detail: 'Sign in'}}));
  await page.route('**/api/hm/auth/login', route => route.fulfill({json: {mfa_required: true, challenge: 'synthetic-challenge'}}));
  await page.route('**/api/hm/auth/mfa/verify', async route => {
    expect(route.request().postDataJSON()).toMatchObject({challenge: 'synthetic-challenge', code: '123456'});
    authenticated = true;
    await route.fulfill({json: profile});
  });
  await page.goto('/platform/login');
  await expect(page).toHaveURL(/\/staff\/login$/);
  await page.getByLabel('Email hoặc tên đăng nhập').fill('operator');
  await page.getByLabel('Mật khẩu', {exact: true}).fill('synthetic-password');
  await page.getByRole('button', {name: 'Đăng nhập', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'Xác thực tài khoản nền tảng'})).toBeVisible();
  await page.getByLabel('Mã xác thực', {exact: true}).fill('123456');
  await page.getByRole('button', {name: 'Xác thực', exact: true}).click();
  await expect(page).toHaveURL(/\/platform$/);
  await expect(page.getByRole('heading', {name: 'Tổng quan nền tảng'})).toBeVisible();
});
