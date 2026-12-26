import { proxyConversationEvents } from "../../../../../../lib/conversation-proxy.js";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(request, { params }) {
  const { id } = await params;
  return proxyConversationEvents(request, id);
}
