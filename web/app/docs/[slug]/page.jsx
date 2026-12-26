import { notFound } from 'next/navigation';
import DocumentationShell from '../../../components/DocumentationShell';
import { guides, guideItems } from '../../../lib/guides';
export function generateStaticParams() {return guides.map(({slug}) => ({slug}));}
export async function generateMetadata({params}) {const {slug}=await params;return {title:`${guides.find(item=>item.slug===slug)?.title || 'Hướng dẫn'} — HomeMatch`};}
export default async function GuidePage({params}) {
  const {slug}=await params; const guide=guides.find(item=>item.slug===slug); if(!guide) notFound();
  return <DocumentationShell title={guide.title} items={guideItems} toc={[{id:slug,title:guide.title}]}>{guide.content}</DocumentationShell>;
}
