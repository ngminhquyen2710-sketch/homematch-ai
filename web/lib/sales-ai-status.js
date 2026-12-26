export function salesAiError(error) {
  const code = error?.message || '';
  if (/EXHAUSTED|PROVIDER_BUDGET_UNAVAILABLE|SANDBOX_BUDGET_UNAVAILABLE/.test(code))
    return 'Hạn mức AI đã hết. Liên hệ quản trị viên để bổ sung; bạn vẫn có thể chat và tìm nhà thủ công.';
  if (/AUTOMATIC_ANALYSIS_DISABLED|AGENCY_AI_DISABLED|PLATFORM_PAUSED/.test(code))
    return 'Quản trị viên đang tắt hỗ trợ AI. Bạn vẫn có thể tiếp tục tư vấn và tìm nhà thủ công.';
  if (/ACTIVE_TERM_REQUIRED|ACCESS_WINDOW_EXPIRED|SANDBOX_EXPIRED/.test(code))
    return 'Quyền sử dụng AI đã hết hạn. Liên hệ quản trị viên; bạn vẫn có thể tiếp tục chat.';
  return 'Hỗ trợ AI tạm thời gián đoạn. Thử lại sau; bạn vẫn có thể tiếp tục tư vấn.';
}

export function quotaLabel(quota) {
  if (quota?.remaining == null) return 'Hạn mức AI do quản trị viên quản lý';
  return `Hạn mức AI còn lại: ${quota.remaining} lượt`;
}
