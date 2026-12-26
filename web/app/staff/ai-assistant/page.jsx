"use client";
import AgencyAiPage from '../../workspace/ai/page';
import LegacyAiSettings from '../../../components/LegacyAiSettings';
import { useStaff } from '../../../components/StaffShell';
import '../../workspace/workspace.css';
export default function Page() {
  const { user } = useStaff();
  if (!user) return <p role="status">Đang kiểm tra quyền…</p>;
  return user.membership_id ? <div className="workspace"><AgencyAiPage /></div> : <LegacyAiSettings />;
}
