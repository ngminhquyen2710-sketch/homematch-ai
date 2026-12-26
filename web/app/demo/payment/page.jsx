import { AgencySite } from '../../../components/AgencySite';
import PaymentDemo from '../../../components/PaymentDemo';
export const metadata = { title: 'Thanh toán VNPay | HomeMatch' };
export default function Page() {
  return <AgencySite title="Thanh toán"><PaymentDemo/></AgencySite>;
}
