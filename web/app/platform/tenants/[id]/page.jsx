import PlatformConsole from "../../../../components/PlatformConsole";
export default async function Page({ params }) {
  const { id } = await params;
  return <PlatformConsole tenantId={id} />;
}
