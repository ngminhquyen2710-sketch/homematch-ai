import { api } from './api';
import { agencyApiBase } from './agency';

// Share the request across homepage and chat. Parallel session creation can
// replace the customer cookie while the first conversation is still in use.
const sessionRequests = new Map();
export function createSessionOnce(unitId, { newChat = false } = {}) {
  const scope = agencyApiBase();
  if (newChat) sessionRequests.delete(scope);
  if (!sessionRequests.has(scope)) {
    const sessionRequest = api(newChat ? '/customer/session/new' : '/customer/session', 'POST', { entry_unit_id: unitId }, undefined, 'customer')
      .then(session => {
        if (typeof session?.conversation_id !== 'string' || !session.conversation_id) {
          throw new Error('Missing customer conversation');
        }
        return session;
      })
      .catch(error => { sessionRequests.delete(scope); throw error; });
    sessionRequests.set(scope, sessionRequest);
  }
  return sessionRequests.get(scope);
}
