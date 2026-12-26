// Cache edits with the authority they were based on; fetching metadata is not consent to rebase.
export function workflowBases(data) {
  const meta=data.conversation;
  const profile={ticket_version:meta.ticket_version,requirement_version:meta.requirement_version ?? null,
    proposal_id:data.proposal?.id ?? null,proposal_version:data.proposal?.version ?? null};
  return {profile,agreement:profile,draft:{id:data.draft?.id ?? null,version:data.draft?.version ?? null,
    status:data.draft?.status ?? null,requirement_version:meta.requirement_version ?? null},
    outcome:{version:meta.version},sharing:{id:data.publication?.id ?? null,ticket_version:meta.ticket_version},
    delivery:{id:data.publication?.id ?? null,ticket_version:meta.ticket_version}};
}

export function driftedParts(bases, next, dirtyParts) {
  return [...dirtyParts].filter(part=>next[part] && JSON.stringify(bases[part])!==JSON.stringify(next[part]));
}

export function hasUnsavedWorkflow(store) {
  return [...store.values()].some(entry=>entry.dirty);
}
