"use client";
import { useEffect, useState } from 'react';
import { api } from '../../../lib/api';
import PropertyDemo from '../../../components/PropertyDemo';

export default function AgencyHome() {
  const [agency,setAgency] = useState(null), [error,setError] = useState('');
  useEffect(()=>{let active=true;api('/capabilities').then(d=>{if(active)setAgency(d.agency);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[]);
  if(error)return <main className="hm-public"><p role="alert">{error}</p></main>;
  if(!agency)return <main className="hm-public"><p role="status">Đang tải đại lý…</p></main>;
  return <><p className="hm-kicker" style={{textAlign:'center',padding:'16px'}}>Bất động sản · {agency.name}</p><PropertyDemo/></>;
}
