import {notFound} from 'next/navigation';
import PlatformConsole from '../../../../../components/PlatformConsole';
export default async function Page({params}){const {id,section}=await params;if(!['setup','billing','ai','logs','members','support','lifecycle','audit'].includes(section))notFound();return <PlatformConsole tenantId={id} section={section}/>;}
