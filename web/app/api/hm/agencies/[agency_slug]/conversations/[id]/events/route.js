import { proxyConversationEvents } from "../../../../../../../../lib/conversation-proxy";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

export async function GET(request, { params }) {
  const { id, agency_slug } = await params;
  return proxyConversationEvents(request, id, agency_slug);
}
