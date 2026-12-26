// Every browser spec has one release owner. Live evidence requires separate credentials.
export const browserLanes = {
  core: ["agency-ai-dashboard.spec.js", "agency-pilot.spec.js", "ai-operations.spec.js",
    "application-hardening.spec.js", "buyer-journey.spec.js", "catalog-selects.spec.js", "first-login-guide.spec.js",
    "consultation.spec.js", "header_and_slider.spec.js", "identity-lifecycle.spec.js",
    "interface-redesign.spec.js", "platform-ai-audit.spec.js", "rate-limit.spec.js",
    "result.spec.js", "sales-legacy-ai.spec.js", "staff-chat-improvements.spec.js", "staff-chat-layout.spec.js", "workspace-role-repair.spec.js"],
  media: ["media.spec.js", "staff-dashboard.spec.js"],
  live: ["gate2-live.spec.js", "ai-flow-evidence.spec.js"],
  workflow: ["comprehensive-audit.spec.js", "consultation-workflow.spec.js", "consultation-result.spec.js", "consultation-recheck.spec.js"],
  payment: ["payment-demo.spec.js"],
  audit: ["audit-live.spec.js"],
};
