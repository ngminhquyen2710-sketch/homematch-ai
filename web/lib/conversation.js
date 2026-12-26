/**
 * Real-time SSE subscription helper for HomeMatch conversations with
 * monotonic cursor tracking, reconnection, and connection status reporting.
 */
import { agencyApiBase } from './agency';

export function subscribeToEvents(conversationId, onEvent, onError, onStatusChange, role, agencySlug) {
  if (typeof window === "undefined" || !conversationId) return () => {};

  let es = null;
  let closed = false;
  let retryTimer = null;
  let lastEventId = 0;
  const apiBase = agencyApiBase(agencySlug);

  function connect() {
    if (closed) return;
    try {
      if (onStatusChange) onStatusChange("connecting");

      let url = `${apiBase}/conversations/${encodeURIComponent(conversationId)}/events`;
      const params = new URLSearchParams();
      if (lastEventId > 0) params.set("last_event_id", String(lastEventId));
      if (role) params.set("role", role);
      const qs = params.toString();
      if (qs) url += `?${qs}`;

      es = new EventSource(url, { withCredentials: true });

      es.onopen = () => {
        if (!closed && onStatusChange) {
          onStatusChange("connected");
        }
      };
      es.addEventListener("rate.limited", (event) => {
        let seconds = 60;
        try { seconds = Math.max(1, Math.min(86400, Number(JSON.parse(event.data).retry_after) || 60)); } catch {}
        es.close();
        es = null;
        if (onStatusChange) onStatusChange("paused");
        window.dispatchEvent(new CustomEvent("homematch:rate-limit", {
          detail: { until: Date.now() + seconds * 1000 }
        }));
        retryTimer = setTimeout(connect, seconds * 1000);
      });

      const handleNamedEvent = (eventType) => (e) => {
        try {
          if (e.lastEventId) {
            const parsedId = Number(e.lastEventId);
            if (!isNaN(parsedId) && parsedId > lastEventId) {
              lastEventId = parsedId;
            }
          }
          const data = JSON.parse(e.data);
          if (data && typeof data.id === "number" && data.id > lastEventId) {
            lastEventId = data.id;
          }
          onEvent({ type: eventType, data });
        } catch (err) {
          console.error(`Error parsing ${eventType} event`, err);
        }
      };

      es.addEventListener("access.revoked", () => {
        closed = true;
        if (retryTimer) clearTimeout(retryTimer);
        if (es) es.close();
        onEvent({type: "access.revoked", data: {}});
        if (onStatusChange) onStatusChange("disconnected");
      });
      es.addEventListener("message.created", handleNamedEvent("message.created"));
      es.addEventListener("criteria.updated", handleNamedEvent("criteria.updated"));
      es.addEventListener("publication.updated", handleNamedEvent("publication.updated"));
      es.addEventListener("conversation.updated", handleNamedEvent("conversation.updated"));
      es.addEventListener("assistant.run.updated", handleNamedEvent("assistant.run.updated"));

      es.addEventListener("reset_required", (e) => {
        lastEventId = 0;
        try {
          const data = JSON.parse(e.data || "{}");
          onEvent({ type: "reset_required", data });
        } catch {
          onEvent({ type: "reset_required", data: {} });
        }
      });

      es.onerror = (err) => {
        if (es) {
          es.close();
          es = null;
        }
        if (!closed) {
          if (onStatusChange) onStatusChange("reconnecting");
          if (onError) onError(err);
          retryTimer = setTimeout(connect, 2000);
        }
      };
    } catch (err) {
      if (!closed) {
        if (onStatusChange) onStatusChange("reconnecting");
        retryTimer = setTimeout(connect, 2000);
      }
    }
  }

  connect();

  return () => {
    closed = true;
    if (onStatusChange) onStatusChange("disconnected");
    if (retryTimer) clearTimeout(retryTimer);
    if (es) {
      es.close();
      es = null;
    }
  };
}
