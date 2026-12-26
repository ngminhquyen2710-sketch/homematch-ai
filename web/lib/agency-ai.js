export const modeLabel = {OFF:'Không dùng AI', MANUAL:'Hỗ trợ theo yêu cầu', LIVE:'Copilot trực tiếp'};
export const featureLabel = {MANUAL:'Hỗ trợ theo yêu cầu', LIVE:'Copilot trực tiếp', CHATBOT:'Chatbot khách hàng', ANALYSIS:'Phân tích / tích hợp'};
export const stateLabel = {COMMITTED:'Hoàn tất', RESERVED:'Đang xử lý', UNKNOWN:'Đang đối soát', RELEASED:'Đã giải phóng'};
export const policyMode = policy => !policy?.enabled ? 'OFF' : policy.automatic_analysis ? 'LIVE' : 'MANUAL';
export const credits = value => value == null ? 'Chưa có dữ liệu' : new Intl.NumberFormat('vi-VN').format(value);
export const moment = value => value ? new Date(value).toLocaleString('vi-VN', {timeZone:'Asia/Ho_Chi_Minh',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'}) : 'Chưa ghi nhận';
export function policyBody(policy, mode) {
  return {version:policy.version, enabled:mode !== 'OFF', automatic_analysis:mode === 'LIVE',
    chatbot_enabled:mode !== 'OFF' && Boolean(policy.chatbot_enabled),
    preset_version:policy.preset_version || '', language:policy.language || 'vi', tone:policy.tone || 'PROFESSIONAL',
    allowed_project_ids:policy.allowed_project_ids || [], input_character_limit:policy.input_character_limit || 1000};
}
