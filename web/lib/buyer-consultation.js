// Public timeline evidence only: a connected stream is not specialist presence.
export function effectiveRecommendationStatus(payload, now=Date.now()) {
  const deadline=Date.parse(payload?.source_fresh_until);
  return payload?.status==='CURRENT' && Number.isFinite(deadline) && deadline<=now ? 'EXPIRED' : payload?.status;
}

export function expireRecommendationMessages(messages, now=Date.now()) {
  let changed=false;
  const next=messages.map(message=>{
    if(message.kind!=='RECOMMENDATION' || effectiveRecommendationStatus(message.payload,now)!=='EXPIRED' || message.payload.status==='EXPIRED')return message;
    changed=true;
    return {...message,payload:{...message.payload,status:'EXPIRED'}};
  });
  return changed?next:messages;
}

export function buyerFlow(messages) {
  const saved = messages.filter(message => !message.failed && !message.optimistic);
  const proposal = saved.filter(message => message.kind === "CRITERIA_PROPOSAL").at(-1);
  const confirmation = saved.filter(message => message.kind === "CRITERIA_CONFIRMED" &&
    message.payload?.proposal_id === proposal?.payload?.proposal_id).at(-1);
  const lastCustomer = saved.filter(message => message.sender_role === "CUSTOMER").at(-1);
  const lastCustomerText = saved.filter(message => message.sender_role === "CUSTOMER" && message.kind === "TEXT").at(-1);
  const publication = saved.filter(message => message.kind === "RECOMMENDATION" && effectiveRecommendationStatus(message.payload) === "CURRENT").at(-1);
  const needsUpdate = Boolean(proposal && lastCustomerText && saved.indexOf(lastCustomerText) > saved.indexOf(proposal));
  const currentPublication = publication && saved.indexOf(publication) > saved.indexOf(lastCustomer);
  return { proposal, confirmation, needsUpdate, currentStep: currentPublication ? 3 : needsUpdate || !proposal ? 0 : confirmation || proposal.payload?.status === "CONFIRMED" ? 2 : 1 };
}

export function mergeBuyerMessages(serverMessages, localMessages) {
  const ids = new Set(serverMessages.map(message => message.client_message_id));
  return [...serverMessages, ...localMessages.filter(message =>
    (message.failed || message.optimistic) && !ids.has(message.client_message_id))];
}
