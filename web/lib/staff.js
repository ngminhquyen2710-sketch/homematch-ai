import { api } from "./api.js";
import { collectPages } from './pagination.js';

export const staffApi = {
  me: () => api("/auth/me"),
  login: (username,password) => api("/auth/login","POST",{username,password}),
  logout: () => api("/auth/logout","POST",{}),
  overview: () => api("/staff/overview"),
  list: (resource,{q="",offset=0,status=""}={}) => {
    const query = new URLSearchParams({limit:"50",offset:String(offset)});
    if (["projects","properties","conversations"].includes(resource)) query.set("q",q);
    if (resource === "conversations") query.set("status",status);
    return api(`/staff/${resource}?${query}`);
  },
  save: (resource,body,create=false) => api(`/staff/${resource}${create ? "" : "/"+encodeURIComponent(body.id)}`,create ? "POST" : "PUT",body),
  createAccount: body => api("/staff/accounts","POST",body),
  editAccount: (id,body) => api(`/staff/accounts/${encodeURIComponent(id)}`,"PATCH",body),
  resetPassword: (id,body) => api(`/staff/accounts/${encodeURIComponent(id)}/password`,"POST",body),
  conversation: (id,before) => api(`/staff/conversations/${encodeURIComponent(id)}${before ? "?before_seq="+before : ""}`),
  assign: (id,version,sale_id) => api(`/staff/conversations/${encodeURIComponent(id)}/assignment`,"POST",{version,sale_id}),
  close: (id,version) => api(`/staff/conversations/${encodeURIComponent(id)}/close`,"POST",{version}),
};

export const projectDefaults = {id:"",name:"",district:"",developer:"",legal_status:"",description:"",cover:null,published:false,archived:false,version:0};
export const propertyDefaults = {id:"",project_id:null,property_type:"APARTMENT",title:"",description:"",city:"",district:"",address:null,legal_status:null,latitude:null,longitude:null,source_provider:null,source_listing_id:null,price:1000000000,bedrooms:null,area:45,floor:null,storeys:null,entrance_direction:null,balcony:null,view:null,amenities:[],availability:"UNKNOWN",published:false,archived:false,media:[],version:0};
export const resourceFields = {
  projects: Object.keys(projectDefaults), properties: Object.keys(propertyDefaults)
};

export function writePayload(resource, row) {
  const payload = Object.fromEntries(resourceFields[resource].map(key => [key,row[key]]));
  const photo = (p) => ({asset_id:p.asset_id, alt:p.alt, caption:p.caption || "", is_illustration:p.is_illustration !== false});
  if (resource === "properties") payload.media = (row.media || []).map(photo);
  if (resource === "projects") payload.cover = row.cover ? photo(row.cover) : null;
  return payload;
}

export function announceAuth(user) {
  const privateFields = new Set(["recovery_codes", "secret", "challenge", "code", "password"]);
  const profile = user ? Object.fromEntries(Object.entries(user).filter(([key]) => !privateFields.has(key))) : null;
  window.dispatchEvent(new CustomEvent("hm_auth_change", {detail:profile}));
  // The signal contains no credentials or account data.
  try { localStorage.setItem("hm_auth_signal",String(Date.now())); } catch { /* Same-tab authentication still works when storage is blocked. */ }
}

export async function allProjects() {
  return collectPages(offset => staffApi.list('projects', { offset }));
}
