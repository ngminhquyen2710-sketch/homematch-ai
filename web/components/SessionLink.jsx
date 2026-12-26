"use client";
import Link from 'next/link';
import { usePublicSession } from './PublicSession';
import { staffHome } from '../lib/ai-operations';
// Presentation only: destination pages and APIs still enforce their own permissions.
export default function SessionLink({ href, children, loginLabel = 'Đăng nhập', hideWhenSignedOut = false, plainWhenSignedOut = false, ...props }) {
  const user = usePublicSession();
  if (user?.tenant_mode && (href.startsWith('/workspace') || href.startsWith('/staff')) && !user.membership_id) {
    if (plainWhenSignedOut) return <span>{children}</span>;
    if (hideWhenSignedOut) return null;
    return <Link {...props} href={staffHome(user)}>{user.platform_roles?.length ? 'Mở bảng điều khiển' : 'Chọn đại lý'}</Link>;
  }
  if (user?.tenant_mode && user.membership_id) {
    const required = [['/workspace/team','team_read'],['/workspace/keys','key_manage'],['/workspace/ai','ai_manage'],
      ['/workspace/billing','billing_manage'],['/workspace/offboarding','billing_manage'],['/staff/chat','sales']].find(([prefix]) => href === prefix || href.startsWith(prefix+'/'));
    if (required && !user.permissions?.[required[1]]) {
      if (hideWhenSignedOut) return null;
      if (plainWhenSignedOut) return <span>{children}</span>;
      return <Link {...props} href={staffHome(user)}>Mở không gian làm việc</Link>;
    }
  }
  if (!user && hideWhenSignedOut) return null;
  if (!user && plainWhenSignedOut) return <span>{children}</span>;
  return <Link {...props} href={user ? href : '/staff/login'}>{user ? children : loginLabel}</Link>;
}
